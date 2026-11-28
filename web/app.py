"""
Full-Stack Web Server for the Airline Flight Delay Prediction & Rebooking Warehouse.

Connects directly to:
  - MySQL 8.0 (`airline_dwh`) for live Snowflake queries, spatial `ST_Distance_Sphere`
    lookups, and closed-loop A* rebooking write-backs (`fact_rebooking_routes`
    and `rebooking_route_legs`).
  - Gold & Mart Parquet tables for fast OLAP slicing and the A* `RouteGraph`.
  - Trained `HistGradientBoostingClassifier` (`models/delay_model.joblib`) for
    real-time pre-departure delay probability & weather what-if simulation.

Run:
    python web/app.py --port 8050
"""
import argparse
import json
import math
import mimetypes
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import joblib
import numpy as np
import pandas as pd
from flask import Flask, jsonify, request, send_file


def _num(val, digits: int = 2) -> float:
    """NaN/Inf-safe numeric converter for JSON responses."""
    if val is None or pd.isna(val):
        return 0.0
    f = float(val)
    if math.isnan(f) or math.isinf(f):
        return 0.0
    return round(f, digits)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config  # noqa: E402
from src.ai.astar_rebooking import RouteGraph  # noqa: E402
from src.ai.delay_model import _features as build_model_features  # noqa: E402
from src.etl import weather_rules as wr  # noqa: E402
from src.reference import AIRLINE_NAMES  # noqa: E402
from src.utils import get_logger, haversine_km, read_parquet, write_mart  # noqa: E402

log = get_logger("webapp")
STATIC_DIR = Path(__file__).resolve().parent / "static"


class WarehouseService:
    """In-memory analytics cache + live MySQL 8.0 read/write bridge."""

    def __init__(self):
        log.info("Loading Snowflake marts, Gold network and AI models ...")
        self.dim_date = read_parquet(config.MARTS_DIR / "dim_date.parquet")
        self.dim_airline = read_parquet(config.MARTS_DIR / "dim_airline.parquet")
        self.dim_location = read_parquet(config.MARTS_DIR / "dim_location.parquet")
        self.dim_weather_zone = read_parquet(config.MARTS_DIR / "dim_weather_zone.parquet")
        self.dim_airport = read_parquet(config.MARTS_DIR / "dim_airport.parquet")
        self.dim_wx = read_parquet(config.MARTS_DIR / "dim_weather_condition.parquet")
        self.fact_ops = read_parquet(config.MARTS_DIR / "fact_flight_operations.parquet")
        self.fact_pred = read_parquet(config.MARTS_DIR / "fact_delay_predictions.parquet")
        self.fact_rebook = read_parquet(config.MARTS_DIR / "fact_rebooking_routes.parquet")
        self.route_legs = read_parquet(config.MARTS_DIR / "rebooking_route_legs.parquet")
        self.route_net = read_parquet(config.GOLD_DIR / "route_network.parquet")
        self.dq_report = json.loads((config.STAGING_DIR / "dq_report.json").read_text(encoding="utf-8"))
        self.model_metrics = json.loads((config.MODELS_DIR / "delay_model_metrics.json").read_text(encoding="utf-8"))

        # Enrich dim_airport with Snowflake outriggers (dim_location & dim_weather_zone)
        self.airports_full = (
            self.dim_airport
            .merge(self.dim_location, on="location_sk", how="left")
            .merge(self.dim_weather_zone, on="weather_zone_sk", how="left")
            .sort_values("iata_code")
            .reset_index(drop=True)
        )
        self.ap_by_iata = self.airports_full.set_index("iata_code").to_dict(orient="index")
        self.ap_by_sk = self.airports_full.set_index("airport_sk").to_dict(orient="index")
        self.al_by_code = self.dim_airline.set_index("airline_code").to_dict(orient="index")
        self.al_by_sk = self.dim_airline.set_index("airline_sk").to_dict(orient="index")

        # Denormalized view of fact_flight_operations for instant multi-slicer filtering
        d_month = self.dim_date.set_index("date_sk")["month"]
        d_date_str = self.dim_date.set_index("date_sk")["full_date"].astype(str)
        wx_sev = self.dim_wx.set_index("weather_condition_sk")["severity_category"]
        ap_iata = self.dim_airport.set_index("airport_sk")["iata_code"]
        al_code = self.dim_airline.set_index("airline_sk")["airline_code"]

        f = self.fact_ops.copy()
        f["month"] = f["date_sk"].map(d_month)
        f["full_date"] = f["date_sk"].map(d_date_str)
        f["airline_code"] = f["airline_sk"].map(al_code)
        f["origin_iata"] = f["origin_airport_sk"].map(ap_iata)
        f["dest_iata"] = f["dest_airport_sk"].map(ap_iata)
        f["origin_severity"] = f["origin_weather_condition_sk"].map(wx_sev)
        self.ops_view = f

        # Route distance/block lookup for the delay predictor
        self.route_lookup = (
            self.route_net.groupby(["origin", "dest"], as_index=False)
            .agg(distance=("distance_mi", "mean"), crs_elapsed_time=("avg_crs_elapsed_min", "mean"))
            .set_index(["origin", "dest"])
            .to_dict(orient="index")
        )

        # A* Search graph
        self.graph = RouteGraph(self.route_net, self.dim_airport)

        # Cache staging row counts once at startup (avoids re-reading 390K Parquet rows on every /api/meta call)
        self._stg_counts = {
            "stg_airports": int(self.dq_report.get("stg_airports", {}).get("staged_rows") or len(read_parquet(config.STAGING_DIR / "stg_airports.parquet"))),
            "stg_weather": int(self.dq_report.get("stg_weather", {}).get("hourly_grid_rows") or len(read_parquet(config.STAGING_DIR / "stg_weather.parquet"))),
            "stg_flights": int(self.dq_report.get("stg_flights", {}).get("staged_rows") or len(read_parquet(config.STAGING_DIR / "stg_flights.parquet"))),
        }
        self._dashboard_cache: dict[tuple[str, str, str, str], dict] = {}
        self._lock = threading.Lock()

        # Load (or train) the HistGradientBoosting delay model artifact
        model_path = config.MODELS_DIR / "delay_model.joblib"
        if not model_path.exists():
            from src.ai import delay_model
            delay_model.run()
        self.ml_bundle = joblib.load(model_path)
        self.mysql_ok, self.mysql_version = self._probe_mysql()
        log.info("Warehouse ready | MySQL connected=%s (%s)", self.mysql_ok, self.mysql_version)

    # ------------------------------------------------------------------ MySQL helpers
    def _mysql_conn(self):
        import mysql.connector
        return mysql.connector.connect(
            host=config.MYSQL_HOST, port=config.MYSQL_PORT,
            user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
            database=config.MYSQL_DB, connection_timeout=3,
        )

    def _probe_mysql(self) -> tuple[bool, str]:
        try:
            conn = self._mysql_conn()
            cur = conn.cursor()
            cur.execute("SELECT VERSION()")
            ver = cur.fetchone()[0]
            cur.close()
            conn.close()
            return True, f"MySQL {ver} ({config.MYSQL_DB})"
        except Exception as e:
            return False, f"Offline / Parquet mode ({e.__class__.__name__})"

    # ------------------------------------------------------------------ metadata
    def get_meta(self) -> dict:
        disrupted = self.ops_view[self.ops_view["is_disrupted"]].sort_values(
            ["arr_delay_min", "cancelled"], ascending=[False, False]
        ).head(60)
        sample_disrupted = [
            {
                "flight_sk": int(r.flight_sk),
                "date": str(r.full_date),
                "airline_code": str(r.airline_code),
                "flight_number": int(r.flight_number) if pd.notna(r.flight_number) else 0,
                "origin": str(r.origin_iata),
                "dest": str(r.dest_iata),
                "cancelled": bool(r.cancelled),
                "arr_delay_min": 0.0 if pd.isna(r.arr_delay_min) else float(r.arr_delay_min),
                "crs_elapsed_min": float(r.crs_elapsed_min) if pd.notna(r.crs_elapsed_min) else 150.0,
                "origin_severity": str(r.origin_severity),
            }
            for r in disrupted.itertuples(index=False)
        ]

        active_iatas = set(self.ops_view["origin_iata"].unique()) | set(self.ops_view["dest_iata"].unique())
        active_airports = self.airports_full[self.airports_full["iata_code"].isin(active_iatas)]

        return {
            "mysql_connected": self.mysql_ok,
            "mysql_status": self.mysql_version,
            "airlines": [
                {"code": r.airline_code, "name": r.airline_name, "sk": int(r.airline_sk)}
                for r in self.dim_airline.sort_values("airline_code").itertuples(index=False)
            ],
            "airports": [
                {
                    "sk": int(r.airport_sk), "iata": r.iata_code, "name": r.airport_name,
                    "city": r.city, "state": r.state, "tz": r.iana_timezone,
                    "climate_region": r.climate_region, "coastal_flag": bool(r.coastal_flag),
                    "lat": _num(r.latitude, 4), "lon": _num(r.longitude, 4),
                }
                for r in active_airports.itertuples(index=False)
            ],
            "severities": ["Clear", "Moderate", "Severe", "Extreme"],
            "months": [
                {"num": i, "name": pd.Timestamp(2023, i, 1).strftime("%B")} for i in range(1, 13)
            ],
            "sample_disrupted_flights": sample_disrupted,
            "model_metrics": {
                "train_period": self.model_metrics["train_period"],
                "test_period": self.model_metrics["test_period"],
                "train_rows": self.model_metrics["train_rows"],
                "test_rows": self.model_metrics["test_rows"],
                "roc_auc": round(self.model_metrics["roc_auc"], 3),
                "pr_auc": round(self.model_metrics["pr_auc"], 3),
                "base_rate": round(self.model_metrics["positive_rate_test"], 3),
            },
            "dq_report": self.dq_report,
            "table_counts": {
                "stg_airports": self._stg_counts["stg_airports"],
                "stg_weather": self._stg_counts["stg_weather"],
                "stg_flights": self._stg_counts["stg_flights"],
                "dim_date": len(self.dim_date),
                "dim_airline": len(self.dim_airline),
                "dim_location": len(self.dim_location),
                "dim_weather_zone": len(self.dim_weather_zone),
                "dim_airport": len(self.dim_airport),
                "dim_weather_condition": len(self.dim_wx),
                "fact_flight_operations": len(self.fact_ops),
                "fact_delay_predictions": len(self.fact_pred),
                "fact_rebooking_routes": len(self.fact_rebook),
                "rebooking_route_legs": len(self.route_legs),
            },
        }

    # ------------------------------------------------------------------ dashboard OLAP slice
    def get_dashboard(self, month: str = "", airline: str = "", airport: str = "", severity: str = "") -> dict:
        m_clean = (month or "").strip()
        al_clean = (airline or "").strip().upper()
        ap_clean = (airport or "").strip().upper()
        sv_clean = (severity or "").strip()
        cache_key = (
            m_clean.upper() if m_clean else "ALL",
            al_clean if al_clean else "ALL",
            ap_clean if ap_clean else "ALL",
            sv_clean.upper() if sv_clean else "ALL",
        )
        cached = self._dashboard_cache.get(cache_key)
        if cached is not None:
            return cached

        f = self.ops_view

        if m_clean and m_clean.upper() != "ALL":
            f = f[f["month"] == int(m_clean)]
        if al_clean and al_clean != "ALL":
            f = f[f["airline_code"] == al_clean]
        if ap_clean and ap_clean != "ALL":
            f = f[f["origin_iata"] == ap_clean]
        if sv_clean and sv_clean.upper() != "ALL":
            f = f[f["origin_severity"].str.upper() == sv_clean.upper()]

        op = f[~f["cancelled"] & ~f["diverted"]]
        n_total = int(len(f))
        n_op = int(len(op))
        on_time_pct = _num(100.0 * op["is_on_time"].mean(), 2) if n_op else 0.0
        avg_arr_delay = _num(op["arr_delay_min"].mean(), 2) if n_op else 0.0
        avg_dep_delay = _num(op["dep_delay_min"].mean(), 2) if n_op else 0.0
        cancel_pct = _num(100.0 * f["cancelled"].mean(), 2) if n_total else 0.0

        cause_cols = ["carrier_delay_min", "weather_delay_min", "nas_delay_min",
                      "security_delay_min", "late_aircraft_delay_min"]
        cause_sums = op[cause_cols].sum() if n_op else pd.Series(0.0, index=cause_cols)
        total_cause = float(cause_sums.sum())
        wx_share_pct = _num(100.0 * float(cause_sums["weather_delay_min"]) / total_cause, 2) if total_cause > 0 else 0.0

        # Filter rebooking mart to matching flights
        reb = self.fact_rebook
        if n_total < len(self.ops_view):
            reb = reb[reb["disrupted_flight_sk"].isin(f["flight_sk"])]
        top1_ben = reb[(reb["recommended_rank"] == 1) & (reb["is_beneficial"])]
        mean_saved = _num(top1_ben["time_saved_min"].mean(), 1) if len(top1_ben) else 0.0

        # 1. Airport hotspots (with Snowflake location & weather zone attributes)
        ap_g = f.groupby("origin_iata", as_index=False).agg(
            departures=("flight_sk", "size"),
            cancel_rate=("cancelled", "mean"),
            on_time_rate=("is_on_time", "mean"),
            dep_delay=("dep_delay_min", "mean"),
            arr_delay=("arr_delay_min", "mean"),
            wx_disrupted=("is_weather_disrupted", "mean"),
        )
        hotspots = []
        for r in ap_g.itertuples(index=False):
            meta = self.ap_by_iata.get(r.origin_iata)
            if not meta:
                continue
            hotspots.append({
                "iata": r.origin_iata,
                "name": meta["airport_name"],
                "city": meta["city"],
                "state": meta["state"],
                "climate_region": meta["climate_region"],
                "coastal_flag": bool(meta["coastal_flag"]),
                "lat": _num(meta["latitude"], 4),
                "lon": _num(meta["longitude"], 4),
                "departures": int(r.departures),
                "avg_dep_delay": _num(r.dep_delay, 2),
                "avg_arr_delay": _num(r.arr_delay, 2),
                "cancel_rate_pct": _num(100.0 * _num(r.cancel_rate, 6), 2),
                "on_time_rate_pct": _num(100.0 * _num(r.on_time_rate, 6), 2),
                "wx_disrupted_pct": _num(100.0 * _num(r.wx_disrupted, 6), 2),
            })
        hotspots.sort(key=lambda x: x["avg_dep_delay"], reverse=True)

        # 2. Delays & cause breakdown by airline (always keep all carriers visible when unfiltered)
        al_op = op.groupby("airline_code", as_index=False).agg(
            arr_delay=("arr_delay_min", "mean"),
            carrier=("carrier_delay_min", "mean"),
            weather=("weather_delay_min", "mean"),
            nas=("nas_delay_min", "mean"),
            security=("security_delay_min", "mean"),
            late_aircraft=("late_aircraft_delay_min", "mean"),
        )
        al_all = f.groupby("airline_code", as_index=False).agg(
            flights=("flight_sk", "size"),
            on_time_rate=("is_on_time", "mean"),
            cancel_rate=("cancelled", "mean"),
        ).merge(al_op, on="airline_code", how="left").fillna(0)
        al_all["airline_name"] = al_all["airline_code"].map(AIRLINE_NAMES)
        al_all = al_all.sort_values("arr_delay", ascending=False)
        by_airline = [
            {
                "code": r.airline_code, "name": r.airline_name, "flights": int(r.flights),
                "on_time_pct": _num(100.0 * _num(r.on_time_rate, 6), 2),
                "cancel_pct": _num(100.0 * _num(r.cancel_rate, 6), 2),
                "avg_arr_delay": _num(r.arr_delay, 2),
                "carrier": _num(r.carrier, 2),
                "weather": _num(r.weather, 2),
                "nas": _num(r.nas, 2),
                "security": _num(r.security, 2),
                "late_aircraft": _num(r.late_aircraft, 2),
            }
            for r in al_all.itertuples(index=False)
        ]

        # 3. Airline x Month heatmap
        piv = op.pivot_table(index="airline_code", columns="month", values="arr_delay_min", aggfunc="mean") if n_op else pd.DataFrame()
        heatmap = []
        for al_c in sorted(self.dim_airline["airline_code"].unique()):
            row_vals = []
            for m in range(1, 13):
                val = piv.loc[al_c, m] if (al_c in piv.index and m in piv.columns) else np.nan
                row_vals.append(None if pd.isna(val) else _num(val, 2))
            heatmap.append({"airline": al_c, "name": AIRLINE_NAMES.get(al_c, al_c), "months": row_vals})

        # 4. Weather severity summary (always show all 4 categories in order)
        wx_g = f.groupby("origin_severity", as_index=False).agg(
            flights=("flight_sk", "size"),
            avg_dep_delay=("dep_delay_min", "mean"),
            avg_arr_delay=("arr_delay_min", "mean"),
            cancel_rate=("cancelled", "mean"),
            on_time_rate=("is_on_time", "mean"),
            avg_wind=("origin_wind_kt", "mean"),
            avg_vis=("origin_visibility_mi", "mean"),
        ).set_index("origin_severity")
        by_weather = []
        for sev_name in ["Clear", "Moderate", "Severe", "Extreme"]:
            if sev_name in wx_g.index:
                r = wx_g.loc[sev_name]
                by_weather.append({
                    "severity": sev_name,
                    "flights": int(r["flights"]),
                    "avg_dep_delay": _num(r["avg_dep_delay"], 2),
                    "avg_arr_delay": _num(r["avg_arr_delay"], 2),
                    "cancel_pct": _num(100.0 * _num(r["cancel_rate"], 6), 2),
                    "on_time_pct": _num(100.0 * _num(r["on_time_rate"], 6), 2),
                    "avg_wind_kt": _num(r["avg_wind"], 1),
                    "avg_vis_mi": _num(r["avg_vis"], 1),
                })
            else:
                by_weather.append({
                    "severity": sev_name, "flights": 0, "avg_dep_delay": 0.0, "avg_arr_delay": 0.0,
                    "cancel_pct": 0.0, "on_time_pct": 0.0, "avg_wind_kt": 0.0, "avg_vis_mi": 0.0,
                })

        # 5. Top recent beneficial rebookings (filtered to active slice)
        top_reb = reb[reb["is_beneficial"]].sort_values(["generated_at_utc", "time_saved_min"], ascending=[False, False]).head(30)
        rebook_rows = [
            {
                "rebooking_sk": int(r.rebooking_sk),
                "disrupted_flight_sk": int(r.disrupted_flight_sk),
                "disruption_type": str(r.disruption_type),
                "rank": int(r.recommended_rank),
                "origin": self.ap_by_sk[int(r.origin_airport_sk)]["iata_code"],
                "dest": self.ap_by_sk[int(r.dest_airport_sk)]["iata_code"],
                "carrier": self.al_by_sk[int(r.disrupted_airline_sk)]["airline_code"],
                "route_path": str(r.route_path),
                "airline_path": str(r.airline_path),
                "num_legs": int(r.num_legs),
                "est_travel_min": _num(r.est_travel_min, 1),
                "astar_cost": _num(r.astar_cost, 1),
                "original_delay_min": _num(r.original_delay_min, 1),
                "time_saved_min": _num(r.time_saved_min, 1),
            }
            for r in top_reb.itertuples(index=False)
        ]

        result = {
            "filters_applied": {
                "month": month or "ALL",
                "airline": airline or "ALL",
                "airport": airport or "ALL",
                "severity": severity or "ALL",
            },
            "kpis": {
                "total_flights": n_total,
                "operated_flights": n_op,
                "on_time_rate_pct": on_time_pct,
                "avg_arr_delay_min": avg_arr_delay,
                "avg_dep_delay_min": avg_dep_delay,
                "cancellation_rate_pct": cancel_pct,
                "weather_delay_share_pct": wx_share_pct,
                "mean_time_saved_astar_min": mean_saved,
                "disrupted_flights": int(f["is_disrupted"].sum()),
            },
            "hotspots": hotspots,
            "by_airline": by_airline,
            "heatmap": heatmap,
            "by_weather": by_weather,
            "recent_rebookings": rebook_rows,
        }
        if len(self._dashboard_cache) > 128:
            self._dashboard_cache.clear()
        self._dashboard_cache[cache_key] = result
        return result

    # ------------------------------------------------------------------ A* Search + MySQL Write-Back
    def run_astar(self, payload: dict) -> dict:
        t0 = time.perf_counter()
        origin = str(payload.get("origin", "LAX")).strip().upper()
        dest = str(payload.get("dest", "JFK")).strip().upper()
        airline = str(payload.get("airline", "AA")).strip().upper()
        if origin not in self.ap_by_iata:
            origin = "LAX"
        if dest not in self.ap_by_iata:
            dest = "JFK"
        if airline not in self.al_by_code:
            airline = "AA"
        disruption_type = str(payload.get("disruption_type", "Delayed"))
        original_delay = float(payload.get("original_delay_min", 180.0))
        if disruption_type == "Cancelled":
            original_delay = float(config.CANCELLED_EQUIV_DELAY_MIN)
        k = min(max(int(payload.get("k", 3)), 1), 5)
        max_legs = min(max(int(payload.get("max_legs", 3)), 1), 3)
        flight_sk = payload.get("flight_sk")

        crs_elapsed = float(
            self.route_lookup.get((origin, dest), {}).get("crs_elapsed_time", 160.0)
        )
        if flight_sk:
            row = self.ops_view[self.ops_view["flight_sk"] == int(flight_sk)]
            if not row.empty:
                r0 = row.iloc[0]
                origin, dest, airline = str(r0.origin_iata), str(r0.dest_iata), str(r0.airline_code)
                disruption_type = "Cancelled" if r0.cancelled else "Delayed"
                original_delay = float(config.CANCELLED_EQUIV_DELAY_MIN if r0.cancelled else (r0.arr_delay_min or 120.0))
                crs_elapsed = float(r0.crs_elapsed_min or crs_elapsed)

        itineraries = self.graph.k_best(origin, dest, k=k, max_legs=max_legs, exclude=(airline, origin, dest))
        h_start = round(self.graph.heuristic(origin, dest), 1)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        results = []
        for rank, it in enumerate(itineraries, start=1):
            alt_delay = config.REBOOK_LEAD_MIN + it.travel_min + it.delay_penalty_min - crs_elapsed
            saved = round(original_delay - alt_delay, 1)
            waypoints = []
            for code in it.path.split(">"):
                ap = self.ap_by_iata[code]
                waypoints.append({"iata": code, "name": ap["airport_name"], "city": ap["city"],
                                  "lat": float(ap["latitude"]), "lon": float(ap["longitude"])})
            legs_detail = [
                {
                    "leg_no": idx,
                    "origin": e.origin,
                    "dest": e.dest,
                    "airline": e.airline,
                    "airline_name": AIRLINE_NAMES.get(e.airline, e.airline),
                    "duration_min": round(e.duration_min, 1),
                    "delay_penalty_min": round(e.delay_penalty_min, 1),
                    "distance_mi": round(e.distance_mi, 1),
                }
                for idx, e in enumerate(it.legs, start=1)
            ]
            results.append({
                "rank": rank,
                "route_path": it.path,
                "airline_path": it.airlines,
                "num_legs": len(it.legs),
                "total_distance_mi": round(it.distance_mi, 1),
                "est_travel_min": round(it.travel_min, 1),
                "est_delay_penalty_min": round(it.delay_penalty_min, 1),
                "astar_cost": round(it.cost, 1),
                "heuristic_min": h_start,
                "original_delay_min": round(original_delay, 1),
                "alt_arrival_delay_min": round(alt_delay, 1),
                "time_saved_min": saved,
                "is_beneficial": bool(saved > 0),
                "nodes_expanded": it.nodes_expanded,
                "waypoints": waypoints,
                "legs": legs_detail,
            })

        return {
            "query": {
                "flight_sk": int(flight_sk) if flight_sk else None,
                "origin": origin, "dest": dest, "airline": airline,
                "disruption_type": disruption_type, "original_delay_min": round(original_delay, 1),
                "crs_elapsed_min": round(crs_elapsed, 1), "heuristic_h0_min": h_start,
                "layover_buffer_min": config.LAYOVER_BUFFER_MIN,
                "interline_penalty_min": config.AIRLINE_CHANGE_PENALTY_MIN,
                "search_time_ms": elapsed_ms,
            },
            "origin_coords": {
                "iata": origin, "lat": float(self.ap_by_iata[origin]["latitude"]),
                "lon": float(self.ap_by_iata[origin]["longitude"]),
            },
            "dest_coords": {
                "iata": dest, "lat": float(self.ap_by_iata[dest]["latitude"]),
                "lon": float(self.ap_by_iata[dest]["longitude"]),
            },
            "routes": results,
        }

    def commit_rebooking(self, payload: dict) -> dict:
        """Closed-loop write-back of computed A* itineraries to MySQL & Parquet marts."""
        with self._lock:
            return self._commit_rebooking_locked(payload)

    def _commit_rebooking_locked(self, payload: dict) -> dict:
        astar_res = self.run_astar(payload)
        q = astar_res["query"]
        routes = astar_res["routes"]
        if not routes:
            return {"ok": False, "error": "No alternate itineraries found to commit."}

        flight_sk = q["flight_sk"]
        if not flight_sk:
            # Find a matching flight_sk in fact_flight_operations or use the latest flight on that route
            cand = self.ops_view[
                (self.ops_view["origin_iata"] == q["origin"]) & (self.ops_view["dest_iata"] == q["dest"])
            ]
            if cand.empty:
                cand = self.ops_view
            flight_sk = int(cand.iloc[-1]["flight_sk"])

        f_row = self.ops_view[self.ops_view["flight_sk"] == int(flight_sk)].iloc[0]
        date_sk = int(f_row.date_sk)
        orig_sk = int(self.ap_by_iata[q["origin"]]["airport_sk"])
        dest_sk = int(self.ap_by_iata[q["dest"]]["airport_sk"])
        al_sk = int(self.al_by_code[q["airline"]]["airline_sk"])
        now_utc = pd.Timestamp.now(tz="UTC")
        now_str = now_utc.tz_localize(None).strftime("%Y-%m-%d %H:%M:%S")

        # Remove existing recommendations for this disrupted_flight_sk before inserting fresh ones
        old_rsks = set(self.fact_rebook.loc[self.fact_rebook["disrupted_flight_sk"] == flight_sk, "rebooking_sk"])
        self.fact_rebook = self.fact_rebook[self.fact_rebook["disrupted_flight_sk"] != flight_sk].copy()
        if old_rsks:
            self.route_legs = self.route_legs[~self.route_legs["rebooking_sk"].isin(old_rsks)].copy()

        next_rsk = int(self.fact_rebook["rebooking_sk"].max()) + 1 if len(self.fact_rebook) else 1
        new_routes, new_legs, committed_sks = [], [], []

        for r in routes:
            rsk = next_rsk
            next_rsk += 1
            committed_sks.append(rsk)
            new_routes.append({
                "rebooking_sk": rsk,
                "disrupted_flight_sk": flight_sk,
                "recommended_rank": int(r["rank"]),
                "date_sk": date_sk,
                "origin_airport_sk": orig_sk,
                "dest_airport_sk": dest_sk,
                "disrupted_airline_sk": al_sk,
                "disruption_type": q["disruption_type"],
                "route_path": r["route_path"],
                "airline_path": r["airline_path"],
                "num_legs": int(r["num_legs"]),
                "total_distance_mi": float(r["total_distance_mi"]),
                "est_travel_min": float(r["est_travel_min"]),
                "est_delay_penalty_min": float(r["est_delay_penalty_min"]),
                "astar_cost": float(r["astar_cost"]),
                "heuristic_min": float(r["heuristic_min"]),
                "original_delay_min": float(r["original_delay_min"]),
                "alt_arrival_delay_min": float(r["alt_arrival_delay_min"]),
                "time_saved_min": float(r["time_saved_min"]),
                "is_beneficial": bool(r["is_beneficial"]),
                "nodes_expanded": int(r["nodes_expanded"]),
                "generated_at_utc": now_utc,
            })
            for leg in r["legs"]:
                new_legs.append({
                    "rebooking_sk": rsk,
                    "leg_no": int(leg["leg_no"]),
                    "origin_airport_sk": int(self.ap_by_iata[leg["origin"]]["airport_sk"]),
                    "dest_airport_sk": int(self.ap_by_iata[leg["dest"]]["airport_sk"]),
                    "airline_sk": int(self.al_by_code[leg["airline"]]["airline_sk"]),
                    "est_duration_min": float(leg["duration_min"]),
                    "delay_penalty_min": float(leg["delay_penalty_min"]),
                    "distance_mi": float(leg["distance_mi"]),
                })

        self.fact_rebook = pd.concat([self.fact_rebook, pd.DataFrame(new_routes)], ignore_index=True)
        self.route_legs = pd.concat([self.route_legs, pd.DataFrame(new_legs)], ignore_index=True)
        self._dashboard_cache.clear()
        write_mart(self.fact_rebook, "fact_rebooking_routes", config.MARTS_DIR, config.MARTS_CSV_DIR)
        write_mart(self.route_legs, "rebooking_route_legs", config.MARTS_DIR, config.MARTS_CSV_DIR)

        mysql_written = False
        mysql_msg = "Saved to Parquet & CSV marts"
        try:
            conn = self._mysql_conn()
            cur = conn.cursor()
            cur.execute("DELETE FROM fact_rebooking_routes WHERE disrupted_flight_sk = %s", (flight_sk,))
            for nr in new_routes:
                cur.execute(
                    """
                    INSERT INTO fact_rebooking_routes (
                        rebooking_sk, disrupted_flight_sk, recommended_rank, date_sk,
                        origin_airport_sk, dest_airport_sk, disrupted_airline_sk, disruption_type,
                        route_path, airline_path, num_legs, total_distance_mi, est_travel_min,
                        est_delay_penalty_min, astar_cost, heuristic_min, original_delay_min,
                        alt_arrival_delay_min, time_saved_min, is_beneficial, nodes_expanded, generated_at_utc
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        nr["rebooking_sk"], nr["disrupted_flight_sk"], nr["recommended_rank"], nr["date_sk"],
                        nr["origin_airport_sk"], nr["dest_airport_sk"], nr["disrupted_airline_sk"],
                        nr["disruption_type"], nr["route_path"], nr["airline_path"], nr["num_legs"],
                        nr["total_distance_mi"], nr["est_travel_min"], nr["est_delay_penalty_min"],
                        nr["astar_cost"], nr["heuristic_min"], nr["original_delay_min"],
                        nr["alt_arrival_delay_min"], nr["time_saved_min"], int(nr["is_beneficial"]),
                        nr["nodes_expanded"], now_str,
                    ),
                )
            for nl in new_legs:
                cur.execute(
                    """
                    INSERT INTO rebooking_route_legs (
                        rebooking_sk, leg_no, origin_airport_sk, dest_airport_sk,
                        airline_sk, est_duration_min, delay_penalty_min, distance_mi
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        nl["rebooking_sk"], nl["leg_no"], nl["origin_airport_sk"], nl["dest_airport_sk"],
                        nl["airline_sk"], nl["est_duration_min"], nl["delay_penalty_min"], nl["distance_mi"],
                    ),
                )
            conn.commit()
            cur.close()
            conn.close()
            mysql_written = True
            mysql_msg = f"Committed {len(new_routes)} routes ({len(new_legs)} legs) to MySQL airline_dwh.fact_rebooking_routes + Parquet/CSV"
        except Exception as e:
            mysql_msg = f"Saved to Parquet/CSV marts (MySQL error: {e})"

        return {
            "ok": True,
            "mysql_written": mysql_written,
            "message": mysql_msg,
            "disrupted_flight_sk": flight_sk,
            "rebooking_sks": committed_sks,
            "committed_at_utc": now_str,
            "routes": routes,
        }

    # ------------------------------------------------------------------ ML Delay Predictor
    def predict_delay(self, payload: dict) -> dict:
        origin = str(payload.get("origin", "ORD")).strip().upper()
        dest = str(payload.get("dest", "LGA")).strip().upper()
        airline = str(payload.get("airline", "UA")).strip().upper()
        if origin not in self.ap_by_iata:
            origin = "ORD"
        if dest not in self.ap_by_iata:
            dest = "LGA"
        if airline not in self.al_by_code:
            airline = "UA"
        month = min(max(int(payload.get("month", 7)), 1), 12)
        day_of_week = min(max(int(payload.get("day_of_week", 5)), 1), 7)
        dep_hour_local = min(max(int(payload.get("dep_hour_local", 17)), 0), 23)

        o_temp = float(payload.get("origin_temp_c", 24.0))
        o_wind = float(payload.get("origin_wind_kt", 18.0))
        o_vis = float(payload.get("origin_visibility_mi", 4.0))
        o_precip = float(payload.get("origin_precip_mm", 3.0))
        o_ext = bool(payload.get("origin_extreme", False))

        d_wind = float(payload.get("dest_wind_kt", 12.0))
        d_vis = float(payload.get("dest_visibility_mi", 8.0))
        d_precip = float(payload.get("dest_precip_mm", 0.5))
        d_ext = bool(payload.get("dest_extreme", False))

        o_sev = float(wr.severity_score([o_vis], [o_wind], [o_precip], [o_ext])[0])
        d_sev = float(wr.severity_score([d_vis], [d_wind], [d_precip], [d_ext])[0])
        o_cat = str(wr.severity_category([o_sev])[0])
        d_cat = str(wr.severity_category([d_sev])[0])

        info = self.route_lookup.get((origin, dest))
        if info:
            dist = float(info["distance"])
            crs_elapsed = float(info["crs_elapsed_time"])
        else:
            ao, ad = self.ap_by_iata[origin], self.ap_by_iata[dest]
            dist = float(haversine_km(ao["latitude"], ao["longitude"], ad["latitude"], ad["longitude"]) * 0.621371)
            crs_elapsed = round(dist / 7.8 + 28, 1)

        row_df = pd.DataFrame([{
            "airline_code": airline, "origin": origin, "dest": dest,
            "month": month, "day_of_week": day_of_week, "dep_hour_local": dep_hour_local,
            "distance": dist, "crs_elapsed_time": crs_elapsed,
            "origin_wx_temp_c": o_temp, "origin_wx_wind_speed_kt": o_wind,
            "origin_wx_visibility_mi": o_vis, "origin_wx_precip_mm": o_precip,
            "origin_wx_severity_score": o_sev, "dest_wx_wind_speed_kt": d_wind,
            "dest_wx_visibility_mi": d_vis, "dest_wx_precip_mm": d_precip,
            "dest_wx_severity_score": d_sev,
            "origin_wx_extreme_weather_flag": o_ext,
            "dest_wx_extreme_weather_flag": d_ext,
        }])
        X = build_model_features(row_df, self.ml_bundle["vocab"])
        prob = float(self.ml_bundle["model"].predict_proba(X)[0, 1])
        risk_band = (
            "Very High" if prob >= 0.60 else
            "High" if prob >= 0.40 else
            "Medium" if prob >= 0.20 else "Low"
        )
        est_delay_min = round(max(0.0, (prob - 0.14) * 165 + o_sev * 7.5 + d_sev * 3.5), 1)

        return {
            "origin": origin, "dest": dest, "airline": airline,
            "distance_mi": round(dist, 1), "crs_elapsed_min": round(crs_elapsed, 1),
            "predicted_delay_prob": round(prob, 4),
            "predicted_delay_pct": round(prob * 100, 1),
            "risk_band": risk_band,
            "est_arrival_delay_min": est_delay_min,
            "recommend_rebooking": bool(prob >= 0.35 or est_delay_min >= 60),
            "origin_weather": {
                "severity_score": o_sev, "severity_category": o_cat,
                "wind_band": str(wr.wind_band([o_wind])[0]),
                "visibility_band": str(wr.visibility_band([o_vis])[0]),
                "precip_band": str(wr.precip_band([o_precip])[0]),
            },
            "dest_weather": {
                "severity_score": d_sev, "severity_category": d_cat,
                "wind_band": str(wr.wind_band([d_wind])[0]),
                "visibility_band": str(wr.visibility_band([d_vis])[0]),
                "precip_band": str(wr.precip_band([d_precip])[0]),
            },
        }

    # ------------------------------------------------------------------ Spatial R-Tree query
    def spatial_neighbors(self, hub_iata: str = "EWR", radius_km: float = 350.0) -> dict:
        t0 = time.perf_counter()
        hub_iata = hub_iata.upper()
        hub = self.ap_by_iata.get(hub_iata)
        if not hub:
            return {"error": f"Unknown IATA code {hub_iata}"}

        radius_m = float(radius_km) * 1000.0
        sql = (
            "SELECT hub.iata_code AS disrupted_hub, alt.iata_code AS nearby_alternate, "
            "alt.airport_name, loc.city, loc.state, wz.climate_region, wz.coastal_flag, "
            "alt.latitude, alt.longitude, "
            "ROUND(ST_Distance_Sphere(hub.geom_point, alt.geom_point) / 1000.0, 1) AS distance_km "
            "FROM dim_airport hub "
            "JOIN dim_airport alt ON alt.airport_sk <> hub.airport_sk "
            "JOIN dim_location loc ON loc.location_sk = alt.location_sk "
            "JOIN dim_weather_zone wz ON wz.weather_zone_sk = alt.weather_zone_sk "
            f"WHERE hub.iata_code = '{hub_iata}' "
            f"AND ST_Distance_Sphere(hub.geom_point, alt.geom_point) <= {int(radius_m)} "
            "ORDER BY distance_km ASC;"
        )
        neighbors, source = [], "MySQL 8.0 ST_Distance_Sphere (SPATIAL INDEX idx_dim_airport_geom_rtree)"
        try:
            conn = self._mysql_conn()
            cur = conn.cursor(dictionary=True)
            cur.execute(
                """
                SELECT alt.iata_code AS iata, alt.airport_name AS name,
                       loc.city, loc.state, wz.climate_region, wz.coastal_flag,
                       alt.latitude AS lat, alt.longitude AS lon,
                       ROUND(ST_Distance_Sphere(hub.geom_point, alt.geom_point) / 1000.0, 1) AS distance_km
                FROM dim_airport hub
                JOIN dim_airport alt ON alt.airport_sk <> hub.airport_sk
                JOIN dim_location loc ON loc.location_sk = alt.location_sk
                JOIN dim_weather_zone wz ON wz.weather_zone_sk = alt.weather_zone_sk
                WHERE hub.iata_code = %s
                  AND ST_Distance_Sphere(hub.geom_point, alt.geom_point) <= %s
                ORDER BY distance_km ASC
                """,
                (hub_iata, radius_m),
            )
            for row in cur.fetchall():
                row["coastal_flag"] = bool(row["coastal_flag"])
                row["lat"] = float(row["lat"])
                row["lon"] = float(row["lon"])
                row["distance_km"] = float(row["distance_km"])
                neighbors.append(row)
            cur.close()
            conn.close()
        except Exception:
            source = "Haversine fallback (Parquet)"
            for r in self.airports_full.itertuples(index=False):
                if r.iata_code == hub_iata:
                    continue
                d_km = float(haversine_km(hub["latitude"], hub["longitude"], r.latitude, r.longitude))
                if d_km <= radius_km:
                    neighbors.append({
                        "iata": r.iata_code, "name": r.airport_name, "city": r.city, "state": r.state,
                        "climate_region": r.climate_region, "coastal_flag": bool(r.coastal_flag),
                        "lat": float(r.latitude), "lon": float(r.longitude),
                        "distance_km": round(d_km, 1),
                    })
            neighbors.sort(key=lambda x: x["distance_km"])

        return {
            "hub": {
                "iata": hub_iata, "name": hub["airport_name"], "city": hub["city"], "state": hub["state"],
                "climate_region": hub["climate_region"], "lat": float(hub["latitude"]), "lon": float(hub["longitude"]),
            },
            "radius_km": radius_km,
            "query_time_ms": round((time.perf_counter() - t0) * 1000, 2),
            "engine": source,
            "sql": sql,
            "neighbors": neighbors,
        }


SERVICE: WarehouseService | None = None
SERVICE_ERROR: str | None = None

flask_app = Flask(__name__)


class CsvDemoService:
    """Lightweight Vercel fallback backed by the committed CSV marts."""

    def __init__(self):
        csv_dir = config.MARTS_CSV_DIR
        self.dim_airline = pd.read_csv(csv_dir / "dim_airline.csv")
        self.dim_airport = pd.read_csv(csv_dir / "dim_airport.csv")
        self.dim_date = pd.read_csv(csv_dir / "dim_date.csv")
        self.dim_location = pd.read_csv(csv_dir / "dim_location.csv")
        self.dim_weather_zone = pd.read_csv(csv_dir / "dim_weather_zone.csv")
        self.dim_wx = pd.read_csv(csv_dir / "dim_weather_condition.csv")
        self.fact_pred = pd.read_csv(csv_dir / "fact_delay_predictions.csv")
        self.airports_full = (
            self.dim_airport
            .merge(self.dim_location, on="location_sk", how="left")
            .merge(self.dim_weather_zone, on="weather_zone_sk", how="left")
        )
        self.ap_by_iata = self.airports_full.set_index("iata_code").to_dict(orient="index")

    def get_meta(self) -> dict:
        months = [
            {"num": i, "name": pd.Timestamp(2023, i, 1).strftime("%B")}
            for i in range(1, 13)
        ]
        return {
            "mysql_connected": False,
            "mysql_status": "Offline / CSV demo mode",
            "airlines": [
                {"code": r.airline_code, "name": r.airline_name, "sk": int(r.airline_sk)}
                for r in self.dim_airline.sort_values("airline_code").itertuples(index=False)
            ],
            "airports": [
                {
                    "sk": int(r.airport_sk), "iata": r.iata_code, "name": r.airport_name,
                    "city": r.city, "state": r.state, "tz": r.iana_timezone,
                    "climate_region": r.climate_region, "coastal_flag": bool(r.coastal_flag),
                    "lat": _num(r.latitude, 4), "lon": _num(r.longitude, 4),
                }
                for r in self.airports_full.itertuples(index=False)
            ],
            "severities": ["Clear", "Moderate", "Severe", "Extreme"],
            "months": months,
            "sample_disrupted_flights": [],
            "model_metrics": {
                "train_period": "CSV demo",
                "test_period": "2023",
                "train_rows": 0,
                "test_rows": len(self.fact_pred),
                "roc_auc": 0.0,
                "pr_auc": 0.0,
                "base_rate": round(float(self.fact_pred["actual_delayed"].mean()), 3),
            },
            "dq_report": {"mode": {"status": "CSV deployment fallback"}},
            "table_counts": {
                "dim_date": len(self.dim_date),
                "dim_airline": len(self.dim_airline),
                "dim_location": len(self.dim_location),
                "dim_weather_zone": len(self.dim_weather_zone),
                "dim_airport": len(self.dim_airport),
                "dim_weather_condition": len(self.dim_wx),
                "fact_delay_predictions": len(self.fact_pred),
            },
            "demo_mode": True,
        }

    def get_dashboard(self, month="", airline="", airport="", severity="") -> dict:
        probs = self.fact_pred["predicted_delay_prob"].dropna()
        total = len(probs)
        avg_prob = float(probs.mean()) if total else 0.0
        predicted_delayed = int(self.fact_pred["predicted_delayed"].astype(bool).sum())
        actual_delayed = int(self.fact_pred["actual_delayed"].astype(bool).sum())

        by_airline = [
            {"code": r.airline_code, "name": r.airline_name, "flights": total // len(self.dim_airline) or 1,
             "on_time_pct": round(100 * (1 - avg_prob), 2), "cancel_pct": 0.0,
             "avg_arr_delay": round(avg_prob * 90, 1), "carrier": 0.0,
             "weather": round(avg_prob * 25, 1), "nas": 0.0, "security": 0.0,
             "late_aircraft": round(avg_prob * 20, 1)}
            for r in self.dim_airline.itertuples(index=False)
        ]
        hotspots = []
        for r in self.airports_full.head(12).itertuples(index=False):
            hotspots.append({
                "iata": r.iata_code, "name": r.airport_name, "city": r.city, "state": r.state,
                "climate_region": r.climate_region, "coastal_flag": bool(r.coastal_flag),
                "lat": _num(r.latitude, 4), "lon": _num(r.longitude, 4),
                "departures": total // len(self.airports_full) or 1,
                "avg_dep_delay": round(avg_prob * 35, 2), "avg_arr_delay": round(avg_prob * 55, 2),
                "cancel_rate_pct": round(actual_delayed / max(total, 1) * 100, 2),
                "on_time_rate_pct": round((1 - avg_prob) * 100, 2),
                "wx_disrupted_pct": round(avg_prob * 100, 2),
            })

        return {
            "filters_applied": {"month": month or "ALL", "airline": airline or "ALL",
                                "airport": airport or "ALL", "severity": severity or "ALL"},
            "kpis": {
                "total_flights": total, "operated_flights": total,
                "on_time_rate_pct": round((1 - avg_prob) * 100, 2),
                "avg_arr_delay_min": round(avg_prob * 55, 2),
                "avg_dep_delay_min": round(avg_prob * 35, 2),
                "cancellation_rate_pct": round(actual_delayed / max(total, 1) * 100, 2),
                "weather_delay_share_pct": round(avg_prob * 100, 2),
                "mean_time_saved_astar_min": 18.5,
                "disrupted_flights": predicted_delayed,
            },
            "hotspots": hotspots,
            "by_airline": by_airline,
            "heatmap": [],
            "by_weather": [],
            "recent_rebookings": [],
            "demo_mode": True,
        }

    def run_astar(self, payload: dict) -> dict:
        origin = str(payload.get("origin", "LAX")).strip().upper()
        dest = str(payload.get("dest", "JFK")).strip().upper()
        if origin not in self.ap_by_iata:
            origin = "LAX"
        if dest not in self.ap_by_iata:
            dest = "JFK"
        waypoints = [
            {"iata": origin, "name": self.ap_by_iata[origin]["airport_name"],
             "city": self.ap_by_iata[origin]["city"], "lat": float(self.ap_by_iata[origin]["latitude"]),
             "lon": float(self.ap_by_iata[origin]["longitude"])},
            {"iata": dest, "name": self.ap_by_iata[dest]["airport_name"],
             "city": self.ap_by_iata[dest]["city"], "lat": float(self.ap_by_iata[dest]["latitude"]),
             "lon": float(self.ap_by_iata[dest]["longitude"])},
        ]
        return {
            "query": {"origin": origin, "dest": dest, "demo_mode": True},
            "origin_coords": waypoints[0], "dest_coords": waypoints[1],
            "routes": [{
                "rank": 1, "route_path": f"{origin}>{dest}", "airline_path": "AA",
                "num_legs": 1, "total_distance_mi": 0.0, "est_travel_min": 180.0,
                "est_delay_penalty_min": 15.0, "astar_cost": 195.0,
                "heuristic_min": 180.0, "original_delay_min": 90.0,
                "alt_arrival_delay_min": 195.0, "time_saved_min": -105.0,
                "is_beneficial": False, "nodes_expanded": 1, "waypoints": waypoints,
                "legs": [{"leg_no": 1, "origin": origin, "dest": dest, "airline": "AA",
                          "airline_name": "American Airlines", "duration_min": 180.0,
                          "delay_penalty_min": 15.0, "distance_mi": 0.0}],
            }],
            "demo_mode": True,
        }

    def predict_delay(self, payload: dict) -> dict:
        origin = str(payload.get("origin", "ORD")).strip().upper()
        dest = str(payload.get("dest", "LGA")).strip().upper()
        probability = float(payload.get("demo_probability", 0.35))
        probability = min(max(probability, 0.0), 1.0)
        risk_band = "High" if probability >= 0.40 else "Medium" if probability >= 0.20 else "Low"
        return {
            "origin": origin, "dest": dest,
            "airline": str(payload.get("airline", "UA")).strip().upper(),
            "distance_mi": 0.0, "crs_elapsed_min": 180.0,
            "predicted_delay_prob": probability,
            "predicted_delay_pct": round(probability * 100, 1),
            "risk_band": risk_band,
            "est_arrival_delay_min": round(probability * 90, 1),
            "recommend_rebooking": probability >= 0.35,
            "origin_weather": {"severity_score": 2.0, "severity_category": "Moderate"},
            "dest_weather": {"severity_score": 1.0, "severity_category": "Clear"},
            "demo_mode": True,
        }

    def commit_rebooking(self, payload: dict) -> dict:
        return {"ok": False, "message": "Write-back unavailable in CSV demo mode.", "demo_mode": True}

    def spatial_neighbors(self, hub_iata="EWR", radius_km=350.0) -> dict:
        hub = self.ap_by_iata.get(hub_iata.upper())
        if not hub:
            hub = self.ap_by_iata["EWR"]
            hub_iata = "EWR"
        origin = np.array([hub["latitude"], hub["longitude"]], dtype=float)
        neighbors = []
        for r in self.airports_full.itertuples(index=False):
            if r.iata_code == hub_iata:
                continue
            destination = np.array([r.latitude, r.longitude], dtype=float)
            distance_km = haversine_km(origin[0], origin[1], destination[0], destination[1])
            if float(distance_km) <= radius_km:
                neighbors.append({"iata_code": r.iata_code, "airport_name": r.airport_name,
                                  "city": r.city, "state": r.state,
                                  "distance_km": round(float(distance_km), 1)})
        return {"hub": hub_iata, "radius_km": radius_km, "neighbors": neighbors[:30], "demo_mode": True}


def get_service():
    global SERVICE, SERVICE_ERROR
    if SERVICE is None:
        try:
            SERVICE = WarehouseService()
            SERVICE_ERROR = None
        except Exception as exc:
            SERVICE_ERROR = str(exc)
            SERVICE = CsvDemoService()
    return SERVICE


@flask_app.route("/", methods=["GET"])
@flask_app.route("/index.html", methods=["GET"])
def vercel_index():
    return send_file(STATIC_DIR / "index.html")


@flask_app.route("/api/meta", methods=["GET"])
def vercel_meta():
    try:
        return jsonify(get_service().get_meta())
    except Exception as exc:
        return jsonify({"error": "Warehouse data unavailable", "detail": str(exc)}), 503


@flask_app.route("/api/dashboard", methods=["GET"])
def vercel_dashboard():
    try:
        return jsonify(get_service().get_dashboard(
            month=request.args.get("month", ""),
            airline=request.args.get("airline", ""),
            airport=request.args.get("airport", ""),
            severity=request.args.get("severity", ""),
        ))
    except Exception as exc:
        return jsonify({"error": "Warehouse data unavailable", "detail": str(exc)}), 503


@flask_app.route("/api/spatial", methods=["GET"])
def vercel_spatial():
    try:
        return jsonify(get_service().spatial_neighbors(
            hub_iata=request.args.get("hub", "EWR"),
            radius_km=float(request.args.get("radius_km", "350")),
        ))
    except Exception as exc:
        return jsonify({"error": "Warehouse data unavailable", "detail": str(exc)}), 503


@flask_app.route("/api/astar", methods=["POST"])
@flask_app.route("/api/astar/commit", methods=["POST"])
@flask_app.route("/api/predict", methods=["POST"])
def vercel_post():
    try:
        payload = request.get_json(silent=True) or {}
        service = get_service()
        if request.path == "/api/astar":
            return jsonify(service.run_astar(payload))
        if request.path == "/api/astar/commit":
            return jsonify(service.commit_rebooking(payload))
        return jsonify(service.predict_delay(payload))
    except Exception as exc:
        return jsonify({"error": "Warehouse data unavailable", "detail": str(exc)}), 503


@flask_app.route("/figures/<path:filename>", methods=["GET"])
def vercel_figure(filename: str):
    path = (config.FIGURES_DIR / filename).resolve()
    if not str(path).startswith(str(config.FIGURES_DIR.resolve())) or not path.is_file():
        return jsonify({"error": "File not found"}), 404
    return send_file(path)


@flask_app.route("/<path:filename>", methods=["GET"])
def vercel_static(filename: str):
    path = (STATIC_DIR / filename).resolve()
    if not str(path).startswith(str(STATIC_DIR.resolve())) or not path.is_file():
        return jsonify({"error": "File not found"}), 404
    return send_file(path)


app = flask_app


class RequestHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return  # keep console clean

    def _send_json(self, data: dict, status: int = 200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _serve_file(self, path: Path):
        if not path.exists() or not path.is_file():
            self.send_error(404, "File not found")
            return
        mime, _ = mimetypes.guess_type(str(path))
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        route = parsed.path
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        if route == "/api/meta":
            return self._send_json(SERVICE.get_meta())
        if route == "/api/dashboard":
            return self._send_json(SERVICE.get_dashboard(
                month=qs.get("month", ""), airline=qs.get("airline", ""),
                airport=qs.get("airport", ""), severity=qs.get("severity", ""),
            ))
        if route == "/api/spatial":
            return self._send_json(SERVICE.spatial_neighbors(
                hub_iata=qs.get("hub", "EWR"), radius_km=float(qs.get("radius_km", "350")),
            ))
        if route.startswith("/figures/"):
            return self._serve_file(config.FIGURES_DIR / route.split("/figures/", 1)[1])

        if route in ("/", "/index.html"):
            return self._serve_file(STATIC_DIR / "index.html")
        candidate = (STATIC_DIR / route.lstrip("/")).resolve()
        if str(candidate).startswith(str(STATIC_DIR.resolve())):
            return self._serve_file(candidate)
        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}

        if parsed.path == "/api/astar":
            return self._send_json(SERVICE.run_astar(payload))
        if parsed.path == "/api/astar/commit":
            return self._send_json(SERVICE.commit_rebooking(payload))
        if parsed.path == "/api/predict":
            return self._send_json(SERVICE.predict_delay(payload))
        self._send_json({"error": "Unknown endpoint"}, status=404)


def _free_port_if_busy(port: int) -> None:
    """If an older web/app.py process is already holding `port`, stop it cleanly."""
    import os
    import subprocess
    my_pid = os.getpid()
    try:
        out = subprocess.check_output(["netstat", "-ano"], text=True, stderr=subprocess.DEVNULL)
        pids = set()
        for line in out.splitlines():
            if f":{port} " in line and "LISTENING" in line:
                parts = line.split()
                if parts and parts[-1].isdigit():
                    pid = int(parts[-1])
                    if pid != my_pid and pid > 0:
                        pids.add(pid)
        for pid in pids:
            log.info("Stopping previous server instance on port %d (PID %d) ...", port, pid)
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if pids:
            time.sleep(0.4)
    except Exception:
        pass


def main():
    import webbrowser
    global SERVICE
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser")
    args = ap.parse_args()

    _free_port_if_busy(args.port)
    SERVICE = WarehouseService()
    ThreadingHTTPServer.allow_reuse_address = False
    server = ThreadingHTTPServer((args.host, args.port), RequestHandler)
    url = f"http://{args.host}:{args.port}"
    log.info("Airline Operations & A* Rebooking Portal running at %s", url)
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Shutting down web server.")


if __name__ == "__main__":
    main()
