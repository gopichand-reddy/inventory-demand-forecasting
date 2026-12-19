# Inventory demand forecasting: ETL, star schema and order planning

Pipeline that combines order exports from two systems, checks them, forecasts weekly demand for 40 products in 3 warehouses, and produces an Excel order plan. Built with SQL (DuckDB), Python and Excel.

> All data is synthetic, including the damaged rows the pipeline is designed to catch.

![Demand forecast](reports/demand_forecast.png)

## Results

- **37,047 order lines loaded and 562 quarantined**, each with a reason. The load stops if any row or unit is unaccounted for.
- **Poisson regression had the lowest error** on the 8 held-out weeks: 22.6% WAPE, against 34.2% for repeating last year and 30.4% for an 8-week average.
- **Choosing a method per product did not help.** It scored 23.0%, slightly worse than using regression everywhere. The order plan still uses the per-product choice; switching to regression everywhere would be simpler.
- **61 of 120 product and warehouse combinations need an order**, costing $182,057 at a 95% service level.

![Forecast accuracy](reports/forecast_accuracy.png)

## How it works

```mermaid
flowchart LR
    A[ERP export] --> C[Staging and checks]
    B[Legacy export] --> C
    C -->|bad rows| Q[Quarantine]
    C --> S[Star schema]
    S --> F[Backtest and forecast]
    F --> X[Excel order plan]
```

| Path | Purpose |
|---|---|
| `sql/01_staging.sql` | Aligns dates, product codes and units; gives each bad row a reason |
| `sql/02_star_schema.sql` | Fact and dimension tables with keys and constraints |
| `src/etl.py` | Runs the load and reconciles rows and units |
| `src/forecast.py` | Rolling backtest, method choice, 8-week forecast |
| `src/planning.py` | Safety stock, order quantities, Excel workbook |

[`reports/order_plan.xlsx`](reports/order_plan.xlsx) uses live formulas: change the service level or review period and every order updates. If Excel opens it in Protected View, choose Enable Editing to calculate the values.

## Run it

```bash
pip install -r requirements.txt
python -m src.report      # runs the pipeline and writes reports/
python -m pytest          # runs the tests
```

## Method notes

- Each backtest forecast uses only data from before its window. Three windows choose the method; the fourth, most recent one measures accuracy.
- Safety stock assumes independent weekly errors that are roughly normal, and lead times that do not vary.
- The legacy system records whole cases, so its demand is rounded up to the case size.
