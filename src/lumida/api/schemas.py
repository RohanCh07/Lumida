"""What the API sends and accepts. Names and numbers only: no connection URLs, no secrets.

Evidence is passed through as stored: it holds measurements and offending-row IDs, the
same as ``lumida finding show`` prints (raw values only where the customer opted in).
"""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class RunOut(BaseModel):
    id: uuid.UUID
    status: str
    started_at: datetime
    finished_at: datetime | None
    error_message: str | None
    stats: dict[str, Any]


class SourceOut(BaseModel):
    name: str
    kind: str
    connection_ref: str | None  # the *name* of the setting holding the URL, never the URL
    alert_webhook_ref: str | None = None  # the *name* of its own webhook setting; None = default
    alerts_to: str = "the console"  # where its alerts go, in words
    run_at: str | None  # local "HH:MM"; None = not scheduled
    timezone: str
    include_schemas: list[str]
    exclude_schemas: list[str]
    created_at: datetime
    disabled: bool
    baseline_done: bool  # False until the first ("quiet baseline") run finished
    health_score: float | None
    open_findings: dict[str, int]  # severity -> count, open + confirmed
    open_by_category: dict[str, int] = Field(default_factory=dict)  # category -> count
    tables: int = 0  # tables and views Lumida currently sees
    last_run: RunOut | None


class ScoreOut(BaseModel):
    score: float
    worst_table: float | None = None
    open_findings: dict[str, int]


class TableScoreOut(ScoreOut):
    table: str


class HealthOut(BaseModel):
    computed_at: datetime
    source: ScoreOut
    previous_score: float | None
    schemas: dict[str, ScoreOut]
    tables: list[TableScoreOut]  # worst first


class HealthPoint(BaseModel):
    at: datetime
    score: float
    open_findings: dict[str, int]  # severity -> count at that run


class RowCountPoint(BaseModel):
    at: datetime
    rows: int


class TableHistory(BaseModel):
    table: str  # schema.table
    rows: int | None  # latest
    last_modified_at: datetime | None  # when its data last changed, if the database says
    points: list[RowCountPoint]  # oldest first


class HistoryOut(BaseModel):
    """What the charts draw: health per run and row counts per table, over ``days``."""

    days: int
    health: list[HealthPoint]  # oldest first, one per run
    tables: list[TableHistory]  # the biggest tables first


class FindingOut(BaseModel):
    id: uuid.UUID
    source: str
    category: str
    check_name: str
    severity: str
    status: str
    origin: str
    title: str
    table: str | None
    column: str | None
    confidence: float | None
    first_detected_at: datetime
    last_detected_at: datetime
    incident: int | None = None  # the number of the incident it was grouped into


class FindingPage(BaseModel):
    total: int
    items: list[FindingOut]


class EventOut(BaseModel):
    at: datetime
    by: str
    from_status: str | None
    to_status: str
    note: str | None


class ChangeOut(BaseModel):
    at: datetime
    kind: str  # schema, rows, scan, or a recorded kind (deploy, etl, migration, config, other)
    title: str
    table: str | None
    scope: str  # this table, linked table, database
    details: dict[str, Any]


class ChangesOut(BaseModel):
    since: datetime
    until: datetime
    changes: list[ChangeOut]  # most recent first
    more: int  # found beyond the ones listed


class PlainOut(BaseModel):
    means: str  # what this kind of problem is, in plain words
    do: str  # a sensible first step


class FindingDetail(FindingOut):
    description: str
    plain: PlainOut | None = None  # the same for every problem of this kind (no AI)
    evidence: dict[str, Any]
    explanation: dict[str, Any] | None  # the AI's plain-language explanation, if any
    resolved_at: datetime | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_note: str | None
    history: list[EventOut]
    changes_before: ChangesOut | None = None  # what changed just before it was first seen


class NewChange(BaseModel):
    """A deploy, ETL change or migration, sent by CI or a person."""

    title: str = Field(min_length=1, max_length=500)
    kind: Literal["deploy", "etl", "migration", "config", "other"] = "deploy"
    at: datetime | None = None  # with a time zone; default now
    details: dict[str, str | int | float] = Field(default_factory=dict)


class IncidentOut(BaseModel):
    number: int
    source: str
    title: str
    status: str
    severity: str
    owner: str | None
    problems: int  # all of them
    active_problems: int  # open + confirmed
    tables: list[str]
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    ticket_key: str | None
    ticket_url: str | None


class IncidentEvent(BaseModel):
    at: datetime
    by: str
    action: str
    note: str | None


class IncidentDetail(IncidentOut):
    findings: list[FindingOut]
    changes_before: ChangesOut | None
    history: list[IncidentEvent]


class IncidentAction(BaseModel):
    action: Literal["assign", "unassign", "rename", "resolve", "reopen"]
    owner: str | None = Field(default=None, max_length=320)  # assign: an email
    title: str | None = Field(default=None, max_length=500)  # rename
    note: str | None = Field(default=None, max_length=2000)  # resolve / reopen


class RuleOut(BaseModel):
    id: uuid.UUID
    source: str
    name: str
    kind: str
    status: str
    origin: str
    confidence: float | None
    spec: dict[str, Any]
    rationale: str | None
    created_at: datetime
    created_by: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    history: list[dict[str, Any]]


class RelationshipOut(BaseModel):
    id: uuid.UUID
    from_table: str
    from_columns: list[str]
    to_table: str
    to_columns: list[str]
    kind: str  # declared (a real foreign key) | inferred
    status: str
    confidence: float | None
    signals: list[str]
    ai_review: dict[str, Any] | None
    reviewed_by: str | None


class QuestionOut(BaseModel):
    key: str
    kind: str
    prompt: str
    hint: str
    suggested: str
    new_table: str | None = Field(None, description="the table it is about, if that table is new")


# --- requests ------------------------------------------------------------------------------
# Who is acting comes from the login, never from the request.

Note = Field(default=None, max_length=2000, description="why (kept in the history)")


class FindingReview(BaseModel):
    action: Literal["confirm", "reject", "resolve", "reopen"]
    note: str | None = Note


class RuleReview(BaseModel):
    action: Literal["approve", "reject", "disable", "enable", "reconsider"]
    note: str | None = Note


class NewRule(BaseModel):
    spec: dict[str, Any] = Field(description='e.g. {"kind": "not_null", "table": ..., ...}')


class RelationshipReview(BaseModel):
    action: Literal["confirm", "reject"]


class Answer(BaseModel):
    key: str = Field(min_length=1, description="the question's key, from GET .../questions")
    value: str = Field(max_length=5000, description='the answer; "" or "?" = not known')


class AnswerOut(BaseModel):
    outcome: str


# --- accounts (Stage 4.3) ------------------------------------------------------------------

Password = Field(min_length=1, max_length=1024)
RoleName = Literal["viewer", "reviewer", "admin"]


class Login(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Password
    cookie: bool = Field(
        default=False,
        description="the web app: keep the session in an HttpOnly cookie instead of returning it",
    )


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: str
    created_at: datetime
    created_by: str
    last_login_at: datetime | None
    disabled: bool
    locked: bool


class LoginOut(BaseModel):
    token: str | None = Field(description='send as "Authorization: Bearer <token>"; None '
                              "when it went into the cookie")  # fmt: skip
    expires_at: datetime
    user: UserOut


class PasswordChange(BaseModel):
    current_password: str = Password
    new_password: str = Password
    keep_api_keys: bool = True  # false: your API keys stop working too


class NewUser(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    name: str = Field(default="", max_length=200)
    role: RoleName = "viewer"
    password: str = Password


class UserChange(BaseModel):
    role: RoleName | None = None
    disabled: bool | None = None


class PasswordReset(BaseModel):
    password: str = Password


class NewApiKey(BaseModel):
    label: str = Field(min_length=1, max_length=200, description='e.g. "jira sync"')
    password: str | None = Field(
        default=None, max_length=1000,
        description="your password, again (needed only where LUMIDA_API_KEY_NEEDS_PASSWORD=true)",
    )  # fmt: skip
    days: int | None = Field(
        default=None, ge=1, le=365, description="how long the key works; empty = until revoked"
    )


class ApiKeyOut(BaseModel):
    id: uuid.UUID
    label: str | None
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None = None


class NewApiKeyOut(ApiKeyOut):
    key: str = Field(description="shown once; store it now")


class AuditOut(BaseModel):
    at: datetime
    actor: str
    action: str
    target_type: str | None
    target_id: str | None
    details: dict[str, Any]


# --- the database map and column history (0.6) ---------------------------------------------


class MapNodeOut(BaseModel):
    table: str
    schema_name: str
    rows: int | None
    health: float | None
    problems: dict[str, int]
    in_source: bool


class MapEdgeOut(BaseModel):
    id: uuid.UUID
    child: str
    child_columns: list[str]
    parent: str
    parent_columns: list[str]
    kind: str
    status: str
    confidence: float | None


class MapOut(BaseModel):
    nodes: list[MapNodeOut]
    edges: list[MapEdgeOut]


class ColumnOut(BaseModel):
    name: str
    type: str
    family: str
    nullable: bool
    in_primary_key: bool
    rows: int | None
    null_rate: float | None
    distinct: int | None
    min: str | None
    max: str | None


class DayRowsOut(BaseModel):
    day: date
    rows: int


class ByDateOut(BaseModel):
    """Rows per day, read from a date column in the data (while there are few scans)."""

    column: str
    days: list[DayRowsOut]


class NewTableOut(BaseModel):
    table: str
    first_seen_at: datetime
    rows: int | None
    checks_done: int  # scans of this table so far
    checks_needed: int  # after this many, it is judged by its own history
    learned_from: str | None  # the date column its past was read from
    open_questions: int
    suggested_rules: int
    problems: int


class TableOut(BaseModel):
    table: str
    kind: str
    rows: int | None
    health: float | None
    problems: dict[str, int]
    primary_key: list[str]
    columns: list[ColumnOut]
    links: list[MapEdgeOut]
    by_date: ByDateOut | None = None


class ColumnPointOut(BaseModel):
    at: datetime
    row_count: int | None
    null_rate: float | None
    distinct_count: int | None
    mean: float | None
    avg_length: float | None
    min_repr: str | None
    max_repr: str | None


class ColumnHistoryOut(BaseModel):
    table: str
    column: str
    days: int
    points: list[ColumnPointOut]


# --- personal data and access (0.6) --------------------------------------------------------


class ReaderOut(BaseModel):
    name: str
    via: str
    superuser: bool


class PersonalColumnOut(BaseModel):
    table: str
    column: str
    kinds: list[str]
    labels: list[str]
    sensitive: bool
    everyone: bool
    row_security: bool
    known: bool
    readers: list[ReaderOut]


class AccessChangeOut(BaseModel):
    column: str  # "schema.table.column"
    login: str
    change: Literal["gained", "lost"]


class PersonalDataOut(BaseModel):
    taken_at: datetime | None
    skipped: str | None
    takeaways: list[str]
    columns: list[PersonalColumnOut]
    logins: list[str]
    changes: list[AccessChangeOut]
    previous_at: datetime | None


# --- migration checks (0.6) ------------------------------------------------------------------


class NewMigrationCheck(BaseModel):
    ignore_columns: list[str] = Field(default_factory=list, max_length=200)
    trim_strings: bool = True


class TableCheckOut(BaseModel):
    left: str
    right: str
    key: list[str]
    columns: list[str]
    rows_left: int
    rows_right: int
    matched: int
    missing: int
    extra: int
    changed: int
    sample_missing: list[str]
    sample_extra: list[str]
    sample_changed: list[str]
    note: str | None
    complete: bool
    identical: bool


class MigrationCheckOut(BaseModel):
    id: uuid.UUID
    started_at: datetime
    finished_at: datetime | None
    status: str
    requested_by: str
    safe: bool
    error: str | None
    tables: list[TableCheckOut]


class PairOut(BaseModel):
    name: str
    left: str
    right: str
    settings: dict[str, Any]
    last_check: MigrationCheckOut | None


# --- plain-English questions (0.6) -----------------------------------------------------------


class NewQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    ai: bool = True  # False = search only, even when AI is on


class CiteOut(BaseModel):
    kind: str
    ref: str
    label: str


class QuestionAnswerOut(BaseModel):
    question: str
    text: str
    cites: list[CiteOut]
    by: str
