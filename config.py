"""Central configuration for the Airline Flight Delay Prediction & Rebooking Warehouse."""
from pathlib import Path
import os

try:
    from dotenv import load_dotenv
except ImportError:  # optional dependency
    load_dotenv = None

ROOT = Path(__file__).resolve().parent
if load_dotenv:
    load_dotenv(ROOT / ".env")

# ---------------------------------------------------------------- paths
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
RAW_FLIGHTS_DIR = RAW_DIR / "flights"                  # US DOT / BTS monthly CSVs
RAW_AIRPORTS_FILE = RAW_DIR / "airports" / "airports.csv"  # Airport master (OurAirports)
RAW_WEATHER_DIR = RAW_DIR / "weather"                  # NOAA hourly observations
RAW_STATIONS_FILE = RAW_DIR / "weather_stations" / "stations.csv"  # Station_ID -> IATA

STAGING_DIR = DATA_DIR / "staging"
BRONZE_DIR = DATA_DIR / "lakehouse" / "bronze"
SILVER_DIR = DATA_DIR / "lakehouse" / "silver"
GOLD_DIR = DATA_DIR / "lakehouse" / "gold"
MARTS_DIR = DATA_DIR / "marts"
MARTS_CSV_DIR = MARTS_DIR / "csv"                      # Power BI import files

REPORTS_DIR = ROOT / "reports"
FIGURES_DIR = REPORTS_DIR / "figures"
MODELS_DIR = ROOT / "models"
SQL_DIR = ROOT / "sql"

# ---------------------------------------------------------------- business rules
ON_TIME_THRESHOLD_MIN = 15          # BTS definition of on-time arrival
DISRUPTION_DELAY_MIN = 60           # arrival delay that triggers rebooking
SEVERE_WEATHER_SCORE = 4            # severity score >= this is "Severe"
WEATHER_FFILL_LIMIT_H = 3           # max hours to forward-fill missing weather

# ---------------------------------------------------------------- A* rebooking engine
LAYOVER_BUFFER_MIN = 45             # minimum connection time added per connection
AIRLINE_CHANGE_PENALTY_MIN = 20     # extra cost when switching carrier (interline)
CRUISE_SPEED_KMH = 950              # heuristic speed (upper bound => admissible h(n))
DELAY_PENALTY_WEIGHT = 1.0          # weight on avg historical arrival delay of a route
CANCEL_PENALTY_MIN = 300            # cost of a cancellation, weighted by cancel rate
MIN_ROUTE_FLIGHTS = 5               # routes with fewer historical flights are ignored
TOP_K_ROUTES = 3                    # alternatives written back per disrupted flight
MAX_LEGS = 3                        # max flights in an alternate itinerary
REBOOK_LEAD_MIN = 60                # time until the alternate itinerary departs
CANCELLED_EQUIV_DELAY_MIN = 720     # assumed delay of a cancelled pax w/o rebooking
REBOOKING_SAMPLE_SIZE = int(os.getenv("REBOOKING_SAMPLE_SIZE", "3000"))

RANDOM_SEED = 42

# ---------------------------------------------------------------- MySQL 8.0 Warehouse
MYSQL_HOST = os.getenv("MYSQL_HOST", "localhost")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DB = os.getenv("MYSQL_DB", "airline_dwh")
