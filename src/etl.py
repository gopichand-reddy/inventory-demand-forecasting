"""Extract the CSV exports, validate them and load the star schema."""
from pathlib import Path

import duckdb

from src.generate_data import DATA_DIR, generate

SQL_DIR = Path(__file__).resolve().parents[1] / "sql"
SOURCES = ("erp_orders", "legacy_orders", "products", "warehouses", "promotions", "stock")
TEXT_ONLY = {"erp_orders", "legacy_orders"}


def build_warehouse(data_dir=DATA_DIR, database=":memory:"):
    data_dir = Path(data_dir)
    if not all((data_dir / f"{s}.csv").exists() for s in SOURCES):
        generate(data_dir)
    con = duckdb.connect(database)
    for source in SOURCES:
        path = (data_dir / f"{source}.csv").as_posix().replace("'", "''")
        option = ", all_varchar = true" if source in TEXT_ONLY else ""
        con.execute(f"CREATE TABLE raw_{source} AS SELECT * FROM read_csv('{path}'{option})")
    for script in ("01_staging.sql", "02_star_schema.sql"):
        con.execute((SQL_DIR / script).read_text(encoding="utf-8"))
    check_load(con)
    return con


def check_load(con):
    """Stop the pipeline if any row or unit went missing between source and fact table."""
    def one(query):
        return con.execute(query).fetchone()[0]

    raw = one("SELECT (SELECT COUNT(*) FROM raw_erp_orders) + (SELECT COUNT(*) FROM raw_legacy_orders)")
    loaded = one("SELECT COUNT(*) FROM fact_demand")
    rejected = one("SELECT COUNT(*) FROM quarantine_orders")
    if raw != loaded + rejected:
        raise ValueError(f"Row count mismatch: {raw} read, {loaded} loaded, {rejected} rejected")

    staged_units = one("""SELECT SUM(quantity_reported * units_per_quantity)
                          FROM checked_orders WHERE rejection_reason IS NULL""")
    fact_units = one("SELECT SUM(units) FROM fact_demand")
    mart_units = one("SELECT SUM(units) FROM mart_weekly_demand")
    if not staged_units == fact_units == mart_units:
        raise ValueError(f"Unit mismatch: {staged_units} staged, {fact_units} in fact, "
                         f"{mart_units} in mart")


def quality_report(con):
    return con.execute("""
        SELECT source_system, rejection_reason, COUNT(*) AS rows_rejected
        FROM quarantine_orders GROUP BY ALL ORDER BY source_system, rows_rejected DESC, 2""").df()


if __name__ == "__main__":
    warehouse = build_warehouse()
    print(quality_report(warehouse).to_string(index=False))
    print("Rows loaded:", warehouse.execute("SELECT COUNT(*) FROM fact_demand").fetchone()[0])
