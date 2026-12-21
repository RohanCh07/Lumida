"""Plain-English questions about a database (0.6): "what broke in orders this week?",
"which tables hold emails?", "is anything wrong with payments?".

The answer comes from what Lumida already knows (tables, health, problems, incidents,
changes, links, where personal data lives), never from the data itself: nothing is
queried in the customer's database and no row value is sent anywhere. Two ways:

- **with AI** (``LUMIDA_LLM_PROVIDER``): the model gets that summary and the question and
  answers in a few sentences, citing what it used. An answer that quotes a number the
  summary doesn't contain, or cites something that doesn't exist, is refused, like the
  finding explanations;
- **without AI** (or offline): a search over the same summary, best matches first.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from lumida.changes.timeline import recent_changes
from lumida.discovery.map import database_map
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    Asset,
    AssetColumn,
    DataSource,
    Finding,
    Incident,
    IncidentStatus,
    utcnow,
)
from lumida.reasoning.explain import unsupported_numbers
from lumida.reasoning.llm import LLMClient, LLMError
from lumida.reasoning.replies import parse_json_reply
from lumida.semantic.access import personal_data_columns

MAX_QUESTION = 500
MAX_ANSWER = 1500
MAX_PROBLEMS = 80
MAX_TABLES = 300
CHANGE_DAYS = 14
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "show",
        "tell",
        "that",
        "the",
        "their",
        "there",
        "this",
        "to",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "all",
        "about",
        "since",
        "last",
        "week",
        "today",
        "yesterday",
        "wrong",
        "broke",
        "broken",
        "table",
        "tables",
        "database",
        "data",
    }
)

SYSTEM_PROMPT = """You answer questions about one database for the people who run it, using
only the JSON summary you are given (what a data-quality tool knows about the database:
its tables with row counts and health from 0 to 100, open problems, incidents, recent
changes, links between tables, and columns holding personal data). You never see the data.

Rules:
- Answer in at most 5 short sentences of plain English. No Markdown headings.
- Use only facts in the summary. Quote numbers exactly as they appear there; never compute
  or estimate new ones.
- If the summary doesn't contain the answer, say so plainly and say what Lumida does know
  that is closest.
- Cite what you used, by the ids in the summary: problems as "p:<id>", tables as
  "t:<schema.table>", incidents as "i:<number>".

Reply with JSON only: {"answer": "...", "cites": ["p:...", "t:...", "i:..."]}"""


class QuestionError(ValueError):
    pass


@dataclass(frozen=True)
class Cite:
    kind: str  # problem | table | incident
    ref: str  # finding id, "schema.table", incident number
    label: str


@dataclass
class Answer:
    question: str
    text: str
    cites: list[Cite] = field(default_factory=list)
    by: str = "search"  # "search", or "<provider>/<model>"


def _check_question(question: str) -> str:
    q = " ".join(question.split())
    if not q:
        raise QuestionError("ask a question, e.g. 'what broke in orders this week?'")
    if len(q) > MAX_QUESTION:
        raise QuestionError(f"keep the question under {MAX_QUESTION} characters")
    return q


def question_context(session: Session, source: DataSource, now: datetime) -> dict[str, Any]:
    """What Lumida knows about the database, in names and numbers. Problem titles are as
    stored (they quote counts, not row values). ``_problem_ids`` maps the short ids to the
    full ones and is never sent."""
    found = database_map(session, source)
    problems = session.execute(
        select(Finding, Asset.schema_name, Asset.name)
        .outerjoin(Asset, Asset.asset_key == Finding.asset_key)
        .where(Finding.data_source_id == source.id, Finding.status.in_(ACTIVE_FINDING_STATUSES))
        .order_by(Finding.last_detected_at.desc())
        .limit(MAX_PROBLEMS)
    ).all()
    columns = {k: n for k, n in session.execute(
        select(AssetColumn.column_key, AssetColumn.name)
        .where(AssetColumn.column_key.in_([f.column_key for f, _, _ in problems if f.column_key]))
    )}  # fmt: skip
    incidents = session.scalars(
        select(Incident).where(Incident.data_source_id == source.id,
                               Incident.status == IncidentStatus.OPEN)
    ).all()  # fmt: skip
    changes = recent_changes(session, source, until=now, days=CHANGE_DAYS)
    return {
        "database": source.name,
        "kind": source.kind.value,
        "today": now.date().isoformat(),
        "tables": [
            {"id": f"t:{n.table}", "rows": n.rows,
             "health": None if n.health is None else round(n.health),
             "open_problems": sum(n.problems.values())}
            for n in found.nodes[:MAX_TABLES] if n.in_source
        ],
        "problems": [
            {"id": f"p:{str(f.id)[:8]}", "severity": f.severity.value, "kind": f.check_name,
             "table": f"{schema}.{name}" if schema else None,
             "column": columns.get(f.column_key) if f.column_key else None,
             "title": f.title, "since": f.first_detected_at.date().isoformat(),
             "status": f.status.value}
            for f, schema, name in problems
        ],
        "incidents": [
            {"id": f"i:{i.number}", "title": i.title, "severity": i.severity.value,
             "owner": i.owner, "since": i.created_at.date().isoformat()}
            for i in incidents
        ],
        "recent_changes": [
            {"at": c.at.date().isoformat(), "kind": c.kind, "title": c.title, "table": c.table}
            for c in changes.changes
        ],
        "links": [
            {"from": f"{e.child}({', '.join(e.child_columns)})", "to": e.parent,
             "declared": e.kind == "declared", "status": e.status}
            for e in found.edges[:200]
        ],
        "_problem_ids": {f"p:{str(f.id)[:8]}": str(f.id) for f, _, _ in problems},
        "personal_data": [
            {"column": f"{c.table}.{c.column}", "kinds": c.kinds}
            for c in personal_data_columns(session, source)
        ],
    }  # fmt: skip


def _cites(raw: Any, context: dict[str, Any]) -> list[Cite]:
    known_tables = {t["id"] for t in context["tables"]}
    known_problems = {p["id"]: p for p in context["problems"]}
    known_incidents = {i["id"]: i for i in context["incidents"]}
    out: list[Cite] = []
    for item in raw if isinstance(raw, list) else []:
        ref = str(item)
        if ref in known_tables:
            out.append(Cite("table", ref[2:], ref[2:]))
        elif ref in known_problems:
            out.append(Cite("problem", context["_problem_ids"][ref], known_problems[ref]["title"]))
        elif ref in known_incidents:
            out.append(Cite("incident", ref[2:], known_incidents[ref]["title"]))
    return list(dict.fromkeys(out))[:10]


def ask_llm(
    session: Session, source: DataSource, question: str, llm: LLMClient, now: datetime | None = None
) -> Answer:
    """One LLM call; the answer is checked before anyone sees it."""
    q = _check_question(question)
    context = question_context(session, source, now or utcnow())
    summary = {k: v for k, v in context.items() if not k.startswith("_")}
    shared = json.dumps(summary, default=str)
    reply = llm.complete_json(SYSTEM_PROMPT, json.dumps({"question": q, "summary": summary}))
    data = parse_json_reply(reply.text)
    if not isinstance(data, dict) or not str(data.get("answer") or "").strip():
        raise LLMError("the AI's answer was empty")
    text = str(data["answer"]).strip()[:MAX_ANSWER]
    unknown = unsupported_numbers(text, shared + q)
    if unknown:
        shown = ", ".join(unknown[:3])
        raise LLMError(f"the AI's answer quoted numbers Lumida doesn't know ({shown}); rephrase")
    return Answer(q, text, _cites(data.get("cites"), context), by=f"{reply.provider}/{reply.model}")


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9_]+", text.lower()) if len(w) > 2 and w not in STOPWORDS]


def search(session: Session, source: DataSource, question: str, now: datetime | None = None,
           limit: int = 8) -> Answer:  # fmt: skip
    """Without AI: the tables, problems and incidents whose names share the most words
    with the question (``order`` matches ``orders`` and ``order_items``)."""
    q = _check_question(question)
    words = _words(q)
    context = question_context(session, source, now or utcnow())
    scored: list[tuple[int, Cite]] = []

    def score(*texts: str | None) -> int:
        hay = " ".join(t for t in texts if t).lower().replace("_", " ").replace(".", " ")
        return sum(1 for w in words if w.rstrip("s") in hay)

    for t in context["tables"]:
        if s := score(t["id"][2:]):
            scored.append((s * 3 + t["open_problems"], Cite("table", t["id"][2:], t["id"][2:])))
    for p in context["problems"]:
        if s := score(p["title"], p["table"], p["column"], p["kind"]):
            full = context["_problem_ids"][p["id"]]
            scored.append((s * 2, Cite("problem", full, p["title"])))
    for i in context["incidents"]:
        if s := score(i["title"]):
            scored.append((s * 2, Cite("incident", i["id"][2:], i["title"])))
    scored.sort(key=lambda x: -x[0])
    cites = [c for _, c in scored[:limit]]
    if not words:
        text = "Ask about a table, a column or a kind of problem, e.g. 'problems in orders'."
    elif not cites:
        text = f"Nothing Lumida knows about {source.name} matches {', '.join(words)}."
    else:
        text = f"{len(cites)} things match {', '.join(words)}. Turn on AI for answers in sentences."
    return Answer(q, text, cites)
