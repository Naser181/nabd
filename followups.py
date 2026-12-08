"""Follow-up tasks: closing the loop from alert to call to commitment to check, and kept or broken.

A task is created in one place, `on_contact`, for every logged outcome (staff contacts, one-click outcomes, hand-off
call-backs and Awn's own calls and WhatsApp reminders). Staff close tasks from the Follow-up tab; the next monthly Retail DATA sheet
closes the promises and plan checks it can answer (`check_sheet`). Control-group clients never get a task.
"""
from datetime import date, datetime, timedelta

import scoring

KINDS = {  # kind: (title, what to do)
    "promise": ("Promise to pay", "Check that the promised payment arrived"),
    "retry": ("Call again", "The client was not reached: call again"),
    "plan_check": ("Plan check", "Confirm the plan in the core system, then check the first installment"),
    "escalation": ("Escalation", "Team lead: review the case and decide the next step"),
    "awn_handoff": ("Awn hand-off", "Awn transferred the call: a colleague calls the client back today"),
}
CLOSE = {  # kind: results staff may close it with ("later" moves a retry on instead of closing it)
    "promise": ("kept", "broken"), "retry": ("later",), "plan_check": ("confirmed",),
    "escalation": ("done",), "awn_handoff": ("done",),
}
RESULTS = {"kept": "Kept", "broken": "Broken", "on_track": "On track", "confirmed": "Confirmed", "resolved": "Resolved",
           "done": "Done", "contacted": "Contacted again", "superseded": "Replaced by a newer task"}
PAID, PROMISED, PLAN = "Paid - resolved", "Reached - will pay on time", "Reached - plan agreed"
NO_ANSWER, REFERRED = "No answer", "Referred to team lead"


def _now():
    return datetime.now().isoformat(timespec="seconds")


def close_open(con, cid, kinds, result, user_id, note=None):
    """Close the client's open tasks of these kinds (every kind when None). Returns how many were closed."""
    sql, args = ("UPDATE followups SET status = 'closed', result = ?, closed_at = ?, closed_by = ?, note = COALESCE(?, note) "
                 "WHERE CUSTOMER_NO = ? AND status = 'open'", [result, _now(), user_id, note, cid])
    if kinds is not None:
        sql, args = sql + f" AND kind IN ({', '.join('?' * len(kinds))})", args + list(kinds)
    return con.execute(sql, args).rowcount


def on_contact(con, cid, outcome, user_id, promise_date=None, source=("contact", None), today=None):
    """Create or close the follow-up tasks for one logged outcome. Returns the new task's id, or None.

    source: ("contact", contacts.id) for staff, ("action", action_log.id) for Awn, whose "transferred" is logged
    as a referral and becomes an awn_handoff rather than an escalation."""
    s, today = {r[0]: r[1] for r in con.execute("SELECT key, value FROM settings")}, today or date.today()
    if scoring.in_control(cid, s):
        return None  # control group: no contact of any kind, so no follow-up either
    if outcome == PAID:
        close_open(con, cid, None, "resolved", user_id)
        return None
    kind, due = None, today
    if outcome == PROMISED:
        kind, due = "promise", promise_date or today + timedelta(days=int(s.get("promise_days", 7)))
    elif outcome == NO_ANSWER:
        since = (datetime.now() - timedelta(days=30)).isoformat()
        recent = con.execute("SELECT COUNT(*) FROM contacts WHERE CUSTOMER_NO = ? AND at >= ?", (cid, since)).fetchone()[0]
        kind, due = ("escalation", today) if recent >= s.get("max_contacts_30d", 3) else \
            ("retry", today + timedelta(days=int(s.get("retry_days", 2))))  # at the contact limit: the lead decides
    elif outcome == PLAN:
        kind, due = "plan_check", today + timedelta(days=1)
    elif outcome == REFERRED:
        kind = "awn_handoff" if source[0] == "action" else "escalation"
    close_open(con, cid, ("retry", "awn_handoff"), "contacted", user_id)  # any new contact answers a pending call-back
    if not kind:
        return None
    close_open(con, cid, (kind,), "superseded", user_id)  # one open task per kind: the newest commitment counts
    return con.execute("INSERT INTO followups (CUSTOMER_NO, kind, due_date, created_at, created_by, source_type, source_id) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", (cid, kind, due.isoformat(), _now(), user_id, *source)).lastrowid


def check_sheet(con, report):
    """Close what a new monthly sheet answers, for tasks created before its REPORT_DATE (`report`, a date).
    Promise past its due date and plan checks: up to date with nothing unpaid -> kept / on_track, else broken.
    Client no longer in `scores` (owes nothing) -> resolved. Returns {result: count}."""
    rep, counts = report.isoformat(), {}
    scores = {r[0]: r for r in con.execute("SELECT CUSTOMER_NO, in_scope, next_due, next_amount FROM scores")}
    for fid, cid, kind, due in con.execute("SELECT id, CUSTOMER_NO, kind, due_date FROM followups "
                                           "WHERE status = 'open' AND substr(created_at, 1, 10) < ?", (rep,)).fetchall():
        sc = scores.get(cid)
        ok = bool(sc and sc[1] and not (not sc[2] and (sc[3] or 0) > 0))  # in scope, no installment unpaid on REPORT_DATE
        if sc is None:
            result = "resolved"
        elif kind == "promise" and due <= rep:
            result = "kept" if ok else "broken"
        elif kind == "plan_check":
            result = "on_track" if ok else "broken"
        else:
            continue
        con.execute("UPDATE followups SET status = 'closed', result = ?, closed_at = ?, closed_by = NULL, note = ? WHERE id = ?",
                    (result, _now(), f"Monthly sheet, REPORT_DATE {report:%d/%m/%Y}", fid))
        counts[result] = counts.get(result, 0) + 1
    return counts


def broken(con, cid=None):
    """{CUSTOMER_NO: when their latest promise or plan was found broken}: the Alerts status "Promise broken"."""
    where, args = (" AND CUSTOMER_NO = ?", (cid,)) if cid else ("", ())
    return dict(con.execute("SELECT CUSTOMER_NO, MAX(closed_at) FROM followups WHERE result = 'broken'" + where
                            + " GROUP BY CUSTOMER_NO", args).fetchall())


def rate(a, b):
    return a / (a + b) if a + b else None


def stats(con, where="", args=(), today=None):
    """Tiles: due today, overdue, promise-kept rate and plans on track (last 90 days), average days to close.
    where/args: the customers filter (alias c) for the signed-in user."""
    day, since = (today or date.today()).isoformat(), (datetime.now() - timedelta(days=90)).isoformat()
    r = con.execute(
        f"""SELECT SUM(f.status = 'open' AND f.due_date = ?), SUM(f.status = 'open' AND f.due_date < ?),
                   SUM(f.kind = 'promise' AND f.result = 'kept' AND f.closed_at >= ?),
                   SUM(f.kind = 'promise' AND f.result = 'broken' AND f.closed_at >= ?),
                   SUM(f.kind = 'plan_check' AND f.result IN ('on_track', 'confirmed') AND f.closed_at >= ?),
                   SUM(f.kind = 'plan_check' AND f.result = 'broken' AND f.closed_at >= ?),
                   AVG(CASE WHEN f.status = 'closed' AND f.result != 'superseded' AND f.closed_at >= ?
                            THEN julianday(f.closed_at) - julianday(f.created_at) END)
            FROM followups f JOIN customers c ON c.CUSTOMER_NO = f.CUSTOMER_NO WHERE 1 = 1{where}""",
        (day, day, since, since, since, since, since, *args)).fetchone()
    due, over, kept, brk, ok, bad, avg = (r[0] or 0, r[1] or 0, r[2] or 0, r[3] or 0, r[4] or 0, r[5] or 0, r[6])
    return {"due_today": due, "overdue": over, "kept": kept, "broken": brk, "kept_rate": rate(kept, brk),
            "plans_ok": ok, "plans_broken": bad, "plans_rate": rate(ok, bad), "avg_days": avg}
