"""Automated verification tests for staging, lakehouse, Snowflake marts and A* search."""
import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from src.ai.astar_rebooking import RouteGraph  # noqa: E402
from src.etl.timeutils import localize_to_utc  # noqa: E402
from src.utils import read_parquet  # noqa: E402


class WarehouseTests(unittest.TestCase):
    def test_dst_utc_conversion(self):
        # 2023-01-15 08:00 EST (UTC-5) -> 13:00 UTC ; 2023-07-15 08:00 EDT (UTC-4) -> 12:00 UTC
        s = pd.Series(pd.to_datetime(["2023-01-15 08:00", "2023-07-15 08:00"]))
        tz = pd.Series(["America/New_York", "America/New_York"])
        utc = localize_to_utc(s, tz)
        self.assertEqual(utc.iloc[0].hour, 13)
        self.assertEqual(utc.iloc[1].hour, 12)

    def test_staging_cleaned_dirty_injections(self):
        ap = read_parquet(config.STAGING_DIR / "stg_airports.parquet")
        fl = read_parquet(config.STAGING_DIR / "stg_flights.parquet")
        self.assertTrue(ap.iata_code.is_unique)
        self.assertTrue(ap.iata_code.str.fullmatch(r"[A-Z0-9]{3}").all())
        self.assertTrue(ap.latitude.between(-90, 90).all() and ap.longitude.between(-180, 180).all())
        self.assertTrue(set(fl.origin).issubset(set(ap.iata_code)))
        self.assertTrue(set(fl.dest).issubset(set(ap.iata_code)))
        self.assertEqual(fl.sched_dep_utc.isna().sum(), 0)

    def test_snowflake_referential_integrity(self):
        d_date = read_parquet(config.MARTS_DIR / "dim_date.parquet")
        d_al = read_parquet(config.MARTS_DIR / "dim_airline.parquet")
        d_loc = read_parquet(config.MARTS_DIR / "dim_location.parquet")
        d_wz = read_parquet(config.MARTS_DIR / "dim_weather_zone.parquet")
        d_ap = read_parquet(config.MARTS_DIR / "dim_airport.parquet")
        d_wx = read_parquet(config.MARTS_DIR / "dim_weather_condition.parquet")
        fact = read_parquet(config.MARTS_DIR / "fact_flight_operations.parquet")
        rebook = read_parquet(config.MARTS_DIR / "fact_rebooking_routes.parquet")
        legs = read_parquet(config.MARTS_DIR / "rebooking_route_legs.parquet")

        # Snowflake links: dim_airport -> dim_location, dim_weather_zone
        self.assertTrue(set(d_ap.location_sk).issubset(set(d_loc.location_sk)))
        self.assertTrue(set(d_ap.weather_zone_sk).issubset(set(d_wz.weather_zone_sk)))
        # Fact -> dimensions
        self.assertTrue(set(fact.date_sk).issubset(set(d_date.date_sk)))
        self.assertTrue(set(fact.airline_sk).issubset(set(d_al.airline_sk)))
        self.assertTrue(set(fact.origin_airport_sk).issubset(set(d_ap.airport_sk)))
        self.assertTrue(set(fact.dest_airport_sk).issubset(set(d_ap.airport_sk)))
        self.assertTrue(set(fact.origin_weather_condition_sk).issubset(set(d_wx.weather_condition_sk)))
        self.assertTrue(set(fact.dest_weather_condition_sk).issubset(set(d_wx.weather_condition_sk)))
        # Rebooking Mart -> Operations Mart
        self.assertGreater(len(rebook), 0)
        self.assertTrue(set(rebook.disrupted_flight_sk).issubset(set(fact.flight_sk)))
        self.assertTrue(set(legs.rebooking_sk).issubset(set(rebook.rebooking_sk)))
        # Predictions Mart -> Operations Mart (100% test rows mapped cleanly)
        pred = read_parquet(config.MARTS_DIR / "fact_delay_predictions.parquet")
        self.assertGreater(len(pred), 0)
        self.assertTrue(pred.flight_sk.is_unique)
        self.assertTrue(set(pred.flight_sk).issubset(set(fact.flight_sk)))
        # 100% UTC weather join coverage (zero Unknown weather_condition_sk == 0)
        self.assertEqual((fact.origin_weather_condition_sk == 0).sum(), 0)
        self.assertEqual((fact.dest_weather_condition_sk == 0).sum(), 0)

    def test_astar_admissibility_and_optimality(self):
        net = read_parquet(config.GOLD_DIR / "route_network.parquet")
        ap = read_parquet(config.MARTS_DIR / "dim_airport.parquet")
        g = RouteGraph(net, ap)
        # heuristic must never exceed any actual edge duration
        for src, edges in g.adj.items():
            for e in edges:
                self.assertLessEqual(g.heuristic(src, e.dest), e.duration_min + 1e-6)
        routes = g.k_best("LAX", "JFK", k=3, exclude=("AA", "LAX", "JFK"))
        self.assertEqual(len(routes), 3)
        costs = [r.cost for r in routes]
        self.assertEqual(costs, sorted(costs))
        for r in routes:
            nodes = r.path.split(">")
            self.assertEqual((nodes[0], nodes[-1]), ("LAX", "JFK"))
            self.assertEqual(len(nodes), len(set(nodes)))  # loop-free
        # Edge cases: identical origin/dest or invalid airport
        self.assertEqual(g.k_best("LAX", "LAX"), [])
        self.assertEqual(g.k_best("INVALID", "JFK"), [])

    def test_web_service_endpoints_and_caching(self):
        from web.app import WarehouseService

        svc = WarehouseService()
        meta = svc.get_meta()
        self.assertEqual(meta["table_counts"]["fact_flight_operations"], len(svc.fact_ops))
        # Dashboard slice + cache hit verification
        d1 = svc.get_dashboard()
        d2 = svc.get_dashboard()
        self.assertIs(d1, d2)
        self.assertGreater(d1["kpis"]["total_flights"], 100000)
        # A* search endpoint (valid + fallback for invalid code)
        astar = svc.run_astar({"origin": "LAX", "dest": "JFK", "airline": "AA", "k": 3})
        self.assertEqual(len(astar["routes"]), 3)
        astar_same = svc.run_astar({"origin": "LAX", "dest": "LAX", "airline": "AA"})
        self.assertEqual(astar_same["routes"], [])
        # ML delay prediction endpoint
        pred = svc.predict_delay({"origin": "ORD", "dest": "LGA", "airline": "UA", "month": 7})
        self.assertTrue(0.0 <= pred["predicted_delay_prob"] <= 1.0)
        # Spatial R-Tree / Haversine neighbors endpoint
        sp = svc.spatial_neighbors("EWR", 350)
        self.assertIn("JFK", [n["iata"] for n in sp["neighbors"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
