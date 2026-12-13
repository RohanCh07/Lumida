"""Defaults for drafting a semantic layer. Global for now (per-source overrides are in the
backlog, as for discovery and rules)."""

from pydantic import BaseModel


class SemanticLayerSettings(BaseModel):
    # A text column with at most this many distinct values is something to slice by
    # (status, country, plan); more is free text or an identifier.
    max_categorical_values: int = 200
    # ... and only if values repeat: distinct values / filled rows at most this (a column
    # of nearly all-different values is an identifier or free text). Unique labels of a
    # lookup table (`name`, `title`) are kept anyway.
    max_categorical_share: float = 0.5
    # ... and only if its values are short on average (long ones are notes, not categories).
    max_categorical_avg_length: float = 40.0
    # Whole-number columns with this few distinct values are codes (status 1..5), not
    # amounts to add up.
    max_integer_codes: int = 20
    # Columns holding personal data (the PII map of `lumida pii`) are left out unless
    # this is switched on; then they're drafted like any other column.
    include_pii: bool = False
    # Granularity of time dimensions in the export (dbt: day, hour, week, ...).
    time_granularity: str = "day"


DEFAULT_SEMANTIC_LAYER_SETTINGS = SemanticLayerSettings()
