"""Shared helpers: logging, timing, Parquet IO and great-circle distance."""
import logging
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

EARTH_RADIUS_KM = 6371.0088
KM_PER_MILE = 1.609344


def get_logger(name: str) -> logging.Logger:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)-10s | %(message)s",
        datefmt="%H:%M:%S",
    )
    return logging.getLogger(name)


@contextmanager
def timed(log: logging.Logger, label: str):
    start = time.perf_counter()
    log.info(">> %s ...", label)
    yield
    log.info("OK %s (%.1fs)", label, time.perf_counter() - start)


def haversine_km(lat1, lon1, lat2, lon2):
    """Vectorised Haversine great-circle distance in kilometres."""
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(x, dtype=float)) for x in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def write_parquet(df: pd.DataFrame, path, partition_cols=None) -> Path:
    path = Path(path)
    if partition_cols:
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path, partition_cols=partition_cols, index=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path, index=False)
    return path


def read_parquet(path) -> pd.DataFrame:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"{path} not found - run the previous pipeline step first.")
    return pd.read_parquet(path)


def write_mart(df: pd.DataFrame, name: str, marts_dir: Path, csv_dir: Path) -> None:
    """Persist a mart table as Parquet (warehouse) and CSV (Power BI import)."""
    write_parquet(df, marts_dir / f"{name}.parquet")
    csv_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv_dir / f"{name}.csv", index=False)


def md_table(df: pd.DataFrame, floatfmt: str = "{:,.2f}") -> str:
    """Tiny markdown table renderer (avoids a tabulate dependency)."""
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for row in df.itertuples(index=False):
        cells = [floatfmt.format(v) if isinstance(v, (float, np.floating)) else str(v) for v in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)
