"""Compare forecasting methods with a rolling backtest and pick one per product and warehouse."""
import numpy as np
import pandas as pd
from sklearn.linear_model import PoissonRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

HORIZON = 8
SELECTION_FOLDS = 3
SEASON = 52


def seasonal_naive(units, promo, future_promo):
    return units[-SEASON:][:len(future_promo)].astype(float)


def moving_average(units, promo, future_promo):
    return np.full(len(future_promo), units[-8:].mean())


def _features(t, promo):
    angle = 2 * np.pi * t / 52.18
    return np.column_stack([t, np.sin(angle), np.cos(angle), promo])


def regression(units, promo, future_promo):
    """Poisson regression on trend, yearly seasonality and the promotion calendar."""
    n, h = len(units), len(future_promo)
    model = make_pipeline(StandardScaler(), PoissonRegressor(alpha=0.01, max_iter=500))
    model.fit(_features(np.arange(n), promo), units)
    return model.predict(_features(np.arange(n, n + h), future_promo))


METHODS = {"seasonal_naive": seasonal_naive, "moving_average": moving_average,
           "regression": regression}


def backtest(weekly):
    """Forecast four consecutive 8-week windows using only the data before each one.

    Folds 0 to 2 choose the method. Fold 3, the most recent, is held out to report accuracy.
    """
    rows = []
    for (sku, warehouse), g in weekly.groupby(["sku", "warehouse_id"]):
        g = g.sort_values("week_start")
        units, promo = g["units"].to_numpy(), g["on_promotion"].to_numpy()
        for fold in range(SELECTION_FOLDS + 1):
            cut = len(units) - HORIZON * (SELECTION_FOLDS + 1 - fold)
            window = slice(cut, cut + HORIZON)
            for name, method in METHODS.items():
                rows.append(pd.DataFrame({
                    "sku": sku, "warehouse_id": warehouse, "fold": fold, "method": name,
                    "week_start": g["week_start"].to_numpy()[window], "actual": units[window],
                    "forecast": method(units[:cut], promo[:cut], promo[window])}))
    out = pd.concat(rows, ignore_index=True)
    out["error"] = out["forecast"] - out["actual"]
    return out


def select_methods(results):
    """Pick the method with the lowest absolute error on the selection folds."""
    error = (results[results["fold"] < SELECTION_FOLDS].assign(abs_error=lambda d: d["error"].abs())
             .groupby(["sku", "warehouse_id", "method"])["abs_error"].sum().unstack())
    return error.idxmin(axis=1).rename("chosen_method").reset_index()


def holdout_accuracy(results, chosen):
    """WAPE and bias on the held-out fold, for each method and for the per-series choice."""
    holdout = results[results["fold"] == SELECTION_FOLDS]
    picked = holdout.merge(chosen, on=["sku", "warehouse_id"])
    picked = picked[picked["method"] == picked["chosen_method"]].assign(method="selected")
    both = pd.concat([holdout, picked[holdout.columns]])
    return both.groupby("method").apply(lambda g: pd.Series({
        "wape": g["error"].abs().sum() / g["actual"].sum(),
        "bias": g["error"].sum() / g["actual"].sum()}), include_groups=False
    ).sort_values("wape").reset_index()


def forecast_next(weekly, promotions, chosen, results):
    """Forecast the next 8 weeks and attach each series' typical weekly error."""
    last = weekly["week_start"].max()
    future = pd.date_range(last + pd.Timedelta(weeks=1), periods=HORIZON, freq="W-MON")
    planned = set(zip(promotions["sku"], pd.to_datetime(promotions["week_start"])))
    fitted = results.merge(chosen, on=["sku", "warehouse_id"])
    fitted = fitted[fitted["method"] == fitted["chosen_method"]]
    rmse = fitted.groupby(["sku", "warehouse_id"])["error"].apply(
        lambda e: float(np.sqrt((e ** 2).mean()))).rename("weekly_rmse").reset_index()

    method_for = chosen.set_index(["sku", "warehouse_id"])["chosen_method"]
    rows = []
    for (sku, warehouse), g in weekly.groupby(["sku", "warehouse_id"]):
        g = g.sort_values("week_start")
        promo = np.array([int((sku, w) in planned) for w in future])
        values = METHODS[method_for[sku, warehouse]](
            g["units"].to_numpy(), g["on_promotion"].to_numpy(), promo)
        rows.append(pd.DataFrame({"sku": sku, "warehouse_id": warehouse,
                                  "week_start": future, "forecast": values}))
    return pd.concat(rows, ignore_index=True), rmse
