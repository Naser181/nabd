"""Return on investment of Nabd + Awn, estimated per month from Nabd's own data.

    ROI = (benefits - costs) / costs

Benefits, for every customer Nabd acted on:
    expected misses avoided  = P(miss within 60 days, from the model) x cure rate of the outcome
    avoided collections cost = misses avoided x cost of one collections case
    avoided credit loss      = misses avoided x roll rate to default x LGD x the customer's exposure
Costs:
    Awn AI calls + SMS + staff call-backs (counted from the Action Log) + platform running cost
    + the build cost spread over its life.

The month is projected from today's alerts: each High/Medium alert gets one action cycle a month, with the outcome
mix seen in the Action Log (or default rates while the log is empty). Cure rates and unit costs are assumptions in
Settings until the pilot's control group measures the real effect, so the result is an ESTIMATE, not a measured return.
"""
import json

DEFAULT_MIX = {"promise_to_pay": 0.30, "plan_agreed": 0.20, "transferred": 0.20, "declined": 0.05, "no_answer": 0.25}
GAIN, COST, TOTAL = "#14A3A8", "#DC5028", "#A7A7AD"  # validated on the dark surface: gains, costs, totals


def _cure(s, outcome, sms_after):
    rate = {"promise_to_pay": s["roi_cure_promise"], "plan_agreed": s["roi_cure_plan"],
            "transferred": s["roi_cure_human"]}.get(outcome, 0.0)
    return max(rate, s["roi_cure_sms"] if sms_after else 0.0)


def outcome_mix(con):
    """Outcome shares of Awn calls so far (one per customer and installment); defaults while there are too few."""
    rows = con.execute("SELECT outcome FROM action_log WHERE channel = 'call' AND status != 'Failed'").fetchall()
    if len(rows) < 5:
        return DEFAULT_MIX, False
    mix = {k: 0 for k in DEFAULT_MIX}
    for (o,) in rows:
        mix[o] = mix.get(o, 0) + 1
    return {k: v / len(rows) for k, v in mix.items()}, True


def compute(con, s, cure_scale=1.0):
    """Projected monthly ROI. cure_scale multiplies every cure rate (sensitivity: 0.5 cautious, 1.25 optimistic)."""
    sc = {**s, **{k: min(1.0, s[k] * cure_scale) for k in ("roi_cure_promise", "roi_cure_plan", "roi_cure_human", "roi_cure_sms")}}
    mix, observed = outcome_mix(con)
    alerts = con.execute(
        """SELECT sc.CUSTOMER_NO, sc.probability, sc.next_amount, COALESCE(sc.override_tier, sc.tier) AS tier,
                  (SELECT JOD FROM accounts a WHERE a.CUSTOMER_NO = sc.CUSTOMER_NO AND a.type = 'current' LIMIT 1) AS cash,
                  (SELECT COALESCE(-SUM(JOD), 0) FROM products p WHERE p.CUSTOMER_NO = sc.CUSTOMER_NO) AS exposure
           FROM scores sc WHERE sc.in_scope = 1 AND COALESCE(sc.override_tier, sc.tier) IN ('High', 'Medium')""").fetchall()
    call_tiers = ["High", "Medium"][:int(s["awn_call_tiers"])]
    n_calls = n_sms = n_human = avoided = coll_benefit = loss_benefit = 0.0
    for a in alerts:
        short = (a["cash"] or 0) < (a["next_amount"] or 0)
        p, exposure = a["probability"] or 0, a["exposure"] or 0
        if a["tier"] in call_tiers:
            n_calls += 1
            for outcome, share in mix.items():  # expected value over the outcome mix
                sms_after = short and outcome in ("no_answer", "declined") and s["awn_sms_no_funds"]
                n_sms += share * sms_after
                n_human += share * (outcome == "transferred")
                saved = p * _cure(sc, outcome, sms_after) * share
                avoided += saved
                coll_benefit += saved * s["roi_cost_collection_case"]
                loss_benefit += saved * s["roi_roll_rate"] * s["roi_lgd"] * exposure
        elif short and s["awn_sms_no_funds"]:
            n_sms += 1
            saved = p * sc["roi_cure_sms"]
            avoided += saved
            coll_benefit += saved * s["roi_cost_collection_case"]
            loss_benefit += saved * s["roi_roll_rate"] * s["roi_lgd"] * exposure
    costs = {"Awn AI calls": n_calls * s["roi_cost_ai_call"], "SMS reminders": n_sms * s["roi_cost_sms"],
             "Staff call-backs": n_human * s["roi_cost_human_call"],
             "Platform + build": s["roi_platform_month"] + s["roi_build_cost"] / max(1, s["roi_build_months"])}
    benefits = {"Collections avoided": coll_benefit, "Credit losses avoided": loss_benefit}
    total_b, total_c = sum(benefits.values()), sum(costs.values())
    run_net = total_b - (total_c - s["roi_build_cost"] / max(1, s["roi_build_months"]))  # before build amortisation
    ops = benefits["Collections avoided"]
    return {
        "roi_ops": (ops - total_c) / total_c if total_c else None,  # operational savings only, no credit-loss benefit
        "loss_share": loss_benefit / total_b if total_b else 0,
        "benefits": benefits, "costs": costs, "total_benefit": total_b, "total_cost": total_c, "net": total_b - total_c,
        "roi": (total_b - total_c) / total_c if total_c else None,
        "payback_months": s["roi_build_cost"] / run_net if run_net > 0 else None,
        "avoided": avoided, "cost_per_avoided": total_c / avoided if avoided else None,
        "alerts": len(alerts), "calls": n_calls, "sms": n_sms, "human": n_human, "mix": mix, "observed_mix": observed,
    }


def waterfall(r, w=640, h=280, pad_l=56, pad_r=16, pad_t=24, pad_b=74):
    """Bridge from benefits, through each cost, to the monthly net. Geometry for an SVG (columns <= 24px wide... capped)."""
    steps = [(k, v, "gain") for k, v in r["benefits"].items()]
    steps.append(("Total benefit", r["total_benefit"], "total"))
    steps += [(k, -v, "cost") for k, v in r["costs"].items()]
    steps.append(("Net a month", r["net"], "total"))
    running, bars = 0.0, []
    for label, v, kind in steps:
        if kind == "total":
            lo, hi = min(0, v), max(0, v)
            running = v
        else:
            lo, hi = sorted((running, running + v))
            running += v
        bars.append({"label": label, "value": v, "kind": kind, "lo": lo, "hi": hi, "end": running})
    vmax = max([b["hi"] for b in bars] + [1])
    vmin = min([b["lo"] for b in bars] + [0])
    ph, pw = h - pad_t - pad_b, w - pad_l - pad_r
    Y = lambda v: pad_t + ph * (vmax - v) / (vmax - vmin)  # noqa: E731
    band = pw / len(bars)
    cw = min(24, band * 0.5)  # dataviz cap: columns <= 24px thick
    out = []
    for i, b in enumerate(bars):
        x = pad_l + band * i + (band - cw) / 2
        y1, y2 = Y(b["hi"]), Y(b["lo"])
        out.append({**b, "x": x, "cx": x + cw / 2, "y": y1, "bh": max(1.5, y2 - y1), "w": cw,
                    "color": {"gain": GAIN, "cost": COST, "total": TOTAL}[b["kind"]],
                    "label_y": (y1 - 7) if b["value"] >= 0 else (y2 + 15),
                    "text": f"{'+' if b['kind'] == 'gain' else ''}{b['value']:,.0f}",
                    "hit_x": pad_l + band * i, "hit_w": band, "lines": _wrap(b["label"])})
    for i, b in enumerate(out[:-1]):  # thin connector at the running total, from this bar to the next
        b["conn_x2"], b["conn_y"] = out[i + 1]["x"], Y(b["end"])
    ticks = []
    span = vmax - vmin
    step = next(s for s in (100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 25000, 50000, 100000) if span / s <= 6)
    t = (vmin // step) * step
    while t <= vmax + 1e-9:
        if t >= vmin - 1e-9:
            ticks.append((Y(t), f"{t:,.0f}"))
        t += step
    return {"w": w, "h": h, "bars": out, "zero": Y(0), "left": pad_l, "right": w - pad_r, "ticks": ticks,
            "base": h - pad_b}


def sensitivity(items, w=640, bar=18, gap=16, label_w=230):
    """items: [(label, roi fraction)]. Horizontal bars from a zero line; gains teal, losses orange; value at the tip."""
    vals = [v for _, v in items]
    lo, hi = min(vals + [0]), max(vals + [0])
    x0, x1 = label_w, w - 70
    X = lambda v: x0 + (x1 - x0) * (v - lo) / ((hi - lo) or 1)  # noqa: E731
    zero, rows = X(0), []
    for i, (label, v) in enumerate(items):
        y = 6 + i * (bar + gap)
        a, b = sorted((zero, X(v)))
        r = min(4, (b - a) / 2, bar / 2)
        if v >= 0:   # square at zero, rounded data-end on the right
            path = f"M{a:.1f},{y} H{b - r:.1f} Q{b:.1f},{y} {b:.1f},{y + r} V{y + bar - r} Q{b:.1f},{y + bar} {b - r:.1f},{y + bar} H{a:.1f} Z"
        else:        # rounded data-end on the left
            path = f"M{b:.1f},{y} H{a + r:.1f} Q{a:.1f},{y} {a:.1f},{y + r} V{y + bar - r} Q{a:.1f},{y + bar} {a + r:.1f},{y + bar} H{b:.1f} Z"
        rows.append({"label": label, "value": f"{v:+.0%}", "path": path, "color": GAIN if v >= 0 else COST,
                     # value beside the bar's free end; for a loss, on the right of the zero line, clear of the name
                     "ty": y + bar / 2, "tx": (b + 8) if v >= 0 else (zero + 8), "anchor": "start",
                     "hit_y": y - gap / 2, "hit_h": bar + gap})
    return {"w": w, "h": 6 + len(items) * (bar + gap), "zero": zero, "x0": x0, "rows": rows}


def _wrap(label, width=12):
    words, lines, cur = label.split(), [], ""
    for wd in words:
        if cur and len(cur) + 1 + len(wd) > width:
            lines.append(cur)
            cur = wd
        else:
            cur = f"{cur} {wd}".strip()
    return lines + [cur]
