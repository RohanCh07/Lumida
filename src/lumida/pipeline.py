"""``lumida run``: the whole nightly job for one source, in order:

    scan -> discover -> rules -> rows -> semantic -> types -> dbhealth -> history -> detect
    -> reconcile -> incidents -> health -> welcome -> alert

Each step commits on its own, so a later failure never loses earlier work. If the scan
fails, the remaining steps are skipped (they would only re-judge yesterday's data). Every
step's outcome is reported; the exit code is 0 only if all steps succeeded.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.orm import Session

from lumida.alerting.notifier import Notifier, notifier_for
from lumida.alerting.router import send_alerts
from lumida.context.welcome import welcome
from lumida.detection.column_types import check_column_types
from lumida.detection.dbhealth import check_db_health
from lumida.detection.early import learn_from_dates
from lumida.detection.rows import check_row_outliers
from lumida.detection.runner import detect
from lumida.discovery.discover import discover
from lumida.graph.models import DataSource, RunStatus, utcnow
from lumida.health_score.engine import compute_health
from lumida.incidents.grouping import group_findings
from lumida.ingestion.scan import AdapterFactory, open_adapter, scan_source
from lumida.reconcile.run import pairs_of, reconcile
from lumida.rules.checks import check_rules
from lumida.semantic.access import check_access
from lumida.semantic.run import check_semantic

STEPS = (
    "scan",
    "discover",
    "rules",
    "rows",
    "semantic",
    "types",
    "dbhealth",
    "history",
    "detect",
    "reconcile",
    "incidents",
    "health",
    "welcome",
    "alert",
)


@dataclass
class StepOutcome:
    step: str
    ok: bool
    detail: str


@dataclass
class PipelineResult:
    source: str
    steps: list[StepOutcome] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.steps) and len(self.steps) == len(STEPS)

    def summary(self) -> str:
        lines = [f"lumida run {self.source}: {'ok' if self.ok else 'FAILED'}"]
        for s in self.steps:
            lines.append(f"  {'ok ' if s.ok else 'ERR'} {s.step:9} {s.detail}")
        skipped = STEPS[len(self.steps) :]
        if skipped:
            lines.append(f"  skipped: {', '.join(skipped)}")
        return "\n".join(lines)


def run_pipeline(
    session: Session,
    source: DataSource,
    *,
    observed_at: datetime | None = None,
    alert: bool = True,
    notifier: Notifier | None = None,
    adapter_factory: AdapterFactory = open_adapter,
) -> PipelineResult:
    result = PipelineResult(source.name)
    now = observed_at or utcnow()

    def step(name: str, action: Callable[[], str]) -> bool:
        try:
            detail = action()
        except Exception as exc:  # a nightly job must report, not crash
            session.rollback()
            result.steps.append(StepOutcome(name, False, f"{type(exc).__name__}: {exc}"[:300]))
            return False
        session.commit()
        result.steps.append(StepOutcome(name, True, detail))
        return True

    def scan() -> str:
        scanned = scan_source(session, source, observed_at=now, adapter_factory=adapter_factory)
        if scanned.status is RunStatus.FAILED:
            session.commit()  # keep the failed run on record
            raise RuntimeError(f"scan failed: {'; '.join(scanned.errors.values()) or 'see run'}")
        return scanned.summary()

    if not step("scan", scan):
        return result
    if not step(
        "discover", lambda: discover(session, source, adapter_factory=adapter_factory).summary()
    ):
        return result
    # Approved business rules: deterministic SQL, no AI (proposing rules is separate).
    if not step(
        "rules", lambda: check_rules(session, source, adapter_factory=adapter_factory).summary()
    ):
        return result
    # Row-level outliers, computed inside the customer database (Stage 2.5).
    if not step(
        "rows",
        lambda: check_row_outliers(session, source, adapter_factory=adapter_factory).summary(),
    ):
        return result
    # Personal data in unexpected places, counted inside the customer database (2.6), and
    # who can read it, from the database's grants (0.6).
    if not step(
        "semantic",
        lambda: "; ".join(
            (
                check_semantic(session, source, adapter_factory=adapter_factory).summary(),
                check_access(session, source, adapter_factory=adapter_factory, now=now).summary(),
            )
        ),
    ):
        return result
    # Columns stored as the wrong type: dates kept as text, money as a rounded number.
    if not step(
        "types",
        lambda: check_column_types(session, source, adapter_factory=adapter_factory).summary(),
    ):
        return result
    if not step(
        "dbhealth",
        lambda: check_db_health(session, source, adapter_factory=adapter_factory).summary(),
    ):
        return result
    # While a table has too few scans, count its rows per day from the dates in the data.
    if not step(
        "history",
        lambda: learn_from_dates(session, source, adapter_factory=adapter_factory).summary(),
    ):
        return result
    if not step("detect", lambda: detect(session, source).summary()):
        return result
    # Pairs this source belongs to (either side), from both sides' latest scans.
    if not step(
        "reconcile",
        lambda: (
            "; ".join(reconcile(session, p).summary() for p in pairs_of(session, source))
            or "no reconciliation pairs"
        ),
    ):
        return result
    # Related problems become one incident to fix, with an owner (0.5).
    if not step("incidents", lambda: group_findings(session, source, now).summary()):
        return result
    if not step("health", lambda: compute_health(session, source, now).summary().splitlines()[0]):
        return result
    # New tables: suggest rules for people to approve (their questions come first, too).
    if not step(
        "welcome", lambda: welcome(session, source, adapter_factory=adapter_factory).summary()
    ):
        return result
    if alert:
        step(
            "alert",
            lambda: send_alerts(session, source, notifier or notifier_for(source), now).summary(),
        )
    else:
        result.steps.append(StepOutcome("alert", True, "skipped (--no-alert)"))
    return result
