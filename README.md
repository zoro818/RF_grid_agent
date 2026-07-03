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
  agent.py                 LangGraph tool-calling agent
  summarizer.py            plain LLM report generator
  run.py                   batch + on-demand entrypoint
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
