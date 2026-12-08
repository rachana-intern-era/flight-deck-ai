"""Create tables and load realistic, deterministic synthetic data.

    python -m app.seed               # as-of = today
    python -m app.seed --as-of 2026-11-29

The data deliberately contains patterns the insights layer should find:
  * Enterprise Applications revenue drops in the current quarter because its largest
    customer (Meridian Retail) is ramping down -> BU below target, revenue decline.
  * Data & AI grows fastest and beats target.
  * Cloud & Infrastructure has a large pending-billing item blocked on milestone sign-off.
  * Three slow-paying customers account for most overdue billing; some invoices > 90 days.
  * A set of open deals are past their close date, stalled, or repeatedly pushed.
All company and person names are fictional.
"""
import argparse
import math
import random
from datetime import date, datetime, timedelta

from sqlalchemy import text

from . import fiscal
from .db import engine, session_scope
from .models import (Base, BusinessUnit, Customer, DataSourceMeta, Geography, Invoice,
                     Opportunity, Payment, PipelineSnapshot, Practice, RevenueEntry,
                     RevenueTarget, SalesOwner, UnbilledWork)

CR = 1e7  # 1 crore
L = 1e5   # 1 lakh

BUS = [  # code, name, base monthly revenue (Cr), monthly growth
    ("DE", "Digital Engineering", 14.0, 0.008),
    ("CI", "Cloud & Infrastructure", 13.0, 0.004),
    ("DA", "Data & AI", 10.5, 0.028),
    ("EA", "Enterprise Applications", 15.0, 0.002),
    ("CS", "Cybersecurity", 7.0, 0.015),
]
PRACTICES = {
    "DE": ["Product Engineering", "Quality Engineering"],
    "CI": ["Cloud Migration", "Managed Infrastructure"],
    "DA": ["Analytics & BI", "AI/ML Solutions"],
    "EA": ["SAP Services", "Salesforce Services"],
    "CS": ["Security Operations", "Identity & Access"],
}
GEOS = ["India", "US", "UK", "Europe", "Middle East", "APAC"]
CUSTOMERS = [  # name, industry, geo, BUs they buy from
    ("Meridian Retail", "Retail", "US", ["EA", "DE", "CI"]),
    ("Kestrel Bank", "Banking", "India", ["CI", "CS", "DA"]),
    ("Aster Health", "Healthcare", "US", ["DA", "DE"]),
    ("Solace Insurance", "Insurance", "UK", ["EA", "DA", "CS"]),
    ("Vantage Telecom", "Telecom", "Middle East", ["CI", "DE"]),
    ("Orion Motors", "Automotive", "Europe", ["DE", "EA"]),
    ("Lotus Pharma", "Pharma", "India", ["DA", "EA", "CS"]),
    ("Bluepeak Energy", "Energy", "Middle East", ["CI", "DA"]),
    ("Crescent Airways", "Aviation", "Middle East", ["EA", "CI"]),
    ("Harbor Foods", "FMCG", "US", ["EA", "DA"]),
    ("Zenith Steel", "Manufacturing", "India", ["EA", "CI", "DE"]),
    ("Silverline Media", "Media", "UK", ["DE", "DA"]),
    ("Trident Shipping", "Logistics", "APAC", ["CI", "CS"]),
    ("Evergreen Hotels", "Hospitality", "APAC", ["EA", "DE"]),
    ("Nimbus Education", "Education", "India", ["DE", "DA"]),
    ("Granite Infra", "Construction", "India", ["EA", "CI"]),
    ("Polaris Mining", "Mining", "APAC", ["CI", "CS", "EA"]),
    ("Cobalt Fintech", "Fintech", "UK", ["DE", "CS", "DA"]),
    ("Northstar Utilities", "Utilities", "US", ["CI", "CS"]),
    ("Saffron Textiles", "Textiles", "India", ["EA", "DA"]),
]
SLOW_PAYERS = {"Zenith Steel": (55, 150), "Crescent Airways": (40, 120), "Polaris Mining": (30, 110)}
OWNERS = {
    "DE": ["Arjun Mehta", "Sara Thomas"], "CI": ["Karan Malhotra", "Priya Nair"],
    "DA": ["Neha Kapoor", "David Lee"], "EA": ["Rohit Sharma", "Emma Clarke"],
    "CS": ["Farhan Ali", "Meera Pillai"],
}
STAGES = [("Qualification", 10), ("Discovery", 25), ("Proposal", 45), ("Negotiation", 65), ("Contracting", 85)]
DEAL_TYPES = ["Platform Modernization", "Managed Services Renewal", "Cloud Migration Wave",
              "Data Platform", "GenAI Pilot", "SAP S/4 Upgrade", "SOC Managed Service",
              "QA Automation", "Salesforce Rollout", "Zero Trust Program", "Analytics CoE",
              "App Support AMS", "Digital Commerce Build", "IAM Implementation"]
BLOCKERS = ["Awaiting milestone sign-off", "PO not yet received", "Timesheet approval pending",
            "Rate dispute with customer", "Customer portal upload pending", "Change request not signed"]


def build(as_of: date, seed: int = 42) -> None:
    rnd = random.Random(seed)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    with session_scope() as s:
        bus = {}
        for code, name, *_ in BUS:
            b = BusinessUnit(code=code, name=name)
            s.add(b)
            bus[code] = b
        geos = {g: Geography(name=g) for g in GEOS}
        s.add_all(geos.values())
        s.flush()
        pracs = {}
        for code, names in PRACTICES.items():
            for n in names:
                p = Practice(name=n, bu_id=bus[code].id)
                s.add(p)
                pracs.setdefault(code, []).append(p)
        custs = {}
        for name, ind, g, _ in CUSTOMERS:
            c = Customer(name=name, industry=ind, geography_id=geos[g].id)
            s.add(c)
            custs[name] = c
        owners = {}
        for code, names in OWNERS.items():
            for n in names:
                o = SalesOwner(name=n, bu_id=bus[code].id)
                s.add(o)
                owners.setdefault(code, []).append(o)
        s.flush()

        # ---------------- Revenue ----------------------------------------
        cur_q = fiscal.quarter_of(as_of)
        first_month = fiscal.fy_start(cur_q.fy - 1)          # start of previous FY
        last_month = fiscal.month_start(as_of)
        months = []
        m = first_month
        while m <= last_month:
            months.append(m)
            m = fiscal.add_months(m, 1)

        # weights of each (customer, practice) within a BU
        combos = {code: [] for code in bus}
        for name, _, g, bu_codes in CUSTOMERS:
            for code in bu_codes:
                for p in pracs[code]:
                    w = rnd.uniform(0.4, 1.6)
                    if name == "Meridian Retail" and code == "EA":
                        w *= 6.5  # dominant EA customer
                    combos[code].append((custs[name], p, geos[g], w))
        actual_by_bu_q: dict[tuple, float] = {}
        for i, mon in enumerate(months):
            fq = fiscal.quarter_of(mon)
            season = 1 + 0.04 * math.sin((mon.month - 1) / 12 * 2 * math.pi)
            for code, _, base, growth in BUS:
                bu_total = base * CR * (1 + growth) ** i * season
                total_w = sum(c[3] for c in combos[code])
                for cust, prac, geo, w in combos[code]:
                    amt = bu_total * w / total_w * rnd.uniform(0.9, 1.1)
                    # Meridian Retail ramps down in the current quarter
                    if cust.name == "Meridian Retail" and fq == cur_q:
                        amt *= 0.45 if code == "EA" else 0.75
                    # Cloud: one customer pauses in current quarter
                    if cust.name == "Vantage Telecom" and code == "CI" and fq == cur_q:
                        amt *= 0.6
                    s.add(RevenueEntry(recognized_month=mon, customer_id=cust.id, bu_id=bus[code].id,
                                       practice_id=prac.id, geography_id=geo.id, amount_inr=round(amt, 2)))
                    key = (code, fq.fy, fq.q)
                    actual_by_bu_q[key] = actual_by_bu_q.get(key, 0) + amt

        # ---------------- Targets (current & previous FY) ------------------
        plan_growth = {"DE": 0.10, "CI": 0.12, "DA": 0.22, "EA": 0.08, "CS": 0.16}
        for fy in (cur_q.fy - 1, cur_q.fy):
            for q in range(1, 5):
                for code, _, base, growth in BUS:
                    if fy == cur_q.fy - 1:
                        # previous-year targets: close to what was achieved
                        act = actual_by_bu_q.get((code, fy, q), base * 3 * CR)
                        tgt = act * rnd.uniform(0.96, 1.05)
                    else:
                        ly = actual_by_bu_q.get((code, fy - 1, q), base * 3 * CR)
                        tgt = ly * (1 + plan_growth[code])
                    s.add(RevenueTarget(fiscal_year=fy, fiscal_quarter=q, bu_id=bus[code].id,
                                        target_inr=round(tgt, -4)))

        # ---------------- Opportunities ------------------------------------
        n = 0
        cust_list = list(CUSTOMERS)
        for _ in range(165):
            name, _, g, bu_codes = rnd.choice(cust_list)
            code = rnd.choice(bu_codes)
            prac = rnd.choice(pracs[code])
            stage, prob = rnd.choices(STAGES, weights=[22, 24, 24, 18, 12])[0]
            value = min(max(math.exp(rnd.gauss(math.log(1.6 * CR), 0.85)), 20 * L), 22 * CR)
            close = as_of + timedelta(days=rnd.randint(-30, 260))
            created = close - timedelta(days=rnd.randint(90, 300))
            last_change = as_of - timedelta(days=rnd.randint(2, 40))
            push = rnd.choices([0, 1, 2, 3], weights=[72, 19, 6, 3])[0]
            status = "Open"
            if close < as_of and rnd.random() < 0.7:
                status = rnd.choice(["Won", "Won", "Lost"])
            if rnd.random() < 0.09:  # stalled deals
                last_change = as_of - timedelta(days=rnd.randint(50, 120))
            if stage == "Contracting" or (stage == "Negotiation" and rnd.random() < 0.5):
                cat = "Committed"
            elif stage in ("Negotiation", "Proposal"):
                cat = "Best Case"
            else:
                cat = "Pipeline"
            if status != "Open":
                cat = "Closed"
                stage = "Won" if status == "Won" else "Lost"
                prob = 100 if status == "Won" else 0
            n += 1
            s.add(Opportunity(code=f"OPP-{1000 + n}", name=f"{name.split()[0]} {rnd.choice(DEAL_TYPES)}",
                              customer_id=custs[name].id, bu_id=bus[code].id, practice_id=prac.id,
                              geography_id=geos[g].id, owner_id=rnd.choice(owners[code]).id,
                              stage=stage, forecast_category=cat, value_inr=round(value, -3),
                              probability=prob, created_date=created, expected_close_date=close,
                              last_stage_change_date=last_change, close_date_push_count=push,
                              status=status))
        # late-stage deals expected to close in the remainder of this quarter
        q_end = cur_q.end
        for _ in range(16):
            name, _, g, bu_codes = rnd.choice(cust_list)
            code = rnd.choice(bu_codes)
            stage = rnd.choice(["Negotiation", "Contracting", "Contracting"])
            n += 1
            s.add(Opportunity(code=f"OPP-{1000 + n}", name=f"{name.split()[0]} {rnd.choice(DEAL_TYPES)}",
                              customer_id=custs[name].id, bu_id=bus[code].id, practice_id=rnd.choice(pracs[code]).id,
                              geography_id=geos[g].id, owner_id=rnd.choice(owners[code]).id, stage=stage,
                              forecast_category="Committed" if rnd.random() < 0.8 else "Best Case",
                              value_inr=round(min(math.exp(rnd.gauss(math.log(2.2 * CR), 0.6)), 12 * CR), -3),
                              probability=dict(STAGES)[stage],
                              created_date=as_of - timedelta(days=rnd.randint(100, 250)),
                              expected_close_date=as_of + timedelta(days=rnd.randint(-12, max(1, (q_end - as_of).days))),
                              last_stage_change_date=as_of - timedelta(days=rnd.randint(2, 30)),
                              close_date_push_count=rnd.choices([0, 1, 2], weights=[70, 22, 8])[0], status="Open"))
        s.flush()

        # ---------------- Pipeline month-end snapshots ----------------------
        open_rows = s.execute(text(
            "select bu_id, geography_id, practice_id, stage, sum(value_inr) v, count(*) c "
            "from opportunities where status='Open' group by 1,2,3,4")).all()
        for k in range(12, 0, -1):
            snap = fiscal.month_end(fiscal.add_months(fiscal.month_start(as_of), -k))
            # pipeline grew ~1.6% a month, with a dip three months ago
            factor = (1 - 0.016 * k) * (0.93 if k == 3 else 1.0)
            for bu_id, geo_id, prac_id, stage, v, c in open_rows:
                f = factor * rnd.uniform(0.85, 1.15)
                s.add(PipelineSnapshot(snapshot_date=snap, bu_id=bu_id, geography_id=geo_id,
                                       practice_id=prac_id, stage=stage,
                                       total_value_inr=round(float(v) * f, 2),
                                       opp_count=max(1, round(c * f))))

        # ---------------- Invoices & payments -------------------------------
        inv_n = 0
        rev_rows = s.execute(text(
            "select recognized_month, customer_id, bu_id, practice_id, geography_id, sum(amount_inr) "
            "from revenue_entries group by 1,2,3,4,5 order by 1")).all()
        cust_by_id = {c.id: c for c in custs.values()}
        for mon, cid, bu_id, prac_id, geo_id, amt in rev_rows:
            inv_date = fiscal.add_months(mon, 1) + timedelta(days=rnd.randint(2, 9))
            if inv_date > as_of:
                continue  # current month not invoiced yet
            terms = rnd.choice([30, 45, 60])
            due = inv_date + timedelta(days=terms)
            inv_n += 1
            cname = cust_by_id[cid].name
            amount = round(float(amt) * rnd.uniform(0.92, 1.0), 2)
            inv = Invoice(invoice_no=f"INV-{24000 + inv_n}", customer_id=cid, bu_id=bu_id,
                          practice_id=prac_id, geography_id=geo_id, invoice_date=inv_date,
                          due_date=due, amount_inr=amount, status="Sent")
            s.add(inv)
            s.flush()
            if (as_of - inv_date).days < 6 and rnd.random() < 0.6:
                inv.status = "Pending Approval"
                continue
            if cname in SLOW_PAYERS:
                lo, hi = SLOW_PAYERS[cname]
                delay = rnd.randint(lo, hi)
            else:
                delay = rnd.choices([rnd.randint(-10, 5), rnd.randint(6, 30), rnd.randint(31, 75)],
                                    weights=[78, 17, 5])[0]
            pay_date = due + timedelta(days=delay)
            # a few recent invoices are disputed (older disputes were resolved and paid)
            if (as_of - inv_date).days < 150 and rnd.random() < 0.04:
                inv.status = "Disputed"
                continue
            # slow payers leave some older invoices unpaid for a long time
            if cname in SLOW_PAYERS and (as_of - due).days < 300 and rnd.random() < 0.25:
                continue
            if pay_date <= as_of:
                if rnd.random() < 0.07:  # partial payment, balance follows ~45 days later
                    s.add(Payment(invoice_id=inv.id, paid_date=pay_date, amount_inr=round(amount * 0.6, 2)))
                    rest = pay_date + timedelta(days=rnd.randint(30, 60))
                    if rest <= as_of and cname not in SLOW_PAYERS:
                        s.add(Payment(invoice_id=inv.id, paid_date=rest, amount_inr=round(amount - round(amount * 0.6, 2), 2)))
                        inv.status = "Paid"
                    else:
                        inv.status = "Partially Paid"
                else:
                    s.add(Payment(invoice_id=inv.id, paid_date=pay_date, amount_inr=amount))
                    inv.status = "Paid"

        # ---------------- Unbilled (pending billing) ------------------------
        for name, _, g, bu_codes in CUSTOMERS:
            for code in bu_codes:
                if rnd.random() < 0.55:
                    continue
                for _ in range(rnd.randint(1, 3)):
                    amt = math.exp(rnd.gauss(math.log(28 * L), 0.7))
                    s.add(UnbilledWork(customer_id=custs[name].id, bu_id=bus[code].id,
                                       practice_id=rnd.choice(pracs[code]).id, geography_id=geos[g].id,
                                       work_completed_date=as_of - timedelta(days=rnd.randint(3, 75)),
                                       amount_inr=round(amt, -3),
                                       billing_type=rnd.choice(["Milestone", "Time & Material", "Fixed Fee"]),
                                       blocker=rnd.choices(BLOCKERS, weights=[20, 18, 30, 8, 16, 8])[0]))
        # The big Cloud milestone waiting for sign-off
        s.add(UnbilledWork(customer_id=custs["Kestrel Bank"].id, bu_id=bus["CI"].id,
                           practice_id=pracs["CI"][0].id, geography_id=geos["India"].id,
                           work_completed_date=as_of - timedelta(days=38), amount_inr=4.2 * CR,
                           billing_type="Milestone", blocker="Awaiting milestone sign-off"))
        s.add(UnbilledWork(customer_id=custs["Vantage Telecom"].id, bu_id=bus["CI"].id,
                           practice_id=pracs["CI"][0].id, geography_id=geos["Middle East"].id,
                           work_completed_date=as_of - timedelta(days=52), amount_inr=1.9 * CR,
                           billing_type="Milestone", blocker="Change request not signed"))

        now = datetime.now()
        s.add_all([
            DataSourceMeta(source="crm", description="CRM opportunities (Sales)", as_of_date=as_of, refreshed_at=now),
            DataSourceMeta(source="pipeline_snapshots", description="Month-end pipeline snapshots",
                           as_of_date=fiscal.month_end(fiscal.add_months(fiscal.month_start(as_of), -1)),
                           refreshed_at=now),
            DataSourceMeta(source="revenue_ledger", description="ERP recognized revenue ledger",
                           as_of_date=as_of, refreshed_at=now),
            DataSourceMeta(source="targets", description="Approved revenue targets (Finance)",
                           as_of_date=as_of, refreshed_at=now),
            DataSourceMeta(source="billing", description="Billing & receivables system",
                           as_of_date=as_of, refreshed_at=now),
        ])
    print(f"Seeded Flight Deck sample data as of {as_of} ({fiscal.quarter_of(as_of).label}).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=None, help="YYYY-MM-DD (default: today)")
    args = ap.parse_args()
    build(date.fromisoformat(args.as_of) if args.as_of else date.today())
