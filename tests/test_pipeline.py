import numpy as np
import pandas as pd
import pytest
from openpyxl import load_workbook

from src import forecast as fc
from src.etl import build_warehouse, check_load, quality_report
from src.generate_data import generate
from src.planning import plan_orders, write_workbook


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    return build_warehouse(generate(tmp_path_factory.mktemp("data"), seed=7))


def test_every_kind_of_damage_is_quarantined_in_both_sources(con):
    found = quality_report(con).groupby("source_system")["rejection_reason"].agg(set)
    expected = {"duplicate line", "unreadable date", "missing quantity",
                "non-positive quantity", "unknown product"}
    assert found["ERP"] == found["Legacy"] == expected


def test_load_check_fails_when_fact_rows_disappear(tmp_path):
    broken = build_warehouse(generate(tmp_path, seed=3))
    broken.execute("DELETE FROM fact_demand WHERE order_line_id = "
                   "(SELECT MIN(order_line_id) FROM fact_demand)")
    with pytest.raises(ValueError, match="Row count mismatch"):
        check_load(broken)


def test_legacy_dates_and_cases_are_converted(con):
    row = con.execute("""
        SELECT l.Dt, l.Cases::INT, d.full_date, f.units, p.case_pack
        FROM raw_legacy_orders l
        JOIN fact_demand f ON f.order_line_id = l.LineNo
        JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key AND w.warehouse_id = 'W3'
        JOIN dim_date d USING (date_key) JOIN dim_product p USING (product_key)
        WHERE l.Dt LIKE '05/__/____' LIMIT 1""").fetchone()
    assert pd.Timestamp(row[2]) == pd.to_datetime(row[0], format="%d/%m/%Y")
    assert row[3] == row[1] * row[4]


def test_weekly_mart_has_no_gaps(con):
    weekly = con.execute("SELECT * FROM mart_weekly_demand").df()
    assert len(weekly) == 40 * 3 * weekly["week_start"].nunique()
    assert not weekly.duplicated(["sku", "warehouse_id", "week_start"]).any()


def series(units):
    weeks = pd.date_range("2022-01-03", periods=len(units), freq="W-MON")
    return pd.DataFrame({"sku": "A", "warehouse_id": "W1", "week_start": weeks,
                         "units": units, "on_promotion": 0})


def test_backtest_never_sees_the_future():
    """Changing the last window must not change any forecast, only the actuals."""
    units = np.random.default_rng(0).poisson(50, 140)
    changed = units.copy()
    changed[-fc.HORIZON:] = 9999
    before, after = fc.backtest(series(units)), fc.backtest(series(changed))
    np.testing.assert_allclose(before["forecast"], after["forecast"])


def test_method_choice_ignores_the_holdout_fold():
    results = fc.backtest(series(np.random.default_rng(1).poisson(50, 140)))
    chosen = fc.select_methods(results)
    results.loc[results["fold"] == fc.SELECTION_FOLDS, "error"] = 1e6
    pd.testing.assert_frame_equal(chosen, fc.select_methods(results))


def test_regression_recovers_a_seasonal_pattern():
    t = np.arange(148)
    truth = 60 * np.exp(0.4 * np.sin(2 * np.pi * t / 52.18))
    out = fc.regression(np.round(truth[:140]), np.zeros(140), np.zeros(8))
    np.testing.assert_allclose(out, truth[140:], rtol=0.06)


def example_plan(on_hand):
    keys = {"sku": ["A"], "warehouse_id": ["W1"]}
    return plan_orders(
        pd.DataFrame({**keys, "forecast": [100.0]}), pd.DataFrame({**keys, "weekly_rmse": [20.0]}),
        pd.DataFrame({**keys, "on_hand": [on_hand], "on_order": [50]}),
        pd.DataFrame({"sku": ["A"], "unit_cost": [2.0], "case_pack": [12], "lead_time_weeks": [3]}))


def test_order_quantity_on_a_hand_worked_example():
    # 4 weeks x 100 + 1.645 x 20 x 2 = 465.8 target; less 150 available = 315.8; 27 cases of 12.
    plan = example_plan(on_hand=100).iloc[0]
    assert plan["target_stock"] == pytest.approx(465.8, abs=0.05)
    assert plan["order_units"] == 324 and plan["order_cost"] == 648


def test_nothing_is_ordered_when_stock_is_sufficient():
    assert example_plan(on_hand=1000)["order_units"].iloc[0] == 0


def test_workbook_uses_live_formulas(tmp_path):
    accuracy = pd.DataFrame({"method": ["regression"], "wape": [0.2], "bias": [0.01]})
    write_workbook(example_plan(100), accuracy, tmp_path / "plan.xlsx")
    book = load_workbook(tmp_path / "plan.xlsx")
    assert book["Order plan"]["L2"].value.startswith("=ROUNDUP")
    assert book["Summary"]["B7"].value.startswith("=SUM")
