"""Defaults for "what changed just before a problem appeared". Global, like the other checks."""

from pydantic import BaseModel, Field


class ChangeSettings(BaseModel):
    # How far back from a problem's first detection to look for changes.
    lookback_days: float = Field(7.0, gt=0)
    # A table's row count moving by at least this share between two runs is a change worth
    # showing (0.5 = grew by half or shrank by half)...
    row_jump_share: float = Field(0.5, gt=0)
    # ...and by at least this many rows (a 4-row table doubling is not news).
    row_jump_min_rows: int = Field(100, ge=0)
    # Also look at tables one link away (a parent table's change often breaks its children).
    linked_depth: int = Field(1, ge=0, le=3)
    max_changes: int = Field(20, gt=0)  # most recent first; the rest are counted


DEFAULT_CHANGE_SETTINGS = ChangeSettings()

# Kinds a person or a CI job may record (anything else is "other").
RECORDED_KINDS = ("deploy", "etl", "migration", "config", "other")
