"""
Exploratory Data Analysis (Python / Pandas / Seaborn / Matplotlib).

Generates the visualisations and summary tables required by the proposal:
  1. delays_by_airline.png          on-time %, cancel %, avg delay & cause breakdown by carrier
  2. delays_by_airport_hotspot.png  spatial delay hotspot map + top-15 delayed origin airports
  3. delays_by_month_heatmap.png    monthly flight volume, delay rate & airline x month heatmap
  4. delay_causes_stacked.png       delay cause share overall and by weather severity
  5. weather_vs_delay.png           visibility/wind vs delay & arrival delay by severity box-plot
  6. astar_rebooking_impact.png     A* time saved distribution & leg count breakdown
  reports/eda_summary.md            headline KPIs and summary tables
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

import config
from src.etl.silver import load_flights_weather
from src.etl.weather_rules import SEVERITY_ORDER
from src.reference import AIRLINE_NAMES
from src.utils import get_logger, md_table, read_parquet, timed

log = get_logger("eda")
CAUSES = ["carrier_delay", "weather_delay", "nas_delay", "security_delay", "late_aircraft_delay"]
CAUSE_LABELS = ["Carrier", "Weather", "NAS", "Security", "Late Aircraft"]
CAUSE_COLORS = ["#2b5c8f", "#d95f02", "#7570b3", "#66a61e", "#e6ab02"]


def _save(fig, name: str) -> None:
    config.FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(config.FIGURES_DIR / name, dpi=160, bbox_inches="tight")
    plt.close(fig)
    log.info("figure %s", name)


def plot_by_airline(s: pd.DataFrame) -> pd.DataFrame:
    op = s[~s.cancelled & ~s.diverted]
    g = s.groupby("airline_code").agg(flights=("flight_date", "size"),
                                      cancel_rate=("cancelled", "mean"),
                                      on_time_rate=("is_on_time", "mean")).reset_index()
    d = op.groupby("airline_code")[["arr_delay", *CAUSES]].mean().reset_index()
    df = g.merge(d, on="airline_code")
    df["airline_name"] = df.airline_code.map(AIRLINE_NAMES).fillna(df.airline_code)
    df = df.sort_values("arr_delay", ascending=True)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5), sharey=True)
    bottom = np.zeros(len(df))
    for col, label, color in zip(CAUSES, CAUSE_LABELS, CAUSE_COLORS):
        ax1.barh(df.airline_name, df[col], left=bottom, label=label, color=color)
        bottom += df[col].to_numpy()
    ax1.set_xlabel("Delay minutes per operated flight (by cause)")
    ax1.set_title("Delay Cause Breakdown by Airline")
    ax1.legend(loc="lower right", frameon=True)

    y = np.arange(len(df))
    ax2.barh(y - 0.18, df.on_time_rate * 100, height=0.35, label="On-Time %", color="#2b8cbe")
    ax2_t = ax2.twiny()
    ax2_t.barh(y + 0.18, df.cancel_rate * 100, height=0.35, label="Cancelled %", color="#de2d26", alpha=0.85)
    ax2.set_yticks(y, df.airline_name)
    ax2.set_xlabel("On-Time Arrival Rate (%)", color="#2b8cbe")
    ax2_t.set_xlabel("Cancellation Rate (%)", color="#de2d26")
    ax2.set_xlim(0, 100)
    ax2.set_title("On-Time vs Cancellation Rate")
    fig.tight_layout()
    _save(fig, "01_delays_by_airline.png")
    return df.sort_values("arr_delay", ascending=False)


def plot_airport_hotspots(s: pd.DataFrame, airports: pd.DataFrame) -> pd.DataFrame:
    op = s[~s.cancelled & ~s.diverted]
    g = s.groupby("origin").agg(departures=("flight_date", "size"), cancel_rate=("cancelled", "mean"),
                                on_time_rate=("is_on_time", "mean"),
                                wx_disrupted=("is_weather_disrupted", "mean")).reset_index()
    d = op.groupby("origin").agg(avg_dep_delay=("dep_delay", "mean"), avg_arr_delay=("arr_delay", "mean")).reset_index()
    df = g.merge(d, on="origin").merge(airports, left_on="origin", right_on="iata_code")
    df = df[df.departures >= max(20, len(s) * 0.002)].sort_values("avg_dep_delay", ascending=False)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5.2), gridspec_kw={"width_ratios": [1.35, 1]})
    sc = ax1.scatter(df.longitude, df.latitude, s=np.sqrt(df.departures) * 3.5, c=df.avg_dep_delay,
                     cmap="YlOrRd", edgecolors="#222", linewidths=0.7, alpha=0.9)
    for r in df.head(15).itertuples():
        ax1.annotate(r.origin, (r.longitude, r.latitude), xytext=(3, 3), textcoords="offset points", fontsize=8)
    plt.colorbar(sc, ax=ax1, label="Avg Departure Delay (min)")
    ax1.set_xlabel("Longitude"); ax1.set_ylabel("Latitude")
    ax1.set_title("Spatial Delay Hotspot Map (bubble size = departures)")
    ax1.grid(True, alpha=0.3)

    top = df.head(15).iloc[::-1]
    ax2.barh(top.origin + " (" + top.city + ")", top.avg_dep_delay, color="#d95f02")
    ax2.set_xlabel("Avg Departure Delay (min)")
    ax2.set_title("Top 15 Delay Hotspot Airports")
    fig.tight_layout()
    _save(fig, "02_delays_by_airport_hotspot.png")
    return df


def plot_monthly_and_heatmap(s: pd.DataFrame) -> pd.DataFrame:
    op = s[~s.cancelled & ~s.diverted]
    m = s.groupby("month").agg(flights=("flight_date", "size"), cancel_rate=("cancelled", "mean"),
                               on_time_rate=("is_on_time", "mean")).reset_index()
    m = m.merge(op.groupby("month").agg(avg_arr_delay=("arr_delay", "mean"),
                                        wx_delay=("weather_delay", "mean")).reset_index(), on="month")
    piv = op.pivot_table(index="airline_code", columns="month", values="arr_delay", aggfunc="mean")

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5), gridspec_kw={"width_ratios": [1, 1.25]})
    ax1.bar(m.month, m.avg_arr_delay, color="#3182bd", label="Avg Arrival Delay (min)")
    ax1.plot(m.month, m.wx_delay * 3, color="#d95f02", marker="o", linewidth=2, label="Weather Delay x3 (min)")
    ax1.set_xticks(range(1, 13))
    ax1.set_xlabel("Month"); ax1.set_ylabel("Minutes")
    ax1.set_title("Seasonality of Flight Delays")
    ax1.legend()

    sns.heatmap(piv, annot=True, fmt=".1f", cmap="YlOrRd", ax=ax2, cbar_kws={"label": "Avg Arrival Delay (min)"})
    ax2.set_title("Airline x Month Average Arrival Delay (min)")
    ax2.set_xlabel("Month"); ax2.set_ylabel("Airline")
    fig.tight_layout()
    _save(fig, "03_delays_by_month_heatmap.png")
    return m


def plot_delay_causes(s: pd.DataFrame) -> pd.DataFrame:
    op = s[~s.cancelled & ~s.diverted]
    totals = op[CAUSES].sum()
    order = [c for c in SEVERITY_ORDER if c in op.origin_wx_severity_category.unique()]
    by_sev = op.groupby("origin_wx_severity_category")[CAUSES].mean().reindex(order)
    by_sev_pct = by_sev.div(by_sev.sum(axis=1).replace(0, np.nan), axis=0) * 100

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))
    ax1.pie(totals, labels=CAUSE_LABELS, autopct="%1.1f%%", startangle=140, colors=CAUSE_COLORS,
            wedgeprops={"edgecolor": "white"})
    ax1.set_title("Share of Total Delay Minutes by Cause")

    bottom = np.zeros(len(by_sev_pct))
    for col, label, color in zip(CAUSES, CAUSE_LABELS, CAUSE_COLORS):
        vals = by_sev_pct[col].fillna(0).to_numpy()
        ax2.bar(by_sev_pct.index, vals, bottom=bottom, label=label, color=color)
        bottom += vals
    ax2.set_ylabel("Share of Delay Minutes (%)")
    ax2.set_xlabel("Origin Weather Severity")
    ax2.set_title("Delay Cause Mix vs Origin Weather Severity")
    ax2.legend(loc="upper right", frameon=True)
    fig.tight_layout()
    _save(fig, "04_delay_causes_stacked.png")
    return by_sev


def plot_weather_impact(s: pd.DataFrame) -> pd.DataFrame:
    op = s[~s.cancelled & ~s.diverted].copy()
    order = [c for c in SEVERITY_ORDER if c in s.origin_wx_severity_category.unique()]
    summary = s.groupby("origin_wx_severity_category").agg(
        flights=("flight_date", "size"), cancel_rate=("cancelled", "mean"),
        on_time_rate=("is_on_time", "mean"), avg_dep_delay=("dep_delay", "mean"),
        avg_arr_delay=("arr_delay", "mean"), avg_wx_delay=("weather_delay", "mean"),
    ).reindex(order).reset_index()

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 5))
    op["clipped_arr_delay"] = op.arr_delay.clip(-25, 180)
    sns.boxplot(data=op, x="origin_wx_severity_category", y="clipped_arr_delay",
                hue="origin_wx_severity_category", order=order,
                palette="YlOrRd", legend=False, showfliers=False, ax=ax1)
    ax1.axhline(15, color="#de2d26", linestyle="--", linewidth=1, label="15-min on-time threshold")
    ax1.set_xlabel("Origin Weather Severity"); ax1.set_ylabel("Arrival Delay (min, clipped)")
    ax1.set_title("Arrival Delay Distribution by Weather Severity")
    ax1.legend()

    s["wind_bin"] = pd.cut(s.origin_wx_wind_speed_kt, bins=[0, 10, 17, 25, 34, 100],
                           labels=["0-10", "10-17", "17-25", "25-34", "34+"])
    w = s.groupby("wind_bin", observed=True).agg(avg_delay=("dep_delay", "mean"),
                                                 cancel_rate=("cancelled", "mean"),
                                                 n=("flight_date", "size")).reset_index()
    ax2.plot(w.wind_bin.astype(str), w.avg_delay, marker="o", linewidth=2.2, color="#2b5c8f", label="Avg Dep Delay (min)")
    ax2_t = ax2.twinx()
    ax2_t.plot(w.wind_bin.astype(str), w.cancel_rate * 100, marker="s", linewidth=2.2, color="#de2d26", label="Cancel Rate (%)")
    ax2.set_xlabel("Origin Wind Speed Band (knots)")
    ax2.set_ylabel("Avg Departure Delay (min)", color="#2b5c8f")
    ax2_t.set_ylabel("Cancellation Rate (%)", color="#de2d26")
    ax2.set_title("Wind Speed vs Departure Delay & Cancellations")
    fig.tight_layout()
    _save(fig, "05_weather_vs_delay.png")
    return summary


def plot_rebooking(rebook: pd.DataFrame) -> None:
    if rebook.empty:
        return
    top = rebook[rebook.recommended_rank == 1]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 4.8))
    for dtype, grp in top.groupby("disruption_type"):
        ax1.hist(grp.time_saved_min.clip(-120, 750), bins=35, alpha=0.65, label=f"{dtype} (n={len(grp):,})")
    ax1.axvline(0, color="#222", linestyle="--")
    ax1.set_xlabel("Estimated Time Saved vs Waiting on Original Flight (min)")
    ax1.set_ylabel("Disrupted Flights")
    ax1.set_title("A* Rank-1 Rebooking Time Saved Distribution")
    ax1.legend()

    legs = rebook.groupby(["recommended_rank", "num_legs"]).size().unstack(fill_value=0)
    legs.plot(kind="bar", stacked=True, ax=ax2, colormap="Blues")
    ax2.set_xlabel("Recommended Rank (1 = best A* itinerary)")
    ax2.set_ylabel("Recommendations")
    ax2.set_title("Alternate Itineraries by Rank and Number of Flight Legs")
    ax2.legend(title="Legs")
    fig.tight_layout()
    _save(fig, "06_astar_rebooking_impact.png")


def write_summary(s, airlines, hotspots, monthly, wx_summary, rebook) -> None:
    op = s[~s.cancelled & ~s.diverted]
    cause_sum = op[CAUSES].sum()
    wx_share = 100 * cause_sum["weather_delay"] / max(cause_sum.sum(), 1)
    top = rebook[rebook.recommended_rank == 1] if len(rebook) else pd.DataFrame()
    mean_saved = top.loc[top.is_beneficial, "time_saved_min"].mean() if len(top) else 0.0

    kpi = pd.DataFrame([
        ("Total Staged Flights", f"{len(s):,}"),
        ("On-Time Arrival Rate (<15 min)", f"{100 * op.is_on_time.mean():.2f}%"),
        ("Average Arrival Delay (operated)", f"{op.arr_delay.mean():.2f} min"),
        ("Cancellation Rate", f"{100 * s.cancelled.mean():.2f}%"),
        ("Weather Delay Share (direct NOAA/BTS)", f"{wx_share:.2f}%"),
        ("Mean Time Saved via A* Rebooking (beneficial rank-1)", f"{mean_saved:.1f} min"),
    ], columns=["KPI", "Value"])

    text = "\n\n".join([
        "# Exploratory Data Analysis Summary",
        "## Headline Warehouse & Power BI KPIs",
        md_table(kpi),
        "## Delays by Airline",
        md_table(airlines[["airline_code", "airline_name", "flights", "on_time_rate", "cancel_rate",
                           "arr_delay", "weather_delay"]].round(3)),
        "## Top 10 Delay Hotspot Airports",
        md_table(hotspots[["origin", "airport_name", "city", "state", "departures", "avg_dep_delay",
                           "cancel_rate", "wx_disrupted"]].head(10).round(3)),
        "## Monthly Seasonality",
        md_table(monthly.round(3)),
        "## Weather Severity vs Flight Performance",
        md_table(wx_summary.round(3)),
    ])
    config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (config.REPORTS_DIR / "eda_summary.md").write_text(text, encoding="utf-8")
    log.info("report  %s", config.REPORTS_DIR / "eda_summary.md")


def run() -> None:
    with timed(log, "Exploratory Data Analysis"):
        sns.set_theme(style="whitegrid")
        s = load_flights_weather()
        airports = read_parquet(config.STAGING_DIR / "stg_airports.parquet")
        rebook = read_parquet(config.MARTS_DIR / "fact_rebooking_routes.parquet")
        airlines = plot_by_airline(s)
        hotspots = plot_airport_hotspots(s, airports)
        monthly = plot_monthly_and_heatmap(s)
        plot_delay_causes(s)
        wx_summary = plot_weather_impact(s)
        plot_rebooking(rebook)
        write_summary(s, airlines, hotspots, monthly, wx_summary, rebook)
