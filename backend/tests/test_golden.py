"""Numeric correctness: every catalog answer must equal an independently written reference
query (plain SQL, written separately from app/queries/handlers.py). Target: 100 % match.

Reference SQL deliberately avoids the app's helper functions, so a bug in the shared query code
would show up here as a mismatch."""
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.db import engine
from app.queries.base import as_of_date
from app.queries.registry import execute
from app.security import DEMO_USERS

CEO = DEMO_USERS["ceo"]


def ref(sql: str, **p) -> float:
    with engine.connect() as c:
        v = c.execute(text(sql), p).scalar()
    return float(v or 0)


def kpi(qid: str, label_part: str, params=None, user=CEO) -> float:
    r = execute(qid, params or {}, user)
    for k in r["kpis"]:
        if label_part.lower() in k["label"].lower():
            return float(k["value"])
    raise AssertionError(f"{qid}: no KPI containing '{label_part}' in {[k['label'] for k in r['kpis']]}")


@pytest.fixture(scope="module")
def d():
    a = as_of_date()
    # Fiscal quarter boundaries computed here independently (Apr-Mar fiscal year)
    qs_month = ((a.month - 4) % 12) // 3 * 3 + 4
    qs = date(a.year if qs_month <= a.month else a.year - 1, (qs_month - 1) % 12 + 1, 1)
    def shift(dt, m):
        y, mo = divmod(dt.month - 1 + m, 12)
        return date(dt.year + y, mo + 1, 1)
    qe = shift(qs, 3)
    pqs = shift(qs, -3)
    months_elapsed = (a.year - qs.year) * 12 + a.month - qs.month + 1
    fy = a.year + 1 if a.month >= 4 else a.year
    return {"as_of": a, "qs": qs, "qe": qe, "pqs": pqs, "pq_cmp_end": shift(pqs, months_elapsed),
            "me": months_elapsed, "fy": fy, "fq": (qs.month - 4) % 12 // 3 + 1, "fy_start": date(fy - 1, 4, 1),
            "shift": shift}


OUTSTANDING = "(i.amount_inr - COALESCE((SELECT SUM(p.amount_inr) FROM payments p WHERE p.invoice_id = i.id AND p.paid_date <= :a), 0))"


def test_sal001_pipeline(d):
    assert kpi("SAL-001", "pipeline value") == pytest.approx(ref("SELECT SUM(value_inr) FROM opportunities WHERE status='Open'"))


def test_sal002_commit(d):
    won = ref("SELECT SUM(value_inr) FROM opportunities WHERE status='Won' AND expected_close_date >= :s AND expected_close_date <= :a",
              s=d["qs"], a=d["as_of"])
    com = ref("SELECT SUM(value_inr) FROM opportunities WHERE status='Open' AND forecast_category='Committed' "
              "AND expected_close_date >= :s AND expected_close_date < :e", s=d["qs"], e=d["qe"])
    assert kpi("SAL-002", "total commit") == pytest.approx(won + com)


def test_sal003_value_at_risk(d):
    v = ref("""SELECT SUM(value_inr) FROM opportunities WHERE status='Open' AND (
               expected_close_date < :a OR :a - last_stage_change_date > 45 OR close_date_push_count >= 2
               OR (expected_close_date <= :a + 30 AND stage IN ('Qualification','Discovery')))""", a=d["as_of"])
    assert kpi("SAL-003", "value at risk") == pytest.approx(v)


def test_sal004_top10(d):
    v = ref("SELECT SUM(value_inr) FROM (SELECT value_inr FROM opportunities WHERE status='Open' ORDER BY value_inr DESC LIMIT 10) t")
    assert kpi("SAL-004", "top 10 value") == pytest.approx(v)


def test_sal005_previous_quarter_end(d):
    v = ref("SELECT SUM(total_value_inr) FROM pipeline_snapshots WHERE snapshot_date = :x", x=d["qs"] - timedelta(days=1))
    assert kpi("SAL-005", "end of") == pytest.approx(v)


def test_sal006_today_matches_live_pipeline(d):
    assert kpi("SAL-006", "pipeline today") == pytest.approx(ref("SELECT SUM(value_inr) FROM opportunities WHERE status='Open'"))


def test_rev001_quarter_revenue(d):
    v = ref("SELECT SUM(amount_inr) FROM revenue_entries WHERE recognized_month >= :s AND recognized_month <= :a", s=d["qs"], a=d["as_of"])
    assert kpi("REV-001", "revenue") == pytest.approx(v)


def test_rev002_company_target(d):
    v = ref("SELECT SUM(target_inr) FROM revenue_targets WHERE fiscal_year = :fy AND fiscal_quarter = :q", fy=d["fy"], q=d["fq"])
    assert kpi("REV-002", "company target") == pytest.approx(v)


def test_rev003_like_for_like_previous(d):
    v = ref("SELECT SUM(amount_inr) FROM revenue_entries WHERE recognized_month >= :s AND recognized_month < :e",
            s=d["pqs"], e=d["pq_cmp_end"])
    r = execute("REV-003", {}, CEO)
    assert float(r["kpis"][1]["value"]) == pytest.approx(v)


def test_rev004_twelve_month_total(d):
    start = d["shift"](d["as_of"].replace(day=1), -11)
    v = ref("SELECT SUM(amount_inr) FROM revenue_entries WHERE recognized_month >= :s AND recognized_month <= :a", s=start, a=d["as_of"])
    assert kpi("REV-004", "total, 12 months") == pytest.approx(v)


def test_rev005_top_bu_share(d):
    tot = ref("SELECT SUM(amount_inr) FROM revenue_entries WHERE recognized_month >= :s AND recognized_month <= :a", s=d["qs"], a=d["as_of"])
    top = ref("""SELECT MAX(v) FROM (SELECT SUM(amount_inr) v FROM revenue_entries WHERE recognized_month >= :s
                 AND recognized_month <= :a GROUP BY bu_id) t""", s=d["qs"], a=d["as_of"])
    assert kpi("REV-005", "#1") == pytest.approx(top / tot * 100)


def test_rev006_change(d):
    cur = ref("SELECT SUM(amount_inr) FROM revenue_entries WHERE recognized_month >= :s AND recognized_month <= :a", s=d["qs"], a=d["as_of"])
    prv = ref("SELECT SUM(amount_inr) FROM revenue_entries WHERE recognized_month >= :s AND recognized_month < :e",
              s=d["pqs"], e=d["pq_cmp_end"])
    assert kpi("REV-006", "change", user=CEO) == pytest.approx(cur - prv)


def test_bil001_pending(d):
    assert kpi("BIL-001", "pending billing") == pytest.approx(ref("SELECT SUM(amount_inr) FROM unbilled_work WHERE NOT is_billed"))


def test_bil002_total_overdue(d):
    v = ref(f"""SELECT SUM(o) FROM (SELECT {OUTSTANDING} o FROM invoices i WHERE i.invoice_date <= :a AND i.due_date < :a
                AND i.status <> 'Pending Approval') t WHERE o > 1""", a=d["as_of"])
    assert kpi("BIL-002", "total overdue") == pytest.approx(v)


def test_bil003_invoiced_this_fy(d):
    v = ref("SELECT SUM(amount_inr) FROM invoices WHERE invoice_date >= :s AND invoice_date <= :a", s=d["fy_start"], a=d["as_of"])
    assert kpi("BIL-003", "invoiced") == pytest.approx(v)


def test_bil004_overdue_today_equals_bil002(d):
    assert kpi("BIL-004", "overdue today") == pytest.approx(kpi("BIL-002", "total overdue"), rel=1e-9)


def test_bil005_over_90(d):
    v = ref(f"""SELECT SUM(o) FROM (SELECT {OUTSTANDING} o FROM invoices i WHERE i.invoice_date <= :a AND i.due_date < :a
                AND i.status <> 'Pending Approval' AND :a - i.due_date > 90) t WHERE o > 1""", a=d["as_of"])
    assert kpi("BIL-005", "outstanding") == pytest.approx(v)


def test_bil006_top_bu(d):
    v = ref("SELECT MAX(s) FROM (SELECT SUM(amount_inr) s FROM unbilled_work WHERE NOT is_billed GROUP BY bu_id) t")
    assert kpi("BIL-006", "#1") == pytest.approx(v)


def test_row_level_security_numbers(d):
    v = ref("""SELECT SUM(o.value_inr) FROM opportunities o JOIN business_units b ON b.id = o.bu_id
               WHERE o.status='Open' AND b.code='DA'""")
    assert kpi("SAL-001", "pipeline value", user=DEMO_USERS["bu_head_da"]) == pytest.approx(v)
    v = ref("""SELECT SUM(o.value_inr) FROM opportunities o JOIN geographies g ON g.id = o.geography_id
               WHERE o.status='Open' AND g.name='US'""")
    assert kpi("SAL-001", "pipeline value", user=DEMO_USERS["sales_us"]) == pytest.approx(v)
