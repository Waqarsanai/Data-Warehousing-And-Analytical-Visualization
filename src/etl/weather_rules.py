"""Weather severity scoring and banding rules (shared by ETL, generator and marts).

Score components (0-3 each): visibility, wind, precipitation, plus +3 if an
extreme-weather flag (thunderstorm, blizzard, dense fog ...) is reported.
    0-1 Clear | 2-3 Moderate | 4-5 Severe | 6+ Extreme
"""
import numpy as np

SEVERITY_ORDER = ["Clear", "Moderate", "Severe", "Extreme", "Unknown"]


def _f(x):
    return np.asarray(x, dtype=float)


def severity_score(visibility_mi, wind_kt, precip_mm, extreme_flag):
    vis, wind, precip, ext = _f(visibility_mi), _f(wind_kt), _f(precip_mm), _f(extreme_flag)
    score = np.select([vis < 1, vis < 3, vis < 5], [3, 2, 1], 0)
    score = score + np.select([wind >= 34, wind >= 25, wind >= 17], [3, 2, 1], 0)
    score = score + np.select([precip >= 7.6, precip >= 2.5, precip > 0.25], [3, 2, 1], 0)
    score = score + np.where(ext > 0, 3, 0)
    return score.astype(float)


def severity_category(score):
    s = _f(score)
    return np.select([s >= 6, s >= 4, s >= 2, s >= 0], ["Extreme", "Severe", "Moderate", "Clear"], "Unknown")


def visibility_band(v):
    v = _f(v)
    return np.select([v < 1, v < 3, v < 5, v >= 5], ["<1 mi", "1-3 mi", "3-5 mi", "5+ mi"], "Unknown")


def wind_band(w):
    w = _f(w)
    return np.select([w < 17, w < 25, w < 34, w >= 34],
                     ["Light (<17 kt)", "Strong (17-25 kt)", "Gale (25-34 kt)", "Storm (34+ kt)"], "Unknown")


def precip_band(p):
    p = _f(p)
    return np.select([p <= 0.25, p < 2.5, p < 7.6, p >= 7.6],
                     ["None/Trace", "Light", "Moderate", "Heavy"], "Unknown")
