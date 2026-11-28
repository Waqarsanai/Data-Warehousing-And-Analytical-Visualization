"""
Delay prediction model (scikit-learn): P(arrival delay >= 15 min or cancelled).

Features available before departure: schedule (month, weekday, local hour),
carrier, origin/destination, distance/block time and the hourly weather at
origin (departure hour) and destination (arrival hour) - in production these
would come from the NOAA forecast instead of observations.

Temporal split: first 9 months train, last 3 months test (no leakage).
Output: models/delay_model_metrics.json and mart fact_delay_predictions.
"""
import json
import joblib

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, classification_report, roc_auc_score

import config
from src.etl.silver import load_flights_weather
from src.utils import get_logger, read_parquet, timed, write_mart

log = get_logger("delaymodel")
CAT = ["airline_code", "origin", "dest"]
NUM = ["month", "day_of_week", "dep_hour_local", "distance", "crs_elapsed_time",
       "origin_wx_temp_c", "origin_wx_wind_speed_kt", "origin_wx_visibility_mi", "origin_wx_precip_mm",
       "origin_wx_severity_score", "dest_wx_wind_speed_kt", "dest_wx_visibility_mi", "dest_wx_precip_mm",
       "dest_wx_severity_score"]
FLAGS = ["origin_wx_extreme_weather_flag", "dest_wx_extreme_weather_flag"]


def _features(s: pd.DataFrame, vocab: dict) -> pd.DataFrame:
    X = s[NUM].astype(float).copy()
    for c in FLAGS:
        X[c] = s[c].astype(float)
    for c in CAT:  # HistGB categorical codes must be < 255 -> keep top-250 values
        X[c] = s[c].map(vocab[c]).fillna(len(vocab[c])).astype(int)
    return X


def run() -> None:
    with timed(log, "Delay prediction model"):
        # Sort by exact same deterministic key as marts.fact_flight_operations so flight_sk aligns 1:1
        s = load_flights_weather().sort_values(["sched_dep_utc", "airline_code", "flight_number"]).reset_index(drop=True)
        s["flight_sk"] = np.arange(1, len(s) + 1)
        y = (s.cancelled | (s.arr_delay >= config.ON_TIME_THRESHOLD_MIN)).astype(int)
        months = np.sort(s.year_month.unique())
        cutoff = months[int(len(months) * 0.75) - 1] if len(months) >= 4 else months[0]
        train = (s.year_month <= cutoff).to_numpy()

        vocab = {c: {v: i for i, v in enumerate(s.loc[train, c].value_counts().index[:250])} for c in CAT}
        X = _features(s, vocab)
        cat_mask = [c in CAT for c in X.columns]
        model = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.08, max_leaf_nodes=48,
                                               categorical_features=cat_mask, early_stopping=True,
                                               random_state=config.RANDOM_SEED)
        model.fit(X[train], y[train])
        proba = model.predict_proba(X[~train])[:, 1]
        y_test = y[~train].to_numpy()
        threshold = 0.5
        metrics = {
            "train_period": f"{months[0]} .. {cutoff}", "test_period": f"> {cutoff}",
            "train_rows": int(train.sum()), "test_rows": int((~train).sum()),
            "positive_rate_test": float(y_test.mean()),
            "roc_auc": float(roc_auc_score(y_test, proba)),
            "pr_auc": float(average_precision_score(y_test, proba)),
            "report@0.5": classification_report(y_test, (proba >= threshold).astype(int), output_dict=True,
                                                zero_division=0),
        }
        config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        (config.MODELS_DIR / "delay_model_metrics.json").write_text(json.dumps(metrics, indent=2))
        joblib.dump({"model": model, "vocab": vocab, "features": list(X.columns)},
                    config.MODELS_DIR / "delay_model.joblib")
        log.info("ROC-AUC %.3f | PR-AUC %.3f (base rate %.3f) on %s test flights",
                 metrics["roc_auc"], metrics["pr_auc"], metrics["positive_rate_test"], f"{len(y_test):,}")

        # Write predictions for the test period into the Operations Mart with direct flight_sk mapping
        pred = pd.DataFrame({
            "flight_sk": s.loc[~train, "flight_sk"].to_numpy(),
            "predicted_delay_prob": proba.round(4),
            "predicted_delayed": (proba >= threshold),
            "risk_band": pd.cut(proba, [0, 0.2, 0.4, 0.6, 1.0001], right=False,
                                labels=["Low", "Medium", "High", "Very High"]).astype(str),
            "actual_delayed": y_test.astype(bool),
            "model_version": "hgb-v1",
        })
        write_mart(pred, "fact_delay_predictions", config.MARTS_DIR, config.MARTS_CSV_DIR)
