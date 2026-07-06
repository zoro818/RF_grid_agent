# Grid RCA Agent

Daily / on-demand **root-cause analysis** for poor 4G/5G network performance across
`geohash7` grids in a telecom circle (starting with **Mumbai**).

For each poor-performing grid the agent decides whether the cause is a **specific cell
issue** or a **structural coverage issue**, and emits a structured, evidence-backed
verdict. A separate summarizer turns that verdict into a human-readable report.

> ⚠️ **Schema is assumed, not confirmed.** All column names used here
> (`geohash7`, `circle_code`, `date`, `avg_rsrp`, `avg_throughput`, `cell_id`, `imsi`, …)
> are assumptions from the build spec. Before running against real data you **must**
> run `DESCRIBE TABLE` / `SHOW COLUMNS` on the six source tables and reconcile.
> Every assumption is marked with a `TODO(schema)` comment.

## Architecture — two components, not multiple agents

```
Trigger → Tool-calling agent (tools + reasoning) → structured verdict JSON
                                                          │
                                                          ▼
                                    Summarizer (LLM, no tools) → readable report
                                                          │
                                                          ▼
                                    AI Gateway → Dashboard / Alert
```

1. **Tool-calling agent** (`src/grid_rca/agent.py`) — the only component with real
   branching/decision logic. Decides which Unity Catalog function to call next based on
   what it finds, then applies classification logic and emits strict JSON.
2. **Summarizer** (`src/grid_rca/summarizer.py`) — a plain LLM call, *not* an agent. No
   tools, no decisions; pure text generation from the already-final verdict JSON.

## Two-tier serving (precompute + read)

The interactive path does **not** recompute from raw data. A daily batch materializes
the evidence; interactive questions read it back and connect it.

```
06:00 daily job  ──►  compute tools (raw KPI/session tables)
                        │  get_poor_grids → get_grid_trend → get_serving_cells → get_cell_kpis
                        ▼
                three materialized tables
                  • grid_rca_poor_grids_trend    (poor grids + trend)
                  • grid_rca_grid_serving_cells  (top-3 cells per grid)
                  • grid_rca_cell_kpis           (normalized cell KPIs + health)
                        │
   user question ──►  Mode B agent  ──►  retrieval tools READ the 3 tables,
                                          connect grid → cells → KPIs → verdict → summary
```

- **Batch writer** — [`materialize.py`](src/grid_rca/materialize.py) (`run_materialize`),
  scheduled at 06:00 by [`jobs/daily_scan_job.yml`](jobs/daily_scan_job.yml). Table DDL
  in [`sql/10_create_output_tables.sql`](sql/10_create_output_tables.sql), names in config.
- **Retrieval tools** — `MaterializedTools` in [`tools.py`](src/grid_rca/tools.py): the same
  tool shapes, but every call is a cheap lookup on a small pre-filtered table.
- **Mode B** — `analyze_grid_materialized` / `build_materialized_agent` in
  [`agent.py`](src/grid_rca/agent.py): connect the three tables into a verdict (deterministic
  core + optional LLM agent for natural-language questions).

Answers reflect the last 06:00 refresh (not intraday). The raw-compute path
(`analyze_grid`) remains for one-off "check this grid right now" needs.

### Daily circle summary (08:00 run)

At **08:00** (after the 06:00 batch) a fixed question is sent to the tool-calling
agent — *"summarize the circle's network performance: how many grids are poor and
why?"* — and **the agent decides which tools to call** to answer it
([`daily_summary.py`](src/grid_rca/daily_summary.py), run with `--agent`):

1. `circle_summary_question(...)` builds the question,
2. the LLM agent (`build_materialized_agent`) picks tools (`list_poor_grids`,
   `get_serving_cells`, `get_cell_kpis` …), reads the materialized tables, and writes
   the briefing itself,
3. the numeric columns (counts by cause) are still computed deterministically from the
   tables so the summary table stays queryable,
4. both are written to `grid_rca_daily_summary` (one row per circle/tech/date).

Scheduled by the `grid_rca_daily_summary` job in
[`jobs/daily_scan_job.yml`](jobs/daily_scan_job.yml). Ask the same question interactively
any time with [`ask.py`](src/grid_rca/ask.py):
`python -m grid_rca.ask --question "summarize Mumbai 4g for 2026-07-06"`.

> Dropping `--agent` falls back to deterministic aggregation + a plain `summarize_circle`
> call — useful for reproducible backfills where you don't want the LLM deciding tools.

## Data sources (Unity Catalog)

| Table | Purpose |
|---|---|
| `jio_mobility_prod.gold.gridx_network_kpi_4g_grids_unique_po` | Grid-level 4G KPIs |
| `jio_mobility_prod.gold.gridx_network_kpi_5g_grids_unique_po` | Grid-level 5G KPIs |
| `jio_mobility_prod.silver.nmhc_4g_intermediate_po` | 4G session data (IMSI × geohash × cell) → serving cells |
| `jio_mobility_prod.silver.nmhc_5g_intermediate_po` | 5G session data → serving cells |
| `jio_mobility_prod.gold.sm_4g_daily_cell_kpi_master` | Daily 4G cell-level KPIs |
| `jio_mobility_prod.gold.er_5g_daily_cell_kpi_master` | Daily 5G cell-level KPIs |

Table names live in [`config/thresholds.yaml`](config/thresholds.yaml) so they can be
overridden per environment.

## Tools (Unity Catalog Functions)

See [`sql/`](sql/). Deploy these once per catalog/schema; the agent calls them by name.

| Function | Hits table |
|---|---|
| `get_poor_grids(tech, circle, rsrp_threshold, target_date)` | gridx grid KPI |
| `get_grid_trend(geohash7_val, tech, circle)` | gridx grid KPI (7-day) |
| `get_serving_cells(geohash7_val, tech, circle)` | nmhc intermediate |
| `get_cell_kpis_4g(cell_id_val, circle, target_date)` | sm_4g cell master |
| `get_cell_kpis_5g(cell_id_val, circle, target_date)` | er_5g cell master |

Two separate cell-KPI functions because SQL can't switch table names dynamically inside
one function body.

## Layout

```
config/thresholds.yaml     table names + per-circle/tech thresholds
sql/                       Unity Catalog SQL function definitions
src/grid_rca/
  config.py                load config
  schema.py                strict pydantic output schema
  tools.py                 UC function wrappers (pluggable SQL executor)
  classifier.py            cell vs coverage vs multi-cell vs insufficient
  tools.py                 GridRcaTools (compute) + MaterializedTools (retrieval)
  materialize.py           daily 06:00 batch: compute + write the 3 tables
  daily_summary.py         daily 08:00 circle briefing (aggregate + prose)
  agent.py                 raw-compute path + Mode B (reads materialized tables)
  summarizer.py            per-grid + circle-level LLM report generators
  run.py                   raw-compute batch + on-demand entrypoint
mlops/                     MLflow backtest + model registration
jobs/daily_scan_job.yml    Databricks Job definition
tests/                     classifier + schema unit tests
```

## Quick start

```bash
pip install -r requirements.txt

# 1. Deploy SQL functions (once) — run each file in sql/ against your catalog.
# 2. Confirm real column names and fix TODO(schema) markers.
# 3. On-demand single grid:
python -m grid_rca.run --circle Mumbai --tech 4g --date 2026-07-03 --geohash7 te7ug3x
# 4. Daily batch scan:
python -m grid_rca.run --circle Mumbai --tech 4g --date 2026-07-03
```

## Open items (from the spec — resolve before production)

1. **Exact column names** for all six tables (`DESCRIBE TABLE`). — `TODO(schema)`
2. **`multi_cell_issue` handling.** Currently routed to `escalation`. — `TODO(logic)`
3. **Threshold values** for "poor" RSRP/throughput (per circle/tech). Placeholders in
   `config/thresholds.yaml`. — `TODO(thresholds)`
4. **5G NSA anchoring** — confirm 5G sessions in `nmhc_5g_intermediate_po` are not
   anchored through 4G cells in a way that distorts serving-cell derivation. — `TODO(5g-nsa)`
