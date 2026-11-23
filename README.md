# Airline Flight Delay Prediction & Rebooking Warehouse

**National University of Computer & Emerging Sciences (FAST-NUCES), Karachi Campus**
Course: *Data Warehousing & Business Intelligence* — Section **BDS-5B**
Group Members: **24K-2524 Waqar Nadeem** · **24K-2544 Ashhad Pervaiz**

---

## 1. Architecture Overview

This project integrates **US DOT On-Time Performance flight logs**, **Airport Master coordinates (OurAirports)**, and **NOAA hourly weather observations** into a **Medallion Lakehouse (Bronze → Silver → Gold)** and two **Snowflake-Schema dimensional data marts** (**Operations Mart** and **Rebooking Mart**), coupled with a closed-loop **A\* (A-Star) Search passenger rebooking engine**, a **Gradient Boosting pre-departure delay prediction model**, **MySQL 8.0 (Composite B-Tree, Flag/Severity, and InnoDB R-Tree `SPATIAL INDEX`)**, and a **Power BI** semantic model.

```
Raw CSVs (DOT Flights | OurAirports | NOAA Weather)
   │
   ├──► Bronze Lakehouse  (data/lakehouse/bronze/*)        immutable raw archive + lineage
   ├──► Staging Tables    (data/staging/stg_*.parquet)     dedup, IATA matching, local -> UTC, hourly wx grid
   │
   ▼
Silver Lakehouse          (data/lakehouse/silver/*)        flights joined with origin & dest hourly weather in UTC
   │
   ▼
Gold Lakehouse            (data/lakehouse/gold/*)          route_delay_summary, route_network (A* weights), airport_daily
   │
   ├──► Operations Mart   (dw.fact_flight_operations, dw.fact_delay_predictions)
   │         ▲
   │    Snowflake Dimensions:
   │      dw.dim_airport ──► dw.dim_location (city, state, country, IANA timezone)
   │                     ──► dw.dim_weather_zone (NOAA climate region, coastal_flag)
   │      dw.dim_date, dw.dim_airline, dw.dim_weather_condition
   │
   └──► A* Rebooking Engine (f(n) = g(n) + h(n)) ──► write-back to Rebooking Mart
                                                     (dw.fact_rebooking_routes, dw.rebooking_route_legs)
```

---

## 2. Project Structure

```
Airline_Delay_Rebooking_DWH/
├── config.py                         # Paths, business thresholds, A* & DB parameters
├── run_pipeline.py                   # Master end-to-end orchestrator
├── requirements.txt
├── .env.example
├── scripts/
│   └── generate_sample_data.py       # Realistic BTS + OurAirports + NOAA generator (with dirty data)
├── src/
│   ├── utils.py                      # Logging, Parquet/CSV IO, vectorised Haversine
│   ├── reference.py                  # Airline names, NOAA climate regions, IANA timezones, coastal hubs
│   ├── etl/
│   │   ├── timeutils.py              # DST-aware local airport schedule -> UTC conversion
│   │   ├── weather_rules.py          # Weather severity scoring & wind/visibility/precip banding
│   │   ├── staging.py                # Extract + Bronze archive + stg_airports / stg_weather / stg_flights
│   │   ├── silver.py                 # Silver hourly weather & flight-weather UTC joins
│   │   ├── gold.py                   # Gold route summaries, A* route network & daily airport KPIs
│   │   └── marts.py                  # Snowflake dimensions + Operations Mart builder
│   ├── ai/
│   │   ├── astar_rebooking.py        # K-best A* Search rebooking engine + Rebooking Mart write-back
│   │   └── delay_model.py            # Pre-departure delay probability classifier (HistGradientBoosting)
│   ├── eda/
│   │   └── eda_analysis.py           # 6 publication figures + reports/eda_summary.md
│   └── load/
│       └── mysql_loader.py           # MySQL 8.0 DDL, batch loader & B-Tree / R-Tree SPATIAL index builder
├── sql/
│   ├── 01_ddl_snowflake_schema.sql   # MySQL 8.0 DDL (staging + Snowflake dims + Operations & Rebooking marts)
│   ├── 02_indexes_and_rtree.sql      # Composite B-Tree, flag & MySQL InnoDB R-Tree SPATIAL INDEX
│   └── 03_analytical_queries.sql     # Analytical, KPI & ST_Distance_Sphere spatial queries
├── powerbi/
│   └── PowerBI_Setup_and_DAX.md      # Power BI relationships, DAX measures & 5 visual specs
├── web/
│   ├── app.py                        # Full-stack Web Portal backend (MySQL 8.0 + A* + ML Predictor)
│   └── static/                       # index.html, styles.css, app.js (Leaflet interactive maps)
├── reports/
│   ├── eda_summary.md                # Auto-generated KPI & EDA tables
│   └── figures/                      # 01..06 PNG visualisations
└── tests/
    └── test_pipeline.py              # Referential integrity, UTC/DST & A* optimality unit tests
```

---

## 3. Quick Start

Run the full pipeline (generates 200,000 realistic flights + 12 months of hourly weather across 31 airports if `data/raw/` is empty, executes Bronze → Staging → Silver → Gold → Snowflake Marts → A\* Rebooking Write-Back → Delay Classifier → EDA plots):

```powershell
cd "Airline_Delay_Rebooking_DWH"
python run_pipeline.py --flights 200000 --regenerate
python -m unittest discover -s tests -v
```

### Launching the Full-Stack Operations & A\* Rebooking Web Portal
```powershell
python -B web/app.py --port 8050
# Open http://127.0.0.1:8050 in your browser
```

### Running on Full Real Datasets (BTS / OurAirports / NOAA LCD)
Drop the raw CSV downloads into:
* `data/raw/flights/*.csv` — US DOT BTS On-Time Performance or Kaggle Airline Delay CSVs (both naming conventions are auto-mapped in `src/etl/staging.py`)
* `data/raw/airports/airports.csv` — OurAirports `airports.csv`
* `data/raw/weather/*.csv` — NOAA Local Climatological Data (LCD) station CSVs
* `data/raw/weather_stations/stations.csv` — `Station_ID,IATA_Code` mapping

Then run `python run_pipeline.py` (without `--regenerate`).

### Loading into MySQL 8.0 (CLI or MySQL Workbench)
1. Configure your MySQL credentials in `.env` (copy from `.env.example`: `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DB=airline_dwh`).
2. Run:
```powershell
python run_pipeline.py --mysql
# or standalone:
python src/load/mysql_loader.py
```
You can also open `sql/01_ddl_snowflake_schema.sql`, `sql/02_indexes_and_rtree.sql`, and `sql/03_analytical_queries.sql` directly in **MySQL Workbench**.
