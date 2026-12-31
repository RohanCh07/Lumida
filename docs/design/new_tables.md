# Design: new tables, new databases and wrong column types

**Status:** built (2026-12-31).
**Code:** `detection/early.py`, `ingestion/sql/by_date.py`, `detection/column_types.py`, `context/welcome.py`, `context/new_tables.py`. No migration was needed.

## The problem
The statistical checks compare a table with its own earlier scans, and need 7 of them. A new table has none, and a five-year-old database that was connected yesterday has none either. So for the first week Lumida asks different questions:

| Question | Step of `lumida run` |
|---|---|
| What do the dates already in the data say is normal? | `history` |
| Is this column stored as the right type? | `types` (also `lumida types NAME`) |
| What should always be true here? | `welcome` (suggested rules and questions) |

None of them uses AI, and all counting happens inside the customer's database.

## 1. Normal from the dates in the data
While a table has fewer than `min_history_scans` scans, `history` picks the column that says when a row came to exist (`created_at`, `ordered_on`, …) and counts rows and empty values per past day, in one query. The counts are kept with the scan (`asset_profile.properties["by_date"]`). The normal checks use them, and switch to real scans by themselves once there are enough.

| Check | Early version |
|---|---|
| `volume_drop` | the last complete day against the usual day (same weekday where possible) |
| `stale_table` | two or more expected days without rows; one empty day may just be a late load |
| `null_rate_spike` | a sudden step in empty values. Needs a second scan, to tell a broken form from a column that is always filled in later |

It is an **estimate**: rows may have been changed or deleted since. So it takes a bigger change to report, the severity is medium instead of high, and the evidence has `early_estimate: true`.

## 2. Columns stored as the wrong type (`wrong_type`)
The database counts how many values match each pattern, in the first 10,000 rows. Only counts come back, never values.

| Stored as | Really | Suggested (Postgres) |
|---|---|---|
| text | date, date and time, time (several ways of writing, mixed ones reported) | `date`, `timestamptz`, `time` |
| text | whole or decimal number (also `1.234,50` and currency signs) | `bigint`, `numeric` |
| text | yes/no, `Y`/`N`, true/false | `boolean` |
| text | UUID, JSON | `uuid`, `jsonb` |
| number | date as `20240131`, or seconds/milliseconds since 1970 (the column name must also suggest a time) | `date`, `timestamptz` |
| number | 0/1 flags (the name must say so) | `boolean` |
| floating point | money | `numeric` |

- **Low** when every value is readable; **medium** when some already aren't, dates are written in more than one way, or money is rounded.
- **Left alone on purpose:** phone numbers, postal codes, keys, codes, version numbers, values with leading zeros, and text columns with fewer than 10 different numbers. They look like numbers but aren't.
- Resolved by itself once the column's type is fixed. Lumida suggests; it never changes a table.

## 3. Welcoming a new table
A table is *new* for 14 days after it first appears; so is every table of a database added in the last 14 days.

- **Suggested rules** (at most 5 per table, and none while 20 wait): rules already approved for a column of the same name elsewhere, dates in the right order, amounts not below zero. Each is tried on the data and dropped if more than 5% of the rows break it. They are stored as `proposed`: **nothing runs until a person approves it**, and a rejected one doesn't come back.
- **Questions:** up to three per new table, each of a different kind, ahead of all others. This applies to tables that appear after the first scan.
- **Web app:** the *New tables* panel on the database's Overview, *Records per day* on the table page.

## Settings
`early_*` and `wrong_type_*` in `detection/settings.py`; the limits of part 3 are constants in `context/welcome.py`.

## Limits
- An empty table can only get structure checks and approved rules until rows arrive.
- **SQL Server** has no regular expressions, so wrong types are judged by column name and stored type only.
- Tables above the sampling threshold are skipped by `history` unless the date column has an index.
- Tables without a usable date column still need about a week.
- AI rule suggestions are not started automatically; they stay on the button, because they use the customer's own AI key.

## How it was checked
Integration tests on real Postgres and MySQL (`tests/integration/test_new_tables.py`, `test_sql_adapter.py`): planted wrong types, a short day, a table that stopped, a form that stopped saving a field, and the clean test lab for 10 nights, where the four checks raised nothing.
