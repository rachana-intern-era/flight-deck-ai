"""Approved, parameterized query handlers – one per logical query ID in the catalog.

Each handler returns a dict with:
  headline   – one plain-English sentence answering the question
  kpis       – big numbers shown on the answer card
  chart      – chart spec (type, x, series, data) or None
  table      – {columns, rows}
  insights   – deterministic "what stands out" findings (no AI involved)
  evidence   – compact numbers passed to the AI layer when an explanation is requested
  period_label, notes
"""
from datetime import timedelta

from .. import fiscal
from ..fmt import inr, pct, plural, safe_pct
from .base import DIM_LABELS, FACTS, Ctx, dim_sql, resolve_period, run, where

EARLY_STAGES = ("Qualification", "Discovery")
STAGE_ORDER = ["Qualification", "Discovery", "Proposal", "Negotiation", "Contracting"]
STALL_DAYS = 45


# ============================================================ helpers
def _col(key, label, fmt="text"):
    return {"key": key, "label": label, "fmt": fmt}


def _ins(text, tone="info"):
    return {"text": text, "tone": tone}


def _share_rows(rows, total, key="value"):
    for r in rows:
        r["share"] = safe_pct(r[key], total) or 0.0
    return rows


def _top_share_insight(rows, total, dim, noun="the total", key="value"):
    if len(rows) < 2 or not total:
        return None
    top = rows[0]
    sh = safe_pct(top[key], total)
    tone = "warn" if sh and sh > 40 else "info"
    return _ins(f"{top['label']} is the largest {DIM_LABELS.get(dim, dim).lower()} at {inr(top[key])} "
                f"({pct(sh, 0)} of {noun}).", tone)


def _stage_sort(rows):
    order = {s: i for i, s in enumerate(STAGE_ORDER)}
    return sorted(rows, key=lambda r: order.get(r["label"], 99))


def _group(fact, measures: str, ctx: Ctx, gb: str, base: str, binds: dict, order="value DESC",
           limit: int | None = None, skip: tuple = ()):
    d = dim_sql(fact, gb)
    w = where(fact, ctx, binds, skip)
    sql = (f"SELECT {d} AS label, {measures} {FACTS[fact]} WHERE {base} AND {w} "
           f"GROUP BY 1 ORDER BY {order}" + (f" LIMIT {int(limit)}" if limit else ""))
    return run(sql, binds)


def _months_between(start, end):
    out, m = [], fiscal.month_start(start)
    while m <= end:
        out.append(m)
        m = fiscal.add_months(m, 1)
    return out


def _bar(rows, series, x="label", kind="bar"):
    return {"type": kind, "x": x, "series": series, "data": rows}


# ============================================================ SALES
def sales_pipeline(ctx: Ctx) -> dict:
    gb = ctx.p("group_by", "bu")
    binds = {"as_of": ctx.as_of}
    w = where("opp", ctx, binds)
    t = run(f"""SELECT COALESCE(SUM(o.value_inr),0) v, COUNT(*) n,
                COALESCE(SUM(o.value_inr*o.probability/100.0),0) wv,
                COUNT(*) FILTER (WHERE o.expected_close_date < CAST(:as_of AS date)) late,
                COALESCE(SUM(o.value_inr) FILTER (WHERE o.stage IN ('Qualification','Discovery')),0) early
                {FACTS['opp']} WHERE o.status='Open' AND {w}""", binds)[0]
    rows = _group("opp", "SUM(o.value_inr) value, COUNT(*) count, SUM(o.value_inr*o.probability/100.0) weighted",
                  ctx, gb, "o.status='Open'", {"as_of": ctx.as_of})
    if gb == "stage":
        rows = _stage_sort(rows)
    _share_rows(rows, t["v"])
    top5 = run(f"SELECT COALESCE(SUM(v),0) s FROM (SELECT o.value_inr v {FACTS['opp']} WHERE o.status='Open' AND {w} "
               f"ORDER BY o.value_inr DESC LIMIT 5) x", binds)[0]["s"]

    ins = []
    if gb != "stage":
        i = _top_share_insight(rows, t["v"], gb, "pipeline")
        if i:
            ins.append(i)
    early = safe_pct(t["early"], t["v"]) or 0
    ins.append(_ins(f"{pct(early, 0)} of the pipeline is still in early stages (Qualification / Discovery).",
                    "warn" if early > 45 else "info"))
    if t["late"]:
        ins.append(_ins(f"{plural(t['late'], 'open deal')} are already past their expected close date – "
                        "see 'Which deals may slip?'.", "warn"))
    c5 = safe_pct(top5, t["v"]) or 0
    ins.append(_ins(f"The 5 largest deals make up {pct(c5, 0)} of the pipeline.", "warn" if c5 > 35 else "info"))
    ins.append(_ins(f"Probability-weighted, the pipeline is worth {inr(t['wv'])} "
                    f"({pct(safe_pct(t['wv'], t['v']), 0)} of face value)."))
    return {
        "headline": f"Our open sales pipeline is {inr(t['v'])} across {plural(t['n'], 'deal')}.",
        "period_label": f"As of {ctx.as_of:%d %b %Y}",
        "kpis": [
            {"label": "Pipeline value", "value": t["v"], "fmt": "inr"},
            {"label": "Open deals", "value": t["n"], "fmt": "int"},
            {"label": "Weighted pipeline", "value": t["wv"], "fmt": "inr", "sub": "value × win probability"},
            {"label": "Average deal size", "value": (t["v"] / t["n"]) if t["n"] else 0, "fmt": "inr"},
        ],
        "chart": _bar(rows, [{"key": "value", "label": "Pipeline", "fmt": "inr"}]),
        "table": {"columns": [_col("label", DIM_LABELS[gb]), _col("value", "Pipeline value", "inr"),
                              _col("count", "Deals", "int"), _col("weighted", "Weighted value", "inr"),
                              _col("share", "Share", "pct")], "rows": rows},
        "insights": ins,
        "evidence": {"total": t["v"], "deals": t["n"], "weighted": t["wv"], "past_close_date": t["late"],
                     "early_stage_share_pct": round(early, 1), "top5_share_pct": round(c5, 1),
                     f"by_{gb}": [{"label": r["label"], "value": r["value"], "count": r["count"]} for r in rows[:8]]},
    }


def committed_forecast(ctx: Ctx) -> dict:
    gb = ctx.p("group_by")
    fq = fiscal.quarter_of(ctx.as_of)
    binds = {"qs": fq.start, "qe": fq.end, "as_of": ctx.as_of}
    w = where("opp", ctx, binds)
    base_c = ("o.status='Open' AND o.forecast_category='Committed' AND o.expected_close_date BETWEEN "
              "CAST(:qs AS date) AND CAST(:qe AS date)")
    base_w = "o.status='Won' AND o.expected_close_date BETWEEN CAST(:qs AS date) AND CAST(:as_of AS date)"
    t = run(f"""SELECT COALESCE(SUM(o.value_inr) FILTER (WHERE {base_c}),0) committed,
                COUNT(*) FILTER (WHERE {base_c}) n_c,
                COALESCE(SUM(o.value_inr) FILTER (WHERE {base_w}),0) won,
                COUNT(*) FILTER (WHERE {base_w}) n_w,
                COUNT(*) FILTER (WHERE {base_c} AND o.expected_close_date < CAST(:as_of AS date)) late_n,
                COALESCE(SUM(o.value_inr) FILTER (WHERE {base_c} AND o.expected_close_date < CAST(:as_of AS date)),0) late_v
                {FACTS['opp']} WHERE {w}""", binds)[0]
    g = gb or "bu"
    rows = _group("opp", f"""COALESCE(SUM(o.value_inr) FILTER (WHERE {base_w}),0) won,
                   COALESCE(SUM(o.value_inr) FILTER (WHERE {base_c}),0) committed,
                   COALESCE(SUM(o.value_inr) FILTER (WHERE {base_c} OR {base_w}),0) value""",
                  ctx, g, f"(({base_c}) OR ({base_w}))", dict(binds))
    total = t["committed"] + t["won"]
    deals = run(f"""SELECT o.code, o.name deal, c.name customer, b.name bu, s.name owner, o.stage,
                    o.value_inr value, o.expected_close_date close_date
                    {FACTS['opp']} WHERE {base_c} AND {w} ORDER BY o.value_inr DESC""", binds)
    ins = []
    if t["late_n"]:
        ins.append(_ins(f"{plural(t['late_n'], 'committed deal')} worth {inr(t['late_v'])} are already past their "
                        "close date but not yet won – these put the commit at risk.", "bad"))
    if deals:
        big = deals[0]
        sh = safe_pct(big["value"], t["committed"]) or 0
        ins.append(_ins(f"Largest committed deal: {big['deal']} ({big['customer']}) at {inr(big['value'])} – "
                        f"{pct(sh, 0)} of open commit.", "warn" if sh > 25 else "info"))
    i = _top_share_insight(sorted(rows, key=lambda r: -r["value"]), total, g, "the quarter's commit")
    if i:
        ins.append(i)
    ins.append(_ins(f"{inr(t['won'])} is already won this quarter ({plural(t['n_w'], 'deal')}); "
                    f"{inr(t['committed'])} is still to close."))
    table = ({"columns": [_col("label", DIM_LABELS[g]), _col("won", "Won so far", "inr"),
                          _col("committed", "Committed (open)", "inr"), _col("value", "Total", "inr")], "rows": rows}
             if gb else
             {"columns": [_col("deal", "Deal"), _col("customer", "Customer"), _col("bu", "Business Unit"),
                          _col("owner", "Owner"), _col("stage", "Stage"), _col("value", "Value", "inr"),
                          _col("close_date", "Expected close", "date")], "rows": deals})
    return {
        "headline": f"Committed forecast for {fq.label} is {inr(total)}: {inr(t['won'])} already won and "
                    f"{inr(t['committed'])} committed across {plural(t['n_c'], 'open deal')}.",
        "period_label": f"{fq.label} ({fq.months_label})",
        "kpis": [
            {"label": "Total commit", "value": total, "fmt": "inr"},
            {"label": "Already won", "value": t["won"], "fmt": "inr", "sub": plural(t["n_w"], "deal")},
            {"label": "Committed, still open", "value": t["committed"], "fmt": "inr", "sub": plural(t["n_c"], "deal")},
            {"label": "Commit past close date", "value": t["late_v"], "fmt": "inr",
             "tone": "bad" if t["late_n"] else None},
        ],
        "chart": {"type": "bar", "x": "label", "stacked": True, "data": rows,
                  "series": [{"key": "won", "label": "Won", "fmt": "inr"},
                             {"key": "committed", "label": "Committed (open)", "fmt": "inr"}]},
        "table": table,
        "insights": ins,
        "evidence": {"quarter": fq.label, "won": t["won"], "committed_open": t["committed"], "late_committed": t["late_v"],
                     "by_group": [{"label": r["label"], "won": r["won"], "committed": r["committed"]} for r in rows]},
    }


def _risk_rows(ctx: Ctx, binds: dict, w: str):
    return run(f"""SELECT o.code, o.name deal, c.name customer, b.name bu, s.name owner, o.stage,
          o.value_inr value, o.expected_close_date close_date,
          (CAST(:as_of AS date) - o.last_stage_change_date) days_in_stage, o.close_date_push_count pushes,
          (o.expected_close_date < CAST(:as_of AS date)) f_past,
          ((CAST(:as_of AS date) - o.last_stage_change_date) > {STALL_DAYS}) f_stalled,
          (o.close_date_push_count >= 2) f_pushed,
          (o.expected_close_date <= CAST(:as_of AS date) + 30 AND o.stage IN ('Qualification','Discovery')) f_early
        {FACTS['opp']} WHERE o.status='Open' AND {w}""", binds)


def at_risk_deals(ctx: Ctx) -> dict:
    gb = ctx.p("group_by")
    binds = {"as_of": ctx.as_of}
    w = where("opp", ctx, binds)
    allrows = _risk_rows(ctx, binds, w)
    pipe_total = sum(r["value"] for r in allrows)
    reasons_map = {"f_past": "Close date passed", "f_stalled": f"No progress {STALL_DAYS}+ days",
                   "f_pushed": "Close date pushed 2+ times", "f_early": "Closing soon but early stage"}
    rows = []
    for r in allrows:
        flags = [lbl for k, lbl in reasons_map.items() if r[k]]
        if not flags:
            continue
        r["risk"] = ", ".join(flags)
        r["risk_score"] = len(flags)
        r["risk_level"] = "High" if len(flags) >= 2 or r["f_past"] else "Medium"
        rows.append(r)
    rows.sort(key=lambda r: (-r["risk_score"], -r["value"]))
    val = sum(r["value"] for r in rows)
    by_reason = []
    for k, lbl in reasons_map.items():
        sel = [r for r in rows if r[k]]
        by_reason.append({"label": lbl, "value": sum(r["value"] for r in sel), "count": len(sel)})
    by_reason.sort(key=lambda r: -r["value"])
    ins = []
    if rows:
        top = max(rows, key=lambda r: r["value"])
        ins.append(_ins(f"Biggest deal at risk: {top['deal']} ({top['customer']}, {inr(top['value'])}) – {top['risk']}.", "bad"))
        ins.append(_ins(f"Most common warning sign: '{by_reason[0]['label']}' "
                        f"({plural(by_reason[0]['count'], 'deal')}, {inr(by_reason[0]['value'])}).", "warn"))
        owners = {}
        for r in rows:
            owners[r["owner"]] = owners.get(r["owner"], 0) + r["value"]
        o = max(owners.items(), key=lambda kv: kv[1])
        ins.append(_ins(f"{o[0]} owns the most value at risk ({inr(o[1])}) – a good first call."))
        high = [r for r in rows if r["risk_level"] == "High"]
        ins.append(_ins(f"{plural(len(high), 'deal')} are high risk (two or more warning signs, or already late)."))
    for r in rows:
        for k in reasons_map:
            r.pop(k, None)
    if gb:
        groups = {}
        for r in rows:
            k = r[{"bu": "bu", "owner": "owner", "customer": "customer"}.get(gb, "bu")]
            g = groups.setdefault(k, {"label": k, "value": 0.0, "count": 0})
            g["value"] += r["value"]
            g["count"] += 1
        grows = sorted(groups.values(), key=lambda r: -r["value"])
        chart = _bar(grows, [{"key": "value", "label": "Value at risk", "fmt": "inr"}])
        table = {"columns": [_col("label", DIM_LABELS.get(gb, gb)), _col("value", "Value at risk", "inr"),
                             _col("count", "Deals", "int")], "rows": grows}
    else:
        chart = _bar(by_reason, [{"key": "value", "label": "Value at risk", "fmt": "inr"}])
        table = {"columns": [_col("deal", "Deal"), _col("customer", "Customer"), _col("bu", "Business Unit"),
                             _col("owner", "Owner"), _col("stage", "Stage"), _col("value", "Value", "inr"),
                             _col("close_date", "Expected close", "date"), _col("risk_level", "Risk", "badge"),
                             _col("risk", "Warning signs")], "rows": rows}
    share = safe_pct(val, pipe_total) or 0
    return {
        "headline": f"{plural(len(rows), 'deal')} worth {inr(val)} show warning signs of slipping "
                    f"({pct(share, 0)} of open pipeline).",
        "period_label": f"Open deals as of {ctx.as_of:%d %b %Y}",
        "kpis": [
            {"label": "Deals at risk", "value": len(rows), "fmt": "int", "tone": "bad" if rows else None},
            {"label": "Value at risk", "value": val, "fmt": "inr"},
            {"label": "Share of pipeline", "value": share, "fmt": "pct"},
            {"label": "Already past close date", "value": next((b["count"] for b in by_reason
                                                                  if b["label"] == "Close date passed"), 0), "fmt": "int"},
        ],
        "chart": chart, "table": table, "insights": ins,
        "notes": [f"Risk rules: close date passed; no stage change for {STALL_DAYS}+ days; close date pushed 2+ times; "
                  "closing within 30 days while in Qualification/Discovery."],
        "evidence": {"deals_at_risk": len(rows), "value_at_risk": val, "share_of_pipeline_pct": round(share, 1),
                     "by_reason": by_reason, "top_deals": [{k: r[k] for k in ("deal", "customer", "value", "risk")}
                                                           for r in rows[:6]]},
    }


def top_deals(ctx: Ctx) -> dict:
    n = int(ctx.p("top_n", 10))
    n = max(1, min(n, 50))
    binds = {"as_of": ctx.as_of}
    w = where("opp", ctx, binds)
    allrows = _risk_rows(ctx, binds, w)
    total = sum(r["value"] for r in allrows)
    rows = sorted(allrows, key=lambda r: -r["value"])[:n]
    fq = fiscal.quarter_of(ctx.as_of)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        flags = [x for x, k in (("late", "f_past"), ("stalled", "f_stalled"), ("pushed", "f_pushed")) if r[k]]
        r["watch"] = ", ".join(flags) if flags else "–"
        r["label"] = f"{r['deal']}"
    val = sum(r["value"] for r in rows)
    this_q = [r for r in rows if fq.start <= r["close_date"] <= fq.end]
    flagged = [r for r in rows if r["watch"] != "–"]
    bus = {}
    for r in rows:
        bus[r["bu"]] = bus.get(r["bu"], 0) + 1
    topbu = max(bus.items(), key=lambda kv: kv[1]) if bus else ("–", 0)
    ins = [_ins(f"The top {len(rows)} deals are worth {inr(val)} – {pct(safe_pct(val, total), 0)} of the whole pipeline.",
                "warn" if (safe_pct(val, total) or 0) > 50 else "info"),
           _ins(f"{plural(len(this_q), 'of these deal')} ({inr(sum(r['value'] for r in this_q))}) are expected to close this quarter."),
           _ins(f"{topbu[0]} has the most deals in this list ({topbu[1]})."),
           ]
    if flagged:
        ins.append(_ins(f"{plural(len(flagged), 'top deal')} carry warning signs: " +
                        "; ".join(f"{r['deal']} ({r['watch']})" for r in flagged[:3]) + ".", "warn"))
    for r in rows:
        for k in ("f_past", "f_stalled", "f_pushed", "f_early", "days_in_stage", "pushes"):
            r.pop(k, None)
    return {
        "headline": f"Our {len(rows)} biggest open deals total {inr(val)}; the largest is {rows[0]['deal']} "
                    f"({rows[0]['customer']}) at {inr(rows[0]['value'])}." if rows else "There are no open deals.",
        "period_label": f"Open deals as of {ctx.as_of:%d %b %Y}",
        "kpis": [{"label": f"Top {len(rows)} value", "value": val, "fmt": "inr"},
                 {"label": "Share of pipeline", "value": safe_pct(val, total) or 0, "fmt": "pct"},
                 {"label": "Closing this quarter", "value": len(this_q), "fmt": "int"},
                 {"label": "With warning signs", "value": len(flagged), "fmt": "int",
                  "tone": "warn" if flagged else None}],
        "chart": {"type": "hbar", "x": "label", "series": [{"key": "value", "label": "Deal value", "fmt": "inr"}],
                  "data": rows},
        "table": {"columns": [_col("rank", "#", "int"), _col("deal", "Deal"), _col("customer", "Customer"),
                              _col("bu", "Business Unit"), _col("owner", "Owner"), _col("stage", "Stage"),
                              _col("value", "Value", "inr"), _col("close_date", "Expected close", "date"),
                              _col("watch", "Watch-outs")], "rows": rows},
        "insights": ins,
        "evidence": {"top_n": len(rows), "total_value": val, "share_pct": safe_pct(val, total),
                     "deals": [{k: r[k] for k in ("deal", "customer", "bu", "value", "stage")} for r in rows]},
    }


def _snapshot_date_on_or_before(d, binds_scope_ctx: Ctx):
    r = run("SELECT MAX(snapshot_date) d FROM pipeline_snapshots WHERE snapshot_date <= CAST(:d AS date)", {"d": d})
    return r[0]["d"]


def pipeline_compare(ctx: Ctx) -> dict:
    gb = ctx.p("group_by", "bu")
    note = []
    if gb not in ("bu", "practice", "geography", "stage"):
        note.append(f"Historical snapshots are not kept by {DIM_LABELS.get(gb, gb).lower()}; showing by business unit.")
        gb = "bu"
    fq = fiscal.quarter_of(ctx.as_of)
    snap_d = _snapshot_date_on_or_before(fq.prev().end, ctx)
    b1 = {}
    cur = _group("opp", "SUM(o.value_inr) value, COUNT(*) count", ctx, gb, "o.status='Open'", b1)
    b2 = {"sd": snap_d}
    prev = _group("snap", "SUM(ps.total_value_inr) value, SUM(ps.opp_count) count", ctx, gb,
                  "ps.snapshot_date = CAST(:sd AS date)", b2)
    pm = {r["label"]: r for r in prev}
    rows = []
    for r in cur:
        p = pm.pop(r["label"], {"value": 0, "count": 0})
        rows.append({"label": r["label"], "current": r["value"], "previous": p["value"],
                     "change": r["value"] - p["value"], "change_pct": safe_pct(r["value"] - p["value"], p["value"])})
    for lbl, p in pm.items():
        rows.append({"label": lbl, "current": 0, "previous": p["value"], "change": -p["value"], "change_pct": -100.0})
    if gb == "stage":
        rows = _stage_sort(rows)
    c, pv = sum(r["current"] for r in rows), sum(r["previous"] for r in rows)
    ch = c - pv
    chp = safe_pct(ch, pv) or 0
    ins = [_ins(f"Pipeline is {'up' if ch >= 0 else 'down'} {inr(abs(ch))} ({pct(chp, 1, True)}) since the end of "
                f"{fq.prev().label}.", "good" if ch >= 0 else "bad")]
    if rows:
        up = max(rows, key=lambda r: r["change"])
        dn = min(rows, key=lambda r: r["change"])
        if up["change"] > 0:
            ins.append(_ins(f"Biggest increase: {up['label']} (+{inr(up['change'])}).", "good"))
        if dn["change"] < 0:
            ins.append(_ins(f"Biggest decrease: {dn['label']} (−{inr(abs(dn['change']))}).", "bad"))
    return {
        "headline": f"Pipeline today is {inr(c)}, {'up' if ch >= 0 else 'down'} {pct(abs(chp), 1)} from {inr(pv)} "
                    f"at the end of {fq.prev().label}.",
        "period_label": f"Today vs {snap_d:%d %b %Y} (end of {fq.prev().label})",
        "kpis": [{"label": "Pipeline today", "value": c, "fmt": "inr"},
                 {"label": f"End of {fq.prev().label}", "value": pv, "fmt": "inr"},
                 {"label": "Change", "value": ch, "fmt": "inr", "tone": "good" if ch >= 0 else "bad"},
                 {"label": "Change %", "value": chp, "fmt": "pct_signed", "tone": "good" if ch >= 0 else "bad"}],
        "chart": {"type": "bar", "x": "label", "data": rows,
                  "series": [{"key": "previous", "label": f"End of {fq.prev().label}", "fmt": "inr"},
                             {"key": "current", "label": "Today", "fmt": "inr"}]},
        "table": {"columns": [_col("label", DIM_LABELS[gb]), _col("previous", f"End of {fq.prev().label}", "inr"),
                              _col("current", "Today", "inr"), _col("change", "Change", "inr_signed"),
                              _col("change_pct", "Change %", "pct_signed")], "rows": rows},
        "insights": ins, "notes": note,
        "evidence": {"current": c, "previous_quarter_end": pv, "change": ch, "change_pct": round(chp, 1),
                     "by_group": rows},
    }


def pipeline_trend(ctx: Ctx) -> dict:
    gb = ctx.p("group_by")
    per = ctx.p("period") or {}
    n = int(per.get("n", 6)) if isinstance(per, dict) and per.get("type") == "last_n_months" else 6
    if gb and gb not in ("bu", "geography", "stage", "practice"):
        gb = "bu"
    dates = [fiscal.month_end(fiscal.add_months(fiscal.month_start(ctx.as_of), -k)) for k in range(n, 0, -1)]
    b = {"dates": dates}
    w = where("snap", ctx, b)
    dsel = f", {dim_sql('snap', gb)} AS grp" if gb else ""
    hist = run(f"SELECT ps.snapshot_date d{dsel}, SUM(ps.total_value_inr) value {FACTS['snap']} "
               f"WHERE ps.snapshot_date = ANY(CAST(:dates AS date[])) AND {w} GROUP BY 1{', 2' if gb else ''} ORDER BY 1", b)
    b2 = {}
    w2 = where("opp", ctx, b2)
    dsel2 = f", {dim_sql('opp', gb)} AS grp" if gb else ""
    live = run(f"SELECT 'today' d{dsel2}, SUM(o.value_inr) value {FACTS['opp']} WHERE o.status='Open' AND {w2}"
               + (" GROUP BY 2" if gb else ""), b2)
    data, groups = {}, []
    for r in hist + live:
        key = "Today" if r["d"] == "today" else f"{r['d']:%b %Y}"
        row = data.setdefault(key, {"label": key})
        if gb:
            row[r["grp"]] = r["value"]
            if r["grp"] not in groups:
                groups.append(r["grp"])
        else:
            row["value"] = r["value"]
    rows = list(data.values())
    totals = [sum(v for k, v in r.items() if k != "label" and v) for r in rows]
    for r, t in zip(rows, totals):
        r["total"] = t
    first, last = totals[0], totals[-1]
    chp = safe_pct(last - first, first) or 0
    pk = rows[totals.index(max(totals))]["label"]
    lo = rows[totals.index(min(totals))]["label"]
    ins = [_ins(f"Pipeline moved from {inr(first)} in {rows[0]['label']} to {inr(last)} today ({pct(chp, 1, True)}).",
                "good" if chp >= 0 else "bad"),
           _ins(f"Highest point: {pk}. Lowest point: {lo}.")]
    for i in range(1, len(totals)):
        d = safe_pct(totals[i] - totals[i - 1], totals[i - 1]) or 0
        if d < -5:
            ins.append(_ins(f"Noticeable dip in {rows[i]['label']} ({pct(d, 1, True)} vs the month before).", "warn"))
    series = ([{"key": g, "label": g, "fmt": "inr"} for g in groups] if gb
              else [{"key": "value", "label": "Pipeline", "fmt": "inr"}])
    cols = [_col("label", "Month")] + [_col(s["key"], s["label"], "inr") for s in series]
    if gb:
        cols.append(_col("total", "Total", "inr"))
    return {
        "headline": f"Pipeline has {'grown' if chp >= 0 else 'shrunk'} {pct(abs(chp), 1)} over the last {n} months, "
                    f"from {inr(first)} to {inr(last)}.",
        "period_label": f"Month-end snapshots, last {n} months + today",
        "kpis": [{"label": "Pipeline today", "value": last, "fmt": "inr"},
                 {"label": f"{rows[0]['label']}", "value": first, "fmt": "inr"},
                 {"label": "Change", "value": chp, "fmt": "pct_signed", "tone": "good" if chp >= 0 else "bad"}],
        "chart": {"type": "line", "x": "label", "series": series, "data": rows},
        "table": {"columns": cols, "rows": rows},
        "insights": ins,
        "evidence": {"months": [{"month": r["label"], "value": t} for r, t in zip(rows, totals)], "change_pct": round(chp, 1)},
    }


# ============================================================ REVENUE
def _rev(ctx: Ctx, start, end, gb=None, skip=(), limit=None):
    b = {"rs": fiscal.month_start(start), "re": end}
    base = "r.recognized_month BETWEEN CAST(:rs AS date) AND CAST(:re AS date)"
    if gb:
        return _group("rev", "SUM(r.amount_inr) value", ctx, gb, base, b, limit=limit, skip=skip)
    w = where("rev", ctx, b, skip)
    return run(f"SELECT COALESCE(SUM(r.amount_inr),0) value {FACTS['rev']} WHERE {base} AND {w}", b)[0]["value"]


def _comparable_prev(per: dict, as_of):
    """Like-for-like previous period."""
    if per["type"] == "quarter":
        fq = per["fq"]
        pq = fq.prev()
        if per["running"]:
            me = len(_months_between(fq.start, per["end"]))
            pe = fiscal.add_months(pq.start, me) - timedelta(days=1)
            lbl = f"{pq.label} same months ({pq.start:%b}–{pe:%b})" if me < 3 else pq.label
            return pq.start, pe, lbl
        return pq.start, pq.end, pq.label
    if per["type"] == "fy":
        s = fiscal.add_months(per["start"], -12)
        e = fiscal.month_end(fiscal.add_months(fiscal.month_start(per["end"]), -12))
        return s, e, f"FY{str(per['fy'] - 1)[-2:]} same months"
    n = per.get("n", 6)
    s = fiscal.add_months(per["start"], -n)
    return s, per["start"] - timedelta(days=1), f"previous {n} months"


def _targets(ctx: Ctx, per: dict, by_bu=False):
    if any(ctx.p(k) for k in ("geography", "practice", "customer")):
        return None  # targets are set by business unit only
    if per["type"] == "quarter":
        qs = [(per["fq"].fy, per["fq"].q)]
    elif per["type"] == "fy":
        qs = [(per["fy"], q) for q in range(1, 5)]
    else:
        return None
    b = {"fys": [q[0] for q in qs], "qs": [q[1] for q in qs]}
    parts = ["(t.fiscal_year, t.fiscal_quarter) IN (SELECT * FROM unnest(CAST(:fys AS int[]), CAST(:qs AS int[])))"]
    if ctx.user.bu_codes:
        b["scope_bu"] = list(ctx.user.bu_codes)
        parts.append("b.code = ANY(:scope_bu)")
    if ctx.p("bu"):
        b["f_bu"] = list(ctx.p("bu"))
        parts.append("b.name = ANY(:f_bu)")
    sql = (f"SELECT b.name label, SUM(t.target_inr) target FROM revenue_targets t JOIN business_units b ON b.id=t.bu_id "
           f"WHERE {' AND '.join(parts)} GROUP BY 1")
    rows = run(sql, b)
    return {r["label"]: r["target"] for r in rows} if by_bu else sum(r["target"] for r in rows)


def _months_factor(per):
    """Run-rate factor for a running quarter/FY: full months ÷ months recognized."""
    if not per.get("running") or per["type"] not in ("quarter", "fy"):
        return 1.0
    me = len(_months_between(per["start"], per["end"]))
    return (3 if per["type"] == "quarter" else 12) / me


def total_revenue(ctx: Ctx) -> dict:
    gb = ctx.p("group_by", "bu")
    per = resolve_period(ctx)
    total = _rev(ctx, per["start"], per["end"])
    rows = _rev(ctx, per["start"], per["end"], gb=gb, limit=15 if gb == "customer" else None)
    _share_rows(rows, total)
    ps, pe, plbl = _comparable_prev(per, ctx.as_of)
    prev = _rev(ctx, ps, pe)
    ch = safe_pct(total - prev, prev) or 0
    tgt = _targets(ctx, per)
    f = _months_factor(per)
    proj = total * f
    kpis = [{"label": "Revenue", "value": total, "fmt": "inr", "sub": per["label"]},
            {"label": f"vs {plbl}", "value": ch, "fmt": "pct_signed", "tone": "good" if ch >= 0 else "bad"}]
    ins = []
    if tgt:
        ach = safe_pct(proj if per["running"] else total, tgt)
        kpis.insert(1, {"label": "Target", "value": tgt, "fmt": "inr"})
        if per["running"] and f > 1:
            kpis.insert(2, {"label": "Projected (run-rate)", "value": proj, "fmt": "inr",
                            "sub": f"{pct(ach, 0)} of target", "tone": "good" if ach >= 100 else "bad"})
            ins.append(_ins(f"At the current run-rate the period would close at {inr(proj)}, "
                            f"{pct(ach, 0)} of the {inr(tgt)} target "
                            f"({'ahead by ' + inr(proj - tgt) if proj >= tgt else 'short by ' + inr(tgt - proj)}).",
                            "good" if ach >= 100 else "bad"))
        else:
            ins.append(_ins(f"Achieved {pct(ach, 0)} of the {inr(tgt)} target.", "good" if ach >= 100 else "bad"))
    ins.append(_ins(f"Revenue is {'up' if ch >= 0 else 'down'} {pct(abs(ch), 1)} vs {plbl} ({inr(prev)}).",
                    "good" if ch >= 0 else "bad"))
    i = _top_share_insight(rows, total, gb, "revenue")
    if i:
        ins.append(i)
    head = f"Revenue for {per['label']} is {inr(total)}"
    head += (f", {'up' if ch >= 0 else 'down'} {pct(abs(ch), 1)} on {plbl}." if prev else ".")
    return {
        "headline": head, "period_label": per["label"], "kpis": kpis,
        "chart": _bar(rows, [{"key": "value", "label": "Revenue", "fmt": "inr"}],
                      kind="hbar" if len(rows) > 7 else "bar"),
        "table": {"columns": [_col("label", DIM_LABELS[gb]), _col("value", "Revenue", "inr"), _col("share", "Share", "pct")],
                  "rows": rows},
        "insights": ins,
        "notes": ["Revenue is recognized monthly; the current month is included as recognized to date."]
        if per.get("running") else [],
        "evidence": {"period": per["label"], "revenue": total, "previous_comparable": prev, "previous_label": plbl,
                     "change_pct": round(ch, 1), "target": tgt, "projected": proj if f > 1 else None,
                     f"by_{gb}": [{"label": r["label"], "value": r["value"]} for r in rows[:8]]},
    }


def revenue_vs_target(ctx: Ctx) -> dict:
    per = resolve_period(ctx)
    if per["type"] not in ("quarter", "fy"):
        per = resolve_period(Ctx(ctx.user, ctx.as_of, {}))
    tg = _targets(ctx, per, by_bu=True) or {}
    act = {r["label"]: r["value"] for r in _rev(ctx, per["start"], per["end"], gb="bu", skip=("geography", "practice", "customer"))}
    f = _months_factor(per)
    rows = []
    for bu in sorted(set(tg) | set(act)):
        a, t = act.get(bu, 0), tg.get(bu, 0)
        proj = a * f
        basis = proj if per["running"] else a
        ach = safe_pct(basis, t)
        status = ("No target" if not t else "On track" if ach >= 100 else "At risk" if ach >= 95 else "Below target")
        rows.append({"label": bu, "actual": a, "projected": proj, "target": t, "achievement": ach or 0,
                     "gap": basis - t, "status": status})
    rows.sort(key=lambda r: r["achievement"])
    below = [r for r in rows if r["status"] == "Below target"]
    risk = [r for r in rows if r["status"] == "At risk"]
    ta, tt = sum(r["actual"] for r in rows), sum(r["target"] for r in rows)
    tp = ta * f
    tach = safe_pct(tp if per["running"] else ta, tt) or 0
    basis_word = "projected " if per["running"] and f > 1 else ""
    if below:
        head = (f"{len(below)} of {len(rows)} business units are below target for {per['label']}: " +
                ", ".join(f"{r['label']} ({basis_word}{pct(r['achievement'], 0)})" for r in below) + ".")
    else:
        head = f"No business unit is below target for {per['label']}."
    ins = []
    for r in below:
        ins.append(_ins(f"{r['label']} is {inr(abs(r['gap']))} short of its {inr(r['target'])} target "
                        f"({basis_word}{pct(r['achievement'], 0)}).", "bad"))
    for r in risk:
        ins.append(_ins(f"{r['label']} is close to the line at {basis_word}{pct(r['achievement'], 0)} – at risk.", "warn"))
    best = max(rows, key=lambda r: r["achievement"]) if rows else None
    if best and best["achievement"] >= 100:
        ins.append(_ins(f"Best performer: {best['label']} at {basis_word}{pct(best['achievement'], 0)} of target.", "good"))
    ins.append(_ins(f"Company overall: {basis_word}{pct(tach, 0)} of the {inr(tt)} target.",
                    "good" if tach >= 100 else "bad"))
    notes = []
    if per["running"] and f > 1:
        notes.append(f"{per['label']}: projection = revenue so far × {f:.1f} (run-rate). "
                     "'At risk' = 95–100% of target; 'Below target' = under 95%.")
    if any(ctx.p(k) for k in ("geography", "practice", "customer")):
        notes.append("Targets are set by business unit, so geography/practice/customer filters were not applied here.")
    return {
        "headline": head, "period_label": per["label"],
        "kpis": [{"label": "Company target", "value": tt, "fmt": "inr"},
                 {"label": "Revenue so far" if per["running"] else "Revenue", "value": ta, "fmt": "inr"},
                 {"label": "Projected achievement" if per["running"] and f > 1 else "Achievement", "value": tach,
                  "fmt": "pct", "tone": "good" if tach >= 100 else "bad"},
                 {"label": "Units below target", "value": len(below), "fmt": "int", "tone": "bad" if below else "good"}],
        "chart": {"type": "bar", "x": "label", "data": rows,
                  "series": [{"key": "target", "label": "Target", "fmt": "inr"},
                             {"key": "projected" if per["running"] and f > 1 else "actual",
                              "label": "Projected" if per["running"] and f > 1 else "Actual", "fmt": "inr"}]},
        "table": {"columns": [_col("label", "Business Unit"), _col("actual", "Revenue so far" if per["running"] else "Revenue", "inr")]
                  + ([_col("projected", "Projected", "inr")] if per["running"] and f > 1 else [])
                  + [_col("target", "Target", "inr"), _col("achievement", "Achievement", "pct"),
                     _col("gap", "Gap to target", "inr_signed"), _col("status", "Status", "badge")], "rows": rows},
        "insights": ins, "notes": notes,
        "evidence": {"period": per["label"], "company_achievement_pct": round(tach, 1),
                     "units": [{k: (round(v, 1) if isinstance(v, float) and k == "achievement" else v)
                                for k, v in r.items()} for r in rows]},
    }


def revenue_compare(ctx: Ctx) -> dict:
    per = resolve_period(ctx)
    gb = ctx.p("group_by")
    if not gb:
        gb = next((k for k in ("geography", "bu", "practice", "customer") if len(ctx.p(k) or []) >= 2), "bu")
    ps, pe, plbl = _comparable_prev(per, ctx.as_of)
    cur = {r["label"]: r["value"] for r in _rev(ctx, per["start"], per["end"], gb=gb)}
    prv = {r["label"]: r["value"] for r in _rev(ctx, ps, pe, gb=gb)}
    rows = []
    for k in set(cur) | set(prv):
        c, p = cur.get(k, 0), prv.get(k, 0)
        rows.append({"label": k, "current": c, "previous": p, "change": c - p, "change_pct": safe_pct(c - p, p)})
    rows.sort(key=lambda r: -r["current"])
    if gb == "customer":
        rows = rows[:15]
    c, p = sum(cur.values()), sum(prv.values())
    ch = c - p
    chp = safe_pct(ch, p) or 0
    ins = [_ins(f"Overall: {'up' if ch >= 0 else 'down'} {inr(abs(ch))} ({pct(chp, 1, True)}).", "good" if ch >= 0 else "bad")]
    if rows:
        up = max(rows, key=lambda r: r["change"])
        dn = min(rows, key=lambda r: r["change"])
        if up["change"] > 0:
            ins.append(_ins(f"Biggest gain: {up['label']} (+{inr(up['change'])}, {pct(up['change_pct'] or 0, 1, True)}).", "good"))
        if dn["change"] < 0:
            ins.append(_ins(f"Biggest drop: {dn['label']} (−{inr(abs(dn['change']))}, {pct(dn['change_pct'] or 0, 1, True)}).", "bad"))
    if len(rows) == 2:
        a, b2 = rows
        ins.append(_ins(f"{a['label']} is {inr(a['current'] - b2['current'])} ahead of {b2['label']} in {per['label']}."))
    if per.get("running"):
        ins.append(_ins("Compared like-for-like: the same number of months in each quarter."))
    return {
        "headline": f"Revenue for {per['label']} is {inr(c)}, {'up' if ch >= 0 else 'down'} {pct(abs(chp), 1)} "
                    f"from {inr(p)} in {plbl}.",
        "period_label": f"{per['label']} vs {plbl}",
        "kpis": [{"label": per["label"], "value": c, "fmt": "inr"}, {"label": plbl, "value": p, "fmt": "inr"},
                 {"label": "Change", "value": ch, "fmt": "inr_signed", "tone": "good" if ch >= 0 else "bad"},
                 {"label": "Change %", "value": chp, "fmt": "pct_signed", "tone": "good" if ch >= 0 else "bad"}],
        "chart": {"type": "bar", "x": "label", "data": rows,
                  "series": [{"key": "previous", "label": plbl, "fmt": "inr"}, {"key": "current", "label": per["label"], "fmt": "inr"}]},
        "table": {"columns": [_col("label", DIM_LABELS[gb]), _col("previous", plbl, "inr"), _col("current", per["label"], "inr"),
                              _col("change", "Change", "inr_signed"), _col("change_pct", "Change %", "pct_signed")], "rows": rows},
        "insights": ins,
        "evidence": {"current_period": per["label"], "previous_period": plbl, "current": c, "previous": p,
                     "change": ch, "change_pct": round(chp, 1), "by_group": rows[:10]},
    }


def revenue_trend(ctx: Ctx) -> dict:
    gb = ctx.p("group_by")
    if gb == "customer":
        gb = "bu"
    per = ctx.p("period") or {}
    n = int(per.get("n", 12)) if isinstance(per, dict) and per.get("type") == "last_n_months" else 12
    start = fiscal.add_months(fiscal.month_start(ctx.as_of), -(n - 1))
    b = {"rs": start, "re": ctx.as_of}
    w = where("rev", ctx, b)
    dsel = f", {dim_sql('rev', gb)} AS grp" if gb else ""
    res = run(f"SELECT r.recognized_month m{dsel}, SUM(r.amount_inr) value {FACTS['rev']} "
              f"WHERE r.recognized_month BETWEEN CAST(:rs AS date) AND CAST(:re AS date) AND {w} "
              f"GROUP BY 1{', 2' if gb else ''} ORDER BY 1", b)
    data, groups = {}, []
    for r in res:
        k = f"{r['m']:%b %Y}"
        row = data.setdefault(k, {"label": k, "_m": r["m"]})
        if gb:
            row[r["grp"]] = r["value"]
            if r["grp"] not in groups:
                groups.append(r["grp"])
        else:
            row["value"] = r["value"]
    rows = list(data.values())
    totals = [sum(v for k, v in r.items() if k not in ("label", "_m") and isinstance(v, float)) for r in rows]
    for r, t in zip(rows, totals):
        r["total"] = t
    yoy_m = fiscal.add_months(rows[-1]["_m"], -12) if rows else None
    yb = {"m": yoy_m}
    wy = where("rev", ctx, yb)
    yoy_v = run(f"SELECT COALESCE(SUM(r.amount_inr),0) v {FACTS['rev']} WHERE r.recognized_month = CAST(:m AS date) AND {wy}", yb)[0]["v"]
    for r in rows:
        r.pop("_m")
    first, last = totals[0], totals[-1]
    chp = safe_pct(last - first, first) or 0
    best = rows[totals.index(max(totals))]["label"]
    l3, p3 = sum(totals[-3:]), sum(totals[-6:-3])
    ins = [_ins(f"Monthly revenue went from {inr(first)} ({rows[0]['label']}) to {inr(last)} ({rows[-1]['label']}), "
                f"{pct(chp, 1, True)}.", "good" if chp >= 0 else "bad"),
           _ins(f"Best month: {best} ({inr(max(totals))}).", "good"),
           _ins(f"Last 3 months total {inr(l3)}, {pct(safe_pct(l3 - p3, p3) or 0, 1, True)} vs the 3 months before.",
                "good" if l3 >= p3 else "bad")]
    if yoy_v:
        y = safe_pct(last - yoy_v, yoy_v) or 0
        ins.append(_ins(f"{rows[-1]['label']} is {pct(y, 1, True)} vs the same month last year ({inr(yoy_v)}).",
                        "good" if y >= 0 else "bad"))
    if gb:
        gch = []
        for g in groups:
            a, z = rows[0].get(g, 0) or 0, rows[-1].get(g, 0) or 0
            gch.append((g, safe_pct(z - a, a) or 0))
        gch.sort(key=lambda x: x[1])
        ins.append(_ins(f"Fastest growing: {gch[-1][0]} ({pct(gch[-1][1], 0, True)}); weakest: {gch[0][0]} "
                        f"({pct(gch[0][1], 0, True)}).", "info"))
    series = ([{"key": g, "label": g, "fmt": "inr"} for g in groups] if gb
              else [{"key": "value", "label": "Revenue", "fmt": "inr"}])
    cols = [_col("label", "Month")] + [_col(s["key"], s["label"], "inr") for s in series] + \
           ([_col("total", "Total", "inr")] if gb else [])
    return {
        "headline": f"Over the last {n} months revenue totalled {inr(sum(totals))}; the latest month "
                    f"({rows[-1]['label']}) was {inr(last)}, {pct(chp, 1, True)} vs {rows[0]['label']}.",
        "period_label": f"{rows[0]['label']} – {rows[-1]['label']}",
        "kpis": [{"label": f"Total, {n} months", "value": sum(totals), "fmt": "inr"},
                 {"label": "Latest month", "value": last, "fmt": "inr"},
                 {"label": "Monthly average", "value": sum(totals) / len(totals), "fmt": "inr"},
                 {"label": f"vs {rows[0]['label']}", "value": chp, "fmt": "pct_signed", "tone": "good" if chp >= 0 else "bad"}],
        "chart": {"type": "line", "x": "label", "series": series, "data": rows},
        "table": {"columns": cols, "rows": rows}, "insights": ins,
        "evidence": {"months": [{"month": r["label"], "value": t} for r, t in zip(rows, totals)]},
    }


def revenue_contribution(ctx: Ctx) -> dict:
    gb = ctx.p("group_by", "bu")
    per = resolve_period(ctx)
    n = int(ctx.p("top_n", 10))
    total = _rev(ctx, per["start"], per["end"])
    rows = _rev(ctx, per["start"], per["end"], gb=gb)
    _share_rows(rows, total)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    shown = rows[:n] if gb == "customer" else rows
    top3 = sum(r["value"] for r in rows[:3])
    ins = []
    i = _top_share_insight(rows, total, gb, "revenue")
    if i:
        ins.append(i)
    ins.append(_ins(f"The top 3 {DIM_LABELS[gb].lower()}s bring in {pct(safe_pct(top3, total), 0)} of revenue.",
                    "warn" if (safe_pct(top3, total) or 0) > 60 else "info"))
    if gb == "customer" and rows and rows[0]["share"] > 10:
        ins.append(_ins(f"Customer concentration: {rows[0]['label']} alone is {pct(rows[0]['share'], 0)} of revenue.", "warn"))
    if len(rows) > 1:
        ins.append(_ins(f"Smallest: {rows[-1]['label']} at {inr(rows[-1]['value'])} ({pct(rows[-1]['share'], 1)})."))
    return {
        "headline": (f"{rows[0]['label']} contributes the most revenue in {per['label']}: {inr(rows[0]['value'])} "
                     f"({pct(rows[0]['share'], 0)} of {inr(total)})." if rows else "No revenue in this period."),
        "period_label": per["label"],
        "kpis": [{"label": "Total revenue", "value": total, "fmt": "inr"},
                 {"label": f"#1 – {rows[0]['label']}" if rows else "#1", "value": rows[0]["share"] if rows else 0, "fmt": "pct"},
                 {"label": "Top 3 share", "value": safe_pct(top3, total) or 0, "fmt": "pct"}],
        "chart": {"type": "pie" if len(shown) <= 6 else "hbar", "x": "label", "data": shown,
                  "series": [{"key": "value", "label": "Revenue", "fmt": "inr"}]},
        "table": {"columns": [_col("rank", "#", "int"), _col("label", DIM_LABELS[gb]), _col("value", "Revenue", "inr"),
                              _col("share", "Share", "pct")], "rows": shown},
        "insights": ins,
        "evidence": {"period": per["label"], "total": total, "ranking": [{"label": r["label"], "value": r["value"],
                                                                         "share_pct": round(r["share"], 1)} for r in shown]},
    }


def revenue_change_drivers(ctx: Ctx) -> dict:
    per = resolve_period(ctx)
    ps, pe, plbl = _comparable_prev(per, ctx.as_of)

    def diff(dim, limit=None):
        cur = {r["label"]: r["value"] for r in _rev(ctx, per["start"], per["end"], gb=dim)}
        prv = {r["label"]: r["value"] for r in _rev(ctx, ps, pe, gb=dim)}
        out = [{"label": k, "current": cur.get(k, 0), "previous": prv.get(k, 0),
                "change": cur.get(k, 0) - prv.get(k, 0),
                "change_pct": safe_pct(cur.get(k, 0) - prv.get(k, 0), prv.get(k, 0))} for k in set(cur) | set(prv)]
        out.sort(key=lambda r: r["change"])
        return out

    by_bu, by_cust, by_prac = diff("bu"), diff("customer"), diff("practice")
    c = sum(r["current"] for r in by_bu)
    p = sum(r["previous"] for r in by_bu)
    ch = c - p
    chp = safe_pct(ch, p) or 0
    neg = [r for r in by_cust if r["change"] < 0]
    pos = [r for r in reversed(by_cust) if r["change"] > 0]
    gross_neg = sum(r["change"] for r in neg)
    for r in by_cust:
        r["share_of_change"] = safe_pct(r["change"], gross_neg) if r["change"] < 0 and gross_neg else None
    # cross-domain evidence: where did the biggest decliner's work sit, and is there pipeline to replace it?
    cust_bu = {}
    if neg:
        b = {"c": neg[0]["label"], "rs": ps, "re": per["end"]}
        w = where("rev", ctx, b)
        cust_bu = {r["label"]: r["value"] for r in run(
            f"SELECT b.name label, SUM(CASE WHEN r.recognized_month >= CAST(:cs AS date) THEN r.amount_inr ELSE -r.amount_inr END) value "
            f"{FACTS['rev']} WHERE c.name = :c AND r.recognized_month BETWEEN CAST(:rs AS date) AND CAST(:re AS date) "
            f"AND (r.recognized_month >= CAST(:cs AS date) OR r.recognized_month <= CAST(:pe AS date)) AND {w} GROUP BY 1",
            {**b, "cs": per["start"], "pe": pe})}
    pipe = None
    if neg and "Sales" in ctx.user.domains:
        b = {"c": neg[0]["label"]}
        w = where("opp", ctx, b)
        pipe = run(f"SELECT COALESCE(SUM(o.value_inr),0) v, COUNT(*) n {FACTS['opp']} WHERE o.status='Open' AND c.name=:c AND {w}", b)[0]
    ins = []
    if ch < 0:
        head = (f"Revenue is down {inr(abs(ch))} ({pct(chp, 1, True)}) in {per['label']} vs {plbl}. "
                f"The largest measured driver is {neg[0]['label']} (−{inr(abs(neg[0]['change']))}).")
    elif neg:
        head = (f"Revenue has not declined: it is up {inr(ch)} ({pct(chp, 1, True)}) vs {plbl}, "
                f"although {neg[0]['label']} fell by {inr(abs(neg[0]['change']))}.")
    else:
        head = f"Revenue has not declined: it is up {inr(ch)} ({pct(chp, 1, True)}) vs {plbl}."
    if neg:
        top3 = sum(r["change"] for r in neg[:3])
        ins.append(_ins(f"The 3 biggest customer declines ({', '.join(r['label'] for r in neg[:3])}) add up to "
                        f"−{inr(abs(top3))}.", "bad"))
        if cust_bu:
            worst_bu = min(cust_bu.items(), key=lambda kv: kv[1])
            ins.append(_ins(f"Most of {neg[0]['label']}'s drop is in {worst_bu[0]} (−{inr(abs(worst_bu[1]))}).", "bad"))
    bu_neg = [r for r in by_bu if r["change"] < 0]
    bu_pos = [r for r in by_bu if r["change"] > 0]
    if bu_neg:
        ins.append(_ins(f"Business units that fell: " + ", ".join(f"{r['label']} (−{inr(abs(r['change']))})" for r in bu_neg) + ".", "bad"))
    if bu_pos:
        ins.append(_ins(f"Offsetting growth: " + ", ".join(f"{r['label']} (+{inr(r['change'])})" for r in reversed(bu_pos)) + ".", "good"))
    if pipe is not None and neg:
        ins.append(_ins(f"{neg[0]['label']} has {inr(pipe['v'])} of open pipeline ({plural(pipe['n'], 'deal')}) "
                        "that could replace some of the lost revenue.", "info"))
    chart_rows = (neg[:6] + pos[:3])
    chart_rows.sort(key=lambda r: r["change"])
    return {
        "headline": head, "period_label": f"{per['label']} vs {plbl} (like-for-like)",
        "kpis": [{"label": per["label"], "value": c, "fmt": "inr"}, {"label": plbl, "value": p, "fmt": "inr"},
                 {"label": "Change", "value": ch, "fmt": "inr_signed", "tone": "good" if ch >= 0 else "bad"},
                 {"label": "Change %", "value": chp, "fmt": "pct_signed", "tone": "good" if ch >= 0 else "bad"}],
        "chart": {"type": "diverging", "x": "label", "data": chart_rows,
                  "series": [{"key": "change", "label": "Change vs previous", "fmt": "inr_signed"}]},
        "table": {"columns": [_col("label", "Customer"), _col("previous", plbl, "inr"), _col("current", per["label"], "inr"),
                              _col("change", "Change", "inr_signed"), _col("change_pct", "Change %", "pct_signed")],
                  "rows": by_cust[:12]},
        "insights": ins,
        "notes": ["These are measured contributors. The data shows WHERE revenue changed, not WHY – reasons need confirmation "
                  "with the business unit or account owners."],
        "evidence": {"current_period": per["label"], "previous_period": plbl, "current": c, "previous": p, "change": ch,
                     "change_pct": round(chp, 1),
                     "by_business_unit": [{k: r[k] for k in ("label", "previous", "current", "change")} for r in by_bu],
                     "largest_customer_declines": [{k: r[k] for k in ("label", "previous", "current", "change")} for r in neg[:5]],
                     "largest_customer_increases": [{k: r[k] for k in ("label", "previous", "current", "change")} for r in pos[:3]],
                     "by_practice": [{k: r[k] for k in ("label", "change")} for r in by_prac],
                     "top_decliner_change_by_bu": cust_bu,
                     "top_decliner_open_pipeline": pipe},
    }


# ============================================================ BILLING
OUTSTANDING = "(i.amount_inr - pay.paid)"
OVERDUE_BASE = (f"i.invoice_date <= CAST(:as_of AS date) AND i.due_date < CAST(:as_of AS date) "
                f"AND {OUTSTANDING} > 1 AND i.status <> 'Pending Approval'")


def _unbilled(ctx: Ctx, gb: str, extra_measures=""):
    b = {"as_of": ctx.as_of}
    w = where("unb", ctx, b)
    t = run(f"""SELECT COALESCE(SUM(u.amount_inr),0) v, COUNT(*) n,
                COALESCE(AVG(CAST(:as_of AS date) - u.work_completed_date),0) age,
                COALESCE(SUM(u.amount_inr) FILTER (WHERE CAST(:as_of AS date) - u.work_completed_date > 30),0) old
                {FACTS['unb']} WHERE NOT u.is_billed AND {w}""", b)[0]
    rows = _group("unb", "SUM(u.amount_inr) value, COUNT(*) count, MAX(CAST(:as_of AS date) - u.work_completed_date) oldest"
                  + extra_measures, ctx, gb, "NOT u.is_billed", {"as_of": ctx.as_of})
    _share_rows(rows, t["v"])
    big = run(f"""SELECT c.name customer, b.name bu, u.amount_inr value, u.blocker,
                  (CAST(:as_of AS date) - u.work_completed_date) age
                  {FACTS['unb']} WHERE NOT u.is_billed AND {w} ORDER BY u.amount_inr DESC LIMIT 5""", b)
    blk = _group("unb", "SUM(u.amount_inr) value, COUNT(*) count", ctx, "blocker", "NOT u.is_billed", {"as_of": ctx.as_of})
    return t, rows, big, blk


def pending_billing(ctx: Ctx) -> dict:
    gb = ctx.p("group_by", "bu")
    t, rows, big, blk = _unbilled(ctx, gb)
    ins = []
    if rows and gb != "blocker":
        i = _top_share_insight(rows, t["v"], gb, "pending billing")
        if i:
            ins.append(i)
    if blk:
        ins.append(_ins(f"Main reason work is not billed: '{blk[0]['label']}' – {inr(blk[0]['value'])} "
                        f"({pct(safe_pct(blk[0]['value'], t['v']), 0)}).", "warn"))
    if big:
        g = big[0]
        ins.append(_ins(f"Single largest item: {g['customer']} ({g['bu']}) {inr(g['value'])}, waiting {g['age']} days – "
                        f"{g['blocker'].lower()}.", "bad" if g["age"] > 30 else "warn"))
    ins.append(_ins(f"{inr(t['old'])} ({pct(safe_pct(t['old'], t['v']), 0)}) has been waiting more than 30 days.",
                    "bad" if (safe_pct(t["old"], t["v"]) or 0) > 40 else "warn"))
    head = f"{inr(t['v'])} of delivered work is waiting to be billed ({plural(t['n'], 'item')})."
    if rows and len(rows) > 1:
        head += f" {rows[0]['label']} has the most: {inr(rows[0]['value'])} ({pct(rows[0]['share'], 0)})."
    return {
        "headline": head, "period_label": f"As of {ctx.as_of:%d %b %Y}",
        "kpis": [{"label": "Pending billing", "value": t["v"], "fmt": "inr"},
                 {"label": "Items", "value": t["n"], "fmt": "int"},
                 {"label": "Average wait", "value": t["age"], "fmt": "days"},
                 {"label": "Waiting > 30 days", "value": t["old"], "fmt": "inr", "tone": "warn"}],
        "chart": _bar(rows, [{"key": "value", "label": "Pending billing", "fmt": "inr"}],
                      kind="hbar" if len(rows) > 7 else "bar"),
        "table": {"columns": [_col("label", DIM_LABELS[gb]), _col("value", "Amount", "inr"), _col("count", "Items", "int"),
                              _col("oldest", "Oldest (days)", "int"), _col("share", "Share", "pct")], "rows": rows},
        "insights": ins,
        "notes": ["Pending billing = work delivered and billable but not yet invoiced. It is different from overdue "
                  "billing (invoices sent and past their due date)."],
        "evidence": {"total": t["v"], "items": t["n"], "avg_days_waiting": round(t["age"], 0), "older_than_30_days": t["old"],
                     f"by_{gb}": [{"label": r["label"], "value": r["value"], "count": r["count"]} for r in rows[:8]],
                     "by_reason": [{"label": r["label"], "value": r["value"], "count": r["count"]} for r in blk],
                     "largest_items": big},
    }


def pending_billing_by_bu(ctx: Ctx) -> dict:
    gb = ctx.p("group_by", "bu")
    t, rows, big, blk = _unbilled(ctx, gb)
    # main blocker per group
    if gb == "bu":
        b = {"as_of": ctx.as_of}
        w = where("unb", ctx, b)
        mb = run(f"""SELECT DISTINCT ON (b.name) b.name label, u.blocker, SUM(u.amount_inr) v
                    {FACTS['unb']} WHERE NOT u.is_billed AND {w} GROUP BY 1, 2 ORDER BY 1, 3 DESC""", b)
        mbm = {r["label"]: r["blocker"] for r in mb}
        for r in rows:
            r["main_reason"] = mbm.get(r["label"], "–")
    ins = []
    if len(rows) > 1:
        ins.append(_ins(f"{rows[0]['label']} has {pct(rows[0]['share'], 0)} of all pending billing.",
                        "warn" if rows[0]["share"] > 35 else "info"))
        ins.append(_ins(f"Lowest: {rows[-1]['label']} at {inr(rows[-1]['value'])}."))
    top_bu_items = [x for x in big if rows and x["bu"] == rows[0]["label"]]
    if top_bu_items:
        x = top_bu_items[0]
        ins.append(_ins(f"In {rows[0]['label']}, the biggest item is {x['customer']} ({inr(x['value'])}, "
                        f"{x['age']} days) – {x['blocker'].lower()}.", "bad"))
    if blk:
        ins.append(_ins(f"Across all units the top blocker is '{blk[0]['label']}' ({inr(blk[0]['value'])}).", "warn"))
    cols = [_col("label", DIM_LABELS[gb]), _col("value", "Pending billing", "inr"), _col("count", "Items", "int"),
            _col("oldest", "Oldest (days)", "int"), _col("share", "Share", "pct")]
    if gb == "bu":
        cols.append(_col("main_reason", "Main reason"))
    return {
        "headline": (f"{rows[0]['label']} has the highest pending billing: {inr(rows[0]['value'])} "
                     f"({pct(rows[0]['share'], 0)} of {inr(t['v'])})." if rows else "There is no pending billing."),
        "period_label": f"As of {ctx.as_of:%d %b %Y}",
        "kpis": [{"label": "Total pending billing", "value": t["v"], "fmt": "inr"},
                 {"label": f"#1 – {rows[0]['label']}" if rows else "#1", "value": rows[0]["value"] if rows else 0, "fmt": "inr"},
                 {"label": "Items", "value": t["n"], "fmt": "int"}],
        "chart": _bar(rows, [{"key": "value", "label": "Pending billing", "fmt": "inr"}], kind="hbar"),
        "table": {"columns": cols, "rows": rows}, "insights": ins,
        "evidence": {"total": t["v"], "ranking": [{k: r.get(k) for k in ("label", "value", "count", "oldest", "main_reason")} for r in rows],
                     "by_reason": blk, "largest_items": big},
    }


def overdue_by_customer(ctx: Ctx) -> dict:
    gb = ctx.p("group_by", "customer")
    n = int(ctx.p("top_n", 10))
    b = {"as_of": ctx.as_of}
    w = where("inv", ctx, b)
    t = run(f"""SELECT COALESCE(SUM({OUTSTANDING}),0) v, COUNT(*) n, COUNT(DISTINCT c.id) nc,
                COALESCE(SUM({OUTSTANDING}) FILTER (WHERE CAST(:as_of AS date) - i.due_date > 90),0) v90,
                COUNT(*) FILTER (WHERE i.status='Disputed') nd
                {FACTS['inv']} WHERE {OVERDUE_BASE} AND {w}""", b)[0]
    rows = _group("inv", f"""SUM({OUTSTANDING}) value, COUNT(*) count,
                  MAX(CAST(:as_of AS date) - i.due_date) oldest,
                  AVG(CAST(:as_of AS date) - i.due_date) avg_days,
                  COALESCE(SUM({OUTSTANDING}) FILTER (WHERE CAST(:as_of AS date) - i.due_date > 90),0) over90""",
                  ctx, gb, OVERDUE_BASE, {"as_of": ctx.as_of})
    _share_rows(rows, t["v"])
    shown = rows[:n] if gb == "customer" else rows
    for i, r in enumerate(shown, 1):
        r["rank"] = i
    top3 = sum(r["value"] for r in rows[:3])
    ins = []
    if rows:
        ins.append(_ins(f"The top 3 ({', '.join(r['label'] for r in rows[:3])}) owe {inr(top3)} – "
                        f"{pct(safe_pct(top3, t['v']), 0)} of all overdue money.", "bad" if (safe_pct(top3, t["v"]) or 0) > 50 else "warn"))
        r0 = rows[0]
        ins.append(_ins(f"{r0['label']}'s overdue invoices are on average {r0['avg_days']:.0f} days late "
                        f"(oldest {r0['oldest']} days).", "bad" if r0["avg_days"] > 60 else "warn"))
    ins.append(_ins(f"{inr(t['v90'])} ({pct(safe_pct(t['v90'], t['v']), 0)}) is more than 90 days past due.",
                    "bad" if t["v90"] else "good"))
    if t["nd"]:
        ins.append(_ins(f"{plural(t['nd'], 'overdue invoice')} are disputed by the customer.", "warn"))
    return {
        "headline": (f"{rows[0]['label']} has the highest overdue billing at {inr(rows[0]['value'])}. "
                     f"Total overdue across {plural(t['nc'], 'customer')} is {inr(t['v'])}." if rows
                     else "There is no overdue billing."),
        "period_label": f"As of {ctx.as_of:%d %b %Y}",
        "kpis": [{"label": "Total overdue", "value": t["v"], "fmt": "inr", "tone": "bad"},
                 {"label": "Overdue invoices", "value": t["n"], "fmt": "int"},
                 {"label": "Customers", "value": t["nc"], "fmt": "int"},
                 {"label": "Over 90 days", "value": t["v90"], "fmt": "inr", "tone": "bad" if t["v90"] else None}],
        "chart": _bar(shown, [{"key": "value", "label": "Overdue", "fmt": "inr"}], kind="hbar"),
        "table": {"columns": [_col("rank", "#", "int"), _col("label", DIM_LABELS[gb]), _col("value", "Overdue amount", "inr"),
                              _col("count", "Invoices", "int"), _col("avg_days", "Avg days late", "int"),
                              _col("over90", "Over 90 days", "inr"), _col("share", "Share", "pct")], "rows": shown},
        "insights": ins,
        "notes": ["Overdue = invoice sent, balance still outstanding after payments, and due date has passed."],
        "evidence": {"total_overdue": t["v"], "invoices": t["n"], "over_90_days": t["v90"], "disputed": t["nd"],
                     "ranking": [{k: r[k] for k in ("label", "value", "count", "avg_days")} for r in shown]},
    }


STATUS_SQL = (f"CASE WHEN i.status='Pending Approval' THEN 'Pending approval' WHEN i.status='Disputed' THEN 'Disputed' "
              f"WHEN {OUTSTANDING} <= 1 THEN 'Paid' WHEN i.due_date < CAST(:as_of AS date) THEN 'Overdue' "
              f"WHEN pay.paid > 0 THEN 'Partially paid' ELSE 'Not yet due' END")


def billing_status(ctx: Ctx) -> dict:
    per = resolve_period(ctx, default="fy")
    gb = ctx.p("group_by")
    b = {"as_of": ctx.as_of, "s": per["start"], "e": per["end"]}
    w = where("inv", ctx, b)
    base = "i.invoice_date BETWEEN CAST(:s AS date) AND CAST(:e AS date)"
    rows = run(f"""SELECT {STATUS_SQL} label, COUNT(*) count, SUM(i.amount_inr) value, SUM({OUTSTANDING}) outstanding
                   {FACTS['inv']} WHERE {base} AND {w} GROUP BY 1 ORDER BY 3 DESC""", b)
    inv_total = sum(r["value"] for r in rows)
    outst = sum(r["outstanding"] for r in rows)
    overdue = next((r["outstanding"] for r in rows if r["label"] == "Overdue"), 0)
    _share_rows(rows, inv_total)
    collected = inv_total - outst
    coll = safe_pct(collected, inv_total) or 0
    ins = [_ins(f"{pct(coll, 0)} of the amount invoiced in {per['label']} has been collected ({inr(collected)}).",
                "good" if coll > 80 else "warn"),
           _ins(f"Overdue is {inr(overdue)} – {pct(safe_pct(overdue, outst), 0)} of everything still outstanding.",
                "bad" if (safe_pct(overdue, outst) or 0) > 30 else "warn")]
    for r in rows:
        if r["label"] == "Disputed":
            ins.append(_ins(f"{plural(r['count'], 'invoice')} ({inr(r['outstanding'])}) are disputed.", "warn"))
        if r["label"] == "Pending approval":
            ins.append(_ins(f"{plural(r['count'], 'invoice')} ({inr(r['value'])}) are waiting for internal approval before sending."))
    chart = {"type": "pie", "x": "label", "data": rows, "series": [{"key": "value", "label": "Invoice amount", "fmt": "inr"}]}
    table = {"columns": [_col("label", "Status", "badge"), _col("count", "Invoices", "int"), _col("value", "Invoice amount", "inr"),
                         _col("outstanding", "Still outstanding", "inr"), _col("share", "Share of amount", "pct")], "rows": rows}
    if gb and gb in ("bu", "customer", "geography", "practice"):
        g = run(f"""SELECT {dim_sql('inv', gb)} label, SUM(i.amount_inr) invoiced,
                    SUM(i.amount_inr) - SUM({OUTSTANDING}) paid,
                    SUM({OUTSTANDING}) FILTER (WHERE {STATUS_SQL} = 'Overdue') overdue,
                    SUM({OUTSTANDING}) FILTER (WHERE {STATUS_SQL} <> 'Overdue') other_open
                    {FACTS['inv']} WHERE {base} AND {w} GROUP BY 1 ORDER BY 2 DESC""", b)
        for r in g:
            r["overdue"] = r["overdue"] or 0.0
            r["other_open"] = r["other_open"] or 0.0
        chart = {"type": "bar", "x": "label", "stacked": True, "data": g,
                 "series": [{"key": "paid", "label": "Paid", "fmt": "inr"}, {"key": "other_open", "label": "Open, not overdue", "fmt": "inr"},
                            {"key": "overdue", "label": "Overdue", "fmt": "inr"}]}
        table = {"columns": [_col("label", DIM_LABELS[gb]), _col("invoiced", "Invoiced", "inr"), _col("paid", "Paid", "inr"),
                             _col("other_open", "Open, not overdue", "inr"), _col("overdue", "Overdue", "inr")], "rows": g}
    return {
        "headline": f"In {per['label']} we raised {plural(sum(r['count'] for r in rows), 'invoice')} worth {inr(inv_total)}: "
                    f"{pct(coll, 0)} collected, {inr(overdue)} overdue.",
        "period_label": f"Invoices raised in {per['label']}",
        "kpis": [{"label": "Invoiced", "value": inv_total, "fmt": "inr"}, {"label": "Collected", "value": collected, "fmt": "inr",
                                                                          "sub": pct(coll, 0)},
                 {"label": "Outstanding", "value": outst, "fmt": "inr"}, {"label": "Overdue", "value": overdue, "fmt": "inr", "tone": "bad"}],
        "chart": chart, "table": table, "insights": ins,
        "evidence": {"period": per["label"], "invoiced": inv_total, "collected": collected, "outstanding": outst,
                     "statuses": [{k: r[k] for k in ("label", "count", "value", "outstanding")} for r in rows]},
    }


def overdue_trend(ctx: Ctx) -> dict:
    gb = ctx.p("group_by")
    per = ctx.p("period") or {}
    n = int(per.get("n", 6)) if isinstance(per, dict) and per.get("type") == "last_n_months" else 6
    dates = [fiscal.month_end(fiscal.add_months(fiscal.month_start(ctx.as_of), -k)) for k in range(n - 1, 0, -1)] + [ctx.as_of]
    b = {"dates": dates}
    w = where("inv", ctx, b)
    dsel = f", {dim_sql('inv', gb)} AS grp" if gb else ""
    sql = f"""WITH d AS (SELECT unnest(CAST(:dates AS date[])) AS d)
      SELECT d.d{dsel}, SUM(GREATEST(i.amount_inr - COALESCE(
               (SELECT SUM(pm.amount_inr) FROM payments pm WHERE pm.invoice_id = i.id AND pm.paid_date <= d.d), 0), 0)) value
      FROM d JOIN invoices i ON i.invoice_date <= d.d AND i.due_date < d.d AND i.status <> 'Pending Approval'
      JOIN business_units b ON b.id=i.bu_id JOIN practices p ON p.id=i.practice_id JOIN geographies g ON g.id=i.geography_id
      JOIN customers c ON c.id=i.customer_id
      WHERE {w} GROUP BY 1{', 2' if gb else ''} ORDER BY 1"""
    res = run(sql, b)
    data, groups = {}, []
    for r in res:
        k = "Today" if r["d"] == ctx.as_of else f"{r['d']:%b %Y}"
        row = data.setdefault(k, {"label": k})
        if gb:
            row[r["grp"]] = r["value"]
            if r["grp"] not in groups:
                groups.append(r["grp"])
        else:
            row["value"] = r["value"]
    rows = list(data.values())
    totals = [sum(v for k, v in r.items() if k != "label" and isinstance(v, float)) for r in rows]
    for r, t in zip(rows, totals):
        r["total"] = t
    first, last = totals[0], totals[-1]
    chp = safe_pct(last - first, first) or 0
    worse = chp > 0
    ins = [_ins(f"Overdue moved from {inr(first)} ({rows[0]['label']}) to {inr(last)} today ({pct(chp, 1, True)}) – "
                f"{'getting worse' if worse else 'improving'}.", "bad" if worse else "good"),
           _ins(f"Peak: {rows[totals.index(max(totals))]['label']} at {inr(max(totals))}.")]
    if len(totals) >= 2:
        m = safe_pct(totals[-1] - totals[-2], totals[-2]) or 0
        ins.append(_ins(f"Since {rows[-2]['label']}: {pct(m, 1, True)}.", "bad" if m > 0 else "good"))
    series = ([{"key": g, "label": g, "fmt": "inr"} for g in groups] if gb else [{"key": "value", "label": "Overdue", "fmt": "inr"}])
    return {
        "headline": f"Overdue billing is {inr(last)} today, {'up' if worse else 'down'} {pct(abs(chp), 1)} from "
                    f"{inr(first)} in {rows[0]['label']}.",
        "period_label": f"Month-end balances, last {n} months",
        "kpis": [{"label": "Overdue today", "value": last, "fmt": "inr", "tone": "bad"},
                 {"label": rows[0]["label"], "value": first, "fmt": "inr"},
                 {"label": "Change", "value": chp, "fmt": "pct_signed", "tone": "bad" if worse else "good"}],
        "chart": {"type": "line", "x": "label", "series": series, "data": rows, "lower_is_better": True},
        "table": {"columns": [_col("label", "Month")] + [_col(s["key"], s["label"], "inr") for s in series]
                  + ([_col("total", "Total", "inr")] if gb else []), "rows": rows},
        "insights": ins,
        "evidence": {"months": [{"month": r["label"], "value": t} for r, t in zip(rows, totals)], "change_pct": round(chp, 1)},
    }


def long_pending_invoices(ctx: Ctx) -> dict:
    days = int(ctx.p("days", 90))
    gb = ctx.p("group_by")
    b = {"as_of": ctx.as_of, "days": days}
    w = where("inv", ctx, b)
    rows = run(f"""SELECT i.invoice_no, c.name customer, b.name bu, i.invoice_date, i.due_date,
                   (CAST(:as_of AS date) - i.due_date) days_overdue, i.amount_inr amount, {OUTSTANDING} outstanding,
                   i.status
                   {FACTS['inv']} WHERE {OVERDUE_BASE} AND CAST(:as_of AS date) - i.due_date > :days AND {w}
                   ORDER BY days_overdue DESC""", b)
    allod = run(f"SELECT COALESCE(SUM({OUTSTANDING}),0) v {FACTS['inv']} WHERE {OVERDUE_BASE} AND {w}", b)[0]["v"]
    val = sum(r["outstanding"] for r in rows)
    cust = {}
    for r in rows:
        k = r["customer"] if gb != "bu" else r["bu"]
        g = cust.setdefault(k, {"label": k, "value": 0.0, "count": 0, "oldest": 0})
        g["value"] += r["outstanding"]
        g["count"] += 1
        g["oldest"] = max(g["oldest"], r["days_overdue"])
    grows = sorted(cust.values(), key=lambda r: -r["value"])
    ins = []
    if rows:
        o = rows[0]
        ins.append(_ins(f"Oldest: {o['invoice_no']} from {o['customer']} – {o['days_overdue']} days past due ({inr(o['outstanding'])}).", "bad"))
        ins.append(_ins(f"{grows[0]['label']} accounts for {pct(safe_pct(grows[0]['value'], val), 0)} of this amount "
                        f"({plural(grows[0]['count'], 'invoice')}).", "bad"))
        ins.append(_ins(f"These invoices are {pct(safe_pct(val, allod), 0)} of all overdue money ({inr(allod)})."))
        if len(grows) <= 3:
            ins.append(_ins(f"Only {plural(len(grows), 'customer')} involved – a focused collections push could clear most of it.", "info"))
    if gb:
        table = {"columns": [_col("label", DIM_LABELS.get(gb if gb == "bu" else "customer")), _col("value", "Outstanding", "inr"),
                             _col("count", "Invoices", "int"), _col("oldest", "Oldest (days)", "int")], "rows": grows}
    else:
        table = {"columns": [_col("invoice_no", "Invoice"), _col("customer", "Customer"), _col("bu", "Business Unit"),
                             _col("invoice_date", "Invoice date", "date"), _col("due_date", "Due date", "date"),
                             _col("days_overdue", "Days past due", "int"), _col("outstanding", "Outstanding", "inr"),
                             _col("status", "Status", "badge")], "rows": rows}
    return {
        "headline": (f"{plural(len(rows), 'invoice')} worth {inr(val)} are more than {days} days past due, "
                     f"from {plural(len(grows), 'customer')}." if rows else f"No invoices are more than {days} days past due."),
        "period_label": f"As of {ctx.as_of:%d %b %Y} · measured from due date",
        "kpis": [{"label": f"Invoices > {days} days", "value": len(rows), "fmt": "int", "tone": "bad" if rows else "good"},
                 {"label": "Outstanding", "value": val, "fmt": "inr"},
                 {"label": "Customers", "value": len(grows), "fmt": "int"},
                 {"label": "Oldest", "value": rows[0]["days_overdue"] if rows else 0, "fmt": "days"}],
        "chart": _bar(grows, [{"key": "value", "label": "Outstanding", "fmt": "inr"}], kind="hbar") if grows else None,
        "table": table, "insights": ins,
        "notes": [f"Age is counted from the invoice due date. Change the threshold by asking e.g. 'more than 60 days'."],
        "evidence": {"threshold_days": days, "count": len(rows), "outstanding": val, "share_of_overdue_pct": safe_pct(val, allod),
                     "by_customer": grows[:8]},
    }


HANDLERS = {
    "sales_pipeline": sales_pipeline, "committed_forecast": committed_forecast, "at_risk_deals": at_risk_deals,
    "top_deals": top_deals, "pipeline_compare": pipeline_compare, "pipeline_trend": pipeline_trend,
    "total_revenue": total_revenue, "revenue_vs_target": revenue_vs_target, "revenue_compare": revenue_compare,
    "revenue_trend": revenue_trend, "revenue_contribution": revenue_contribution,
    "revenue_change_drivers": revenue_change_drivers, "pending_billing": pending_billing,
    "pending_billing_by_bu": pending_billing_by_bu, "overdue_by_customer": overdue_by_customer,
    "billing_status": billing_status, "overdue_trend": overdue_trend, "long_pending_invoices": long_pending_invoices,
}


# ============================================================ home tiles
def home_kpis(ctx: Ctx) -> list[dict]:
    tiles = []
    d = ctx.user.domains
    if "Sales" in d:
        b = {"as_of": ctx.as_of}
        w = where("opp", ctx, b)
        r = run(f"SELECT COALESCE(SUM(o.value_inr),0) v, COUNT(*) n, COUNT(*) FILTER (WHERE o.expected_close_date < CAST(:as_of AS date)) late "
                f"{FACTS['opp']} WHERE o.status='Open' AND {w}", b)[0]
        tiles.append({"id": "pipeline", "label": "Sales pipeline", "value": r["v"], "fmt": "inr",
                      "sub": f"{r['n']} open deals · {r['late']} past close date", "tone": "warn" if r["late"] else None,
                      "question_id": "SAL-001"})
    if "Revenue" in d:
        per = resolve_period(Ctx(ctx.user, ctx.as_of, {}))
        rev = _rev(ctx, per["start"], per["end"])
        tgt = _targets(ctx, per) or 0
        proj = rev * _months_factor(per)
        ach = safe_pct(proj, tgt) or 0
        tiles.append({"id": "revenue", "label": f"Revenue {per['fq'].label}", "value": rev, "fmt": "inr",
                      "sub": f"Projected {pct(ach, 0)} of {inr(tgt)} target", "tone": "good" if ach >= 100 else "bad",
                      "progress": min(ach, 130), "question_id": "REV-002"})
    if "Billing" in d:
        b = {"as_of": ctx.as_of}
        w = where("unb", ctx, b)
        r = run(f"SELECT COALESCE(SUM(u.amount_inr),0) v, COUNT(*) n {FACTS['unb']} WHERE NOT u.is_billed AND {w}", b)[0]
        tiles.append({"id": "pending", "label": "Pending billing", "value": r["v"], "fmt": "inr",
                      "sub": f"{r['n']} items not yet invoiced", "tone": "warn", "question_id": "BIL-001"})
        b = {"as_of": ctx.as_of}
        w = where("inv", ctx, b)
        r = run(f"SELECT COALESCE(SUM({OUTSTANDING}),0) v, COALESCE(SUM({OUTSTANDING}) FILTER (WHERE CAST(:as_of AS date) - i.due_date > 90),0) v90 "
                f"{FACTS['inv']} WHERE {OVERDUE_BASE} AND {w}", b)[0]
        tiles.append({"id": "overdue", "label": "Overdue billing", "value": r["v"], "fmt": "inr",
                      "sub": f"{inr(r['v90'])} over 90 days", "tone": "bad", "question_id": "BIL-002"})
    return tiles
