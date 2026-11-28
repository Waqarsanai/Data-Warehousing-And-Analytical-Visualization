"""
GOLD layer: business-level aggregates.

  gold/route_delay_summary   origin x dest x airline x month KPIs
  gold/route_network         origin x dest x airline edge weights for the A* engine
  gold/airport_daily         departures KPIs per airport per day (hotspot map)
"""
import numpy as np
import pandas as pd

import config
from src.etl.silver import load_flights_weather
from src.utils import get_logger, timed, write_parquet

log = get_logger("gold")


def route_delay_summary(s: pd.DataFrame) -> pd.DataFrame:
    s = s.assign(
        operated=~s.cancelled & ~s.diverted,
        arr_delay_op=s.arr_delay.where(~s.cancelled & ~s.diverted),
        total_cause_delay=s[["carrier_delay", "weather_delay", "nas_delay", "security_delay", "late_aircraft_delay"]].sum(axis=1),
        severe_wx=s.is_weather_disrupted.fillna(False),
    )
    keys = ["origin", "dest", "airline_code", "year_month"]
    g = s.groupby(keys).agg(
        flights=("flight_date", "size"), operated=("operated", "sum"), cancelled=("cancelled", "sum"),
        diverted=("diverted", "sum"), on_time=("is_on_time", "sum"), avg_dep_delay_min=("dep_delay", "mean"),
        avg_arr_delay_min=("arr_delay_op", "mean"), avg_crs_elapsed_min=("crs_elapsed_time", "mean"),
        avg_actual_elapsed_min=("actual_elapsed_time", "mean"), distance_mi=("distance", "mean"),
        weather_delay_min=("weather_delay", "sum"), total_cause_delay_min=("total_cause_delay", "sum"),
        severe_weather_flights=("severe_wx", "sum"),
    ).reset_index()
    p90 = s[s.operated].groupby(keys)["arr_delay"].quantile(0.9).rename("p90_arr_delay_min").reset_index()
    g = g.merge(p90, on=keys, how="left")
    g["on_time_rate"] = g.on_time / g.operated.replace(0, np.nan)
    g["cancel_rate"] = g.cancelled / g.flights
    g["weather_delay_share"] = g.weather_delay_min / g.total_cause_delay_min.replace(0, np.nan)
    return g


def route_network(s: pd.DataFrame) -> pd.DataFrame:
    op = ~s.cancelled & ~s.diverted
    s = s.assign(arr_delay_pos=s.arr_delay.clip(lower=0).where(op))
    g = s.groupby(["origin", "dest", "airline_code"]).agg(
        flights=("flight_date", "size"), avg_crs_elapsed_min=("crs_elapsed_time", "mean"),
        avg_arr_delay_pos_min=("arr_delay_pos", "mean"), cancel_rate=("cancelled", "mean"),
        distance_mi=("distance", "mean"),
    ).reset_index()
    g = g[g.flights >= config.MIN_ROUTE_FLIGHTS].copy()
    g["avg_arr_delay_pos_min"] = g.avg_arr_delay_pos_min.fillna(0)
    g["delay_penalty_min"] = config.DELAY_PENALTY_WEIGHT * g.avg_arr_delay_pos_min + g.cancel_rate * config.CANCEL_PENALTY_MIN
    g["edge_cost_min"] = g.avg_crs_elapsed_min + g.delay_penalty_min
    return g.round(3)


def airport_daily(s: pd.DataFrame) -> pd.DataFrame:
    g = s.groupby(["origin", "flight_date"]).agg(
        departures=("flight_date", "size"), cancelled=("cancelled", "sum"), on_time=("is_on_time", "sum"),
        avg_dep_delay_min=("dep_delay", "mean"), avg_origin_severity=("origin_wx_severity_score", "mean"),
        max_origin_severity=("origin_wx_severity_score", "max"),
    ).reset_index().rename(columns={"origin": "iata_code"})
    g["cancel_rate"] = g.cancelled / g.departures
    g["on_time_rate"] = g.on_time / (g.departures - g.cancelled).replace(0, np.nan)
    return g


def run() -> None:
    with timed(log, "Gold layer"):
        s = load_flights_weather()
        for name, fn in (("route_delay_summary", route_delay_summary), ("route_network", route_network),
                         ("airport_daily", airport_daily)):
            df = fn(s)
            write_parquet(df, config.GOLD_DIR / f"{name}.parquet")
            log.info("gold/%-20s %8s rows", name, f"{len(df):,}")
