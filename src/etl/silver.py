"""
SILVER layer: conformed, enriched records.

  silver/weather_hourly   hourly weather per airport + severity score/category/bands
  silver/flights_weather  every staged flight joined with origin weather at the
                          scheduled departure hour and destination weather at the
                          scheduled arrival hour (UTC), partitioned by year_month.
"""
import numpy as np
import pandas as pd

import config
from src.etl import weather_rules as wr
from src.utils import get_logger, read_parquet, timed, write_parquet

log = get_logger("silver")

WX_COLS = ["temp_c", "wind_speed_kt", "visibility_mi", "precip_mm", "extreme_weather_flag", "weather_type",
           "severity_score", "severity_category", "visibility_band", "wind_band", "precip_band"]
CATEGORICAL_WX = ["severity_category", "visibility_band", "wind_band", "precip_band"]


def build_weather_hourly(stg_weather: pd.DataFrame) -> pd.DataFrame:
    wx = stg_weather.copy()
    wx["severity_score"] = wr.severity_score(wx.visibility_mi, wx.wind_speed_kt, wx.precip_mm, wx.extreme_weather_flag)
    no_obs = wx[["visibility_mi", "wind_speed_kt"]].isna().all(axis=1) & ~wx.extreme_weather_flag
    wx.loc[no_obs, "severity_score"] = np.nan
    wx["severity_category"] = wr.severity_category(wx.severity_score)
    wx["visibility_band"] = wr.visibility_band(wx.visibility_mi)
    wx["wind_band"] = wr.wind_band(wx.wind_speed_kt)
    wx["precip_band"] = wr.precip_band(wx.precip_mm)
    return wx


def build_flights_weather(flights: pd.DataFrame, wx: pd.DataFrame) -> pd.DataFrame:
    f = flights.copy()
    f["dep_hour_utc"] = f.sched_dep_utc.dt.floor("h").astype("datetime64[ns, UTC]")
    f["arr_hour_utc"] = f.sched_arr_utc.dt.floor("h").astype("datetime64[ns, UTC]")
    w = wx[["iata_code", "obs_hour_utc", *WX_COLS]].copy()
    w["obs_hour_utc"] = w.obs_hour_utc.astype("datetime64[ns, UTC]")

    for side, code_col, hour_col in (("origin", "origin", "dep_hour_utc"), ("dest", "dest", "arr_hour_utc")):
        side_wx = w.rename(columns={"iata_code": code_col, "obs_hour_utc": hour_col,
                                    **{c: f"{side}_wx_{c}" for c in WX_COLS}})
        f = f.merge(side_wx, on=[code_col, hour_col], how="left")
        for c in CATEGORICAL_WX:
            f[f"{side}_wx_{c}"] = f[f"{side}_wx_{c}"].fillna("Unknown")
        f[f"{side}_wx_extreme_weather_flag"] = f[f"{side}_wx_extreme_weather_flag"].astype("boolean").fillna(False).astype(bool)
        f[f"{side}_wx_weather_type"] = f[f"{side}_wx_weather_type"].fillna("")

    operated = ~f.cancelled & ~f.diverted
    f["is_on_time"] = operated & (f.arr_delay < config.ON_TIME_THRESHOLD_MIN)
    f["is_disrupted"] = f.cancelled | (f.arr_delay >= config.DISRUPTION_DELAY_MIN)
    f["is_weather_disrupted"] = ((f.origin_wx_severity_score >= config.SEVERE_WEATHER_SCORE)
                                 | (f.dest_wx_severity_score >= config.SEVERE_WEATHER_SCORE))
    f["year"] = f.flight_date.dt.year
    f["month"] = f.flight_date.dt.month
    f["year_month"] = f.flight_date.dt.strftime("%Y-%m")
    f["day_of_week"] = f.flight_date.dt.dayofweek + 1
    f["dep_hour_local"] = f.sched_dep_local.dt.hour
    bucket = pd.cut(f.arr_delay, bins=[-np.inf, 0, 15, 60, 180, np.inf], right=False,
                    labels=["Early", "On-time (0-15)", "Moderate (15-60)", "Major (60-180)", "Severe (180+)"])
    f["delay_bucket"] = np.select([f.cancelled, f.diverted], ["Cancelled", "Diverted"], bucket.astype(str))
    return f


def run() -> None:
    with timed(log, "Silver layer"):
        wx = build_weather_hourly(read_parquet(config.STAGING_DIR / "stg_weather.parquet"))
        write_parquet(wx, config.SILVER_DIR / "weather_hourly.parquet")
        flights = read_parquet(config.STAGING_DIR / "stg_flights.parquet")
        fw = build_flights_weather(flights, wx)
        write_parquet(fw, config.SILVER_DIR / "flights_weather", partition_cols=["year_month"])
        cov = (fw.origin_wx_severity_category != "Unknown").mean()
        log.info("silver/flights_weather: %s rows, origin-weather match %.1f%%", f"{len(fw):,}", cov * 100)


def load_flights_weather() -> pd.DataFrame:
    df = read_parquet(config.SILVER_DIR / "flights_weather")
    df["year_month"] = df["year_month"].astype(str)
    return df
