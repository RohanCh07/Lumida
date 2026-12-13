# Design: drafting a semantic layer (step 1)

**Status:** step 1 built 2026-12-13: draft, review, dbt export, CLI. Lint, types, 12 unit and 3 integration tests pass. The lab's export passes `dbt parse` (dbt-core 1.12.8) and `mf validate-configs` (MetricFlow 0.214, including the checks against the database), and `mf query` answers across joins (orders by channel per month; invoices by customer's sign-up year). The user's own test run is pending.
**Code:** `src/lumida/semantic_layer/` (`draft.py` pure, `store.py`, `export_dbt.py`, `cli.py`, `settings.py`), table `semantic_element` (migration 0008).

## Why
A semantic layer tells BI tools and AI agents what the business means by its tables: what exists (customers, orders), how tables join, what you can slice by, and how each number is calculated. Writing one by hand is slow, and the hard parts (which joins are real, which column is the order date, which ids are unique) are what Lumida already finds. So Lumida **drafts** it, a person **approves** each piece, and Lumida **exports** a file the team keeps in git. Same principle as everywhere else: Lumida proposes, people approve, the engine enforces.

## What becomes what

| Lumida knows | Becomes |
|---|---|
| a single-column primary key; else a declared unique key; else an id-like column that is unique and never empty | **primary entity** named after the table (`customers` → `customer`; the schema is added only when two tables would get the same name) |
| declared and **confirmed** relationships to another table's primary key | **foreign entity** with the parent's entity name, which is how dbt joins. A second link to the same table is named after its column (`billing_customer_id` → `billing_customer`) |
| date / timestamp columns | **time dimensions** (granularity `day`). One is the table's **default time** (`agg_time_dimension`): a column for when a row happened (`created`, `ordered`, `*_date`) is preferred over `updated`, `loaded`, `refreshed`, `last_*` |
| text with few, short, repeating values (≤ 200 distinct, ≤ 40 characters on average, distinct/filled ≤ 0.5); `name`/`title`/`label` columns of lookup tables; true/false; whole numbers with ≤ 20 values that aren't amounts | **categorical dimensions** |
| every table with a default time | **count** metric (`order_count`) |
| decimal/float columns, and whole numbers named like amounts (`qty`, `total`, plurals like `lifetime_orders`) | **sum** (`total_amount`), or **average** for prices, rates, percentages, scores |
| descriptions from people and from dbt `schema.yml` | `description` on models and columns |

Left out, on purpose:
- **Keys** are never dimensions or metrics, including the columns of relationships still waiting for review (they become joins once confirmed). `lumida semantic draft` says how many are waiting.
- **Personal data:** columns the PII map (`lumida pii`) found, and columns whose name announces it (email, phone, first/last name, address lines, birth date…). `include_pii=True` in the settings turns this off. Left-out columns are not even selected by the exported dbt model.
- **Metrics on tables with no time column:** dbt can't aggregate a metric without one (MetricFlow rejects the query), so none are drafted.
- **Views:** not profiled, so too little to go on.

All thresholds are named settings in `semantic_layer/settings.py`. No AI is involved in step 1; every element stores why it was drafted (`lumida semantic show`).

## Review
Each element is a row in `semantic_element` (kind entity/dimension/metric, stable table and column keys, definition, origin, status, evidence with the reason and the review history). Statuses and transitions are the same as rules: proposed → active / rejected, active ↔ disabled, rejected → proposed (reconsider).

Drafting again (after a new scan, or after confirming relationships):
- never duplicates an element (signature = kind + table key + column key + role);
- refreshes proposals that are still untouched;
- never changes an element a person reviewed or renamed, and never re-proposes a rejected one;
- withdraws proposals the new draft no longer makes.

Because elements point at stable keys, a renamed column keeps its element and the export uses the new name. A dropped column's element is left out of the export with a warning.

## Export: dbt, latest YAML spec
`lumida semantic export shop --out DIR` writes, under `DIR/models/lumida/`:

| File | What |
|---|---|
| `_lumida__sources.yml` | the tables as dbt sources (exact names, quoted) |
| `stg_<schema>_<table>.sql` | one model per table that selects only the columns the semantic layer uses, renamed to snake_case with `adapter.quote`, so it works on every database dbt supports |
| `_lumida__semantic_models.yml` | per model: `semantic_model: {enabled: true}`, `agg_time_dimension`, entities and dimensions under `columns`, simple metrics under `metrics`; `primary_entity` for a table without a single-column key that has dimensions |
| `metricflow_time_spine.sql` | the calendar MetricFlow needs, from `dbt.date_spine` (`--no-time-spine` if the project has one) |

If `DIR` has no `dbt_project.yml`, a minimal one is written (profile `lumida_semantic_layer`). The output is stable: the same approved elements give the same files. Model names have no double underscores (MetricFlow rejects them). Only names and definitions are written, never values or connection details. `--include-proposed` previews the whole draft.

The latest spec needs dbt 1.12+, dbt v2 or the dbt platform. The legacy top-level `semantic_models:` format is not written.

## Commands
```bash
lumida semantic draft shop                      # draft or refresh
lumida semantic list shop --status proposed     # what to review (--table to narrow)
lumida semantic show shop ID                    # definition, why, history
lumida semantic approve shop ID ...             # or --all-proposed after reading the list
lumida semantic reject|disable|enable|reconsider shop ID ...
lumida semantic rename shop ID revenue          # a better name; drafting won't overwrite it
lumida semantic export shop --out ../analytics  # then: dbt parse && mf validate-configs
```

## Answer key (lab, seed 23, tiny, relationships confirmed)
What a person would write by hand, and what the draft gives:

| Table | Expected | Drafted |
|---|---|---|
| shop.orders | entity order; customer join; time `order_date`; status, channel; order count, total amount | ✅ all |
| shop.customers | entity customer; time `created_at`; no email/phone/names | ✅ |
| shop.order_items | joins to order and product | ✅ (no metrics: no time column) |
| shop.products | entity product; category join; name, is_active; average unit price | ✅ (+ total weight, debatable) |
| shop.payments | entity payment; time `paid_at`; method; payment count, total amount | ✅ |
| legacy.INV_HDR | entity; link to CUST_MASTER (undeclared, confirmed); `INV_DT`; status code; count, total | ✅ |
| reporting.customer_summary | `last_order_date` as time; lifetime orders and revenue | ✅ |
| reporting.daily_sales | `sales_date` as the time | ✗ it's the primary key, so it's the entity and `loaded_at` becomes the time |

## Next steps
2. **AI names, descriptions and business metrics** (ratios, sums of expressions such as `qty * price`), proposed with confidence through `reasoning/llm.py`, from schema and profiles only.
3. **API and a *Semantic layer* tab** on the database page (approve/reject, download).
4. **Drift checks** in the nightly run: a column an approved element uses was dropped or changed type, a join's parent key stopped being unique (totals double-count), a join's orphan rate jumped, a metric's daily value jumped.
5. **Cube** export, then Apache Ossie (formerly Open Semantic Interchange) when it settles; reading a team's existing dbt semantic models so drift checks cover hand-written ones.

Known limits: a date primary key isn't also offered as a time dimension; one-to-one tables (a summary keyed by `customer_id`) get their own entity rather than joining as the customer; composite links don't become entities; settings are global.
