"""The audit report as a page: self-contained HTML (inline styles, no scripts, nothing
loaded from elsewhere; prints well to PDF) or Markdown (for a wiki or a pull request).

Every value from the store goes through ``html.escape``: table and column names are the
customer's, and a report must never run markup from them.
"""

from datetime import datetime
from html import escape

from lumida.audit.report import AuditReport

SEVERITY_COLORS = {
    "critical": "#b42318",
    "high": "#d9480f",
    "medium": "#b7791f",
    "low": "#4b5563",
    "info": "#6b7280",
}
KIND_NAMES = {"postgres": "PostgreSQL", "mysql": "MySQL", "sqlserver": "SQL Server",
              "oracle": "Oracle", "snowflake": "Snowflake"}  # fmt: skip


def _day(at: datetime | None) -> str:
    return at.strftime("%d %b %Y") if at else "never"


def _when(at: datetime | None) -> str:
    return at.strftime("%d %b %Y, %H:%M UTC") if at else "never"


def _health_word(score: float | None) -> str:
    if score is None:
        return "not scored yet"
    return "healthy" if score >= 85 else "needs attention" if score >= 60 else "unhealthy"


# --- HTML ----------------------------------------------------------------------------------

CSS = """
:root { --ink:#18181b; --muted:#5b5b66; --line:#e4e4e7; --soft:#f7f6f3; --accent:#a8834a; }
* { box-sizing: border-box; }
body { margin:0; background:#fff; color:var(--ink);
  font: 14px/1.55 "Geist", "Inter", -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 900px; margin: 0 auto; padding: 48px 40px 64px; }
h1 { font-size: 30px; line-height: 1.15; margin: 6px 0 4px; letter-spacing: -0.01em; }
h2 {
  font-size: 18px;
  margin: 40px 0 10px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
h3 { font-size: 14px; margin: 18px 0 6px; }
p { margin: 6px 0; }
code, .mono {
  font-family: "JetBrains Mono", ui-monospace, Menlo, Consolas, monospace;
  font-size: 12.5px;
}
.kicker {
  text-transform: uppercase;
  letter-spacing: .12em;
  font-size: 11px;
  color: var(--accent);
  font-weight: 600;
}
.muted { color: var(--muted); }
.small { font-size: 12.5px; }
.brand {
  display:flex;
  justify-content:space-between;
  align-items:center;
  font-size: 12.5px;
  color: var(--muted);
}
.brand b { color: var(--ink); letter-spacing: .02em; }
.tiles { display:grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin: 22px 0 8px; }
.tile {
  background: var(--soft);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 14px;
}
.tile b { display:block; font-size: 24px; line-height: 1.2; }
.tile span { font-size: 12px; color: var(--muted); }
.takeaways {
  background: #fbf8f1;
  border-left: 3px solid var(--accent);
  padding: 12px 16px;
  border-radius: 0 8px 8px 0;
}
.takeaways li { margin: 4px 0; }
table { width: 100%; border-collapse: collapse; margin: 8px 0; font-size: 13px; }
th {
  text-align: left;
  font-weight: 600;
  color: var(--muted);
  font-size: 11.5px;
  text-transform: uppercase;
  letter-spacing: .06em;
}
th, td { padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: top; }
td.num, th.num { text-align: right; white-space: nowrap; }
.sev {
  display:inline-block;
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: .05em;
  white-space: nowrap;
}
.problem {
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 10px 14px;
  margin: 8px 0;
  break-inside: avoid;
}
.problem p { color: var(--muted); font-size: 13px; }
.bar { height: 6px; background: var(--line); border-radius: 3px; overflow: hidden; }
.bar i { display:block; height: 100%; background: var(--accent); }
footer {
  margin-top: 40px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
  font-size: 12px;
  color: var(--muted);
}
@media print {
  main { padding: 0; max-width: none; }
  h2 { break-after: avoid; }
  .tile, .problem, tr { break-inside: avoid; }
  @page { size: A4; margin: 16mm 14mm; }
}
"""


def _sev(severity: str) -> str:
    color = SEVERITY_COLORS.get(severity, "#4b5563")
    return f'<span class="sev" style="color:{color}">{escape(severity)}</span>'


def _rows(headers: list[str], rows: list[list[str]], numeric: set[int] | None = None) -> str:
    numeric = numeric or set()
    head = "".join(f'<th{" class=num" if i in numeric else ""}>{escape(h)}</th>'
                   for i, h in enumerate(headers))  # fmt: skip
    body = "".join(
        "<tr>" + "".join(f'<td{" class=num" if i in numeric else ""}>{cell}</td>'
                         for i, cell in enumerate(row)) + "</tr>"
        for row in rows
    )  # fmt: skip
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def to_html(r: AuditReport) -> str:
    e = escape
    kind = KIND_NAMES.get(r.kind, r.kind)
    health = f"{r.health:.0f}" if r.health is not None else "-"
    tiles = [
        (f"{health}<small style='font-size:13px;color:#5b5b66'> / 100</small>",
         f"Health score, {_health_word(r.health)}"),
        (str(r.problems_total), "Problems needing attention"),
        (f"{r.tables:,}", f"Tables watched ({r.columns:,} columns)"),
        (str(r.found_links_total), "Hidden links between tables"),
        (str(len(r.personal_data)), "Columns holding personal data"),
        (str(len(r.incidents)), "Open incidents"),
    ]  # fmt: skip
    out = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        f"<title>Database health audit: {e(r.source)}</title>",
        f"<style>{CSS}</style></head><body><main>",
        "<div class='brand'><b>LUMIDA</b><span>Database health audit · "
        f"{e(_day(r.generated_at))}</span></div>",
        "<div class='kicker' style='margin-top:28px'>Database health audit</div>",
        f"<h1>{e(r.source)}</h1>",
        f"<p class='muted'>{e(kind)} · {r.tables:,} tables, {r.views:,} views in "
        f"{len(r.schemas)} schema{'s' if len(r.schemas) != 1 else ''} · "
        f"{r.runs} run{'s' if r.runs != 1 else ''} since {e(_day(r.first_run_at))}, "
        f"last {e(_when(r.last_run_at))}"
        + (f" ({e(r.last_run_status)})" if r.last_run_status else "")
        + "</p>",
        "<div class='tiles'>"
        + "".join(f"<div class='tile'><b>{v}</b><span>{e(k)}</span></div>" for v, k in tiles)
        + "</div>",
        "<h3>In short</h3><ul class='takeaways'>"
        + "".join(f"<li>{e(t)}</li>" for t in r.takeaways)
        + "</ul>",
    ]

    # Health
    if r.health is not None:
        out.append("<h2>Health</h2>")
        out.append(
            "<p class='muted small'>100 means no open problems. Each table loses points "
            "for its open problems, more for severe ones; schemas and the whole database "
            "average their tables, weighted by how critical people marked them.</p>"
        )
        if r.schema_health:
            out.append(_rows(["Part (schema)", "Health", ""], [
                [f"<code>{e(name)}</code>", f"{score:.0f}",
                 f"<div class='bar'><i style='width:{max(score, 2):.0f}%'></i></div>"]
                for name, score in r.schema_health.items()
            ], {1}))  # fmt: skip
        if r.worst_tables:
            out.append("<h3>Tables that need the most care</h3>")
            out.append(_rows(["Table", "Health", "Open problems"], [
                [f"<code>{e(t.table)}</code>", f"{t.score:.0f}", str(t.problems)]
                for t in r.worst_tables
            ], {1, 2}))  # fmt: skip

    # Problems
    out.append("<h2>Problems</h2>")
    if not r.problems_total:
        out.append("<p>No open problems.</p>")
    else:
        by_sev = ", ".join(f"{n} {e(s)}" for s, n in r.by_severity.items())
        out.append(f"<p>{r.problems_total} open: {by_sev}.</p>")
        out.append(_rows(["Kind", "Problems"],
                         [[e(k), str(n)] for k, n in r.by_category.items()], {1}))  # fmt: skip
        minor = sum(r.minor_by_check.values())
        shown = len(r.problems)
        more = f" (the {shown} most severe)" if shown < r.problems_total - minor else ""
        out.append(f"<h3>Details{more}</h3>")
        for p in r.problems:
            where = f" · <code>{e(p.table)}</code>" if p.table else ""
            out.append(
                f"<div class='problem'>{_sev(p.severity)} "
                f"<span class='muted small'>· {e(p.category)}"
                f"{where} · first seen {e(_day(p.first_seen))}"
                + (" · confirmed by a person" if p.status == "confirmed" else "")
                + f"</span><div><b>{e(p.title)}</b></div>"
                + (f"<div>{e(p.means)}</div>" if p.means else "")
                + f"<p>{e(p.description)}</p></div>"
            )
        if minor:
            kinds = ", ".join(f"{n} {e(check)}" for check, n in r.minor_by_check.items())
            out.append(f"<p class='muted small'>Also {minor} minor problem"
                       f"{'s' if minor != 1 else ''} (low severity): {kinds}.</p>")  # fmt: skip

    # Relationships and structure
    out.append("<h2>Links between tables</h2>")
    out.append(f"<p>The database itself lists {r.declared_links} link"
               f"{'s' if r.declared_links != 1 else ''} between tables. Lumida found "
               f"{r.found_links_total} more from names, matching values "
               "and the queries the application runs.</p>")  # fmt: skip
    if r.found_links:
        out.append(_rows(["This field", "Points to", "How sure", "Status"], [
            [f"<code>{e(link.child)}</code>", f"<code>{e(link.parent)}</code>",
             f"{link.confidence:.0%}" if link.confidence is not None else "-",
             "confirmed" if link.status == "confirmed" else "to review"]
            for link in r.found_links
        ], {2}))  # fmt: skip
    if r.no_primary_key_total:
        out.append(f"<h3>Tables without a primary key ({r.no_primary_key_total})</h3>")
        out.append(
            "<p>"
            + ", ".join(f"<code>{e(t)}</code>" for t in r.no_primary_key)
            + (" …" if r.no_primary_key_total > len(r.no_primary_key) else "")
            + "</p>"
        )

    # Personal data
    out.append("<h2>Where personal data lives</h2>")
    if r.personal_data:
        out.append(
            "<p class='muted small'>Counted inside the database from a sample of each "
            "table; no value was read out. Share = part of the values that look like "
            "it.</p>"
        )
        out.append(_rows(["Column", "Holds"], [
            [f"<code>{e(p.column)}</code>",
             ", ".join(f"{e(k.replace('_', ' '))} ({share:.0%})" for k, share in p.kinds.items())]
            for p in r.personal_data
        ]))  # fmt: skip
    else:
        out.append("<p>No personal data found in the columns checked.</p>")
    if r.personal_data_unexpected:
        out.append(
            f"<p><b>{r.personal_data_unexpected}</b> of these are in columns whose name "
            "doesn't say so: easy to leak, and missed by deletion requests.</p>"
        )

    # Incidents and changes
    if r.incidents:
        out.append("<h2>Open incidents</h2>")
        out.append(_rows(["#", "Incident", "Severity", "Problems", "Owner"], [
            [str(i.number), e(i.title), _sev(i.severity), str(i.problems), e(i.owner or "nobody")]
            for i in r.incidents
        ], {0, 3}))  # fmt: skip
    out.append("<h2>What changed in the last 7 days</h2>")
    if r.changes:
        out.append(_rows(["When", "What"], [
            [f"<span class='mono'>{e(c.at.strftime('%d %b %H:%M'))}</span>", e(c.title)]
            for c in r.changes
        ]))  # fmt: skip
        if r.changes_more:
            out.append(f"<p class='muted small'>… and {r.changes_more} more.</p>")
    else:
        out.append("<p>No schema changes, row-count jumps, failed scans or recorded deploys.</p>")

    # Method
    track = ""
    if r.confirmed or r.rejected:
        track = (f" People have reviewed {r.confirmed + r.rejected} problems so far: "
                 f"{r.confirmed} confirmed as real, {r.rejected} rejected.")  # fmt: skip
    out.append(
        "<footer><p><b>How this was measured.</b> Lumida ran inside your network with a "
        "read-only login. Every measurement was computed inside the database; only names, "
        "counts and other aggregates were kept, and nothing was sent to Lumida's makers. "
        f"{r.active_rules} approved business rule{'s' if r.active_rules != 1 else ''} were "
        f"checked{f', {r.proposed_rules} more await review' if r.proposed_rules else ''}."
        f"{e(track)}</p>"
        f"<p>Generated {e(_when(r.generated_at))} by Lumida {e(r.version)}. "
        "lumida.rohanchauhan.in</p></footer>"
    )
    out.append("</main></body></html>")
    return "\n".join(out)


# --- Markdown ------------------------------------------------------------------------------


def _md(text: str) -> str:
    """Names in Markdown: no table breaks, no markup from the customer's names."""
    return text.replace("|", "\\|").replace("`", "'").replace("\n", " ")


def to_markdown(r: AuditReport) -> str:
    kind = KIND_NAMES.get(r.kind, r.kind)
    health = f"{r.health:.0f}/100 ({_health_word(r.health)})" if r.health is not None else "-"
    lines = [
        f"# Database health audit: {_md(r.source)}",
        "",
        f"{kind} · {r.tables:,} tables, {r.views:,} views, {r.columns:,} columns · "
        f"{r.runs} runs since {_day(r.first_run_at)}, last {_when(r.last_run_at)}  ",
        f"Generated {_when(r.generated_at)} by Lumida {r.version}",
        "",
        "| Health | Open problems | Hidden links | Personal-data columns | Open incidents |",
        "|---|---|---|---|---|",
        f"| {health} | {r.problems_total} | {r.found_links_total} | {len(r.personal_data)} "
        f"| {len(r.incidents)} |",
        "",
        "## In short",
        "",
        *(f"- {_md(t)}" for t in r.takeaways),
    ]
    if r.worst_tables:
        lines += ["", "## Tables that need the most care", "", "| Table | Health | Problems |",
                  "|---|---:|---:|"]  # fmt: skip
        lines += [f"| `{_md(t.table)}` | {t.score:.0f} | {t.problems} |" for t in r.worst_tables]
    lines += ["", "## Problems", ""]
    if r.problems_total:
        lines.append(", ".join(f"{n} {s}" for s, n in r.by_severity.items()) + ".")
        lines += ["", "| Severity | Problem | Table | First seen |", "|---|---|---|---|"]
        lines += [
            f"| {p.severity} | {_md(p.title)} | {f'`{_md(p.table)}`' if p.table else ''} "
            f"| {_day(p.first_seen)} |"
            for p in r.problems
        ]
        if r.minor_by_check:
            kinds = ", ".join(f"{n} {check}" for check, n in r.minor_by_check.items())
            lines += ["", f"Also {sum(r.minor_by_check.values())} minor (low severity): {kinds}."]
    else:
        lines.append("No open problems.")
    lines += ["", "## Links between tables", "",
              f"Declared: {r.declared_links}. Found by Lumida: {r.found_links_total}."]  # fmt: skip
    if r.found_links:
        lines += ["", "| Child | Parent | Confidence | Status |", "|---|---|---:|---|"]
        lines += [
            f"| `{_md(link.child)}` | `{_md(link.parent)}` | "
            f"{f'{link.confidence:.0%}' if link.confidence is not None else '-'} | {link.status} |"
            for link in r.found_links
        ]
    if r.no_primary_key_total:
        lines += ["", f"Tables without a primary key ({r.no_primary_key_total}): "
                  + ", ".join(f"`{_md(t)}`" for t in r.no_primary_key)]  # fmt: skip
    lines += ["", "## Where personal data lives", ""]
    if r.personal_data:
        lines += ["| Column | Holds |", "|---|---|"]
        lines += [
            f"| `{_md(p.column)}` | "
            + ", ".join(f"{k.replace('_', ' ')} ({s:.0%})" for k, s in p.kinds.items())
            + " |"
            for p in r.personal_data
        ]
    else:
        lines.append("No personal data found in the columns checked.")
    if r.incidents:
        lines += ["", "## Open incidents", "", "| # | Incident | Severity | Problems | Owner |",
                  "|---:|---|---|---:|---|"]  # fmt: skip
        lines += [f"| {i.number} | {_md(i.title)} | {i.severity} | {i.problems} | "
                  f"{_md(i.owner or 'nobody')} |" for i in r.incidents]  # fmt: skip
    lines += ["", "## What changed in the last 7 days", ""]
    lines += [f"- {c.at:%d %b %H:%M}: {_md(c.title)}" for c in r.changes] or [
        "Nothing recorded or measured."
    ]
    lines += ["", "---", "",
              "Measured by Lumida inside your network with a read-only login; only names and "
              "aggregates were kept, nothing was sent anywhere.", ""]  # fmt: skip
    return "\n".join(lines)
