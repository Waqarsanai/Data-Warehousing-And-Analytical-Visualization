"""Time-zone helpers: local airport time <-> UTC (DST-aware, vectorised per zone)."""
import numpy as np
import pandas as pd


def hhmm_to_minutes(values: pd.Series) -> pd.Series:
    """BTS hhmm integers (e.g. 1435, 2400) -> minutes after local midnight."""
    v = pd.to_numeric(values, errors="coerce")
    v = v.where((v >= 0) & (v <= 2400) & ((v % 100) < 60))
    return (v // 100) * 60 + (v % 100)


def localize_to_utc(local_naive: pd.Series, tz: pd.Series) -> pd.Series:
    """Interpret naive local timestamps in each row's IANA zone and convert to UTC.

    Ambiguous fall-back hours are treated as standard time, non-existent
    spring-forward times are shifted forward.
    """
    out = pd.Series(pd.NaT, index=local_naive.index, dtype="datetime64[ns, UTC]")
    for zone, idx in tz.groupby(tz, sort=False).groups.items():
        s = local_naive.loc[idx]
        out.loc[idx] = (
            s.dt.tz_localize(zone, ambiguous=np.zeros(len(s), dtype=bool), nonexistent="shift_forward")
            .dt.tz_convert("UTC")
        )
    return out


def utc_to_local_naive(utc: pd.Series, tz: pd.Series) -> pd.Series:
    out = pd.Series(pd.NaT, index=utc.index, dtype="datetime64[ns]")
    for zone, idx in tz.groupby(tz, sort=False).groups.items():
        out.loc[idx] = utc.loc[idx].dt.tz_convert(zone).dt.tz_localize(None)
    return out
