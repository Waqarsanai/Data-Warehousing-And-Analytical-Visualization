"""
LOAD step: build the dimensional marts (Snowflake schema) from Silver/Gold.

Conformed dimensions (schema dw):
  dim_date, dim_airline, dim_weather_condition,
  dim_airport -> dim_location (city/state/country/timezone)
              -> dim_weather_zone (climate_region, coastal_flag)
Operations Mart : fact_flight_operations
Rebooking Mart  : fact_rebooking_routes, rebooking_route_legs  (written by the A* engine)
"""
import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar

import config
from src.etl.silver import load_flights_weather
from src.reference import AIRLINE_NAMES, COASTAL_IATA, STATE_CLIMATE_REGION
from src.utils import get_logger, read_parquet, timed, write_mart

log = get_logger("marts")
WX_KEY = ["severity_category", "visibility_band", "wind_band", "precip_band", "extreme_weather_flag"]


def save(df: pd.DataFrame, name: str) -> None:
    write_mart(df, name, config.MARTS_DIR, config.MARTS_CSV_DIR)
    log.info("mart %-24s %9s rows", name, f"{len(df):,}")


def dim_date(dates: pd.Series) -> pd.DataFrame:
    d = pd.DataFrame({"full_date": pd.date_range(dates.min(), dates.max(), freq="D")})
    hol = USFederalHolidayCalendar().holidays(d.full_date.min(), d.full_date.max())
    d.insert(0, "date_sk", d.full_date.dt.strftime("%Y%m%d").astype(int))
    d["year"] = d.full_date.dt.year
    d["quarter"] = d.full_date.dt.quarter
    d["month"] = d.full_date.dt.month
    d["month_name"] = d.full_date.dt.month_name()
    d["day_of_month"] = d.full_date.dt.day
    d["day_of_week"] = d.full_date.dt.dayofweek + 1
    d["day_name"] = d.full_date.dt.day_name()
    d["week_of_year"] = d.full_date.dt.isocalendar().week.astype(int)
    d["is_weekend"] = d.day_of_week >= 6
    d["is_us_holiday"] = d.full_date.isin(hol)
    d["season"] = d.month.map({12: "Winter", 1: "Winter", 2: "Winter", 3: "Spring", 4: "Spring", 5: "Spring",
                               6: "Summer", 7: "Summer", 8: "Summer"}).fillna("Fall")
    d["full_date"] = d.full_date.dt.date
    return d


def dim_airline(codes: pd.Series) -> pd.DataFrame:
    c = sorted(codes.dropna().unique())
    return pd.DataFrame({"airline_sk": range(1, len(c) + 1), "airline_code": c,
                         "airline_name": [AIRLINE_NAMES.get(x, x) for x in c]})


def airport_snowflake(airports: pd.DataFrame):
    a = airports.copy()
    loc_cols = ["city", "state", "country", "iana_timezone"]
    loc = a[loc_cols].drop_duplicates().sort_values(loc_cols).reset_index(drop=True)
    loc.insert(0, "location_sk", range(1, len(loc) + 1))

    a["climate_region"] = np.where(a.country == "US", a.state.map(STATE_CLIMATE_REGION).fillna("Other US"), "International")
    a["coastal_flag"] = a.iata_code.isin(COASTAL_IATA) | a.state.isin(["HI"])
    wz = a[["climate_region", "coastal_flag"]].drop_duplicates().sort_values(["climate_region", "coastal_flag"]).reset_index(drop=True)
    wz.insert(0, "weather_zone_sk", range(1, len(wz) + 1))

    ap = a.merge(loc, on=loc_cols).merge(wz, on=["climate_region", "coastal_flag"])
    ap = ap.sort_values("iata_code").reset_index(drop=True)
    ap.insert(0, "airport_sk", range(1, len(ap) + 1))
    ap = ap[["airport_sk", "iata_code", "airport_name", "latitude", "longitude", "elevation_ft",
             "airport_type", "location_sk", "weather_zone_sk"]]
    return ap, loc, wz


def dim_weather_condition(s: pd.DataFrame) -> pd.DataFrame:
    parts = [s[[f"{side}_wx_{c}" for c in WX_KEY]].set_axis(WX_KEY, axis=1) for side in ("origin", "dest")]
    combos = pd.concat(parts).drop_duplicates()
    combos = combos[combos.severity_category != "Unknown"].sort_values(WX_KEY).reset_index(drop=True)
    combos.insert(0, "weather_condition_sk", range(1, len(combos) + 1))
    unknown = pd.DataFrame([{"weather_condition_sk": 0, "severity_category": "Unknown", "visibility_band": "Unknown",
                             "wind_band": "Unknown", "precip_band": "Unknown", "extreme_weather_flag": False}])
    return pd.concat([unknown, combos], ignore_index=True)


def _wx_key(df: pd.DataFrame, prefix: str = "") -> pd.Series:
    key = df[f"{prefix}{WX_KEY[0]}"].astype(str)
    for c in WX_KEY[1:]:
        key = key + "|" + df[f"{prefix}{c}"].astype(str)
    return key


def fact_flight_operations(s, d_airline, d_airport, d_wx) -> pd.DataFrame:
    ap = d_airport.set_index("iata_code")["airport_sk"]
    al = d_airline.set_index("airline_code")["airline_sk"]
    wx = pd.Series(d_wx.weather_condition_sk.values, index=_wx_key(d_wx))
    s = s.sort_values(["sched_dep_utc", "airline_code", "flight_number"]).reset_index(drop=True)
    f = pd.DataFrame({
        "flight_sk": np.arange(1, len(s) + 1),
        "date_sk": s.flight_date.dt.strftime("%Y%m%d").astype(int),
        "airline_sk": s.airline_code.map(al).astype(int),
        "origin_airport_sk": s.origin.map(ap).astype(int),
        "dest_airport_sk": s.dest.map(ap).astype(int),
        "origin_weather_condition_sk": _wx_key(s, "origin_wx_").map(wx).fillna(0).astype(int),
        "dest_weather_condition_sk": _wx_key(s, "dest_wx_").map(wx).fillna(0).astype(int),
        "flight_number": s.flight_number, "tail_number": s.tail_number,
        "sched_dep_utc": s.sched_dep_utc, "sched_arr_utc": s.sched_arr_utc,
        "actual_dep_utc": s.actual_dep_utc, "actual_arr_utc": s.actual_arr_utc,
        "dep_delay_min": s.dep_delay, "arr_delay_min": s.arr_delay,
        "cancelled": s.cancelled, "cancellation_code": s.cancellation_code, "diverted": s.diverted,
        "is_on_time": s.is_on_time, "is_disrupted": s.is_disrupted,
        "is_weather_disrupted": s.is_weather_disrupted.fillna(False).astype(bool),
        "crs_elapsed_min": s.crs_elapsed_time, "actual_elapsed_min": s.actual_elapsed_time,
        "air_time_min": s.air_time, "distance_mi": s.distance,
        "carrier_delay_min": s.carrier_delay, "weather_delay_min": s.weather_delay, "nas_delay_min": s.nas_delay,
        "security_delay_min": s.security_delay, "late_aircraft_delay_min": s.late_aircraft_delay,
        "origin_severity_score": s.origin_wx_severity_score, "dest_severity_score": s.dest_wx_severity_score,
        "origin_temp_c": s.origin_wx_temp_c.round(1), "origin_wind_kt": s.origin_wx_wind_speed_kt,
        "origin_visibility_mi": s.origin_wx_visibility_mi, "origin_precip_mm": s.origin_wx_precip_mm.round(2),
    })
    return f


def run() -> None:
    with timed(log, "Dimensional marts (Snowflake schema)"):
        s = load_flights_weather()
        airports = read_parquet(config.STAGING_DIR / "stg_airports.parquet")
        d_date = dim_date(s.flight_date)
        d_airline = dim_airline(s.airline_code)
        d_airport, d_location, d_zone = airport_snowflake(airports)
        d_wx = dim_weather_condition(s)
        fact = fact_flight_operations(s, d_airline, d_airport, d_wx)
        for df, name in ((d_date, "dim_date"), (d_airline, "dim_airline"), (d_location, "dim_location"),
                         (d_zone, "dim_weather_zone"), (d_airport, "dim_airport"),
                         (d_wx, "dim_weather_condition"), (fact, "fact_flight_operations")):
            save(df, name)
