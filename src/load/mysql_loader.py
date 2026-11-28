"""
Bulk loader for MySQL 8.0 (using mysql-connector-python).

1. Connects to MySQL and executes sql/01_ddl_snowflake_schema.sql (creates
   database `airline_dwh`, staging tables, Snowflake dimensions with
   `POINT SRID 4326`, Operations Mart and Rebooking Mart).
2. Batch-inserts all staging and mart Parquet tables in foreign-key order
   (populating `dim_airport.geom_point` via `ST_SRID(POINT(lon, lat), 4326)`).
3. Executes sql/02_indexes_and_rtree.sql to build the composite B-Tree,
   flag/severity and InnoDB R-Tree `SPATIAL INDEX` indexes.

Connection parameters come from MYSQL_HOST / MYSQL_PORT / MYSQL_USER /
MYSQL_PASSWORD / MYSQL_DB in .env or environment variables.
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import config  # noqa: E402
from src.utils import get_logger, read_parquet, timed  # noqa: E402

log = get_logger("mysqlload")
BATCH_SIZE = 5000

LOAD_ORDER = [
    ("stg_airports", config.STAGING_DIR / "stg_airports.parquet"),
    ("stg_weather", config.STAGING_DIR / "stg_weather.parquet"),
    ("stg_flights", config.STAGING_DIR / "stg_flights.parquet"),
    ("dim_date", config.MARTS_DIR / "dim_date.parquet"),
    ("dim_airline", config.MARTS_DIR / "dim_airline.parquet"),
    ("dim_location", config.MARTS_DIR / "dim_location.parquet"),
    ("dim_weather_zone", config.MARTS_DIR / "dim_weather_zone.parquet"),
    ("dim_airport", config.MARTS_DIR / "dim_airport.parquet"),
    ("dim_weather_condition", config.MARTS_DIR / "dim_weather_condition.parquet"),
    ("fact_flight_operations", config.MARTS_DIR / "fact_flight_operations.parquet"),
    ("fact_delay_predictions", config.MARTS_DIR / "fact_delay_predictions.parquet"),
    ("fact_rebooking_routes", config.MARTS_DIR / "fact_rebooking_routes.parquet"),
    ("rebooking_route_legs", config.MARTS_DIR / "rebooking_route_legs.parquet"),
]


def _exec_sql_script(cursor, sql_text: str) -> None:
    lines = [ln for ln in sql_text.splitlines() if not ln.strip().startswith("--")]
    for stmt in "\n".join(lines).split(";"):
        s = stmt.strip()
        if s:
            cursor.execute(s)
            if cursor.with_rows:
                cursor.fetchall()


def _clean_df(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in out.columns:
        dt = out[col].dtype
        if isinstance(dt, pd.DatetimeTZDtype):
            out[col] = out[col].dt.tz_convert("UTC").dt.tz_localize(None).dt.strftime("%Y-%m-%d %H:%M:%S")
        elif pd.api.types.is_datetime64_any_dtype(dt):
            out[col] = out[col].dt.strftime("%Y-%m-%d %H:%M:%S")
        elif pd.api.types.is_bool_dtype(dt):
            out[col] = out[col].astype(int)
    return out


def _to_python_rows(df: pd.DataFrame) -> list[tuple]:
    """Fast vectorized conversion of DataFrame to Python tuples with None for NaN/NA."""
    clean = df.replace([np.inf, -np.inf], np.nan)
    obj = clean.astype(object).where(pd.notna(clean), None)
    return list(obj.itertuples(index=False, name=None))


def _insert_table(conn, cur, table: str, df: pd.DataFrame) -> None:
    df = _clean_df(df)
    cols = list(df.columns)
    if table == "dim_airport":
        col_sql = ", ".join(cols + ["geom_point"])
        placeholders = ", ".join(["%s"] * len(cols) + ["ST_SRID(POINT(%s, %s), 4326)"])
        sql = f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})"
        df_ext = df.copy()
        df_ext["_lon"] = df["longitude"]
        df_ext["_lat"] = df["latitude"]
        rows = _to_python_rows(df_ext)
    else:
        col_sql = ", ".join(cols)
        placeholders = ", ".join(["%s"] * len(cols))
        sql = f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})"
        rows = _to_python_rows(df)

    for i in range(0, len(rows), BATCH_SIZE):
        cur.executemany(sql, rows[i:i + BATCH_SIZE])
    conn.commit()


def run() -> None:
    import mysql.connector

    ddl = (config.SQL_DIR / "01_ddl_snowflake_schema.sql").read_text(encoding="utf-8")
    idx = (config.SQL_DIR / "02_indexes_and_rtree.sql").read_text(encoding="utf-8")

    with timed(log, f"MySQL 8.0 load into {config.MYSQL_HOST}:{config.MYSQL_PORT}/{config.MYSQL_DB}"):
        conn = mysql.connector.connect(
            host=config.MYSQL_HOST,
            port=config.MYSQL_PORT,
            user=config.MYSQL_USER,
            password=config.MYSQL_PASSWORD,
        )
        cur = conn.cursor()
        try:
            _exec_sql_script(cur, ddl)
            conn.commit()
            cur.execute(f"USE {config.MYSQL_DB}")
            cur.execute("SET unique_checks = 0")
            cur.execute("SET foreign_key_checks = 0")
            for table, path in LOAD_ORDER:
                if not path.exists():
                    continue
                df = read_parquet(path)
                _insert_table(conn, cur, table, df)
                log.info("INSERT %-26s %9s rows", table, f"{len(df):,}")
            cur.execute("SET foreign_key_checks = 1")
            cur.execute("SET unique_checks = 1")

            _exec_sql_script(cur, idx)
            conn.commit()
            log.info("MySQL B-Tree, Flag and R-Tree SPATIAL indexes built and ANALYZEd.")
        finally:
            cur.close()
            conn.close()


def verify() -> None:
    import mysql.connector

    conn = mysql.connector.connect(
        host=config.MYSQL_HOST, port=config.MYSQL_PORT,
        user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
        database=config.MYSQL_DB,
    )
    cur = conn.cursor()
    queries = (config.SQL_DIR / "03_analytical_queries.sql").read_text(encoding="utf-8")
    lines = [ln for ln in queries.splitlines() if not ln.strip().startswith("--")]
    for i, stmt in enumerate([s.strip() for s in "\n".join(lines).split(";") if s.strip()], start=1):
        if stmt.upper().startswith("USE "):
            continue
        cur.execute(stmt)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        print(f"\n--- Query {i} ({len(rows)} rows) ---")
        print(pd.DataFrame(rows, columns=cols).head(8).to_string(index=False))
    cur.close()
    conn.close()


if __name__ == "__main__":
    if "--verify" in sys.argv:
        verify()
    else:
        run()
        verify()
