# Unity Catalog SQL functions

These are the **tools** the tool-calling agent invokes. Deploy each once into the schema
named by `functions_schema` in `config/thresholds.yaml` (default
`jio_mobility_prod.gold`).

```bash
# Example: run against a SQL warehouse
databricks sql query --warehouse-id <id> --file sql/01_get_poor_grids.sql
# ...repeat for each file, or paste into a Databricks SQL editor / notebook.
```

All functions are **read-only** (`SELECT` only) — no tool writes to any table.

> ⚠️ `TODO(schema)`: column names (`geohash7`, `circle_code`, `date`, `avg_rsrp`,
> `avg_throughput`, `cell_id`, `imsi`, `geohash`) are **assumed**. Run `DESCRIBE TABLE`
> on each source table and correct before deploying. Two separate cell-KPI functions
> exist because SQL cannot switch table names dynamically inside one function body.

| File | Function |
|---|---|
| `01_get_poor_grids.sql` | `get_poor_grids` |
| `02_get_grid_trend.sql` | `get_grid_trend` |
| `03_get_serving_cells.sql` | `get_serving_cells` |
| `04a_get_cell_kpis_4g.sql` | `get_cell_kpis_4g` |
| `04b_get_cell_kpis_5g.sql` | `get_cell_kpis_5g` |
