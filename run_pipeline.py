"""
Master end-to-end pipeline runner for the
Airline Flight Delay Prediction & Rebooking Warehouse.

Steps:
  0. (Automatic if data/raw is empty, or --regenerate) synthetic data generator
  1. Extract & Stage  -> Bronze archive + stg_airports, stg_weather, stg_flights
  2. Transform Silver -> silver/weather_hourly + silver/flights_weather (UTC join)
  3. Transform Gold   -> gold/route_delay_summary, route_network, airport_daily
  4. Load Marts       -> Snowflake dimensions + fact_flight_operations (+ Power BI CSVs)
  5. AI A* Rebooking  -> K-best A* search + write-back to fact_rebooking_routes
  6. AI Delay Model   -> HistGradientBoosting delay classifier + fact_delay_predictions
  7. EDA & Figures    -> reports/figures/*.png + reports/eda_summary.md
  8. (Optional --mysql) MySQL 8.0 DDL, batch load and B-Tree/Flag/R-Tree SPATIAL indexes
"""
import argparse
import time

import config
from scripts.generate_sample_data import main as generate_data
from src.ai import astar_rebooking, delay_model
from src.eda import eda_analysis
from src.etl import gold, marts, silver, staging
from src.utils import get_logger

log = get_logger("pipeline")


def raw_files_present() -> bool:
    return (config.RAW_AIRPORTS_FILE.exists()
            and any(config.RAW_FLIGHTS_DIR.glob("*.csv"))
            and any(config.RAW_WEATHER_DIR.glob("*.csv")))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--flights", type=int, default=200_000,
                    help="Synthetic flights to generate when data/raw is empty or --regenerate is passed")
    ap.add_argument("--year", type=int, default=2023)
    ap.add_argument("--rebook-sample", type=int, default=None,
                    help="Override REBOOKING_SAMPLE_SIZE for the A* write-back step")
    ap.add_argument("--regenerate", action="store_true", help="Regenerate synthetic raw CSVs before running")
    ap.add_argument("--mysql", action="store_true", help="Also load staging & marts into MySQL 8.0")
    ap.add_argument("--web", action="store_true", help="Launch the Web UI portal on http://127.0.0.1:8050 after completion")
    args = ap.parse_args()

    t0 = time.perf_counter()
    if args.rebook_sample is not None:
        config.REBOOKING_SAMPLE_SIZE = args.rebook_sample
    if args.regenerate or not raw_files_present():
        generate_data(n_flights=args.flights, year=args.year)

    staging.run()
    silver.run()
    gold.run()
    marts.run()
    astar_rebooking.run()
    delay_model.run()
    eda_analysis.run()

    if args.mysql:
        from src.load.mysql_loader import run as mysql_run
        mysql_run()

    log.info("PIPELINE COMPLETE in %.1fs | marts -> %s | figures -> %s",
             time.perf_counter() - t0, config.MARTS_CSV_DIR, config.FIGURES_DIR)

    if args.web:
        from web.app import main as web_main
        import sys
        sys.argv = ["web/app.py"]
        web_main()


if __name__ == "__main__":
    main()
