"""Management insights: strategic conclusions and charts, computed from Nabd's own data.

Charts are drawn server-side as SVG geometry (no chart library, nothing loaded from outside), following
the dataviz rules: one accent hue for the data that matters (#DC5028, validated on the dark surface),
neutral grey for references, thin marks with 4px rounded data-ends, hairline grids, selective labels,
a hover/focus tooltip on every mark, and a table view for every chart.
"""
import json
from datetime import date, timedelta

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


TIER_ACTIONS = {"High": "Call before any lateness", "Medium": "Reminder, then a call", "Watch": "Monitor, re-scored",
                "Low": "No action needed"}


def portfolio_flow(total, owing, watched, late, tiers, w=1000, h=440):
    """Sankey-style geometry: all clients -> owe the bank -> up to date (Nabd) or late -> risk tier -> action.

    Link widths are proportional to clients (the widest is 48px); each source stacks its links top to bottom.
    """
    cols, nw = [16, 262, 508, 788], 196
    spec = [  # (key, label, clients, kind), one list per column
        [("all", "All clients", total, "node")],
        [("owe", "Owe the bank", owing, "node"), ("none", "Nothing owed today", total - owing, "muted")],
        [("up", "Up to date: Nabd watches", watched, "node"), ("late", "Already late: collections", late, "muted")],
        [("t_" + t.lower(), f"{t} risk", tiers.get(t, 0), t.lower()) for t in ("High", "Medium", "Watch", "Low")],
    ]
    edges = {"all": ["owe", "none"], "owe": ["up", "late"], "up": ["t_high", "t_medium", "t_watch", "t_low"]}
    scale = 48 / max(1, total)
    width = lambda n: max(2.0, n["value"] * scale)  # noqa: E731
    nodes = {}
    for c, col in enumerate(spec):
        slot = h / len(col)
        nh = min(78, slot - 14)
        for i, (key, label, value, kind) in enumerate(col):
            y = slot * i + (slot - nh) / 2
            nodes[key] = {"key": key, "x": cols[c], "y": y, "w": nw, "h": nh, "cy": y + nh / 2, "label": label,
                          "value": value, "kind": kind, "share": value / total if total else 0,
                          "sub": TIER_ACTIONS[label.split()[0]] if c == 3 else None}
    links = []
    for src, dsts in edges.items():
        s = nodes[src]
        off = (s["h"] - sum(width(nodes[d]) for d in dsts)) / 2  # stack the outgoing links, centred on the node
        for dst in dsts:
            d, wd = nodes[dst], width(nodes[dst])
            y1, x1, x2 = s["y"] + off + wd / 2, s["x"] + s["w"], d["x"]
            off += wd
            xm = (x1 + x2) / 2
            links.append({"d": f"M{x1:.1f},{y1:.1f} C{xm:.1f},{y1:.1f} {xm:.1f},{d['cy']:.1f} {x2:.1f},{d['cy']:.1f}",
                          "w": round(wd, 1), "kind": d["kind"],
                          "tip": f"{s['label']} → {d['label']}: {d['value']:,} clients"})
    return {"w": w, "h": h, "nodes": list(nodes.values()), "links": links}


def build(con, alerts, meta, settings, today=None):
    """alerts: the rows from app._alerts (in-scope customers for this user). Returns everything the page shows."""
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
        "SELECT month, AVG(missed_payment) FROM customer_month GROUP BY month ORDER BY month")]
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
    # 4. Instalments due from alerted customers, by week.
    weeks = []
    for w in range(5):
        lo, hi = w * 7, w * 7 + 6
        amt = sum(r["next_amount"] for r in act if r["days_left"] is not None and lo <= r["days_left"] <= hi)
        weeks.append((f"{(today + timedelta(days=lo)).strftime('%d %b')}", amt))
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
                  "Card under pressure": "Card instalment plans are the main lever for card risk.",
                  "Income reduced": "Rescheduling capacity with credit approval will be needed.",
                  "Borrowing elsewhere": "Over-indebtedness reviews need team-lead time.",
                  "Instalment unpaid today": "A same-day call before the first day of lateness is the cheapest cure.",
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
    if unpaid:  # Retail DATA sheet: no instalment dates, but amounts that fell due and are unpaid at 0 days
        conclusions.append(f"{len(unpaid):,} clients have an instalment unpaid on the report date, "
                           f"{jod(sum(r['next_amount'] for r in unpaid))} in all, still at 0 days past due: call them first.")
    else:
        conclusions.append(f"{len(urgent)} alerts fall due within {settings['urgent_days']:.0f} days and "
                           f"{jod(at_risk_amount)} of instalments from alerted customers is due in the next 30 days.")

    decisions = [
        ("Approve the pilot", "Collector capacity, start date and a control group so the saving can be proven."),
        ("Load the bank's history", "Retrain on 24+ months of real data before any customer is contacted from Nabd."),
        ("Confirm the support options", "Which due-date moves and instalment plans collectors may offer without approval."),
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
