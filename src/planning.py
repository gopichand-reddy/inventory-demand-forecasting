"""Turn forecasts into reorder quantities, in Python and as a live Excel workbook."""
import numpy as np
from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from scipy.stats import norm

SERVICE_LEVEL = 0.95
REVIEW_WEEKS = 1


def plan_orders(forecast, rmse, stock, products, service_level=SERVICE_LEVEL,
                review_weeks=REVIEW_WEEKS):
    """Order up to expected demand plus safety stock over lead time and review period."""
    average = (forecast.groupby(["sku", "warehouse_id"])["forecast"].mean()
               .rename("weekly_forecast").reset_index())
    plan = (average.merge(rmse, on=["sku", "warehouse_id"])
            .merge(stock, on=["sku", "warehouse_id"])
            .merge(products[["sku", "unit_cost", "case_pack", "lead_time_weeks"]], on="sku"))
    # Match the rounding shown in the workbook so both give the same quantities.
    plan[["weekly_forecast", "weekly_rmse"]] = plan[["weekly_forecast", "weekly_rmse"]].round(2)
    weeks = plan["lead_time_weeks"] + review_weeks
    plan["safety_stock"] = norm.ppf(service_level) * plan["weekly_rmse"] * np.sqrt(weeks)
    plan["target_stock"] = plan["weekly_forecast"] * weeks + plan["safety_stock"]
    short = (plan["target_stock"] - plan["on_hand"] - plan["on_order"]).clip(lower=0)
    plan["order_units"] = (np.ceil(short / plan["case_pack"]) * plan["case_pack"]).astype(int)
    plan["order_cost"] = plan["order_units"] * plan["unit_cost"]
    return plan


INPUTS = ["sku", "warehouse_id", "weekly_forecast", "weekly_rmse", "lead_time_weeks",
          "on_hand", "on_order", "case_pack", "unit_cost"]
HEADERS = ["SKU", "Warehouse", "Weekly forecast", "Weekly error (RMSE)", "Lead time (weeks)",
           "On hand", "On order", "Case pack", "Unit cost", "Safety stock", "Target stock",
           "Order units", "Order cost"]


def write_workbook(plan, accuracy, path):
    """Planners can change the yellow cells and every order quantity updates."""
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    sheet = book.create_sheet("Order plan")
    bold, header = Font(bold=True), PatternFill("solid", fgColor="DCE9FA")
    entry = PatternFill("solid", fgColor="FFF4CC")
    last = len(plan) + 1

    summary["A1"] = "Inventory order plan"
    summary["A1"].font = Font(bold=True, size=14)
    summary["A2"] = "Synthetic data. Change the yellow cells to test other policies."
    rows = [("Service level", SERVICE_LEVEL, "0.0%"),
            ("Review period (weeks)", REVIEW_WEEKS, "0"),
            ("Products to order", f"=COUNTIF('Order plan'!L2:L{last},\">0\")", "0"),
            ("Total order cost", f"=SUM('Order plan'!M2:M{last})", "$#,##0"),
            ("Safety stock (units)", f"=SUM('Order plan'!J2:J{last})", "#,##0")]
    for r, (label, value, fmt) in enumerate(rows, start=4):
        summary.cell(r, 1, label)
        summary.cell(r, 2, value).number_format = fmt
    summary["B4"].fill = summary["B5"].fill = entry
    summary["A10"], summary["B10"], summary["C10"] = "Order cost by warehouse", "Cost", "Share"
    for r, warehouse in enumerate(sorted(plan["warehouse_id"].unique()), start=11):
        summary.cell(r, 1, warehouse)
        summary.cell(r, 2, f"=SUMIF('Order plan'!B2:B{last},A{r},'Order plan'!M2:M{last})"
                     ).number_format = "$#,##0"
        summary.cell(r, 3, f'=IF($B$7=0,"",B{r}/$B$7)').number_format = "0%"
    summary["A16"], summary["B16"], summary["C16"] = "Holdout accuracy by method", "WAPE", "Bias"
    for r, row in enumerate(accuracy.itertuples(), start=17):
        summary.cell(r, 1, row.method.replace("_", " ").capitalize())
        summary.cell(r, 2, float(row.wape)).number_format = "0.0%"
        summary.cell(r, 3, float(row.bias)).number_format = "0.0%"
    for cell in (*summary[10][:3], *summary[16][:3]):
        cell.font, cell.fill = bold, header
    summary.column_dimensions["A"].width = 32
    summary.column_dimensions["B"].width = summary.column_dimensions["C"].width = 14

    sheet.append(HEADERS)
    for r, record in enumerate(plan[INPUTS].itertuples(index=False), start=2):
        sheet.append([v.item() if hasattr(v, "item") else v for v in record] + [
            f"=NORMSINV(Summary!$B$4)*D{r}*SQRT(E{r}+Summary!$B$5)",
            f"=C{r}*(E{r}+Summary!$B$5)+J{r}",
            f"=ROUNDUP(MAX(0,K{r}-F{r}-G{r})/H{r},0)*H{r}",
            f"=L{r}*I{r}"])
    formats = {"C": "0.0", "D": "0.0", "I": "$0.00", "J": "0", "K": "0", "L": "0", "M": "$#,##0"}
    for column, fmt in formats.items():
        for cell in sheet[column][1:]:
            cell.number_format = fmt
    for cell in sheet[1]:
        cell.font, cell.fill = bold, header
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for i in range(1, len(HEADERS) + 1):
        sheet.column_dimensions[get_column_letter(i)].width = 12
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = f"A1:M{last}"
    sheet.conditional_formatting.add(
        f"L2:L{last}", FormulaRule(formula=["$L2>0"], font=Font(bold=True)))
    book.save(path)
