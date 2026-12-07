"""Management insights: strategic conclusions and charts, computed from Nabd's own data.

Charts are drawn server-side as SVG geometry (no chart library, nothing loaded from outside), following
the dataviz rules: one accent hue for the data that matters (#DC5028, validated on the dark surface),
neutral grey for references, thin marks with 4px rounded data-ends, hairline grids, selective labels,
a hover/focus tooltip on every mark, and a table view for every chart.
"""
import json
import math
from datetime import date, timedelta

import retail
import scoring

W, H = 640, 240                     # SVG viewBox for line/column charts
PAD = dict(l=48, r=24, t=16, b=36)


def _nice_max(v):
    for step in (0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000,
                 2500, 5000, 10000, 20000, 25000, 50000, 100000):
        if v <= step * 4:
            return step * 4, step
    return v, v / 4


def _ticks(vmax, fmt):
    top, step = _nice_max(vmax or 1)
    return top, [(i * step, fmt(i * step)) for i in range(5)]


def _bar_path(x0, x1, y, h, r=4):
    """Horizontal bar: square at the baseline (x0), 4px rounded data-end (x1)."""
    r = max(0, min(r, (x1 - x0), h / 2))
    return (f"M{x0:.1f},{y:.1f} H{x1 - r:.1f} Q{x1:.1f},{y:.1f} {x1:.1f},{y + r:.1f} V{y + h - r:.1f} "
            f"Q{x1:.1f},{y + h:.1f} {x1 - r:.1f},{y + h:.1f} H{x0:.1f} Z")


def _col_path(x, w, y0, y1, r=4):
    """Column: square at the baseline (y0), 4px rounded top (y1)."""
    r = max(0, min(r, (y0 - y1), w / 2))
    return (f"M{x:.1f},{y0:.1f} V{y1 + r:.1f} Q{x:.1f},{y1:.1f} {x + r:.1f},{y1:.1f} H{x + w - r:.1f} "
            f"Q{x + w:.1f},{y1:.1f} {x + w:.1f},{y1 + r:.1f} V{y0:.1f} Z")


def line_chart(points, fmt, label_last=True):
    """points: [(x_label, value)]. Returns geometry for a single-series line with a 10% area wash."""
    vmax = max(v for _, v in points)
    top, ticks = _ticks(vmax, fmt)
    pw, ph = W - PAD["l"] - PAD["r"], H - PAD["t"] - PAD["b"]
    n = len(points)
    xs = [PAD["l"] + pw * i / max(1, n - 1) for i in range(n)]
    ys = [PAD["t"] + ph * (1 - v / top) for _, v in points]
    path = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    base = PAD["t"] + ph
    area = path + f" L{xs[-1]:.1f},{base:.1f} L{xs[0]:.1f},{base:.1f} Z"
    step = max(1, n // 6)
    return {"w": W, "h": H, "path": path, "area": area, "base": base, "left": PAD["l"], "right": W - PAD["r"],
            "yticks": [(PAD["t"] + ph * (1 - v / top), lab) for v, lab in ticks],
            "xticks": [(xs[i], points[i][0]) for i in range(0, n, step)],
            "pts": [{"x": x, "y": y, "label": lab, "value": fmt(v)} for x, y, (lab, v) in zip(xs, ys, points)],
            "end": {"x": xs[-1], "y": ys[-1], "value": fmt(points[-1][1])} if label_last else None}


def hbars(items, fmt, width=640, bar=18, gap=14, label_w=190):
    """items: [(label, value)] sorted. Ranked horizontal bars, value at the tip."""
    vmax = max([v for _, v in items] + [1])
    x0, x1max = label_w, width - 70
    rows = []
    for i, (lab, v) in enumerate(items):
        y = 8 + i * (bar + gap)
        x1 = x0 + max(2, (x1max - x0) * v / vmax)
        rows.append({"y": y, "ty": y + bar / 2, "label": lab, "value": fmt(v), "path": _bar_path(x0, x1, y, bar),
                     "tip_x": x1 + 8, "hit_y": y - gap / 2, "hit_h": bar + gap})
    return {"w": width, "h": 8 + len(items) * (bar + gap), "x0": x0, "rows": rows}


def columns(items, fmt):
    """items: [(label, value)]. Columns <= 24px wide... capped, value on the cap."""
    vmax = max([v for _, v in items] + [1])
    top, ticks = _ticks(vmax, fmt)
    pw, ph = W - PAD["l"] - PAD["r"], H - PAD["t"] - PAD["b"]
    band = pw / max(1, len(items))
    cw = min(24, band * 0.5)  # dataviz cap: columns <= 24px thick, the rest of the band is air
    base = PAD["t"] + ph
    cols = []
    for i, (lab, v) in enumerate(items):
        x = PAD["l"] + band * i + (band - cw) / 2
        y1 = base - ph * v / top
        cols.append({"x": x, "cx": x + cw / 2, "path": _col_path(x, cw, base, min(y1, base - 1)), "label": lab,
                     "value": fmt(v), "cap_y": y1 - 6, "hit_x": PAD["l"] + band * i, "hit_w": band})
    return {"w": W, "h": H, "base": base, "left": PAD["l"], "right": W - PAD["r"], "cols": cols,
            "yticks": [(PAD["t"] + ph * (1 - v / top), lab) for v, lab in ticks]}


def gain_chart(gains):
    """Model capture curve vs random targeting, both on one 0-100% axis."""
    pw, ph = W - PAD["l"] - PAD["r"], H - PAD["t"] - PAD["b"]
    X = lambda pct: PAD["l"] + pw * pct / 100  # noqa: E731
    Y = lambda frac: PAD["t"] + ph * (1 - frac)  # noqa: E731
    path = "M" + " L".join(f"{X(g['contacted']):.1f},{Y(g['caught']):.1f}" for g in gains)
    at = {g["contacted"]: g["caught"] for g in gains}
    pts = [{"x": X(g["contacted"]), "y": Y(g["caught"]), "label": f"Contact top {g['contacted']}%",
            "value": f"{g['caught']:.0%} of missed payments caught (random: {g['contacted']}%)"} for g in gains[1:]]
    return {"w": W, "h": H, "path": path, "random": f"M{X(0):.1f},{Y(0):.1f} L{X(100):.1f},{Y(1):.1f}",
            "left": PAD["l"], "right": W - PAD["r"], "base": Y(0), "pts": pts,
            "yticks": [(Y(f), f"{f:.0%}") for f in (0, .25, .5, .75, 1)],
            "xticks": [(X(p), f"{p}%") for p in (0, 20, 40, 60, 80, 100)],
            "mark": {"x": X(10), "y": Y(at.get(10, 0)), "value": f"{at.get(10, 0):.0%}"},
            "rand_label": {"x": X(78), "y": Y(.78) + 16}}


def share_bars(bands, w=640, bar=34, gap=26, label_w=150):
    """Two 100% bars: share of clients vs share of expected late cases, per band (High / Medium / Low).

    bands: [(band, clients, expected late cases)]. Segments are separated by a 2px gap (dataviz spacer).
    """
    rows, x0, x1 = [], label_w, w - 8
    for i, (label, idx) in enumerate((("New clients", 1), ("Expected late cases", 2))):
        total = sum(b[idx] for b in bands) or 1
        y, x, segs = 8 + i * (bar + gap), x0, []
        for b in bands:
            share = b[idx] / total
            sw = (x1 - x0) * share
            segs.append({"x": x, "w": max(0.0, sw - 2), "band": b[0].lower(), "share": share, "text": f"{share:.0%}",
                         "show": sw >= 40, "tip": f"{b[0]} risk: {b[idx]:,.0f} {label.lower()} ({share:.1%})"})
            x += sw
        rows.append({"label": label, "y": y, "ty": y + bar / 2, "segs": segs})
    return {"w": w, "h": 8 + 2 * (bar + gap) - gap + 8, "bar": bar, "x0": x0, "rows": rows}


def dumbbell(items, w=640, row=30, label_w=150):
    """items: [(label, past rate or None, expected rate)]. Past (grey) to expected (orange) per row, sorted."""
    vmax = max([e for _, _, e in items] + [p for _, p, _ in items if p is not None] + [0.01])
    top, step = _nice_max(vmax)
    x0, x1 = label_w, w - 60
    X = lambda v: x0 + (x1 - x0) * v / top  # noqa: E731
    rows = []
    for i, (label, past, exp) in enumerate(items):
        y = 22 + i * row
        worse = past is not None and exp > past
        rows.append({"label": label, "y": y, "xp": X(past) if past is not None else None, "xe": X(exp),
                     "past": f"{past:.1%}" if past is not None else "–", "exp": f"{exp:.1%}", "worse": worse,
                     "tip": f"{label}: expected {exp:.1%} for new clients" +
                            (f" vs {past:.1%} for past clients ({'higher' if worse else 'lower'})" if past is not None else "")})
    ticks = [(X(v), f"{v:.0%}") for v in [step * k for k in range(5)]]
    return {"w": w, "h": 22 + len(items) * row, "x0": x0, "x1": x1, "rows": rows, "ticks": ticks}


def control_effect(con, s, sheets, where="", args=()):
    """Measured effect: clients High/Medium on the previous sheet, contacted vs control, and what the latest sheet
    shows for them (past due = in collections now, or still up to date). Clients who paid off and left the sheet
    are not counted. where/args: the customers filter (alias c). Returns {"ready": False, ...} until it can measure."""
    if not s.get("control_on") or sheets < 2:
        return {"ready": False, "on": bool(s.get("control_on")), "sheets": sheets}
    groups = {"contacted": [0, 0], "control": [0, 0]}  # [clients, past due now]
    for r in con.execute(f"""SELECT sc.CUSTOMER_NO, sc.in_scope,
                                    EXISTS (SELECT 1 FROM contacts ct WHERE ct.CUSTOMER_NO = sc.CUSTOMER_NO) AS contacted
                             FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO
                             WHERE sc.prev_tier IN ('High', 'Medium'){where}""", args):
        ctl = scoring.in_control(r["CUSTOMER_NO"], s)
        key = "control" if ctl and not r["contacted"] else "contacted" if r["contacted"] and not ctl else None
        if key:  # control clients contacted anyway, and clients nobody reached, are left out of both groups
            groups[key][0] += 1
            groups[key][1] += not r["in_scope"]
    rate = lambda g: g[1] / g[0] if g[0] else None  # noqa: E731
    rc, rk = rate(groups["contacted"]), rate(groups["control"])
    return {"ready": True, "on": True, "sheets": sheets,
            "contacted": {"n": groups["contacted"][0], "late": groups["contacted"][1], "rate": rc},
            "control": {"n": groups["control"][0], "late": groups["control"][1], "rate": rk},
            "diff": rk - rc if rc is not None and rk is not None else None,
            "small": min(groups["contacted"][0], groups["control"][0]) < 100}


def build(con, alerts, meta, settings, today=None, scope=("", ())):
    """alerts: the rows from app._alerts (in-scope customers for this user, already filtered).
    scope: the same customers filter (SQL fragment on alias c, args) for what is read from other tables.
    Returns everything the page shows."""
    today = today or date.today()
    snapshot = bool(meta and meta.get("kind") == "snapshot")
    watched = len(alerts)
    act = [r for r in alerts if r["tier"] in ("High", "Medium")]
    signalled = sum(1 for r in alerts if r["codes"])
    urgent = [r for r in act if r["urgent"]]
    contacted = [r for r in act if r["status"] != "New"]
    plans = [r for r in act if r["status"] == "Plan agreed"]
    expected_all = sum(r["probability"] or 0 for r in alerts)
    expected_act = sum(r["probability"] or 0 for r in act)
    at_risk_amount = sum(r["next_amount"] for r in act if r["days_left"] is not None and r["days_left"] <= 30)
    expected_amount = sum((r["probability"] or 0) * r["next_amount"] for r in act)

    # 1. Portfolio trend: share of customers missing a payment each month (all customers with a loan or card).
    trend = [(m[2:].replace("-", "/"), rate) for m, rate in con.execute(
        "SELECT month, AVG(missed_payment) FROM customer_month WHERE CUSTOMER_NO IN "
        f"(SELECT c.CUSTOMER_NO FROM customers c WHERE 1 = 1{scope[0]}) GROUP BY month ORDER BY month", scope[1])]
    # 2. Drivers among alerts, by scenario.
    scen = {}
    for r in act:
        scen[r["scenario"]] = scen.get(r["scenario"], 0) + 1
    drivers = sorted(((scoring.SCENARIOS[k]["title"] if k else "Model pattern, no rule signal", n)
                      for k, n in scen.items()), key=lambda x: -x[1])
    leaders = [lab for lab, n in drivers if drivers and n == drivers[0][1]]
    # 3. Funnel from watched to plan agreed.
    funnel = [("Customers watched", watched), ("Showing a change", signalled), ("Alerts (High + Medium)", len(act)),
              ("Due within the urgent window", len(urgent)), ("Contacted", len(contacted)), ("Plan agreed", len(plans))]
    # 4. Installments due from alerted customers, by week.
    weeks = []
    for w in range(5):
        lo, hi = w * 7, w * 7 + 6
        amt = sum(r["next_amount"] for r in act if r["days_left"] is not None and lo <= r["days_left"] <= hi)
        weeks.append((f"{(today + timedelta(days=lo)).strftime('%d/%m/%Y')}", amt))
    # 5. Products held by alerted customers.
    ids = [r["CUSTOMER_NO"] for r in act]
    prod = {}
    if ids:
        q = ",".join("?" * len(ids))
        for t, n in con.execute(f"SELECT SUB_TYPE, COUNT(DISTINCT CUSTOMER_NO) FROM products WHERE CUSTOMER_NO IN ({q}) "
                                f"GROUP BY SUB_TYPE", ids):
            prod[t] = n
    products = sorted(prod.items(), key=lambda x: -x[1])

    pct = lambda v: f"{v:.1%}"  # noqa: E731
    num = lambda v: f"{v:,.0f}"  # noqa: E731
    jod = lambda v: f"{v:,.0f} JOD"  # noqa: E731
    charts = {
        "trend": line_chart(trend, pct) if trend else None,
        "drivers": hbars(drivers, num) if drivers else None,
        "funnel": hbars(funnel, num, label_w=230),
        "weeks": columns(weeks, jod),
        "products": hbars(products, num) if products else None,
        "gain": gain_chart(meta["deployed_oot"]["gains"]) if meta and meta["deployed_oot"].get("gains") else None,
    }

    # Conclusions: every sentence is computed from the figures above.
    first, last = (trend[0][1], trend[-1][1]) if trend else (0, 0)
    recent = sum(v for _, v in trend[-3:]) / max(1, len(trend[-3:])) if trend else 0
    older = sum(v for _, v in trend[:3]) / max(1, len(trend[:3])) if trend else 0
    top_driver = drivers[0] if drivers else None
    g10 = meta["deployed_oot"]["capture_top10"] if meta else None
    conclusions = []
    if watched:
        conclusions.append(f"{len(act)} of {watched:,} watched customers ({len(act) / watched:.1%}) are showing enough "
                           f"change to call before their next payment. Nabd expects about {expected_act:.0f} of them to "
                           + ("slip into arrears if nothing is done." if snapshot else "miss a payment within 60 days if nothing is done."))
    if top_driver:
        lead_text = (f"The biggest driver is “{top_driver[0]}”" if len(leaders) == 1 else
                     "The joint biggest drivers are " + " and ".join(f"“{x}”" for x in leaders))
        advice = {"Salary late or missing": "Working with large payroll employers and aligning due dates "
                                            "to salary day would remove much of the salary risk.",
                  "Payments bouncing": "Returned cheques and failed debits need same-week contact; "
                                       "they are the clearest early sign.",
                  "Tight monthly budget": "Due-date moves and reminders are the cheapest fix for budget-timing risk.",
                  "Card under pressure": "Card installment plans are the main lever for card risk.",
                  "Income reduced": "Rescheduling capacity with credit approval will be needed.",
                  "Borrowing elsewhere": "Over-indebtedness reviews need team-lead time.",
                  "Installment unpaid today": "A same-day call before the first day of lateness is the cheapest cure.",
                  "Repayment behind schedule": "Watch-list and past-maturity clients need a team-lead plan."}
        conclusions.append(f"{lead_text} ({top_driver[1]} of {len(act)} alerts{'' if len(leaders) == 1 else ' each'}). "
                           + " ".join(advice[x] for x in leaders if x in advice))
    if g10 is not None:
        conclusions.append(f"Targeting works: contacting the riskiest 10% of customers would reach {g10:.0%} of the "
                           f"customers who go on to miss a payment, against 10% with random calls"
                           f"{' (on synthetic data; to be confirmed on bank data)' if meta['data_source'] == 'synthetic' else ''}.")
    if trend:
        direction = "rising" if recent > older * 1.1 else "falling" if recent < older * 0.9 else "stable"
        conclusions.append(f"The share of customers missing a payment is {direction}: {recent:.1%} a month over the "
                           f"last 3 months against {older:.1%} at the start of the period.")
    unpaid = [r for r in act if r["next_due"] is None and r["next_amount"]]
    if unpaid:  # Retail DATA sheet: no installment dates, but amounts that fell due and are unpaid at 0 days
        conclusions.append(f"{len(unpaid):,} clients have an installment unpaid on the report date, "
                           f"{jod(sum(r['next_amount'] for r in unpaid))} in all, still at 0 days past due: call them first.")
    else:
        conclusions.append(f"{len(urgent)} alerts fall due within {settings['urgent_days']:.0f} days and "
                           f"{jod(at_risk_amount)} of installments from alerted customers is due in the next 30 days.")

    decisions = [
        ("Approve the pilot", "Collector capacity, start date and a control group so the saving can be proven."),
        ("Load the bank's history", "Retrain on 24+ months of real data before any customer is contacted from Nabd."),
        ("Confirm the support options", "Which due-date moves and installment plans collectors may offer without approval."),
        ("Decide on Jev", "Keep the outside check off real data until privacy and CBJ approval."),
        ("Name the owners", "Model owner, independent validation and the approving committee."),
    ]
    tables = {  # the table-view twin of every chart, already formatted
        "gain": [(f"{g['contacted']}%", f"{g['caught']:.0%}") for g in (meta["deployed_oot"].get("gains", []) if meta else [])],
        "drivers": [(a, num(b)) for a, b in drivers],
        "trend": [(a, pct(b)) for a, b in trend],
        "funnel": [(a, num(b)) for a, b in funnel],
        "weeks": [(a, num(b)) for a, b in weeks],
        "products": [(a, num(b)) for a, b in products],
    }
    return {"tables": tables, "watched": watched, "alerts": len(act), "urgent": len(urgent), "plans": len(plans),
            "contacted": len(contacted), "expected_act": expected_act, "expected_all": expected_all,
            "at_risk_amount": at_risk_amount, "expected_amount": expected_amount, "charts": charts,
            "conclusions": conclusions, "decisions": decisions, "leaders": leaders, "trend": trend, "drivers": drivers, "funnel": funnel,
            "weeks": weeks, "products": products, "g10": g10, "meta": meta}


# ---------- Executive dashboard (leads and credit risk) ----------
#
# Every number is an SQL aggregate or a count over the rows app._alerts already loaded; every sentence is an English
# template (translated with i18n.t, then formatted) filled with those numbers, so nothing is invented.

PROMISED, PLAN = "Reached - will pay on time", "Reached - plan agreed"
ALERT = ("High", "Medium")
MIX = ["High", "Medium", "Watch", "Low", "Already late"]
NO_BRANCH = "(no BRANCH_NAME)"


def pct(v):
    return f"{v:.1%}"


def _num(v):
    return f"{v:,.0f}"


def _compact(v):
    """1,284 / 12.9K / 4.2M: auto-compact figures for tiles and bar tips (the table view keeps the full value)."""
    v = v or 0
    return f"{v / 1e6:.1f}M" if abs(v) >= 1e6 else f"{v / 1e3:.1f}K" if abs(v) >= 1e4 else f"{v:,.0f}"


def _change(now, prev, up_good, fmt):
    """A KPI's change vs the previous sheet: arrow, amount and a word, so colour is never the only cue."""
    if now is None or prev is None:
        return None
    d = now - prev
    if abs(d) < 1e-9:
        return {"arrow": "■", "dir": "same", "text": "", "cls": "d-flat", "word": "no change"}
    good = (d > 0) == up_good
    return {"arrow": "▲" if d > 0 else "▼", "dir": "up" if d > 0 else "down", "text": fmt(abs(d)),
            "cls": "d-good" if good else "d-bad", "word": "better" if good else "worse"}


def _sql_num(col):
    """A Retail DATA text column as a number, as retail.num reads it (thousands commas dropped, empty = 0)."""
    return f"CAST(REPLACE(COALESCE(r.\"{col}\", ''), ',', '') AS REAL)"


_HISTORY = {}  # (filter, data signature) -> per-sheet aggregates; past sheets never change, so only an import or a re-score moves the key


def _history(con, where, args, fn):
    """Memoise an aggregate over the imported sheets until the data changes (a new sheet, a re-import, a re-score).
    ponytail: per process, cleared at 256 entries; one row of numbers per sheet and filter, so memory stays tiny."""
    sig = (tuple(con.execute("SELECT COUNT(*), MAX(rowid) FROM retail_accounts").fetchone())
           + tuple(con.execute("SELECT MAX(scored_at), COUNT(*) FROM scores").fetchone()))
    key = (fn.__name__, where, tuple(args), sig)
    if key not in _HISTORY:
        if len(_HISTORY) > 256:
            _HISTORY.clear()
        _HISTORY[key] = fn(con, where, args)
    return _HISTORY[key]


def sheet_stats(con, where="", args=()):
    """Per imported REPORT_DATE, oldest first, from the verbatim Retail DATA history: financed clients who owe the
    bank, up to date (watched), unpaid on the report date at 0 days, and past due (collections). The scoring's own
    definitions (retail.score_portfolio): non-Overdrawn facilities with JOD < 0, the client's worst NUMBER_OF_DUEDAY.
    where/args: the customers filter (alias c).
    ponytail: re-aggregates every imported sheet on each load (a fraction of a second per 100k-row sheet); past a
    few dozen sheets, store these per REPORT_DATE at import time instead."""
    join = ' JOIN customers c ON c.CUSTOMER_NO = r."CUSTOMER_NO"' if where else ""
    sql = f"""SELECT rd, COUNT(*), SUM(dpd = 0), SUM(dpd = 0 AND ovd > 0), SUM(dpd > 0)
              FROM (SELECT r."REPORT_DATE" AS rd, MAX({_sql_num('NUMBER_OF_DUEDAY')}) AS dpd,
                           SUM({_sql_num('OVERDUE_PRINCIPAL_LCY')} + {_sql_num('OVERDUE_INT_COMM_LCY')}) AS ovd
                    FROM retail_accounts r{join}
                    WHERE r."SUB_TYPE" != 'Overdrawn' AND {_sql_num('JOD')} < 0{where}
                    GROUP BY r."REPORT_DATE", r."CUSTOMER_NO")
              GROUP BY rd"""
    out = [{"report": rd, "clients": n, "watched": up or 0, "unpaid": un or 0, "late": late or 0}
           for rd, n, up, un, late in con.execute(sql, args) if retail.parse_date(rd)]
    return sorted(out, key=lambda r: retail.parse_date(r["report"]))


def _short(name, n=24):
    return name if len(name) <= n else name[:n - 1] + "…"


def _bars(items, value, fmt, tip, label_w=200):
    """Ranked bars for named groups; each row keeps its group's own name (for drill-down links) and a full tip."""
    c = hbars([(_short(i["name"] or NO_BRANCH), value(i)) for i in items], fmt, label_w=label_w)
    for r, i in zip(c["rows"], items):
        r.update(key=i["name"], tip=tip(i))
    return c


def _say(sev, text, **args):
    return {"sev": sev, "text": text, "args": args}


def _act(title, why, button, target, **args):
    return {"title": title, "why": why, "button": button, "link": target, "args": args}


def pie(slices, r=80):
    """SVG pie geometry: one path per non-empty slice, clockwise from 12 o'clock; slot = colour step (1..n)."""
    total = sum(n for _, n in slices)
    out, a = [], -math.pi / 2
    for i, (label, n) in enumerate(slices, 1):
        if not n:
            continue
        b = a + 2 * math.pi * n / total
        if n == total:  # one full slice: a circle (an arc cannot start and end on the same point)
            d = f"M{r},0 A{r},{r} 0 1,1 {r - 0.01},0 Z"
        else:
            x1, y1, x2, y2 = r * math.cos(a), r * math.sin(a), r * math.cos(b), r * math.sin(b)
            d = f"M0,0 L{x1:.2f},{y1:.2f} A{r},{r} 0 {int(b - a > math.pi)},1 {x2:.2f},{y2:.2f} Z"
        out.append({"label": label, "n": n, "share": n / total, "slot": i, "d": d})
        a = b
    return {"r": r, "total": total, "slices": out, "legend": [(i, label, n, n / total if total else 0)
                                                              for i, (label, n) in enumerate(slices, 1)]} if total else None


def working_days_end(today, days=7):
    """The `days`-th working day from today, today included (Jordan: Sunday to Thursday; Friday and Saturday off)."""
    d, n = today, 0
    while True:
        n += d.weekday() not in (4, 5)
        if n == days:
            return d
        d += timedelta(days=1)


def executive(con, rows, s, fu, where="", args=(), keep=None):
    """The executive Dashboard: headline, KPIs with their change vs the previous sheet, trend, where the risk is,
    product mix, outcome funnel, risk mix, key insights and recommended actions.
    rows: app._alerts for this user and filter; fu: followups.stats; where/args: the same customers filter (alias c);
    keep: the Branch / RM filter, carried on every drill-down link as (endpoint, params)."""
    keep = dict(keep or {})
    sheets = _history(con, where, args, sheet_stats)
    latest, prev = (sheets[-1] if sheets else None), (sheets[-2] if len(sheets) > 1 else None)
    rep = retail.parse_date(latest["report"]) if latest else None
    alerts = [r for r in rows if r["tier"] in ALERT]
    unpaid = [r for r in rows if r["next_due"] is None and r["next_amount"]]  # Retail DATA: OVD1, due and unpaid at 0 days
    unpaid_amt = sum(r["next_amount"] for r in unpaid)
    urgent = [r for r in alerts if r["urgent"] and r["status"] not in ("Plan agreed", "Monitoring", "Resolved")]
    week_end = working_days_end(date.today())  # alerts unpaid today or with an installment due by then
    call_week = [r for r in alerts if (r["next_due"] is None and r["next_amount"]) or (r["next_due"] and r["next_due"] <= week_end)]
    high = [r for r in rows if r["tier"] == "High"]
    watched = len(rows)
    rate_all = len(alerts) / watched if watched else 0

    # Risk mix now and on the previous sheet (prev_tier), and who moved into collections since.
    mix_now, mix_both, mix_prev, moved = {}, {}, {}, 0
    for now_t, prev_t, n in con.execute(
            "SELECT CASE WHEN sc.in_scope = 0 THEN 'Already late' ELSE COALESCE(sc.override_tier, sc.tier) END, sc.prev_tier, "
            f"COUNT(*) FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO WHERE 1 = 1{where} GROUP BY 1, 2", args):
        mix_now[now_t] = mix_now.get(now_t, 0) + n
        if prev and prev_t in MIX:
            mix_both[now_t] = mix_both.get(now_t, 0) + n
            mix_prev[prev_t] = mix_prev.get(prev_t, 0) + n
            moved += n if now_t == "Already late" and prev_t in scoring.TIERS else 0
    late = mix_now.get("Already late", 0)

    # Where the risk is (branch) and product mix: one GROUP BY each over the scored, filtered clients.
    scope = ("s AS (SELECT sc.CUSTOMER_NO, COALESCE(sc.override_tier, sc.tier) AS t FROM scores sc "
             f"JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO WHERE sc.in_scope = 1{where})")
    by_branch = {}  # one pass over the rows already loaded; exposure = the Alerts list's balance (|JOD| on every facility)
    for r in rows:
        b = by_branch.setdefault(r["BRANCH_NAME"] or "", {"name": r["BRANCH_NAME"] or "", "watched": 0, "high": 0, "medium": 0,
                                                           "exposure": 0.0, "unpaid": 0})
        b["watched"] += 1
        b["unpaid"] += r["next_due"] is None and bool(r["next_amount"])
        if r["tier"] in ALERT:
            b["high" if r["tier"] == "High" else "medium"] += 1
            b["exposure"] += r["balance"] or 0
    branches = list(by_branch.values())
    for b in branches:
        b["alerts"] = b["high"] + b["medium"]
    products = [dict(zip(("name", "watched", "alerts", "exposure"), r)) for r in con.execute(
        "WITH " + scope + " SELECT p.SUB_TYPE, COUNT(DISTINCT s.CUSTOMER_NO), "
        "COUNT(DISTINCT CASE WHEN s.t IN ('High', 'Medium') THEN s.CUSTOMER_NO END), "
        "SUM(CASE WHEN s.t IN ('High', 'Medium') THEN ABS(p.JOD) ELSE 0 END) "
        "FROM s JOIN products p ON p.CUSTOMER_NO = s.CUSTOMER_NO GROUP BY p.SUB_TYPE", args)]
    for p in products:
        p["rate"] = p["alerts"] / p["watched"] if p["watched"] else 0
    exposure = sum(b["exposure"] for b in branches)

    # Outcome funnel: alerts -> contacted -> promised or plan -> kept (each stage inside the one before).
    contacted = {r["CUSTOMER_NO"] for r in alerts if r["last_contact"]}
    committed = contacted & {c for (c,) in con.execute(
        "SELECT DISTINCT CUSTOMER_NO FROM contacts WHERE outcome IN (?, ?) OR plan_agreed = 1", (PROMISED, PLAN))}
    kept = committed & {c for (c,) in con.execute(
        "SELECT DISTINCT CUSTOMER_NO FROM followups WHERE result IN ('kept', 'on_track', 'confirmed')")}

    def share(n):
        return n / len(alerts) if alerts else 0
    # Outcome pie: every alert in exactly one group, from not contacted to a kept commitment.
    outcome = [("Not contacted yet", len(alerts) - len(contacted)), ("Contacted, no commitment yet", len(contacted) - len(committed)),
               ("Promised or plan agreed, not kept yet", len(committed) - len(kept)), ("Kept the promise or plan", len(kept))]

    # Changes vs the previous sheet (None until there is one).
    exp_prev = alerts_prev = kept_now = kept_prev = None
    if prev:
        def prev_exposure(con, where, args):  # last sheet's balance of the clients who were High or Medium on it
            return con.execute(
                f'SELECT SUM(ABS({_sql_num("JOD")})) FROM retail_accounts r JOIN scores sc ON sc.CUSTOMER_NO = r."CUSTOMER_NO" '
                f'JOIN customers c ON c.CUSTOMER_NO = r."CUSTOMER_NO" WHERE r."REPORT_DATE" = ? '
                f"AND sc.prev_tier IN ('High', 'Medium'){where}", (prev["report"], *args)).fetchone()[0] or 0
        exp_prev = _history(con, where, args, prev_exposure)
        alerts_prev = mix_prev.get("High", 0) + mix_prev.get("Medium", 0)
        iso = [retail.parse_date(x["report"]).isoformat() for x in sheets[-3:]]
        bounds = ("0000-00-00", *iso) if len(iso) == 2 else tuple(iso)

        def kept_rate(lo, hi):  # promises due between two sheets: kept / (kept + broken)
            k, b = con.execute("SELECT SUM(f.result = 'kept'), SUM(f.result = 'broken') FROM followups f "
                               "JOIN customers c ON c.CUSTOMER_NO = f.CUSTOMER_NO WHERE f.kind = 'promise' "
                               f"AND f.due_date > ? AND f.due_date <= ?{where}", (lo, hi, *args)).fetchone()
            k, b = k or 0, b or 0
            return k / (k + b) if k + b else None
        kept_prev, kept_now = kept_rate(bounds[0], bounds[1]), kept_rate(bounds[1], bounds[2])

    def link(endpoint, **kw):
        return endpoint, {**keep, **kw}

    def jodf(v):
        return f"{_compact(v)} JOD"

    def pts(v):
        return f"{v * 100:.1f} pts"
    kpis = [
        {"key": "watched", "label": "Clients watched", "value": _num(watched), "unit": "", "accent": "",
         "tip": ("Financed clients up to date on every facility (NUMBER_OF_DUEDAY = 0): Nabd scores each one. Opens every alert level.", {}),
         "change": _change(watched, prev and prev["watched"], True, _num), "link": link("queue", tiers="all")},
        {"key": "alerts", "label": "High + Medium alerts", "value": _num(len(alerts)), "unit": "", "accent": "high",
         "tip": ("Clients to contact before their next payment. Change: against the levels on the previous sheet (prev_tier).", {}),
         "change": _change(len(alerts), alerts_prev, False, _num), "link": link("queue", tiers="call")},
        {"key": "exposure", "label": "Exposure of alerted clients", "value": _compact(exposure), "unit": "JOD", "accent": "",
         "tip": ("Balance of High and Medium clients, as on the Alerts list (|JOD| on every facility): {jod} JOD. Opens Insights.",
                 {"jod": _num(exposure)}),
         "change": _change(exposure, exp_prev, False, jodf), "link": link("insights_page")},
        {"key": "unpaid", "label": "Unpaid today", "value": _num(len(unpaid)), "unit": "", "accent": "high",
         "tip": ("Installments that fell due on the report date and are unpaid at 0 days past due: {jod} JOD. Opens the calendar "
                 "on that day.", {"jod": _num(unpaid_amt)}),
         "change": _change(len(unpaid), prev and prev["unpaid"], False, _num),
         "link": link("due_calendar", view="day", y=rep.year, m=rep.month, d=rep.day) if rep else link("queue", tiers="call")},
        {"key": "kept", "label": "Promise-kept rate", "value": f"{fu['kept_rate']:.0%}" if fu["kept_rate"] is not None else "–",
         "unit": "", "accent": "", "tip": ("Promises closed in the last 90 days that were kept ({k} kept, {b} broken). Change: promises due "
                                           "since the previous sheet against those due before it. Opens Follow-up.",
                                           {"k": _num(fu["kept"]), "b": _num(fu["broken"])}),
         "change": _change(kept_now, kept_prev, True, pts), "link": link("followups_page", tab="closed")},
        {"key": "late", "label": "Moved to collections", "value": _num(late), "unit": "", "accent": "neutral",
         "tip": ("Clients past due on the latest sheet: standard collections handles them. {m} of them were up to date on the "
                 "previous sheet. Opens the calendar month.", {"m": _num(moved)}),
         "change": _change(late, prev and prev["late"], False, _num),
         "link": link("due_calendar", view="month", y=rep.year, m=rep.month) if rep else link("queue", tiers="all")},
    ]
    for k in kpis:  # why a KPI shows no change: no previous sheet yet, or nothing to compare in one of the periods
        k["no_compare"] = None if k["change"] else ("No promises to compare yet" if prev else
                                                   "First sheet: no comparison yet" if sheets else "No monthly sheet yet: no comparison")

    # Charts (dataviz: one hue for magnitude, thin marks, hover + focus tips, a table twin for each).
    by_high = sorted(branches, key=lambda b: (-b["high"], -b["alerts"], b["name"]))
    top_bj = sorted(branches, key=lambda b: (-b["exposure"], b["name"]))[:10]
    prods = sorted(products, key=lambda p: (-p["alerts"], p["name"]))
    prods_j = sorted(products, key=lambda p: (-p["exposure"], p["name"]))

    def btip(b):
        return (f"{b['name'] or NO_BRANCH}: {b['high']:,} High, {b['medium']:,} Medium of {b['watched']:,} watched; "
                f"{b['exposure']:,.0f} JOD exposure; {b['unpaid']:,} unpaid today")

    def ptip(p):
        return (f"{p['name']}: {p['alerts']:,} alerts of {p['watched']:,} watched clients ({p['rate']:.1%}); "
                f"{p['exposure']:,.0f} JOD owed on it by alerted clients")
    charts = {
        "branch_n": _bars(by_high[:10], lambda b: b["alerts"], _num, btip) if alerts else None,
        "branch_j": _bars(top_bj, lambda b: b["exposure"], _compact, btip) if exposure else None,
        "prod_n": _bars(prods, lambda p: p["alerts"], _num, ptip, 170) if prods and alerts else None,
        "prod_j": _bars(prods_j, lambda p: p["exposure"], _compact, ptip, 170) if prods and exposure else None,
        "pie": pie(outcome),
        "trend_late": line_chart([(retail.show_date(x["report"]), x["late"] / x["clients"]) for x in sheets], pct) if prev else None,
        "trend_unpaid": line_chart([(retail.show_date(x["report"]), x["unpaid"] / x["clients"]) for x in sheets], pct) if prev else None,
    }
    tables = {
        "trend": [(retail.show_date(x["report"]), f"{x['clients']:,}", pct(x["late"] / x["clients"]), pct(x["unpaid"] / x["clients"])) for x in sheets],
        "branches": [(b["name"] or NO_BRANCH, b["name"], f"{b['high']:,}", f"{b['medium']:,}", f"{b['exposure']:,.0f}",
                      f"{b['unpaid']:,}", f"{b['watched']:,}") for b in by_high],
        "products": [(p["name"], f"{p['watched']:,}", f"{p['alerts']:,}", pct(p["rate"]), f"{p['exposure']:,.0f}") for p in prods],
        "outcome": [(lab, f"{n:,}", pct(share(n))) for lab, n in outcome],
    }

    # Key insights: computed sentences, each with a severity (an icon and a word, never colour alone).
    notes = []
    if unpaid:
        notes.append(_say("risk", "{n} clients have an installment unpaid on the report date ({jod} JOD) and are still at "
                                  "0 days past due.", n=_num(len(unpaid)), jod=_num(unpaid_amt)))
    if prev:
        a_, b_ = prev["late"] / prev["clients"], latest["late"] / latest["clients"]
        word = "rose" if b_ > a_ + 1e-4 else "fell" if b_ < a_ - 1e-4 else "held"
        notes.append(_say({"rose": "risk", "fell": "good", "held": "info"}[word],
                          {"rose": "Clients past due rose from {a} to {b} of financed clients between {d1} and {d2}.",
                           "fell": "Clients past due fell from {a} to {b} of financed clients between {d1} and {d2}.",
                           "held": "Clients past due held at {b} of financed clients between {d1} and {d2}."}[word],
                          a=pct(a_), b=pct(b_), d1=retail.show_date(prev["report"]), d2=retail.show_date(latest["report"])))
    highs = sum(b["high"] for b in branches)
    lead_b = by_high[0] if by_high and by_high[0]["high"] else None
    b_share = lead_b["high"] / highs if lead_b else 0
    if lead_b and len(branches) > 1:
        notes.append(_say("watch" if b_share >= .25 else "info", "{branch} holds {share} of all High alerts ({n} of {total}).",
                          branch=lead_b["name"] or NO_BRANCH, share=f"{b_share:.0%}", n=_num(lead_b["high"]), total=_num(highs)))
    big = [p for p in products if p["watched"] >= 20] or products
    top_p = max(big, key=lambda p: (p["rate"], p["watched"])) if big and alerts else None
    if top_p:
        notes.append(_say("watch" if top_p["rate"] >= 1.25 * rate_all else "info",
                          "{product} has the highest alert rate: {rate} of its watched clients, against {avg} across the portfolio.",
                          product=top_p["name"], rate=pct(top_p["rate"]), avg=pct(rate_all)))
    if alerts:
        c_share = share(len(contacted))
        notes.append(_say("risk" if c_share < .25 else "watch" if c_share < .6 else "good",
                          "{c} of {n} alerts ({pct}) have been contacted so far; {k} kept their promise or plan.",
                          c=_num(len(contacted)), n=_num(len(alerts)), pct=f"{c_share:.0%}", k=_num(len(kept))))
    if len(notes) < 3:
        notes.insert(0, _say("info", "{w} clients are up to date and watched; {a} of them ({pct}) are High or Medium alerts.",
                             w=_num(watched), a=_num(len(alerts)), pct=pct(rate_all)))

    # Recommended actions: the first three that apply, most urgent first, each with where to act.
    acts = []
    if unpaid:
        acts.append(_act("Call the {n} unpaid-today clients first", "{jod} JOD fell due on {date} and is still unpaid at 0 days past due.",
                         "Open Alerts", link("queue", tiers="call"), n=_num(len(unpaid)), jod=_num(unpaid_amt),
                         date=latest["report"] if latest else ""))
    elif urgent:
        acts.append(_act("Work the {n} alerts due within {d} days", "Open alerts whose next payment falls inside the urgent window.",
                         "Open Alerts", link("queue", tiers="call"), n=_num(len(urgent)), d=f"{s['urgent_days']:.0f}"))
    if top_p and top_p["rate"] >= 1.25 * rate_all:
        acts.append(_act("Review {product} underwriting", "{rate} of its watched clients are alerts, against {avg} across the portfolio.",
                         "Open Insights", link("insights_page"), product=top_p["name"], rate=pct(top_p["rate"]), avg=pct(rate_all)))
    if lead_b and lead_b["name"] and len(branches) > 1 and b_share >= .25:
        acts.append(_act("Brief {branch} on its {n} High alerts", "{share} of all High alerts sit in this one branch.",
                         "Open its alerts", ("queue", {**keep, "tiers": "call", "branch": lead_b["name"]}),
                         branch=lead_b["name"], n=_num(lead_b["high"]), share=f"{b_share:.0%}"))
    if len(sheets) < 2:
        acts.append(_act("Upload next month's sheet", "Trends, KPI changes and risk movement appear after the second monthly "
                         "Retail DATA sheet; credit risk uploads it in Settings.", "Open Settings", ("settings", {})))
    if alerts and share(len(contacted)) < .5:
        acts.append(_act("Contact the {n} alerts nobody has reached", "{pct} of alerts have no contact logged yet.", "Open Alerts",
                         link("queue", tiers="call"), n=_num(len(alerts) - len(contacted)), pct=f"{1 - share(len(contacted)):.0%}"))
    if fu["due_today"] + fu["overdue"]:
        acts.append(_act("Clear the {n} follow-ups due today", "Promises to check, call-backs and escalations; {o} are overdue.",
                         "Open Follow-up", link("followups_page"), n=_num(fu["due_today"] + fu["overdue"]), o=_num(fu["overdue"])))
    acts.append(_act("Read the drivers behind the alerts", "Insights shows why clients were flagged, how well the model targets "
                     "them and the measured effect.", "Open Insights", link("insights_page")))

    if alerts and unpaid:
        head = _say("", "{a} clients need a call within 7 working days; {u} installments are unpaid today.", a=_num(len(call_week)), u=_num(len(unpaid)))
    elif alerts:
        head = _say("", "{a} clients need a call before their next payment; {u} fall due within {d} days.",
                    a=_num(len(alerts)), u=_num(len(urgent)), d=f"{s['urgent_days']:.0f}")
    else:
        head = _say("", "No client needs a call today: {w} clients are up to date.", w=_num(watched))
    return {"head": head, "report": latest["report"] if latest else None, "prev_report": prev["report"] if prev else None,
            "sheets": len(sheets), "kpis": kpis, "notes": notes[:5], "actions": acts[:3], "charts": charts, "tables": tables,
            "watched": watched, "alerts": len(alerts), "unpaid": len(unpaid), "unpaid_amount": unpaid_amt,
            "exposure": exposure, "late": late, "moved": moved, "outcome": outcome,
            "call_week": len(call_week), "week_end": week_end, "high": len(high),
            "high_exposure": sum(r["balance"] or 0 for r in high), "par": rate_all}
