"""Every kind of problem is explained in plain words, without database jargon."""

import re

from lumida.detection.checks import structural, timeseries, values
from lumida.detection.column_types import WRONG_TYPE
from lumida.detection.dbhealth import CHECK_PREFIX as DB_PREFIX
from lumida.detection.rows import ROW_OUTLIER
from lumida.discovery.checks import ORPHAN_CHECK, PARENT_UNIQUE_CHECK
from lumida.ingestion.postgres import health
from lumida.plain import PLAIN, plain_words
from lumida.reconcile.run import CHECK_PREFIX as RECONCILE_PREFIX
from lumida.rules.checks import RULE_CHECK
from lumida.semantic.access import PII_PUBLIC_ACCESS, PII_WIDE_ACCESS
from lumida.semantic.run import PII_UNEXPECTED

DB_KINDS = (
    health.UNUSED_INDEX,
    health.TABLE_BLOAT,
    health.SLOW_QUERY,
    health.IDLE_IN_TRANSACTION,
    health.SEQUENCE_EXHAUSTION,
)
# The metrics of lumida.reconcile.compare.Difference, and a table missing from the copy.
COPY_METRICS = (
    "table_missing", "row_count", "null_rate", "distinct_count", "total", "minimum", "maximum",
)  # fmt: skip


def test_every_check_is_explained_and_nothing_else_is() -> None:
    checks = {c.name for m in (structural, timeseries, values) for c in m.CHECKS}
    checks |= {WRONG_TYPE, ROW_OUTLIER, ORPHAN_CHECK, PARENT_UNIQUE_CHECK, RULE_CHECK}
    checks |= {PII_UNEXPECTED, PII_PUBLIC_ACCESS, PII_WIDE_ACCESS}
    checks |= {DB_PREFIX + kind for kind in DB_KINDS}
    checks |= {RECONCILE_PREFIX + metric for metric in COPY_METRICS}
    assert checks == set(PLAIN)


def test_the_words_are_plain() -> None:
    jargon = re.compile(r"\b(null|schema|foreign key|orphan|etl|cardinality|dml|ddl)s?\b", re.I)
    for check, words in PLAIN.items():
        for text in (words.means, words.do):
            assert not jargon.search(text), (check, text)
            assert text.endswith("."), (check, text)
            assert not re.search(r"\d", text), (check, text)


def test_an_unknown_check_has_no_text() -> None:
    assert plain_words("something_new") is None
