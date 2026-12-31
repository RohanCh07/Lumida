"""What each kind of problem means, in words anyone can follow.

A finding's title and description give the exact numbers for the people who fix it. These
two sentences are for everyone else: what this kind of problem means, and a sensible first
step. They are fixed text for each check (no AI, no numbers), so they're always there and
never wrong about a particular database. A test fails if a check has no text here.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PlainWords:
    means: str  # what this kind of problem is, and why it matters
    do: str  # a sensible first step


PLAIN: dict[str, PlainWords] = {
    # Structure
    "column_removed": PlainWords(
        "A field that used to be stored in this table is gone. Reports or apps that still "
        "use it can stop working or show blanks.",
        "Ask whoever changed the database whether this was planned, and what still uses the field.",
    ),
    "type_changed": PlainWords(
        "A field now stores a different kind of information than before, for example text "
        "instead of a number, or longer text. Things that read it may not expect that.",
        "Ask whoever changed the database whether this was planned.",
    ),
    "nullability_changed": PlainWords(
        "The rule about whether this field may be left empty has changed.",
        "Ask whoever changed the database whether this was planned.",
    ),
    "primary_key_removed": PlainWords(
        "Each row in this table used to have a guaranteed unique ID, and that guarantee is "
        "gone. The same record can now be saved twice without anyone noticing.",
        "Ask your database team to put the unique ID (the primary key) back.",
    ),
    "missing_primary_key": PlainWords(
        "Nothing in this table guarantees that each row is unique, so the same record could "
        "be saved twice without anyone noticing.",
        "Ask your database team whether this table should have a unique ID (a primary key).",
    ),
    "unindexed_foreign_key": PlainWords(
        "This field connects two tables, but the database has no shortcut (an index) for "
        "looking it up. The data isn't wrong, but pages and reports can get slow.",
        "Not urgent. Mention it to your database team, especially if something feels slow.",
    ),
    "wrong_type": PlainWords(
        "This field holds one kind of information but is stored as another, like a date kept "
        "as plain text. It then sorts and adds up wrongly, and nothing stops someone from "
        "saving a value that makes no sense.",
        "Show this to your database team. They can change how the field is stored, after "
        "fixing any values that can't be read.",
    ),
    # Links between tables
    "orphan_rows": PlainWords(
        "Some records belong to something that doesn't exist, like an order whose customer "
        "is missing. They can disappear from reports or make totals wrong.",
        "Look at the listed records and find out whether the missing ones were deleted or "
        "never arrived.",
    ),
    "parent_key_not_unique": PlainWords(
        "Other tables use this field to point at one record, but the same value appears more "
        "than once. Reports can count things twice.",
        "Check the repeated values and decide which record is the right one.",
    ),
    # Values
    "null_rate_spike": PlainWords(
        "This field is left empty much more often than usual. A form, an app or an import may "
        "have stopped filling it in.",
        "Find out what fills this field in, and whether it changed recently.",
    ),
    "out_of_range": PlainWords(
        "A number appeared that is very different from anything seen here before, such as a "
        "negative amount or one that is far too large.",
        "Look up the smallest and largest values and check whether they can be right.",
    ),
    "inconsistent_categories": PlainWords(
        "A new value appeared in a field that normally holds the same few values. It may be "
        "another spelling of an existing one, like “USA” next to “US”, and that splits totals "
        "in reports.",
        "Decide whether the new value is correct. If it isn't, fix it where it's typed in.",
    ),
    "duplicate_values": PlainWords(
        "Values here were always different from each other, and now some are the same. The "
        "same customer or item may have been saved twice.",
        "Compare the matching records and check whether they are the same person or thing.",
    ),
    # Time
    "volume_drop": PlainWords(
        "Far fewer new records arrived than on a usual day. An import may have failed or "
        "stopped halfway, so reports for this period may be incomplete.",
        "Check whether the job that fills this table finished, and run it again if needed.",
    ),
    "stale_table": PlainWords(
        "This table normally gets new data, but nothing new has arrived. Reports that use it "
        "are showing old numbers.",
        "Check whether the job that fills this table ran.",
    ),
    "freshness_deadline": PlainWords(
        "New data is later than the deadline your team set. Reports that use this table are "
        "showing old numbers.",
        "Check whether the job that fills this table ran.",
    ),
    # Rules and unusual rows
    "business_rule": PlainWords(
        "Some records break a rule that your team approved. For example, an order that was "
        "shipped before it was placed.",
        "Look at the listed records. If they are fine, change or switch off the rule.",
    ),
    "row_outlier": PlainWords(
        "A few records have a number far above what is normal here. It could be a typing "
        "mistake, a test, or a real but unusual case.",
        "Look at the listed records and check whether they can be right.",
    ),
    # Copies that should match
    "reconcile_table_missing": PlainWords(
        "This table should also exist in the copy of the database, but it wasn't found there.",
        "Check whether copying this table was switched off, or whether it was renamed.",
    ),
    "reconcile_row_count": PlainWords(
        "The original and its copy don't have the same number of records. Reports that use "
        "the copy may be missing something, or counting too much.",
        "Check whether the last copy job finished.",
    ),
    "reconcile_null_rate": PlainWords(
        "A field is empty more often in one of the two databases than in the other, so "
        "something was lost or changed while copying.",
        "Check how the copy job fills this field.",
    ),
    "reconcile_distinct_count": PlainWords(
        "A field has more different values in one of the two databases than in the other, so "
        "the copy isn't exact.",
        "Check how the copy job fills this field.",
    ),
    "reconcile_total": PlainWords(
        "Adding up this field gives a different total in the original and in the copy. "
        "Reports made from each one won't agree.",
        "Check whether the last copy job finished, and whether it changes this number.",
    ),
    "reconcile_minimum": PlainWords(
        "The smallest or earliest value isn't the same in the original and in the copy, so "
        "the copy isn't exact.",
        "Check whether older records were left out when copying.",
    ),
    "reconcile_maximum": PlainWords(
        "The largest or latest value isn't the same in the original and in the copy, so the "
        "copy isn't exact.",
        "Check whether the newest records have been copied yet.",
    ),
    # Personal data
    "pii_unexpected": PlainWords(
        "Something that looks like personal data, such as an email or a card number, is in a "
        "place that wasn't meant for it. It can be shared by accident, or missed when someone "
        "asks you to delete their data.",
        "Find out how it got there, move or remove it, and tell whoever handles privacy.",
    ),
    "pii_public_access": PlainWords(
        "Everyone who can log in to this database can read this personal data.",
        "Ask your database team to limit it to the people who need it.",
    ),
    "pii_wide_access": PlainWords(
        "Many logins can read this sensitive data. Each extra one is another way for it to leak.",
        "Go through the list and ask your database team to remove the ones that don't need it.",
    ),
    # The database itself
    "db_unused_index": PlainWords(
        "The database keeps a lookup shortcut (an index) that nothing uses. It takes up space "
        "and makes saving a little slower.",
        "Not urgent. Your database team can decide whether to remove it.",
    ),
    "db_table_bloat": PlainWords(
        "This table is full of leftovers from old, deleted records. That wastes space and can "
        "make it slow.",
        "Ask your database team to clean it up (a vacuum).",
    ),
    "db_slow_query": PlainWords(
        "The database is often asked a question that takes a long time to answer. People may "
        "notice it as a slow page or report.",
        "Show this to the developers. It can often be made faster.",
    ),
    "db_idle_in_transaction": PlainWords(
        "A program started a change and never finished it. While it waits, it can block "
        "others and stop the database from cleaning up.",
        "Ask your developers which program this is. It may need a restart.",
    ),
    "db_sequence_exhaustion": PlainWords(
        "The counter that hands out new ID numbers is close to its limit. When it runs out, "
        "no new records can be saved in this table.",
        "Tell your database team soon, so they can raise the limit in time.",
    ),
}


def plain_words(check_name: str) -> PlainWords | None:
    """The plain explanation of a check, or None for one this version doesn't know."""
    return PLAIN.get(check_name)
