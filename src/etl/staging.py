"""
EXTRACT step: raw source files -> Bronze archive + cleaned staging tables.

  Bronze  : every raw file is archived untouched (all columns as text) as
            Parquet with lineage columns (_source_file, _ingested_at_utc).
  Staging : stg_airports, stg_weather, stg_flights
            - trims / upper-cases IATA codes, removes duplicates
            - standardises local schedule times to UTC (DST-aware)
            - flags cancelled & diverted flights
            - matches airport codes against the airport master (rejects logged)
            - cleans weather sentinels / out-of-range values, builds an hourly grid

Supports both the proposal layout of the sources and the native layouts of
BTS TranStats, the Kaggle 2009-2018 delay dataset, OurAirports and NOAA LCD.
"""
import json

import numpy as np
import pandas as pd

import config
from src.etl.timeutils import hhmm_to_minutes, localize_to_utc
from src.reference import STATE_TZ
from src.utils import get_logger, timed, write_parquet

log = get_logger("staging")

# ------------------------------------------------------------------ column maps
FLIGHT_ALIASES = {
    # BTS TranStats
    "FlightDate": "flight_date", "Reporting_Airline": "airline_code", "Tail_Number": "tail_number",
    "Flight_Number_Reporting_Airline": "flight_number", "Origin": "origin", "Dest": "dest",
    "CRSDepTime": "crs_dep_time", "DepTime": "dep_time", "DepDelay": "dep_delay",
    "CRSArrTime": "crs_arr_time", "ArrTime": "arr_time", "ArrDelay": "arr_delay",
    "Cancelled": "cancelled", "CancellationCode": "cancellation_code", "Diverted": "diverted",
    "CRSElapsedTime": "crs_elapsed_time", "ActualElapsedTime": "actual_elapsed_time", "AirTime": "air_time",
    "Distance": "distance", "CarrierDelay": "carrier_delay", "WeatherDelay": "weather_delay",
    "NASDelay": "nas_delay", "SecurityDelay": "security_delay", "LateAircraftDelay": "late_aircraft_delay",
    # Kaggle "Airline Delay and Cancellation Data 2009-2018" (upper snake case)
    "FL_DATE": "flight_date", "OP_CARRIER": "airline_code", "OP_CARRIER_FL_NUM": "flight_number",
    "ORIGIN": "origin", "DEST": "dest", "CRS_DEP_TIME": "crs_dep_time", "DEP_TIME": "dep_time",
    "DEP_DELAY": "dep_delay", "CRS_ARR_TIME": "crs_arr_time", "ARR_TIME": "arr_time", "ARR_DELAY": "arr_delay",
    "CANCELLED": "cancelled", "CANCELLATION_CODE": "cancellation_code", "DIVERTED": "diverted",
    "CRS_ELAPSED_TIME": "crs_elapsed_time", "ACTUAL_ELAPSED_TIME": "actual_elapsed_time",
    "AIR_TIME": "air_time", "DISTANCE": "distance", "CARRIER_DELAY": "carrier_delay",
    "WEATHER_DELAY": "weather_delay", "NAS_DELAY": "nas_delay", "SECURITY_DELAY": "security_delay",
    "LATE_AIRCRAFT_DELAY": "late_aircraft_delay",
}
FLIGHT_COLS = list(dict.fromkeys(FLIGHT_ALIASES.values()))
FLIGHT_NUMERIC = ["crs_dep_time", "dep_time", "dep_delay", "crs_arr_time", "arr_time", "arr_delay", "cancelled",
                  "diverted", "crs_elapsed_time", "actual_elapsed_time", "air_time", "distance"]
CAUSE_COLS = ["carrier_delay", "weather_delay", "nas_delay", "security_delay", "late_aircraft_delay"]

AIRPORT_COLS = ["iata_code", "airport_name", "city", "state", "country", "latitude", "longitude",
                "iana_timezone", "elevation_ft", "airport_type"]
WEATHER_NUMERIC = {  # column: valid range
    "temp_c": (-60, 60), "dew_point_c": (-70, 40), "humidity_pct": (0, 100), "wind_speed_kt": (0, 150),
    "visibility_mi": (0, 10), "precip_mm": (0, 300), "pressure_hpa": (850, 1090),
}
SENTINELS = [-9999, 9999, -999, 999.9, 99999]


def _read_raw(path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False,
                     na_values=["", "NA", "NaN", "nan", "null", "NULL"], low_memory=False)
    return df.loc[:, ~df.columns.str.startswith("Unnamed")]


def _archive_bronze(df: pd.DataFrame, source: str, path) -> None:
    out = df.copy()
    out["_source_file"] = path.name
    out["_ingested_at_utc"] = pd.Timestamp.now(tz="UTC")
    write_parquet(out, config.BRONZE_DIR / source / f"{path.stem}.parquet")


def _clean_code(s: pd.Series) -> pd.Series:
    return s.astype("string").str.strip().str.upper()


# ------------------------------------------------------------------ airports
def stage_airports() -> tuple[pd.DataFrame, dict]:
    path = config.RAW_AIRPORTS_FILE
    raw = _read_raw(path)
    _archive_bronze(raw, "airports", path)

    if "iata_code" in raw.columns:  # native OurAirports airports.csv
        df = pd.DataFrame({
            "iata_code": raw["iata_code"], "airport_name": raw.get("name"), "city": raw.get("municipality"),
            "state": raw.get("iso_region", pd.Series(index=raw.index, dtype="string")).str.split("-").str[-1],
            "country": raw.get("iso_country"), "latitude": raw.get("latitude_deg"),
            "longitude": raw.get("longitude_deg"), "iana_timezone": pd.NA,
            "elevation_ft": raw.get("elevation_ft"), "airport_type": raw.get("type"),
        })
    else:  # proposal layout
        df = raw.rename(columns={
            "IATA_Code": "iata_code", "Airport_Name": "airport_name", "City": "city", "State": "state",
            "Country": "country", "Latitude": "latitude", "Longitude": "longitude",
            "IANA_Timezone": "iana_timezone", "Elevation_Ft": "elevation_ft", "Airport_Type": "airport_type"})
        for c in AIRPORT_COLS:
            if c not in df.columns:
                df[c] = pd.NA
        df = df[AIRPORT_COLS].copy()

    n_raw = len(df)
    df["iata_code"] = _clean_code(df["iata_code"])
    df = df[df["iata_code"].str.fullmatch(r"[A-Z0-9]{3}").fillna(False).astype(bool)].copy()
    n_no_code = n_raw - len(df)
    for c in ["latitude", "longitude", "elevation_ft"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    geo_ok = df.latitude.between(-90, 90) & df.longitude.between(-180, 180)
    n_bad_geo = int((~geo_ok).sum())
    df = df[geo_ok].copy()

    df["airport_name"] = df["airport_name"].astype("string").str.strip().fillna("Unknown Airport")
    df["city"] = df["city"].astype("string").str.strip().fillna("Unknown")
    df["state"] = _clean_code(df["state"]).fillna("NA")
    df["country"] = _clean_code(df["country"]).fillna("US")
    df["airport_type"] = df["airport_type"].astype("string").str.strip().fillna("large_airport")
    tz = df["iana_timezone"].astype("string").str.strip().replace("", pd.NA)
    df["iana_timezone"] = tz.fillna(df["state"].map(STATE_TZ).astype("string")).fillna("UTC")
    for zone in df["iana_timezone"].unique():  # validate zones
        try:
            pd.Timestamp("2023-01-01").tz_localize(zone)
        except Exception:
            log.warning("Invalid timezone %r -> UTC", zone)
            df.loc[df["iana_timezone"] == zone, "iana_timezone"] = "UTC"

    rank = df["airport_type"].map({"large_airport": 0, "medium_airport": 1, "small_airport": 2}).fillna(3)
    n_before = len(df)
    df = df.assign(_r=rank).sort_values(["iata_code", "_r"]).drop_duplicates("iata_code").drop(columns="_r")
    df = df.reset_index(drop=True)
    for c in ["iata_code", "airport_name", "city", "state", "country", "iana_timezone", "airport_type"]:
        df[c] = df[c].astype(str)

    write_parquet(df, config.STAGING_DIR / "stg_airports.parquet")
    dq = dict(raw_rows=n_raw, missing_or_invalid_iata=n_no_code, invalid_coordinates=n_bad_geo,
              duplicate_iata_removed=n_before - len(df), staged_rows=len(df))
    log.info("stg_airports: %s", dq)
    return df, dq


# ------------------------------------------------------------------ weather
def _convert_lcd(raw: pd.DataFrame) -> pd.DataFrame:
    """Map native NOAA LCD columns to the proposal layout (imperial -> metric)."""
    num = lambda c: pd.to_numeric(raw.get(c, pd.Series(index=raw.index, dtype=str)).astype(str)
                                  .str.replace("s", "", regex=False).replace("T", "0"), errors="coerce")
    wtype = raw.get("HourlyPresentWeatherType", pd.Series("", index=raw.index)).fillna("")
    return pd.DataFrame({
        "Station_ID": raw["STATION"], "Observation_UTC": raw["DATE"],  # NB: LCD DATE is local standard time
        "Temp_C": (num("HourlyDryBulbTemperature") - 32) * 5 / 9, "Dew_Point_C": (num("HourlyDewPointTemperature") - 32) * 5 / 9,
        "Humidity_Pct": num("HourlyRelativeHumidity"), "Wind_Speed_Kt": num("HourlyWindSpeed") * 0.868976,
        "Visibility_Miles": num("HourlyVisibility"), "Precipitation_mm": num("HourlyPrecipitation") * 25.4,
        "Pressure_hPa": num("HourlySeaLevelPressure") * 33.8639, "Weather_Type": wtype,
        "Extreme_Weather_Flag": wtype.str.contains(r"TS|\+SN|BLSN|FC|GR|FZRA|\+RA", regex=True).astype(int),
    })


def stage_weather(airports: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    st_path = config.RAW_STATIONS_FILE
    stations_raw = _read_raw(st_path)
    _archive_bronze(stations_raw, "weather_stations", st_path)
    stations = pd.DataFrame({"station_id": stations_raw["Station_ID"].astype("string").str.strip(),
                             "iata_code": _clean_code(stations_raw["IATA_Code"])}).dropna().drop_duplicates("station_id")

    files = sorted(config.RAW_WEATHER_DIR.glob("*.csv"))
    if not files:
        raise FileNotFoundError(f"No weather CSVs in {config.RAW_WEATHER_DIR}")
    frames = []
    for p in files:
        raw = _read_raw(p)
        _archive_bronze(raw, "weather", p)
        frames.append(_convert_lcd(raw) if "HourlyDryBulbTemperature" in raw.columns else raw)
    df = pd.concat(frames, ignore_index=True).rename(columns={
        "Station_ID": "station_id", "Observation_UTC": "observation_utc", "Temp_C": "temp_c",
        "Dew_Point_C": "dew_point_c", "Humidity_Pct": "humidity_pct", "Wind_Speed_Kt": "wind_speed_kt",
        "Visibility_Miles": "visibility_mi", "Precipitation_mm": "precip_mm", "Pressure_hPa": "pressure_hpa",
        "Weather_Type": "weather_type", "Extreme_Weather_Flag": "extreme_weather_flag"})
    for c in [*WEATHER_NUMERIC, "weather_type", "extreme_weather_flag"]:
        if c not in df.columns:
            df[c] = np.nan

    n_raw = len(df)
    df = df.drop_duplicates()
    n_dup = n_raw - len(df)
    n_sentinel = n_out_of_range = 0
    for c, (lo, hi) in WEATHER_NUMERIC.items():
        s = pd.to_numeric(df[c], errors="coerce")
        sent = s.isin(SENTINELS)
        n_sentinel += int(sent.sum())
        s = s.mask(sent)
        if c == "visibility_mi":
            s = s.clip(upper=10)  # LCD reports >10 mi as 10
        bad = s.notna() & ~s.between(lo, hi)
        n_out_of_range += int(bad.sum())
        df[c] = s.mask(bad)
    df["extreme_weather_flag"] = _clean_code(df["extreme_weather_flag"]).isin(["1", "1.0", "Y", "YES", "TRUE", "T"])
    df["station_id"] = df["station_id"].astype("string").str.strip()
    df["observation_utc"] = pd.to_datetime(df["observation_utc"], utc=True, errors="coerce")
    df = df.dropna(subset=["observation_utc"])
    df["obs_hour_utc"] = df["observation_utc"].dt.round("h")

    df = df.merge(stations, on="station_id", how="inner")
    n_unmapped = n_raw - n_dup - len(df)
    df = df[df["iata_code"].isin(airports["iata_code"])]

    agg = (df.groupby(["iata_code", "obs_hour_utc"], as_index=False)
             .agg(temp_c=("temp_c", "mean"), dew_point_c=("dew_point_c", "mean"),
                  humidity_pct=("humidity_pct", "mean"), wind_speed_kt=("wind_speed_kt", "max"),
                  visibility_mi=("visibility_mi", "min"), precip_mm=("precip_mm", "sum"),
                  pressure_hpa=("pressure_hpa", "mean"), weather_type=("weather_type", "first"),
                  extreme_weather_flag=("extreme_weather_flag", "max")))
    agg["is_imputed"] = False

    # complete hourly grid per airport (+24h tail for late-night Dec 31 local flights arriving Jan 1 UTC)
    hours = pd.date_range(agg.obs_hour_utc.min(), agg.obs_hour_utc.max() + pd.Timedelta(hours=24), freq="h")
    grid = pd.MultiIndex.from_product([agg.iata_code.unique(), hours], names=["iata_code", "obs_hour_utc"])
    agg = agg.set_index(["iata_code", "obs_hour_utc"]).reindex(grid).reset_index()
    agg["is_imputed"] = agg["is_imputed"].isna()
    fill_cols = ["temp_c", "dew_point_c", "humidity_pct", "wind_speed_kt", "visibility_mi", "pressure_hpa"]
    grouped_wx = agg.groupby("iata_code")[fill_cols]
    agg[fill_cols] = grouped_wx.ffill(limit=max(config.WEATHER_FFILL_LIMIT_H, 24)).bfill(limit=config.WEATHER_FFILL_LIMIT_H)
    agg["precip_mm"] = agg["precip_mm"].fillna(0.0)
    agg["extreme_weather_flag"] = agg["extreme_weather_flag"].astype("boolean").fillna(False).astype(bool)
    agg["weather_type"] = agg["weather_type"].fillna("").astype(str)
    agg["obs_hour_utc"] = agg["obs_hour_utc"].astype("datetime64[ns, UTC]")

    write_parquet(agg, config.STAGING_DIR / "stg_weather.parquet")
    dq = dict(raw_rows=n_raw, duplicate_rows_removed=n_dup, sentinel_values_nulled=n_sentinel,
              out_of_range_values_nulled=n_out_of_range, rows_unmapped_station=n_unmapped,
              hourly_grid_rows=len(agg), imputed_hours=int(agg.is_imputed.sum()),
              still_missing_temp=int(agg.temp_c.isna().sum()))
    log.info("stg_weather: %s", dq)
    return agg, dq


# ------------------------------------------------------------------ flights
def stage_flights(airports: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    files = sorted(config.RAW_FLIGHTS_DIR.glob("*.csv"))
    if not files:
        raise FileNotFoundError(f"No flight CSVs in {config.RAW_FLIGHTS_DIR}")
    frames = []
    for p in files:
        raw = _read_raw(p)
        _archive_bronze(raw, "flights", p)
        sel = {c: FLIGHT_ALIASES[c] for c in raw.columns if c in FLIGHT_ALIASES}
        part = raw[list(sel)].rename(columns=sel)
        frames.append(part.loc[:, ~part.columns.duplicated()])
        log.info("  %-45s %9s rows", p.name, f"{len(raw):,}")
    df = pd.concat(frames, ignore_index=True)
    for c in FLIGHT_COLS:
        if c not in df.columns:
            df[c] = pd.NA
    df = df[FLIGHT_COLS]

    n_raw = len(df)
    for c in ["airline_code", "origin", "dest", "tail_number", "cancellation_code"]:
        df[c] = _clean_code(df[c])
    df = df.drop_duplicates().reset_index(drop=True)
    n_dup = n_raw - len(df)
    df["flight_number"] = pd.to_numeric(df["flight_number"], errors="coerce").astype("Int64")
    for c in FLIGHT_NUMERIC + CAUSE_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["flight_date"] = pd.to_datetime(df["flight_date"], errors="coerce", format="mixed").dt.normalize()
    df["cancelled"] = df["cancelled"].fillna(0) > 0
    df["diverted"] = df["diverted"].fillna(0) > 0

    # ---- airport code matching
    codes = set(airports["iata_code"])
    missing_core = df[["flight_date", "airline_code", "origin", "dest", "crs_dep_time"]].isna().any(axis=1)
    unmatched = ~df["origin"].isin(codes) | ~df["dest"].isin(codes)
    reject_mask = missing_core | unmatched
    rejects = df[reject_mask].assign(reject_reason=np.where(missing_core[reject_mask], "missing_core_field", "unmatched_iata"))
    df = df[~reject_mask].copy()

    # ---- UTC standardisation
    tz = airports.set_index("iata_code")["iana_timezone"]
    df["origin_tz"] = df["origin"].map(tz).astype(str)
    df["dest_tz"] = df["dest"].map(tz).astype(str)
    df["sched_dep_local"] = df["flight_date"] + pd.to_timedelta(hhmm_to_minutes(df["crs_dep_time"]), unit="m")
    df["sched_dep_utc"] = localize_to_utc(df["sched_dep_local"], df["origin_tz"])

    arr_local = df["flight_date"] + pd.to_timedelta(hhmm_to_minutes(df["crs_arr_time"]), unit="m")
    arr_from_local = localize_to_utc(arr_local, df["dest_tz"])
    for _ in range(2):  # overnight / date-line rollover
        arr_from_local = arr_from_local.where(arr_from_local >= df["sched_dep_utc"], arr_from_local + pd.Timedelta(days=1))
    arr_from_elapsed = df["sched_dep_utc"] + pd.to_timedelta(df["crs_elapsed_time"], unit="m")
    n_tz_mismatch = int(((arr_from_elapsed - arr_from_local).abs() > pd.Timedelta(minutes=5)).sum())
    df["sched_arr_utc"] = arr_from_elapsed.fillna(arr_from_local)

    bad_time = df["sched_dep_utc"].isna() | df["sched_arr_utc"].isna()
    rejects = pd.concat([rejects, df[bad_time].assign(reject_reason="invalid_schedule_time")], ignore_index=True)
    df = df[~bad_time].copy()

    df["actual_dep_utc"] = (df["sched_dep_utc"] + pd.to_timedelta(df["dep_delay"], unit="m")).where(~df["cancelled"])
    df["actual_arr_utc"] = (df["sched_arr_utc"] + pd.to_timedelta(df["arr_delay"], unit="m")).where(
        ~df["cancelled"] & ~df["diverted"])
    operated = ~df["cancelled"] & ~df["diverted"]
    for c in CAUSE_COLS:  # BTS leaves causes blank when delay < 15 min
        df[c] = df[c].fillna(0).where(operated)
    df = df.sort_values("sched_dep_utc").reset_index(drop=True)

    write_parquet(df, config.STAGING_DIR / "stg_flights.parquet")
    write_parquet(rejects.astype({c: "string" for c in rejects.columns if rejects[c].dtype == object}),
                  config.STAGING_DIR / "rejects" / "stg_flights_rejects.parquet")
    dq = dict(raw_rows=n_raw, duplicate_rows_removed=n_dup,
              rejected_unmatched_iata=int((rejects.reject_reason == "unmatched_iata").sum()),
              rejected_missing_core=int((rejects.reject_reason == "missing_core_field").sum()),
              rejected_invalid_time=int((rejects.reject_reason == "invalid_schedule_time").sum()),
              local_vs_elapsed_arrival_mismatch=n_tz_mismatch,
              cancelled_flagged=int(df.cancelled.sum()), diverted_flagged=int(df.diverted.sum()),
              staged_rows=len(df))
    log.info("stg_flights: %s", dq)
    return df, dq


def run() -> dict:
    with timed(log, "Staging (Extract + Bronze archive)"):
        airports, dq_a = stage_airports()
        _, dq_w = stage_weather(airports)
        _, dq_f = stage_flights(airports)
    report = {"generated_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
              "stg_airports": dq_a, "stg_weather": dq_w, "stg_flights": dq_f}
    (config.STAGING_DIR / "dq_report.json").write_text(json.dumps(report, indent=2))
    return report
