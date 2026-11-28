"""
Synthetic source-data generator.

Produces raw files that mirror the column layout of the three real sources so
the full pipeline can be developed and demoed offline:

  data/raw/flights/On_Time_Reporting_Carrier_<year>_<m>.csv   (US DOT / BTS)
  data/raw/airports/airports.csv                              (Airport master / OurAirports)
  data/raw/weather/weather_<yyyy>_<mm>.csv                    (NOAA hourly obs)
  data/raw/weather_stations/stations.csv                      (Station_ID -> IATA)

Weather is generated first and *drives* delays/cancellations, so the
weather-vs-delay analysis and the prediction model have real signal.
Dirty records (duplicates, lowercase/space-padded codes, unknown airports,
-9999 sentinels, gaps) are injected on purpose to exercise the staging layer.

Swap in the real downloads (same folders) to run on real data.

Usage:  python scripts/generate_sample_data.py --flights 250000 --year 2023
"""
import argparse
import calendar
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from src.etl.timeutils import localize_to_utc, utc_to_local_naive  # noqa: E402
from src.etl.weather_rules import severity_score  # noqa: E402
from src.reference import COASTAL_IATA  # noqa: E402
from src.utils import get_logger, haversine_km  # noqa: E402

log = get_logger("generator")

# IATA, name, city, state, lat, lon, IANA tz, elevation_ft
AIRPORTS = [
    ("ATL", "Hartsfield-Jackson Atlanta International Airport", "Atlanta", "GA", 33.6407, -84.4277, "America/New_York", 1026),
    ("LAX", "Los Angeles International Airport", "Los Angeles", "CA", 33.9416, -118.4085, "America/Los_Angeles", 125),
    ("ORD", "Chicago O'Hare International Airport", "Chicago", "IL", 41.9742, -87.9073, "America/Chicago", 672),
    ("DFW", "Dallas/Fort Worth International Airport", "Dallas-Fort Worth", "TX", 32.8998, -97.0403, "America/Chicago", 607),
    ("DEN", "Denver International Airport", "Denver", "CO", 39.8561, -104.6737, "America/Denver", 5434),
    ("JFK", "John F. Kennedy International Airport", "New York", "NY", 40.6413, -73.7781, "America/New_York", 13),
    ("SFO", "San Francisco International Airport", "San Francisco", "CA", 37.6213, -122.3790, "America/Los_Angeles", 13),
    ("SEA", "Seattle-Tacoma International Airport", "Seattle", "WA", 47.4502, -122.3088, "America/Los_Angeles", 433),
    ("LAS", "Harry Reid International Airport", "Las Vegas", "NV", 36.0840, -115.1537, "America/Los_Angeles", 2181),
    ("MCO", "Orlando International Airport", "Orlando", "FL", 28.4312, -81.3081, "America/New_York", 96),
    ("EWR", "Newark Liberty International Airport", "Newark", "NJ", 40.6895, -74.1745, "America/New_York", 18),
    ("CLT", "Charlotte Douglas International Airport", "Charlotte", "NC", 35.2144, -80.9473, "America/New_York", 748),
    ("PHX", "Phoenix Sky Harbor International Airport", "Phoenix", "AZ", 33.4352, -112.0101, "America/Phoenix", 1135),
    ("IAH", "George Bush Intercontinental Airport", "Houston", "TX", 29.9902, -95.3368, "America/Chicago", 97),
    ("MIA", "Miami International Airport", "Miami", "FL", 25.7959, -80.2870, "America/New_York", 8),
    ("BOS", "Boston Logan International Airport", "Boston", "MA", 42.3656, -71.0096, "America/New_York", 20),
    ("MSP", "Minneapolis-Saint Paul International Airport", "Minneapolis", "MN", 44.8848, -93.2223, "America/Chicago", 841),
    ("DTW", "Detroit Metropolitan Wayne County Airport", "Detroit", "MI", 42.2162, -83.3554, "America/Detroit", 645),
    ("PHL", "Philadelphia International Airport", "Philadelphia", "PA", 39.8744, -75.2424, "America/New_York", 36),
    ("LGA", "LaGuardia Airport", "New York", "NY", 40.7769, -73.8740, "America/New_York", 21),
    ("BWI", "Baltimore/Washington International Airport", "Baltimore", "MD", 39.1774, -76.6684, "America/New_York", 143),
    ("SLC", "Salt Lake City International Airport", "Salt Lake City", "UT", 40.7899, -111.9791, "America/Denver", 4227),
    ("DCA", "Ronald Reagan Washington National Airport", "Arlington", "VA", 38.8512, -77.0402, "America/New_York", 15),
    ("SAN", "San Diego International Airport", "San Diego", "CA", 32.7338, -117.1933, "America/Los_Angeles", 17),
    ("TPA", "Tampa International Airport", "Tampa", "FL", 27.9755, -82.5332, "America/New_York", 26),
    ("PDX", "Portland International Airport", "Portland", "OR", 45.5898, -122.5951, "America/Los_Angeles", 31),
    ("HNL", "Daniel K. Inouye International Airport", "Honolulu", "HI", 21.3245, -157.9251, "Pacific/Honolulu", 13),
    ("AUS", "Austin-Bergstrom International Airport", "Austin", "TX", 30.1975, -97.6664, "America/Chicago", 542),
    ("BNA", "Nashville International Airport", "Nashville", "TN", 36.1263, -86.6774, "America/Chicago", 599),
    ("MSY", "Louis Armstrong New Orleans International Airport", "New Orleans", "LA", 29.9934, -90.2580, "America/Chicago", 4),
    ("ANC", "Ted Stevens Anchorage International Airport", "Anchorage", "AK", 61.1743, -149.9962, "America/Anchorage", 152),
]
# In the master list but without service in the flight file (realistic noise)
MASTER_ONLY = [
    ("MDW", "Chicago Midway International Airport", "Chicago", "IL", 41.7868, -87.7522, "America/Chicago", 620),
    ("DAL", "Dallas Love Field", "Dallas", "TX", 32.8471, -96.8518, "America/Chicago", 487),
    ("OAK", "Oakland International Airport", "Oakland", "CA", 37.7126, -122.2197, "America/Los_Angeles", 9),
    ("RDU", "Raleigh-Durham International Airport", "Raleigh", "NC", 35.8801, -78.7880, "America/New_York", 435),
    ("STL", "St. Louis Lambert International Airport", "St. Louis", "MO", 38.7487, -90.3700, "America/Chicago", 618),
]

# airline -> (hubs, delay factor)
AIRLINES = {
    "AA": (["DFW", "CLT", "ORD", "MIA", "PHL", "PHX"], 1.05),
    "DL": (["ATL", "DTW", "MSP", "SLC", "SEA", "JFK", "LAX", "BOS"], 0.85),
    "UA": (["ORD", "DEN", "IAH", "EWR", "SFO"], 1.05),
    "WN": (["DEN", "LAS", "PHX", "BWI", "AUS", "BNA", "MCO"], 1.00),
    "B6": (["JFK", "BOS", "MCO"], 1.25),
    "AS": (["SEA", "PDX", "SFO"], 0.90),
    "NK": (["LAS", "MCO", "DFW"], 1.30),
    "F9": (["DEN", "LAS", "MCO"], 1.30),
    "HA": (["HNL"], 0.70),
}
EXTRA_ROUTES = [("HA", "HNL", x) for x in ["LAX", "SFO", "SEA", "PDX", "LAS", "SAN", "PHX"]] + [
    ("AS", "SEA", "ANC"), ("AS", "PDX", "ANC"), ("AS", "SEA", "HNL"), ("AS", "SFO", "HNL"),
    ("DL", "SEA", "ANC"), ("DL", "LAX", "HNL"), ("DL", "ATL", "HNL"), ("UA", "SFO", "HNL"),
    ("UA", "DEN", "HNL"), ("UA", "ORD", "ANC"), ("AA", "DFW", "HNL"), ("AA", "PHX", "HNL"),
]
SUMMER_STORM_STATES = {"FL", "TX", "LA", "GA", "NC", "TN", "AZ", "CO"}
STD_OFFSET = {"America/New_York": -5, "America/Detroit": -5, "America/Chicago": -6, "America/Denver": -7,
              "America/Phoenix": -7, "America/Los_Angeles": -8, "America/Anchorage": -9, "Pacific/Honolulu": -10}
HOUR_W = np.array([5, 7, 8, 8, 7, 6, 6, 6, 6, 7, 7, 7, 6, 6, 5, 4, 3, 2], float)  # local 05..22
HOUR_W /= HOUR_W.sum()


def _smooth(x, w):
    return np.convolve(x, np.ones(w) / w, mode="same")


# ------------------------------------------------------------------ airports
def gen_airports(rng) -> pd.DataFrame:
    rows = [dict(IATA_Code=a[0], Airport_Name=a[1], City=a[2], State=a[3], Country="US", Latitude=a[4],
                 Longitude=a[5], IANA_Timezone=a[6], Elevation_Ft=a[7], Airport_Type="large_airport")
            for a in AIRPORTS + MASTER_ONLY]
    df = pd.DataFrame(rows)
    dirty = pd.DataFrame([
        dict(IATA_Code=" atl ", Airport_Name="Hartsfield Jackson Atlanta Intl (dup)", City="Atlanta", State="GA",
             Country="US", Latitude=33.6407, Longitude=-84.4277, IANA_Timezone="America/New_York",
             Elevation_Ft=1026, Airport_Type="medium_airport"),
        dict(IATA_Code="", Airport_Name="Downtown Manhattan Heliport", City="New York", State="NY", Country="US",
             Latitude=40.7012, Longitude=-74.0090, IANA_Timezone="America/New_York", Elevation_Ft=7,
             Airport_Type="heliport"),
        dict(IATA_Code="ZZZ", Airport_Name="Broken Coordinates Field", City="Nowhere", State="KS", Country="US",
             Latitude=123.0, Longitude=-500.0, IANA_Timezone="", Elevation_Ft=0, Airport_Type="small_airport"),
    ])
    return pd.concat([df, dirty], ignore_index=True).sample(frac=1, random_state=1)


# ------------------------------------------------------------------ weather
def gen_weather(rng, year):
    ndays = 366 if calendar.isleap(year) else 365
    hours = pd.date_range(f"{year}-01-01", periods=ndays * 24 + 72, freq="h", tz="UTC")
    H, A = len(hours), len(AIRPORTS)
    doy, hod = hours.dayofyear.to_numpy(), hours.hour.to_numpy()
    season = -np.cos(2 * np.pi * (doy - 15) / 365.25)  # -1 mid-Jan, +1 mid-Jul
    sev, ext_all, frames, stations = np.zeros((A, H)), np.zeros((A, H), bool), [], []

    for i, (code, name, city, state, lat, lon, tz, elev) in enumerate(AIRPORTS):
        local_h = (hod + STD_OFFSET[tz]) % 24
        base = 40 - 0.6 * lat - 3.5 * elev * 0.3048 / 1000
        amp = 2 + 0.35 * max(lat - 18, 0)
        temp = base + amp * season + 4 * np.sin(2 * np.pi * (local_h - 9) / 24) + 20 * _smooth(rng.normal(0, 1, H), 48)
        wind = _smooth(rng.gamma(2.2, 4.0, H), 4)
        precip, stype = np.zeros(H), np.zeros(H, int)  # 1 rain 2 thunder 3 snow
        summer, winter = state in SUMMER_STORM_STATES, (lat >= 37 or elev > 4000)
        prob = 1 + (2.0 if summer else 0.3) * np.clip(season, 0, None) + (2.0 if winter else 0.3) * np.clip(-season, 0, None)
        for s in rng.choice(H, rng.poisson(25 if state in {"AZ", "NV"} else 55), p=prob / prob.sum()):
            e = min(s + int(rng.integers(2, 14)), H)
            inten = rng.gamma(2.0, 2.2)
            prof = np.sin(np.linspace(0, np.pi, e - s + 2)[1:-1])
            precip[s:e] += inten * prof
            wind[s:e] += 6 + inten * 1.8 * prof + rng.normal(0, 3)
            thunder = summer and season[s] > 0.2 and rng.random() < 0.6
            stype[s:e] = np.where(stype[s:e] == 2, 2, 2 if thunder else 1)
        drizzle = rng.random(H) < 0.02
        precip[drizzle] += rng.gamma(1, 0.4, drizzle.sum())
        stype[(precip > 0.25) & (temp < 0.5) & (stype != 2)] = 3
        fog = (rng.random(H) < (0.024 if code in COASTAL_IATA else 0.012)) & (local_h < 10)
        vis = 10 - precip * 1.1 - np.where(stype == 3, 3, 0) + rng.normal(0, 0.3, H)
        vis[fog] = rng.uniform(0.1, 1.5, fog.sum())
        vis = np.clip(vis, 0.1, 10).round(2)
        wind = np.clip(wind, 0, None).round(0)
        precip = precip.round(2)
        ext = (wind >= 34) | (vis < 0.5) | (precip >= 10) | ((stype == 2) & (precip >= 6))
        humidity = np.clip(55 + 4 * precip + rng.normal(0, 10, H) + fog * 30, 8, 100).round(0)
        dew = (temp - (100 - humidity) / 5).round(1)
        pressure = (1013 - 1.5 * precip - (wind - 8) * 0.3 + 6 * _smooth(rng.normal(0, 1, H), 24) * 5).round(1)
        wtype = np.select([stype == 2, stype == 3, stype == 1, fog, vis < 5], ["TS", "SN", "RA", "FG", "BR"], "")

        sev[i], ext_all[i] = severity_score(vis, wind, precip, ext), ext
        station_id = f"USW000{23100 + i * 37:05d}"
        stations.append(dict(Station_ID=station_id, Station_Name=f"{city.upper()} {code} AIRPORT", IATA_Code=code,
                             Latitude=lat, Longitude=lon, Elevation_m=round(elev * 0.3048, 1)))
        frames.append(pd.DataFrame({
            "Station_ID": station_id, "Station_Name": f"{city.upper()} {code} AIRPORT",
            "Observation_UTC": (hours - pd.Timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M:%SZ"),  # LCD-style :51 obs
            "Temp_C": temp.round(1), "Dew_Point_C": dew, "Humidity_Pct": humidity, "Wind_Speed_Kt": wind,
            "Visibility_Miles": vis, "Precipitation_mm": precip, "Pressure_hPa": pressure,
            "Weather_Type": wtype, "Extreme_Weather_Flag": ext.astype(int),
        }))

    raw = pd.concat(frames, ignore_index=True)
    n = len(raw)
    num_cols = ["Temp_C", "Dew_Point_C", "Humidity_Pct", "Wind_Speed_Kt", "Visibility_Miles", "Pressure_hPa"]
    for col in num_cols:  # random missing values
        raw.loc[rng.random(n) < 0.004, col] = np.nan
    raw.loc[rng.random(n) < 0.0015, "Temp_C"] = -9999          # sentinel values
    raw.loc[rng.random(n) < 0.0010, "Wind_Speed_Kt"] = -9999
    raw = raw[rng.random(n) > 0.003]                            # reporting gaps
    raw = pd.concat([raw, raw.sample(frac=0.001, random_state=7)], ignore_index=True)  # duplicate reports
    wx = dict(sev=sev, ext=ext_all, t0=hours[0], H=H)
    return raw, pd.DataFrame(stations), wx


# ------------------------------------------------------------------ flights
def build_routes(rng) -> pd.DataFrame:
    pool = [a[0] for a in AIRPORTS if a[0] not in ("HNL", "ANC")]
    routes = {}
    for al, (hubs, _) in AIRLINES.items():
        for h in hubs:
            if h == "HNL":
                continue
            for d in rng.choice([c for c in pool if c != h], size=11, replace=False):
                for key in ((al, h, str(d)), (al, str(d), h)):
                    routes[key] = max(routes.get(key, 0), 1.5)
        for h1 in hubs:
            for h2 in hubs:
                if h1 != h2:
                    routes[(al, h1, h2)] = 3.0
    for al, a, b in EXTRA_ROUTES:
        routes[(al, a, b)] = routes[(al, b, a)] = 1.0
    df = pd.DataFrame([(*k, w) for k, w in routes.items()], columns=["airline", "origin", "dest", "weight"])
    coords = {a[0]: (a[4], a[5]) for a in AIRPORTS}
    o = np.array([coords[c] for c in df.origin]); d = np.array([coords[c] for c in df.dest])
    df["distance_mi"] = (haversine_km(o[:, 0], o[:, 1], d[:, 0], d[:, 1]) * 0.621371).round().astype(int)
    df["crs_elapsed"] = (df.distance_mi / 7.8 + 28).round().astype(int)
    df["weight"] *= np.where(df.distance_mi < 1500, 1.2, 0.8)
    df["flight_no_base"] = rng.integers(100, 6000, len(df))
    return df.sort_values(["airline", "origin", "dest"]).reset_index(drop=True)


def _hhmm(ts: pd.Series) -> pd.Series:
    return ts.dt.hour * 100 + ts.dt.minute


def gen_flights(rng, n, year, wx, seed) -> pd.DataFrame:
    routes = build_routes(rng)
    log.info("  %d airline-routes generated", len(routes))
    idx_of = {a[0]: i for i, a in enumerate(AIRPORTS)}
    tz_of = {a[0]: a[6] for a in AIRPORTS}
    city_of = {a[0]: f"{a[2]}, {a[3]}" for a in AIRPORTS}
    state_of = {a[0]: a[3] for a in AIRPORTS}

    r = routes.iloc[rng.choice(len(routes), size=n, p=(routes.weight / routes.weight.sum()).to_numpy())].reset_index(drop=True)
    ndays = 366 if calendar.isleap(year) else 365
    flight_date = pd.Series(pd.Timestamp(year=year, month=1, day=1) + pd.to_timedelta(rng.integers(0, ndays, n), unit="D"))
    hour = rng.choice(np.arange(5, 23), size=n, p=HOUR_W)
    minute = rng.choice(np.arange(0, 60, 5), size=n)
    dep_local = flight_date + pd.to_timedelta(hour * 60 + minute, unit="m")
    dep_utc = localize_to_utc(dep_local, r.origin.map(tz_of))
    elapsed = (r.crs_elapsed.to_numpy() + rng.integers(-3, 4, n)).astype(int)
    arr_utc = dep_utc + pd.to_timedelta(elapsed, unit="m")
    arr_local = utc_to_local_naive(arr_utc, r.dest.map(tz_of))

    oi, di = r.origin.map(idx_of).to_numpy(), r.dest.map(idx_of).to_numpy()
    hd = ((dep_utc - wx["t0"]).dt.total_seconds() // 3600).astype(int).clip(0, wx["H"] - 1).to_numpy()
    ha = ((arr_utc - wx["t0"]).dt.total_seconds() // 3600).astype(int).clip(0, wx["H"] - 1).to_numpy()
    sev_o, sev_d = wx["sev"][oi, hd], wx["sev"][di, ha]
    ext_o, ext_d = wx["ext"][oi, hd], wx["ext"][di, ha]

    month = flight_date.dt.month.to_numpy()
    peak = np.isin(month, [6, 7, 8, 12]).astype(float) + 0.5 * np.isin(month, [1, 2])
    af = r.airline.map({k: v[1] for k, v in AIRLINES.items()}).to_numpy()
    p_delay = np.clip(0.11 * af + 0.04 * peak + 0.007 * (hour - 5) + 0.05 * np.minimum(sev_o, 6)
                      + 0.025 * np.minimum(sev_d, 6), 0.02, 0.95)
    delayed = rng.random(n) < p_delay
    arr_delay = np.where(delayed, 15 + rng.exponential(28 + 9 * sev_o), np.clip(rng.normal(-6, 7, n), -35, 14)).round()
    dep_delay = np.where(delayed, arr_delay + rng.normal(4, 8, n), np.clip(rng.normal(-2, 5, n), -20, 14)).round()

    p_cancel = np.clip(0.007 * af + 0.03 * (sev_o >= 4) + 0.012 * (sev_d >= 4) + 0.16 * ext_o + 0.06 * ext_d, 0, 0.9)
    cancelled = rng.random(n) < p_cancel
    wx_related = (sev_o >= 4) | ext_o | (sev_d >= 4) | ext_d
    canc_code = np.where(wx_related & (rng.random(n) < 0.8), "B", rng.choice(["A", "C", "D"], n, p=[0.55, 0.42, 0.03]))
    diverted = ~cancelled & (rng.random(n) < 0.002 + 0.01 * ext_d)

    has_cause = ~cancelled & ~diverted & (arr_delay >= 15)
    w = np.column_stack([0.30 * af, 0.03 + 0.12 * sev_o + 0.05 * sev_d, 0.22 + 0.03 * sev_d,
                         np.full(n, 0.004), 0.25 + 0.02 * (hour - 5)]) * rng.gamma(1.0, 1.0, (n, 5))
    w /= w.sum(1, keepdims=True)
    total = np.where(has_cause, arr_delay, 0)
    parts = np.floor(w * total[:, None])
    parts[np.arange(n), w.argmax(1)] += total - parts.sum(1)

    taxi = rng.integers(14, 36, n)
    tails = {al: [f"N{rng.integers(100, 999)}{chr(65 + rng.integers(26))}{chr(65 + rng.integers(26))}" for _ in range(300)]
             for al in AIRLINES}
    df = pd.DataFrame({
        "Year": flight_date.dt.year, "Quarter": flight_date.dt.quarter, "Month": month,
        "DayofMonth": flight_date.dt.day, "DayOfWeek": flight_date.dt.dayofweek + 1,
        "FlightDate": flight_date.dt.strftime("%Y-%m-%d"), "Reporting_Airline": r.airline,
        "Tail_Number": [tails[a][k] for a, k in zip(r.airline, rng.integers(0, 300, n))],
        "Flight_Number_Reporting_Airline": r.flight_no_base + hour % 4,
        "Origin": r.origin, "OriginCityName": r.origin.map(city_of), "OriginState": r.origin.map(state_of),
        "Dest": r.dest, "DestCityName": r.dest.map(city_of), "DestState": r.dest.map(state_of),
        "CRSDepTime": hour * 100 + minute,
        "DepTime": _hhmm(dep_local + pd.to_timedelta(dep_delay, unit="m")).replace(0, 2400),
        "DepDelay": dep_delay, "DepDelayMinutes": np.maximum(dep_delay, 0),
        "CRSArrTime": _hhmm(arr_local),
        "ArrTime": _hhmm(arr_local + pd.to_timedelta(arr_delay, unit="m")).replace(0, 2400),
        "ArrDelay": arr_delay, "ArrDelayMinutes": np.maximum(arr_delay, 0),
        "Cancelled": cancelled.astype(float), "CancellationCode": np.where(cancelled, canc_code, ""),
        "Diverted": diverted.astype(float), "CRSElapsedTime": elapsed,
        "ActualElapsedTime": elapsed + arr_delay - dep_delay, "AirTime": elapsed + arr_delay - dep_delay - taxi,
        "Distance": r.distance_mi,
        "CarrierDelay": parts[:, 0], "WeatherDelay": parts[:, 1], "NASDelay": parts[:, 2],
        "SecurityDelay": parts[:, 3], "LateAircraftDelay": parts[:, 4],
    })
    cause_cols = ["CarrierDelay", "WeatherDelay", "NASDelay", "SecurityDelay", "LateAircraftDelay"]
    df.loc[~has_cause, cause_cols] = np.nan
    df.loc[cancelled, ["DepTime", "DepDelay", "DepDelayMinutes", "ArrTime", "ArrDelay", "ArrDelayMinutes",
                       "ActualElapsedTime", "AirTime"]] = np.nan
    df.loc[diverted, ["ArrTime", "ArrDelay", "ArrDelayMinutes", "ActualElapsedTime", "AirTime"]] = np.nan

    # ---- dirty-data injection
    df = pd.concat([df, df.sample(frac=0.001, random_state=seed)], ignore_index=True)       # duplicates
    bad = rng.choice(len(df), int(n * 0.0005), replace=False)
    df.loc[bad, "Origin"] = " " + df.loc[bad, "Origin"].str.lower() + " "                    # messy codes
    df.loc[rng.choice(len(df), max(1, int(n * 0.0002)), replace=False), "Dest"] = "XXX"      # unknown airport
    return df


def _clear(folder: Path, pattern: str):
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.glob(pattern):
        f.unlink()


def main(n_flights=250_000, year=2023, seed=config.RANDOM_SEED):
    rng = np.random.default_rng(seed)
    log.info("Generating airport master ...")
    airports = gen_airports(rng)
    config.RAW_AIRPORTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    airports.to_csv(config.RAW_AIRPORTS_FILE, index=False)

    log.info("Generating hourly weather for %d stations ...", len(AIRPORTS))
    weather, stations, wx = gen_weather(rng, year)
    config.RAW_STATIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    stations.to_csv(config.RAW_STATIONS_FILE, index=False)
    _clear(config.RAW_WEATHER_DIR, "weather_*.csv")
    weather = weather[weather.Observation_UTC.str.startswith(f"{year}-")].copy()
    ym = weather.Observation_UTC.str[:7]
    for key, part in weather.groupby(ym):
        part.to_csv(config.RAW_WEATHER_DIR / f"weather_{key.replace('-', '_')}.csv", index=False)
    log.info("  %s weather rows", f"{len(weather):,}")

    log.info("Generating %s flights ...", f"{n_flights:,}")
    flights = gen_flights(rng, n_flights, year, wx, seed)
    _clear(config.RAW_FLIGHTS_DIR, "On_Time_Reporting_Carrier_*.csv")
    for m, part in flights.groupby("Month"):
        part.to_csv(config.RAW_FLIGHTS_DIR / f"On_Time_Reporting_Carrier_{year}_{int(m)}.csv", index=False)
    log.info("  %s flight rows written to %s", f"{len(flights):,}", config.RAW_FLIGHTS_DIR)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--flights", type=int, default=250_000)
    ap.add_argument("--year", type=int, default=2023)
    ap.add_argument("--seed", type=int, default=config.RANDOM_SEED)
    a = ap.parse_args()
    main(a.flights, a.year, a.seed)
