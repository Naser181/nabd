"""Due-date calendar: when each lender's installments fall, how much, and what happened to them.

Due date (the sheet has no installment schedule, so it is ESTIMATED until the core system's schedule is connected):
    the installment falls on the START_DATE's day of the month (or the facility's own due_day when Nabd has one),
    every month after START_DATE up to MATURITY_DATE; capped at the month's last day.
Amount: the facility's own installment when known, else the amount owed / months left to MATURITY_DATE.
Status of an installment due on date D, read from the sheet's arrears on the report date (rep):
    D > rep                                -> upcoming
    NUMBER_OF_DUEDAY > 0 and D >= rep - dpd -> collections (unpaid and past due: moved to the collection phase)
    dpd = 0, overdue amount > 0, D = the latest due date -> unpaid (fell due, still at 0 days)
    otherwise                              -> resolved (paid: nothing overdue from that date)
Each new monthly sheet re-reads these, so the calendar fills with real outcomes over time.
Only installment loans that still owe (or are in arrears) are scheduled: paid-off loans have nothing left to fall due,
and cards and overdrawn accounts have no fixed installment. Past months therefore show today's borrowers only.
"""
import calendar
from datetime import date, timedelta

STATUSES = ["resolved", "unpaid", "collections", "upcoming"]
LABELS = {"resolved": "Resolved (paid)", "unpaid": "Unpaid today (0 days)", "collections": "Moved to collections",
          "upcoming": "Upcoming"}
NO_SCHEDULE = {"Cards", "Overdrawn"}


def _months(a, b):
    return (b.year - a.year) * 12 + b.month - a.month


def due_on(loan, y, m):
    """The loan's installment date in month (y, m), or None if no installment falls in that month."""
    day = min(loan["day"], calendar.monthrange(y, m)[1])
    d = date(y, m, day)
    return d if loan["start"] < d <= loan["end"] else None


def next_due(loan, after):
    """The loan's first installment date on or after `after` (ESTIMATED like the calendar), or None past maturity."""
    y, m = after.year, after.month
    for _ in range(2):
        d = due_on(loan, y, m)
        if d and d >= after:
            return d
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return None


def status(loan, d, rep):
    if d > rep:
        return "upcoming"
    if loan["dpd"] > 0 and d >= rep - timedelta(days=loan["dpd"]):
        return "collections"
    if loan["dpd"] == 0 and loan["overdue"] > 0 and d > rep - timedelta(days=31) and d == _latest_due(loan, rep):
        return "unpaid"
    return "resolved"


def _latest_due(loan, rep):
    d = due_on(loan, rep.year, rep.month)
    if d and d <= rep:
        return d
    prev = (rep.replace(day=1) - timedelta(days=1))
    return due_on(loan, prev.year, prev.month)


def loan(p, rep, parse):
    """One facility row (products + score) -> the scheduling dict, or None when it has no installment schedule."""
    start, end = parse(p["START_DATE"]), parse(p["MATURITY_DATE"])
    owed = -(p["JOD"] or 0)
    if p["SUB_TYPE"] in NO_SCHEDULE or not start or not end or end <= start:
        return None
    if owed <= 0 and not p["NUMBER_OF_DUEDAY"]:
        return None  # paid off (JOD 0 on the report date): no installments left to fall due
    left = max(1, _months(rep, end))
    inst = p["instalment"] or (owed / left if owed > 0 else 0)
    return {"CUSTOMER_NO": p["CUSTOMER_NO"], "name": p["CUSTOMER_NAME1"], "type": p["SUB_TYPE"], "start": start, "end": end,
            "day": p["due_day"] or start.day, "amount": round(inst, 3), "dpd": p["NUMBER_OF_DUEDAY"] or 0,
            "overdue": (p["OVERDUE_PRINCIPAL_LCY"] or 0) + (p["OVERDUE_INT_COMM_LCY"] or 0), "tier": p["tier"]}


def _blank():
    return {"n": 0, "amount": 0.0, "types": {}, **{s: 0 for s in STATUSES}, "c30": 0, "at_risk": 0}


def _add(agg, ln, st):
    agg["n"] += 1
    agg["amount"] += ln["amount"]
    t = agg["types"].setdefault(ln["type"], {"n": 0, "amount": 0.0, **{s: 0 for s in STATUSES}})
    t["n"] += 1
    t["amount"] += ln["amount"]
    t[st] += 1
    agg[st] += 1
    agg["c30"] += st == "collections" and ln["dpd"] >= 30
    agg["at_risk"] += st == "upcoming" and ln["tier"] in ("High", "Medium")


def month(loans, y, m, rep):
    """{day: aggregate} for every day of month (y, m) that has an installment due, plus the month total."""
    days, total = {}, _blank()
    for ln in loans:
        d = due_on(ln, y, m)
        if d:
            st = status(ln, d, rep)
            _add(days.setdefault(d.day, _blank()), ln, st)
            _add(total, ln, st)
    return days, total


def year(loans, y, rep):
    """{month: aggregate} for year y, plus the year total."""
    months, total = {}, _blank()
    for m in range(1, 13):
        _, months[m] = month(loans, y, m, rep)
        for k in ("n", "amount", "c30", "at_risk", *STATUSES):
            total[k] += months[m][k]
        for t, v in months[m]["types"].items():
            tt = total["types"].setdefault(t, {"n": 0, "amount": 0.0, **{s: 0 for s in STATUSES}})
            for k in v:
                tt[k] += v[k]
    return months, total


def day(loans, d, rep):
    """The aggregate for one date, and the lenders due that day with their status."""
    agg, rows = _blank(), []
    for ln in loans:
        if due_on(ln, d.year, d.month) == d:
            st = status(ln, d, rep)
            _add(agg, ln, st)
            rows.append({**ln, "status": st})
    order = {s: i for i, s in enumerate(["collections", "unpaid", "upcoming", "resolved"])}
    rows.sort(key=lambda r: (order[r["status"]], -r["amount"]))
    return agg, rows


def weeks(y, m):
    """Calendar rows for the month grid, weeks starting on Sunday; 0 = a blank cell."""
    return calendar.Calendar(firstweekday=6).monthdayscalendar(y, m)
