"""Simulate order exports from two systems that disagree on layout, dates and units.

The data is synthetic. The ERP export uses ISO dates and units; the legacy export uses
day/month/year dates and cases. A small share of rows is damaged on purpose so the
pipeline has something to catch.
"""
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
WEEKS = pd.date_range("2023-01-02", periods=156, freq="W-MON")
CATEGORIES = ["Filters", "Fasteners", "Seals", "Lubricants"]
WAREHOUSES = pd.DataFrame({"warehouse_id": ["W1", "W2", "W3"],
                           "warehouse_name": ["Central", "Coastal", "Northern"],
                           "source_system": ["ERP", "ERP", "Legacy"]})


def make_products(rng, n=40):
    return pd.DataFrame({
        "sku": [f"SKU-{i:03d}" for i in range(1, n + 1)],
        "category": rng.choice(CATEGORIES, n),
        "unit_cost": rng.uniform(2, 60, n).round(2),
        "case_pack": rng.choice([6, 12, 24], n),
        "lead_time_weeks": rng.integers(1, 7, n),
    })


def make_demand(rng, products):
    """Weekly demand with trend, yearly seasonality, promotions and noise."""
    promo = pd.DataFrame(rng.random((len(WEEKS) + 8, len(products))) < 0.06)
    t = np.arange(len(WEEKS))
    frames = []
    for i, p in products.iterrows():
        phase, amplitude = rng.uniform(0, 2 * np.pi), rng.uniform(0.05, 0.45)
        trend, lift = rng.normal(0.0012, 0.0015), rng.uniform(1.3, 1.9)
        base = rng.lognormal(3.9, 0.5)
        for warehouse, share in zip(WAREHOUSES["warehouse_id"], (1.0, 0.7, 0.45)):
            mean = (base * share * np.exp(trend * t + amplitude * np.sin(2 * np.pi * t / 52.18 + phase))
                    * np.where(promo[i][:len(WEEKS)], lift, 1))
            units = rng.negative_binomial(18, 18 / (18 + mean))
            frames.append(pd.DataFrame({"sku": p["sku"], "warehouse_id": warehouse,
                                        "week": WEEKS, "units": units}))
    calendar = pd.DataFrame(
        [(products["sku"][c], WEEKS[0] + pd.Timedelta(weeks=w))
         for w, c in zip(*np.nonzero(promo.to_numpy()))], columns=["sku", "week_start"])
    return pd.concat(frames, ignore_index=True), calendar


def to_orders(rng, demand):
    """Split each week's units over one to three order lines on weekdays."""
    demand = demand[demand["units"] > 0]
    parts = np.minimum(rng.integers(1, 4, len(demand)), demand["units"])
    rows = demand.loc[demand.index.repeat(parts)].copy()
    line = rows.groupby(level=0).cumcount()
    count = parts.loc[rows.index].to_numpy()
    rows["quantity"] = rows["units"] // count + (line.to_numpy() < rows["units"] % count)
    rows["order_date"] = rows["week"] + pd.to_timedelta(rng.integers(0, 5, len(rows)), unit="D")
    rows = rows.sort_values("order_date", kind="stable").reset_index(drop=True)
    rows.insert(0, "order_line_id", [f"L{i:07d}" for i in range(1, len(rows) + 1)])
    return rows[["order_line_id", "order_date", "warehouse_id", "sku", "quantity"]]


def damage(rng, frame, quantity, date, sku):
    """Break about 1.5% of rows: missing, negative, unparseable, unknown or repeated."""
    frame = frame.astype({quantity: object, date: object})
    picked = np.array_split(rng.choice(len(frame), int(len(frame) * 0.015), replace=False), 5)
    frame.iloc[picked[0], frame.columns.get_loc(quantity)] = None
    frame.iloc[picked[1], frame.columns.get_loc(quantity)] *= -1
    frame.iloc[picked[2], frame.columns.get_loc(date)] = "not recorded"
    frame.iloc[picked[3], frame.columns.get_loc(sku)] = "SKU-999"
    return pd.concat([frame, frame.iloc[picked[4]]], ignore_index=True)


def generate(data_dir=DATA_DIR, seed=42):
    rng = np.random.default_rng(seed)
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    products = make_products(rng)
    demand, promotions = make_demand(rng, products)
    orders = to_orders(rng, demand)

    erp = orders[orders["warehouse_id"] != "W3"].copy()
    erp["order_date"] = erp["order_date"].dt.strftime("%Y-%m-%d")
    damage(rng, erp, "quantity", "order_date", "sku").to_csv(
        data_dir / "erp_orders.csv", index=False)

    # The legacy system ships whole cases only, so its quantities are rounded up to cases.
    old = orders[orders["warehouse_id"] == "W3"].merge(products[["sku", "case_pack"]], on="sku")
    legacy = pd.DataFrame({
        "LineNo": old["order_line_id"], "Dt": old["order_date"].dt.strftime("%d/%m/%Y"),
        "Item": old["sku"].str.lower().str.replace("-", " "),
        "Cases": np.ceil(old["quantity"] / old["case_pack"]).astype(int)})
    damage(rng, legacy, "Cases", "Dt", "Item").to_csv(data_dir / "legacy_orders.csv", index=False)

    recent = demand[demand["week"] >= WEEKS[-8]].groupby(["sku", "warehouse_id"])["units"].mean()
    stock = recent.reset_index().merge(products[["sku", "lead_time_weeks"]], on="sku")
    cover = rng.uniform(0.4, 2.0, len(stock)) * (stock["lead_time_weeks"] + 1)
    stock["on_hand"] = (stock["units"] * cover).round().astype(int)
    stock["on_order"] = np.where(rng.random(len(stock)) < 0.3, (stock["units"] * 2).round(), 0).astype(int)
    stock[["sku", "warehouse_id", "on_hand", "on_order"]].to_csv(data_dir / "stock.csv", index=False)

    products.to_csv(data_dir / "products.csv", index=False)
    WAREHOUSES.to_csv(data_dir / "warehouses.csv", index=False)
    promotions.to_csv(data_dir / "promotions.csv", index=False)
    return data_dir


if __name__ == "__main__":
    print(f"Wrote data to {generate()}")
