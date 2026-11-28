"""
AI component: A* (A-Star) search rebooking engine with warehouse write-back.

    f(n) = g(n) + h(n)
    g(n) = sum(scheduled flight duration) + layover buffer per connection
           + Gold-layer route delay penalty (+ interline penalty when switching carrier)
    h(n) = Haversine distance(n, destination) / cruise speed   [minutes]

h(n) never over-estimates (every itinerary must cover at least the great-circle
distance and no airliner block time beats CRUISE_SPEED_KMH), so it is admissible
and consistent, and A* returns optimal itineraries. The search keeps popping the
goal until K distinct loop-free itineraries are found (K-best A*).

Results are written back to the Rebooking Mart:
    fact_rebooking_routes   one row per (disrupted flight, recommended rank)
    rebooking_route_legs    one row per flight leg of every recommendation
"""
import heapq
import itertools
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

import config
from src.utils import KM_PER_MILE, get_logger, haversine_km, read_parquet, timed, write_mart

log = get_logger("astar")


@dataclass(frozen=True)
class Edge:
    origin: str
    dest: str
    airline: str
    duration_min: float
    delay_penalty_min: float
    distance_mi: float


@dataclass
class Itinerary:
    legs: tuple
    cost: float
    nodes_expanded: int = 0
    travel_min: float = field(init=False)
    delay_penalty_min: float = field(init=False)

    def __post_init__(self):
        self.travel_min = sum(e.duration_min for e in self.legs) + config.LAYOVER_BUFFER_MIN * (len(self.legs) - 1)
        self.delay_penalty_min = sum(e.delay_penalty_min for e in self.legs)

    @property
    def path(self) -> str:
        return ">".join([self.legs[0].origin] + [e.dest for e in self.legs])

    @property
    def airlines(self) -> str:
        return ">".join(e.airline for e in self.legs)

    @property
    def distance_mi(self) -> float:
        return sum(e.distance_mi for e in self.legs)


class RouteGraph:
    def __init__(self, network: pd.DataFrame, airports: pd.DataFrame,
                 layover_min=config.LAYOVER_BUFFER_MIN, interline_min=config.AIRLINE_CHANGE_PENALTY_MIN,
                 cruise_kmh=config.CRUISE_SPEED_KMH):
        self.layover, self.interline, self.cruise_kmh = layover_min, interline_min, cruise_kmh
        self.adj: dict[str, list[Edge]] = defaultdict(list)
        for r in network.itertuples(index=False):
            self.adj[r.origin].append(Edge(r.origin, r.dest, r.airline_code, float(r.avg_crs_elapsed_min),
                                           float(r.delay_penalty_min), float(r.distance_mi)))
        self.coords = {r.iata_code: (r.latitude, r.longitude) for r in airports.itertuples(index=False)}
        self._h_cache: dict[tuple, float] = {}

    def heuristic(self, node: str, goal: str) -> float:
        key = (node, goal)
        if key not in self._h_cache:
            if node in self.coords and goal in self.coords:
                (la1, lo1), (la2, lo2) = self.coords[node], self.coords[goal]
                self._h_cache[key] = float(haversine_km(la1, lo1, la2, lo2)) / self.cruise_kmh * 60
            else:
                self._h_cache[key] = 0.0
        return self._h_cache[key]

    def step_cost(self, edge: Edge, prev: Edge | None) -> float:
        cost = edge.duration_min + edge.delay_penalty_min
        if prev is not None:
            cost += self.layover + (self.interline if edge.airline != prev.airline else 0)
        return cost

    def k_best(self, src: str, dst: str, k: int = config.TOP_K_ROUTES, max_legs: int = config.MAX_LEGS,
               exclude: tuple | None = None) -> list[Itinerary]:
        """K lowest-cost loop-free itineraries src -> dst. `exclude` = (airline, origin, dest) edge to skip."""
        if src == dst or src not in self.adj or dst not in self.coords:
            return []
        tie = itertools.count()
        open_heap = [(self.heuristic(src, dst), next(tie), 0.0, src, ())]
        pops = defaultdict(int)
        seen_paths: set[tuple[str, str]] = set()
        results, expanded = [], 0
        while open_heap and len(results) < k:
            _, _, g, node, legs = heapq.heappop(open_heap)
            if node == dst:
                it = Itinerary(legs, g, expanded)
                sig = (it.path, it.airlines)
                if sig not in seen_paths:
                    seen_paths.add(sig)
                    results.append(it)
                continue
            prev = legs[-1] if legs else None
            state_key = (node, prev.airline if prev else "")
            pops[state_key] += 1
            if pops[state_key] > k or len(legs) >= max_legs:
                continue
            expanded += 1
            visited = {src, *(e.dest for e in legs)}
            next_len = len(legs) + 1
            for e in self.adj.get(node, ()):
                if next_len == max_legs and e.dest != dst:
                    continue
                if e.dest in visited or (exclude and (e.airline, e.origin, e.dest) == exclude):
                    continue
                g2 = g + self.step_cost(e, prev)
                heapq.heappush(open_heap, (g2 + self.heuristic(e.dest, dst), next(tie), g2, e.dest, legs + (e,)))
        for it in results:
            it.nodes_expanded = expanded
        return results


def run() -> None:
    with timed(log, "A* rebooking engine + write-back"):
        net = read_parquet(config.GOLD_DIR / "route_network.parquet")
        d_airport = read_parquet(config.MARTS_DIR / "dim_airport.parquet")
        d_airline = read_parquet(config.MARTS_DIR / "dim_airline.parquet")
        fact = read_parquet(config.MARTS_DIR / "fact_flight_operations.parquet")
        graph = RouteGraph(net, d_airport)

        iata_of = d_airport.set_index("airport_sk")["iata_code"].to_dict()
        ap_sk = {k: int(v) for k, v in d_airport.set_index("iata_code")["airport_sk"].to_dict().items()}
        al_code = d_airline.set_index("airline_sk")["airline_code"].to_dict()
        al_sk = {k: int(v) for k, v in d_airline.set_index("airline_code")["airline_sk"].to_dict().items()}

        disrupted = fact[fact.is_disrupted]
        n = min(config.REBOOKING_SAMPLE_SIZE, len(disrupted))
        sample = disrupted.sample(n=n, random_state=config.RANDOM_SEED).sort_values("flight_sk")
        log.info("%s disrupted flights in warehouse, rebooking a sample of %s", f"{len(disrupted):,}", f"{n:,}")

        cache, routes, legs = {}, [], []
        generated_at = pd.Timestamp.now(tz="UTC")
        for fl in sample.itertuples(index=False):
            o, d, al = iata_of[fl.origin_airport_sk], iata_of[fl.dest_airport_sk], al_code[fl.airline_sk]
            key = (o, d, al)
            if key not in cache:
                cache[key] = graph.k_best(o, d, exclude=(al, o, d))
            raw_delay = 0.0 if pd.isna(fl.arr_delay_min) else float(fl.arr_delay_min)
            original_delay = float(config.CANCELLED_EQUIV_DELAY_MIN) if fl.cancelled else raw_delay
            crs_el = 150.0 if pd.isna(fl.crs_elapsed_min) else float(fl.crs_elapsed_min)
            h_val = round(graph.heuristic(o, d), 1)
            for rank, it in enumerate(cache[key], start=1):
                alt_delay = config.REBOOK_LEAD_MIN + it.travel_min + it.delay_penalty_min - crs_el
                rsk = len(routes) + 1
                routes.append(dict(
                    rebooking_sk=rsk, disrupted_flight_sk=fl.flight_sk, recommended_rank=rank, date_sk=fl.date_sk,
                    origin_airport_sk=fl.origin_airport_sk, dest_airport_sk=fl.dest_airport_sk,
                    disrupted_airline_sk=fl.airline_sk, disruption_type="Cancelled" if fl.cancelled else "Delayed",
                    route_path=it.path, airline_path=it.airlines, num_legs=len(it.legs),
                    total_distance_mi=round(it.distance_mi, 1), est_travel_min=round(it.travel_min, 1),
                    est_delay_penalty_min=round(it.delay_penalty_min, 1), astar_cost=round(it.cost, 1),
                    heuristic_min=h_val, original_delay_min=original_delay,
                    alt_arrival_delay_min=round(alt_delay, 1), time_saved_min=round(original_delay - alt_delay, 1),
                    is_beneficial=bool(original_delay - alt_delay > 0), nodes_expanded=it.nodes_expanded,
                    generated_at_utc=generated_at))
                for i, e in enumerate(it.legs, start=1):
                    legs.append(dict(rebooking_sk=rsk, leg_no=i, origin_airport_sk=ap_sk[e.origin],
                                     dest_airport_sk=ap_sk[e.dest], airline_sk=al_sk[e.airline],
                                     est_duration_min=round(e.duration_min, 1),
                                     delay_penalty_min=round(e.delay_penalty_min, 1), distance_mi=round(e.distance_mi, 1)))

        fr, fl_legs = pd.DataFrame(routes), pd.DataFrame(legs)
        write_mart(fr, "fact_rebooking_routes", config.MARTS_DIR, config.MARTS_CSV_DIR)
        write_mart(fl_legs, "rebooking_route_legs", config.MARTS_DIR, config.MARTS_CSV_DIR)
        if len(fr):
            top = fr[fr.recommended_rank == 1]
            log.info("fact_rebooking_routes %s rows | coverage %.1f%% | mean time saved (rank-1) %.0f min | "
                     "beneficial %.1f%% | avg nodes expanded %.1f",
                     f"{len(fr):,}", 100 * top.disrupted_flight_sk.nunique() / max(n, 1), top.time_saved_min.mean(),
                     100 * top.is_beneficial.mean(), top.nodes_expanded.mean())
