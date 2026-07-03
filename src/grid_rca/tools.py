"""Tool wrappers around the Unity Catalog SQL functions.

These are the functions the agent calls. Each one invokes a deployed UC function
and returns a list of plain dict rows (JSON-friendly for the LLM tool interface).

A pluggable `SqlExecutor` runs the SQL:
  * `SparkSqlExecutor`      — uses the ambient `spark` session (on a Databricks cluster).
  * `ConnectorSqlExecutor`  — uses databricks-sql-connector (off-cluster / serving).

All queries are read-only. Parameters are passed as SQL literals via a small,
strict quoting helper (values are validated/escaped — never interpolate raw input).
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Dict, List, Optional, Protocol

from . import config

Row = Dict[str, Any]


# --------------------------------------------------------------------------- #
# SQL literal quoting (read-only functions, but still never trust raw input).
# --------------------------------------------------------------------------- #
_IDENT_RE = re.compile(r"^[A-Za-z0-9_.]+$")


def _q_str(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected str, got {type(value).__name__}")
    return "'" + value.replace("'", "''") + "'"


def _q_date(value: str | _dt.date) -> str:
    if isinstance(value, _dt.date):
        value = value.isoformat()
    # Validate ISO date; reject anything else so it can't smuggle SQL.
    _dt.date.fromisoformat(value)
    return f"DATE'{value}'"


def _q_double(value: float) -> str:
    return repr(float(value))


def _ident(value: str) -> str:
    """Validate a fully-qualified identifier (catalog.schema.name)."""
    if not _IDENT_RE.match(value):
        raise ValueError(f"unsafe identifier: {value!r}")
    return value


# --------------------------------------------------------------------------- #
# Executors
# --------------------------------------------------------------------------- #
class SqlExecutor(Protocol):
    def query(self, sql: str) -> List[Row]: ...


class SparkSqlExecutor:
    """Runs SQL through an ambient or injected Spark session."""

    def __init__(self, spark: Any | None = None) -> None:
        if spark is None:
            try:
                from pyspark.sql import SparkSession  # type: ignore

                spark = SparkSession.getActiveSession()
            except Exception:  # pragma: no cover - only on non-Spark hosts
                spark = None
        if spark is None:
            raise RuntimeError("No active Spark session; pass one or use ConnectorSqlExecutor.")
        self._spark = spark

    def query(self, sql: str) -> List[Row]:
        df = self._spark.sql(sql)
        return [row.asDict(recursive=True) for row in df.collect()]


class ConnectorSqlExecutor:
    """Runs SQL through databricks-sql-connector (off-cluster)."""

    def __init__(self, server_hostname: str, http_path: str, access_token: str) -> None:
        from databricks import sql as _dbsql  # lazy import

        self._connect = lambda: _dbsql.connect(
            server_hostname=server_hostname,
            http_path=http_path,
            access_token=access_token,
        )

    def query(self, sql: str) -> List[Row]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql)
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]


def default_executor() -> SqlExecutor:
    """Prefer Spark when available (on-cluster), else read connector creds from env."""
    try:
        return SparkSqlExecutor()
    except Exception:
        import os

        host = os.environ.get("DATABRICKS_SERVER_HOSTNAME")
        path = os.environ.get("DATABRICKS_HTTP_PATH")
        token = os.environ.get("DATABRICKS_TOKEN")
        if not all((host, path, token)):
            raise RuntimeError(
                "No Spark session and DATABRICKS_SERVER_HOSTNAME / DATABRICKS_HTTP_PATH / "
                "DATABRICKS_TOKEN not all set."
            )
        return ConnectorSqlExecutor(host, path, token)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# GridRcaTools — one object bundling the executor + config for the agent.
# --------------------------------------------------------------------------- #
class GridRcaTools:
    def __init__(
        self,
        executor: Optional[SqlExecutor] = None,
        cfg: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.executor = executor or default_executor()
        self.cfg = cfg or config.load_config()
        self._schema = _ident(config.functions_schema(self.cfg))

    def _fn(self, name: str) -> str:
        return f"{self._schema}.{name}"

    def get_poor_grids(
        self, tech: str, circle: str, rsrp_threshold: float, target_date: str
    ) -> List[Row]:
        """Flagged geohash7 grids below the RSRP threshold for a circle/tech/date."""
        sql = (
            f"SELECT * FROM {self._fn('get_poor_grids')}"
            f"({_q_str(tech)}, {_q_str(circle)}, {_q_double(rsrp_threshold)}, {_q_date(target_date)})"
        )
        return self.executor.query(sql)

    def get_grid_trend(self, geohash7_val: str, tech: str, circle: str) -> List[Row]:
        """Last 7 days of RSRP/throughput for one grid, ordered by date."""
        sql = (
            f"SELECT * FROM {self._fn('get_grid_trend')}"
            f"({_q_str(geohash7_val)}, {_q_str(tech)}, {_q_str(circle)})"
        )
        return self.executor.query(sql)

    def get_serving_cells(self, geohash7_val: str, tech: str, circle: str) -> List[Row]:
        """Cell ids serving a grid, ranked by session count (last 7 days)."""
        sql = (
            f"SELECT * FROM {self._fn('get_serving_cells')}"
            f"({_q_str(geohash7_val)}, {_q_str(tech)}, {_q_str(circle)})"
        )
        rows = self.executor.query(sql)
        limit = int(self.cfg.get("max_serving_cells", 5))
        return rows[:limit]

    def get_cell_kpis(self, cell_id_val: str, tech: str, circle: str, target_date: str) -> List[Row]:
        """Per-cell daily KPIs — dispatches to the 4g/5g UC function by tech."""
        tech = tech.lower()
        fn = "get_cell_kpis_4g" if tech == "4g" else "get_cell_kpis_5g"
        sql = (
            f"SELECT * FROM {self._fn(fn)}"
            f"({_q_str(cell_id_val)}, {_q_str(circle)}, {_q_date(target_date)})"
        )
        return self.executor.query(sql)
