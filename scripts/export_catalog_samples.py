"""Add / refresh the "Sample Output" column of the catalog workbook from live answers.

    cd backend
    python ../scripts/export_catalog_samples.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import openpyxl  # noqa: E402
from openpyxl.styles import Alignment, Font  # noqa: E402

from app.fmt import inr  # noqa: E402
from app.queries.base import as_of_date  # noqa: E402
from app.queries.registry import execute, questions  # noqa: E402
from app.security import DEMO_USERS  # noqa: E402

BOOK = ROOT / "docs" / "Flight_Deck_Business_Question_Catalog_IMPLEMENTED.xlsx"


def kpi_text(k):
    v, f = k["value"], k["fmt"]
    if f.startswith("inr"):
        s = inr(v)
    elif f.startswith("pct"):
        s = f"{v:+.1f}%" if f == "pct_signed" else f"{v:.1f}%"
    elif f == "days":
        s = f"{v:.0f} days"
    else:
        s = f"{v:,.0f}"
    return f"{k['label']}: {s}"


def sample(qid):
    r = execute(qid, {}, DEMO_USERS["ceo"])
    lines = [r["headline"], "KPIs – " + "; ".join(kpi_text(k) for k in r["kpis"])]
    if r.get("insights"):
        lines.append("Insight – " + r["insights"][0]["text"])
    lines.append(f"Chart: {r['chart']['type'] if r.get('chart') else 'none'}; table: {len(r['table']['rows'])} rows; "
                 f"drilldowns: {', '.join(f['label'] for f in r.get('follow_ups', []))}")
    return "\n".join(lines)


def main():
    wb = openpyxl.load_workbook(BOOK)
    qs = questions()
    for sheet in ("Sales", "Revenue", "Billing"):
        ws = wb[sheet]
        header_row = next(r for r in range(1, 10) if ws.cell(r, 1).value == "Question ID")
        for r in range(1, header_row):  # tidy a header written to the wrong row by an earlier version
            for c in ws[r]:
                if c.value and str(c.value).startswith("Sample Output"):
                    c.value = None
        col = None
        for c in ws[header_row]:
            if c.value and str(c.value).startswith("Sample Output"):
                col = c.column
        if col is None:
            col = ws.max_column + 1
        hdr = ws.cell(header_row, col, f"Sample Output (synthetic data, as of {as_of_date():%d %b %Y})")
        hdr.font = Font(bold=True)
        hdr.alignment = Alignment(wrap_text=True, vertical="top")
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = 70
        for row in ws.iter_rows(min_row=header_row + 1):
            qid = row[0].value
            if qid in qs:
                c = ws.cell(row[0].row, col, sample(qid))
                c.alignment = Alignment(wrap_text=True, vertical="top")
                ws.row_dimensions[row[0].row].height = 120
    wb.save(BOOK)
    print("updated", BOOK)


if __name__ == "__main__":
    main()
