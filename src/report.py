"""Run the pipeline end to end: load, backtest, forecast, plan orders and write reports."""
import json
from pathlib import Path

import matplotlib.pyplot as plt

from src.etl import build_warehouse, quality_report
from src.forecast import backtest, forecast_next, holdout_accuracy, select_methods
from src.planning import plan_orders, write_workbook

REPORTS = Path(__file__).resolve().parents[1] / "reports"
INK, MUTED, GRID, BLUE, ORANGE = "#191919", "#666666", "#e6e6e6", "#257de0", "#f47230"
METHOD_NAMES = {"selected": "Best method per series", "regression": "Poisson regression",
                "moving_average": "8-week moving average", "seasonal_naive": "Same week last year"}
plt.switch_backend("Agg")
plt.rcParams.update({
    "font.size": 10, "text.color": INK, "axes.edgecolor": GRID, "axes.labelcolor": MUTED,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False,
    "axes.spines.right": False, "axes.spines.left": False, "grid.color": GRID,
    "axes.axisbelow": True, "axes.titlelocation": "left", "axes.titleweight": "bold",
    "axes.titlesize": 12, "axes.titlepad": 12, "figure.dpi": 150, "savefig.bbox": "tight",
})


def plot_accuracy(accuracy):
    fig, ax = plt.subplots(figsize=(7, 2.8))
    bars = ax.barh(accuracy["method"].map(METHOD_NAMES), accuracy["wape"], height=0.45, color=BLUE)
    ax.bar_label(bars, [f"{v:.1%}" for v in accuracy["wape"]], padding=4, color=INK)
    ax.invert_yaxis()
    ax.set_xticks([])
    ax.spines["bottom"].set_visible(False)
    ax.tick_params(length=0, labelcolor=INK)
    ax.set_title("Forecast error on the held-out 8 weeks (WAPE, lower is better)")
    fig.savefig(REPORTS / "forecast_accuracy.png")


def plot_total_forecast(weekly, forecast):
    history = weekly.groupby("week_start")["units"].sum().tail(78)
    ahead = forecast.groupby("week_start")["forecast"].sum()
    fig, ax = plt.subplots(figsize=(9, 3.4))
    ax.plot(history.index, history, color=BLUE, lw=2, label="Actual demand")
    ax.plot(ahead.index, ahead, color=ORANGE, lw=2, label="Forecast, next 8 weeks")
    ax.set_ylim(0)
    ax.grid(True, axis="y")
    ax.yaxis.set_major_formatter("{x:,.0f}")
    ax.tick_params(length=0)
    ax.legend(frameon=False, loc="lower left", ncols=2)
    ax.set_title("Weekly units, all products and warehouses")
    fig.savefig(REPORTS / "demand_forecast.png")


def main():
    REPORTS.mkdir(exist_ok=True)
    con = build_warehouse()
    quality = quality_report(con)
    weekly = con.execute("SELECT * FROM mart_weekly_demand").df()
    results = backtest(weekly)
    chosen = select_methods(results)
    accuracy = holdout_accuracy(results, chosen)
    forecast, rmse = forecast_next(weekly, con.table("raw_promotions").df(), chosen, results)
    plan = plan_orders(forecast, rmse, con.table("raw_stock").df(), con.table("raw_products").df())

    tables = {"rejected_rows": quality, "forecast_accuracy": accuracy, "order_plan": plan}
    for name, frame in tables.items():
        frame.to_csv(REPORTS / f"{name}.csv", index=False, float_format="%.4f")
    write_workbook(plan, accuracy, REPORTS / "order_plan.xlsx")
    plot_accuracy(accuracy)
    plot_total_forecast(weekly, forecast)
    summary = {
        "rows_loaded": con.execute("SELECT COUNT(*) FROM fact_demand").fetchone()[0],
        "rows_rejected": int(quality["rows_rejected"].sum()),
        "series": len(chosen),
        "methods_chosen": {k: int(v) for k, v in chosen["chosen_method"].value_counts().items()},
        "holdout_wape": {r.method: round(float(r.wape), 4) for r in accuracy.itertuples()},
        "series_to_order": int((plan["order_units"] > 0).sum()),
        "order_cost": round(float(plan["order_cost"].sum()), 2),
    }
    (REPORTS / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(quality.to_string(index=False))
    print(accuracy.to_string(index=False, float_format="%.4f"))


if __name__ == "__main__":
    main()
