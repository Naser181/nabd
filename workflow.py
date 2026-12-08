"""Nabd early-warning workflow: one record per client installment, from Awn's call to a result in the Nabd model.

    7 working days before the due date  ->  Awn calls (High and Medium)                        state CALL_INITIATED
    1  Answered, paid                   ->  checked in core banking -> PAID                    channel awn_direct
       Answered, promised to pay        ->  WAITING_DUE_DATE -> core banking on the due date   channel promise
    2  No answer (or a Low-risk client  ->  WhatsApp -> WAITING_DUE_DATE -> core banking       channel sms (WhatsApp)
       short of funds: no call)             reply 1, will pay on time: promise, checked on the due date
                                            reply 2, needs a person: stage 3, an Appian branch task
    3  Human interaction                ->  Appian task for the client's branch, 2-working-day SLA       channel branch
       (transferred, plan agreed or      ->  resolved in Appian: ACTION_TAKEN (RESCHEDULE, CHANGE_DUE_DATE, POSTPONE,
        declined on the call)                GRACE_PERIOD <= 15 days) or PAID, else NOT_PAID
    Terminal results PAID, ACTION_TAKEN, NOT_PAID feed the Nabd risk analysis (percentages by channel and branch).

Core banking (payment status) and Appian (branch tasks) run like Awn: live once IT sets their URL and key in
instance/integrations.json, otherwise a SIMULATION, labelled as such, so the whole flow can be shown and tested.
Working days: Sunday to Thursday, minus the public holidays in instance/holidays.txt (one YYYY-MM-DD per line).
"""
import json
import os
import random
import secrets
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

STATES = ("CALL_INITIATED", "WAITING_DUE_DATE", "BRANCH_TASK", "PAID", "ACTION_TAKEN", "NOT_PAID")
TERMINAL = ("PAID", "ACTION_TAKEN", "NOT_PAID")
ACTIONS = ("RESCHEDULE", "CHANGE_DUE_DATE", "POSTPONE", "GRACE_PERIOD", "PAID")
# ponytail: the reminder channel keeps its key "sms" (CHECK constraints on workflows and action_log; SQLite cannot alter
# them in place) and is labelled WhatsApp everywhere on screen. Rename the key with a table rebuild if it ever matters.
CHANNELS = {"awn_direct": "Awn direct", "promise": "Promised to pay", "sms": "WhatsApp", "branch": "Branch resolution"}
REPLIES = {"pay": "Will pay on time", "human": "Asked for a person", "none": "No reply"}  # WhatsApp reply buttons
LEAD_DAYS, SLA_DAYS, MAX_GRACE = 7, 2, 15
CALL_TO_BRANCH = {"paid": None, "promise_to_pay": None, "no_answer": None, "message_only": None,  # every other one needs a person
                  "transferred": "branch", "plan_agreed": "branch", "declined": "branch"}
# Fixed-date public holidays in Jordan; the bank adds the Islamic holidays (they move each year) to holidays.txt.
FIXED_HOLIDAYS = ((1, 1), (5, 1), (5, 25), (12, 25))

CONF_FILE = None      # set by app.py: instance/integrations.json
HOLIDAYS_FILE = None  # set by app.py: instance/holidays.txt


class Invalid(ValueError):
    """A transition or input the workflow does not allow."""


# ---------- working days ----------

def holidays():
    days = set()
    if HOLIDAYS_FILE and os.path.exists(HOLIDAYS_FILE):
        with open(HOLIDAYS_FILE) as f:
            for line in f:
                line = line.split("#")[0].strip()
                if line:
                    days.add(date.fromisoformat(line))
    return days


def is_working_day(d, hol=None):
    return d.weekday() not in (4, 5) and (d.month, d.day) not in FIXED_HOLIDAYS and d not in (holidays() if hol is None else hol)


def add_working_days(d, n, hol=None):
    """The date n working days after d (d itself not counted)."""
    hol = holidays() if hol is None else hol
    while n > 0:
        d += timedelta(days=1)
        n -= is_working_day(d, hol)
    return d


# ---------- connectors: core banking (payment status) and Appian (branch tasks) ----------

def config(name):
    if CONF_FILE and os.path.exists(CONF_FILE):
        with open(CONF_FILE) as f:
            return json.load(f).get(name) or {}
    return {}


def mode(name):
    c = config(name)
    return "live" if c.get("url") and c.get("key") else "simulation"


def api_token():
    """The shared secret Awn and Appian send back to Nabd (header X-Nabd-Token). Created once, kept in the config."""
    conf = {}
    if CONF_FILE and os.path.exists(CONF_FILE):
        with open(CONF_FILE) as f:
            conf = json.load(f)
    if not conf.get("api_token") and CONF_FILE:
        conf["api_token"] = secrets.token_urlsafe(32)
        with open(CONF_FILE, "w") as f:
            json.dump(conf, f, indent=2)
        try:
            os.chmod(CONF_FILE, 0o600)
        except OSError:
            pass
    return conf.get("api_token")


def _call(name, method, path, body=None):
    c = config(name)
    req = urllib.request.Request(c["url"].rstrip("/") + path, data=json.dumps(body).encode() if body else None, method=method,
                                 headers={"Authorization": f"Bearer {c['key']}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise RuntimeError(f"{name} unreachable: {e}") from e


def payment_status(wf):
    """Core banking: was this installment paid? Returns (paid: bool, mode)."""
    if mode("core_banking") == "live":
        r = _call("core_banking", "GET", f"/v1/installments?customer_no={wf['CUSTOMER_NO']}&due_date={wf['due_date']}")
        return bool(r.get("paid")), "live"
    # Simulation, seeded so a re-run gives the same answer: promises (on the call or WhatsApp reply 1) are kept more often
    # than reminders with no reply.
    rng = random.Random(f"pay-{wf['CUSTOMER_NO']}-{wf['due_date']}")
    promised = wf["channel"] == "promise" or (wf["channel"] == "sms" and "wa_reply" in wf.keys() and wf["wa_reply"] == "pay")
    return rng.random() < (0.8 if promised else {"awn_direct": 0.97, "sms": 0.65}.get(wf["channel"], 0.6)), "simulation"


def create_branch_task(wf, reason):
    """Appian: open a task for the client's branch. Returns (task reference, mode)."""
    body = {"customer_no": wf["CUSTOMER_NO"], "branch_code": wf["branch_code"], "due_date": wf["due_date"],
            "amount": wf["amount"], "reason": reason, "sla_deadline": wf["sla_deadline"],
            "resolutions": list(ACTIONS), "max_grace_days": MAX_GRACE}
    if mode("appian") == "live":
        return _call("appian", "POST", "/v1/tasks", body).get("task_id"), "live"
    rng = random.Random(f"appian-{wf['CUSTOMER_NO']}-{wf['due_date']}")
    return f"SIM-APPIAN-{rng.randint(100000, 999999)}", "simulation"


# ---------- state machine ----------

def _now():
    return datetime.now().isoformat(timespec="seconds")


def _set(con, wf, **cols):
    cols["updated_at"] = _now()
    if cols.get("state") in TERMINAL:
        cols["closed_at"] = cols["updated_at"]
    con.execute(f"UPDATE workflows SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", (*cols.values(), wf["id"]))
    return get(con, wf["id"])


def get(con, wid):
    return con.execute("SELECT * FROM workflows WHERE id = ?", (wid,)).fetchone()


def start(con, cid, due_date, amount, branch_code, call_ref=None):
    """Open the workflow for one installment (CALL_INITIATED). None if this installment already has one."""
    cur = con.execute("INSERT OR IGNORE INTO workflows (CUSTOMER_NO, due_date, amount, branch_code, state, call_ref, created_at, "
                      "updated_at) VALUES (?, ?, ?, ?, 'CALL_INITIATED', ?, ?, ?)",
                      (cid, due_date, amount, branch_code, call_ref, _now(), _now()))
    return get(con, cur.lastrowid) if cur.rowcount else None


def on_call(con, wf, outcome, send_sms=None, today=None):
    """Awn's call outcome -> the next state. send_sms(): sends the WhatsApp reminder, returns its reference (branch 2).
    "message_only": a Low-risk client Awn does not call, whose balance cannot cover the installment: WhatsApp only."""
    if wf["state"] != "CALL_INITIATED":
        raise Invalid(f"call outcome for a workflow in {wf['state']}")
    if outcome not in CALL_TO_BRANCH:
        raise Invalid(f"unknown call outcome {outcome!r}")
    if outcome == "paid":                                                      # 1A: verify, then log PAID
        paid, _ = payment_status({**dict(wf), "channel": "awn_direct"})
        return _set(con, wf, state="PAID" if paid else "WAITING_DUE_DATE", channel="awn_direct" if paid else "promise")
    if outcome == "promise_to_pay":                                            # 1B: check on the due date
        return _set(con, wf, state="WAITING_DUE_DATE", channel="promise")
    if outcome in ("no_answer", "message_only"):                              # 2: WhatsApp, then the due date
        return _set(con, wf, state="WAITING_DUE_DATE", channel="sms", sms_ref=send_sms() if send_sms else None)
    sla = add_working_days(today or date.today(), SLA_DAYS).isoformat()        # 3: the client's branch, in Appian
    wf = _set(con, wf, state="BRANCH_TASK", channel="branch", sla_deadline=sla)
    ref, _ = create_branch_task(wf, outcome)
    return _set(con, wf, task_ref=ref)


def on_reply(con, wf, reply, today=None):
    """The client's WhatsApp reply. "pay": a promise, still checked in core banking on the due date. "human": stage 3,
    a task for the client's branch in Appian (2-working-day SLA). One reply per reminder."""
    if wf["state"] != "WAITING_DUE_DATE" or wf["channel"] != "sms" or wf["wa_reply"]:
        raise Invalid("a WhatsApp reply needs a reminder still waiting for its due date, not answered yet")
    if reply == "pay":
        return _set(con, wf, wa_reply="pay")
    if reply != "human":
        raise Invalid("reply must be pay or human")
    sla = add_working_days(today or date.today(), SLA_DAYS).isoformat()
    wf = _set(con, wf, wa_reply="human", state="BRANCH_TASK", channel="branch", sla_deadline=sla)
    ref, _ = create_branch_task(wf, "whatsapp_human")
    return _set(con, wf, task_ref=ref)


def on_due_date(con, wf):
    """WAITING_DUE_DATE on or after the due date: core banking decides PAID or NOT_PAID."""
    if wf["state"] != "WAITING_DUE_DATE":
        raise Invalid(f"due-date check for a workflow in {wf['state']}")
    paid, _ = payment_status(wf)
    return _set(con, wf, state="PAID" if paid else "NOT_PAID")


def resolve_branch(con, wf, outcome, action_type=None, grace_days=None, by=None, note=None):
    """Appian (or a team lead in simulation) closes a branch task.
    outcome ACTION_TAKEN needs one of ACTIONS (PAID logs PAID); GRACE_PERIOD needs 1..15 days. NOT_PAID closes as not paid."""
    if wf["state"] != "BRANCH_TASK":
        raise Invalid(f"branch resolution for a workflow in {wf['state']}")
    if outcome == "NOT_PAID":
        return _set(con, wf, state="NOT_PAID", resolved_by=by, note=note)
    if outcome != "ACTION_TAKEN":
        raise Invalid("outcome must be ACTION_TAKEN or NOT_PAID")
    if action_type not in ACTIONS:
        raise Invalid(f"action_type must be one of {', '.join(ACTIONS)}")
    if action_type == "GRACE_PERIOD":
        try:
            grace_days = int(grace_days)
        except (TypeError, ValueError):
            raise Invalid("GRACE_PERIOD needs grace_days") from None
        if not 1 <= grace_days <= MAX_GRACE:
            raise Invalid(f"grace_days must be 1 to {MAX_GRACE}")
    else:
        grace_days = None
    return _set(con, wf, state="PAID" if action_type == "PAID" else "ACTION_TAKEN", action_type=action_type,
                grace_days=grace_days, resolved_by=by, note=note)


def demo_branch_resolution(wf):
    """While Appian is not connected: the branch's answer for one task, seeded by client and due date so a re-run gives
    the same answer. (outcome, action_type, grace_days); None once Appian is live (the branch answers there).
    Mix: about 62% action taken (reschedule 30%, change due date 20%, postpone 20%, grace period 30% of 3 to 15 days),
    20% paid at the branch, 18% not paid."""
    if mode("appian") == "live":
        return None
    rng = random.Random(f"branch-{wf['CUSTOMER_NO']}-{wf['due_date']}")
    r = rng.random()
    if r < 0.18:
        return "NOT_PAID", None, None
    if r < 0.38:
        return "ACTION_TAKEN", "PAID", None
    kind = rng.choices(("RESCHEDULE", "CHANGE_DUE_DATE", "POSTPONE", "GRACE_PERIOD"), (30, 20, 20, 30))[0]
    return "ACTION_TAKEN", kind, rng.choice((3, 5, 7, 7, 10, 10, 14, 15)) if kind == "GRACE_PERIOD" else None


def demo_resolve(con):
    """While Appian is not connected, Nabd assumes the branch has entered its answer: every open branch task gets its
    result as soon as it is opened, so each client has a branch result (well inside the 2-working-day SLA).
    Every answer goes through resolve_branch, so its checks apply; a closed task is never resolved again.
    Returns the counts by result (ACTION_TAKEN split by action type)."""
    n = {}
    if mode("appian") == "live":
        return n
    for wf in con.execute("SELECT * FROM workflows WHERE state = 'BRANCH_TASK'").fetchall():
        outcome, kind, grace = demo_branch_resolution(wf)
        wf = resolve_branch(con, wf, outcome, kind, grace, by=f"Branch {wf['branch_code'] or '-'}",
                            note="Appian not connected yet: branch answer given by Nabd")
        key = wf["state"] if wf["state"] != "ACTION_TAKEN" else wf["action_type"]
        n[key] = n.get(key, 0) + 1
    return n


# ---------- scheduled jobs ----------

def due_window(today=None, hol=None):
    """Installments Awn should call for today: due exactly LEAD_DAYS working days ahead. A due date on a weekend or
    holiday falls after the previous working day's target, so it is picked up then and never missed."""
    today = today or date.today()
    hol = holidays() if hol is None else hol
    return add_working_days(today, LEAD_DAYS - 1, hol), add_working_days(today, LEAD_DAYS, hol)  # (after, up to)


def evaluate_due(con, today=None):
    """Daily: every promise or WhatsApp reminder whose due date has come -> PAID / NOT_PAID from core banking."""
    today = (today or date.today()).isoformat()
    n = {"PAID": 0, "NOT_PAID": 0}
    for wf in con.execute("SELECT * FROM workflows WHERE state = 'WAITING_DUE_DATE' AND due_date <= ?", (today,)).fetchall():
        n[on_due_date(con, wf)["state"]] += 1
    return n


def sla_monitor(con, today=None):
    """Daily: open branch tasks past their 2-working-day deadline are flagged overdue (once). Returns the new ones."""
    today = (today or date.today()).isoformat()
    rows = con.execute("SELECT id FROM workflows WHERE state = 'BRANCH_TASK' AND sla_breached = 0 AND sla_deadline < ?",
                       (today,)).fetchall()
    con.executemany("UPDATE workflows SET sla_breached = 1, updated_at = ? WHERE id = ?", [(_now(), r[0]) for r in rows])
    return len(rows)


# ---------- Nabd risk analysis ----------

def analytics(con, where="", args=()):
    """Terminal results: overall Paid / Action taken / Not paid %, then by channel and by branch_code.
    Commitment % = (paid + action taken) / all closed. where/args: optional filter on workflows (alias w)."""
    def pack(rows):
        out = {}
        for key, state, n in rows:
            g = out.setdefault(key, {"PAID": 0, "ACTION_TAKEN": 0, "NOT_PAID": 0})
            g[state] += n
        for g in out.values():
            total = sum(g.values())
            g.update(total=total, paid_pct=g["PAID"] / total if total else 0, action_pct=g["ACTION_TAKEN"] / total if total else 0,
                     not_paid_pct=g["NOT_PAID"] / total if total else 0,
                     commitment_pct=(g["PAID"] + g["ACTION_TAKEN"]) / total if total else 0, pct=whole_pcts(g))
        return out
    base = f"FROM workflows w WHERE w.state IN ('PAID', 'ACTION_TAKEN', 'NOT_PAID'){where}"
    overall = pack(con.execute(f"SELECT 'all', w.state, COUNT(*) {base} GROUP BY 2", args)).get("all")
    by_channel = pack(con.execute(f"SELECT w.channel, w.state, COUNT(*) {base} GROUP BY 1, 2", args))
    by_branch = pack(con.execute(f"SELECT COALESCE(w.branch_code, ''), w.state, COUNT(*) {base} GROUP BY 1, 2", args))
    open_ = dict(con.execute(f"SELECT w.state, COUNT(*) FROM workflows w WHERE w.state NOT IN ('PAID', 'ACTION_TAKEN', 'NOT_PAID')"
                             f"{where} GROUP BY 1", args).fetchall())
    overdue = con.execute(f"SELECT COUNT(*) FROM workflows w WHERE w.state = 'BRANCH_TASK' AND w.sla_breached = 1{where}",
                          args).fetchone()[0]
    actions = {k: {"n": n, "avg_grace": g} for k, n, g in con.execute(
        f"SELECT w.action_type, COUNT(*), AVG(w.grace_days) {base} AND w.state = 'ACTION_TAKEN' GROUP BY 1 ORDER BY 2 DESC", args)}
    # WhatsApp results by the client's reply ("asked for a person" ones were closed by their branch)
    replies = pack(con.execute(f"SELECT COALESCE(w.wa_reply, 'none'), w.state, COUNT(*) {base} "
                               f"AND (w.channel = 'sms' OR w.wa_reply IS NOT NULL) GROUP BY 1, 2", args))
    return {"overall": overall, "by_channel": {CHANNELS.get(k, k): v for k, v in by_channel.items()},
            "wa_replies": [(label, replies.get(k)) for k, label in REPLIES.items()] if replies else [],
            "by_branch": by_branch, "open": open_, "branch_overdue": overdue, "actions": actions,
            "channels": [(label, by_channel.get(k)) for k, label in CHANNELS.items()]}  # fixed order, None = no results yet


def whole_pcts(g):
    """Whole percentages that always add up to 100: Not paid is rounded half up, then the commitment that is left is split
    between Paid and Action taken in proportion. So Paid + Action taken = the commitment shown, and the bar adds up."""
    total = g["PAID"] + g["ACTION_TAKEN"] + g["NOT_PAID"]
    if not total:
        return {"PAID": 0, "ACTION_TAKEN": 0, "NOT_PAID": 0, "commitment": 0}
    not_paid = (200 * g["NOT_PAID"] + total) // (2 * total)  # half up, integers only
    kept = g["PAID"] + g["ACTION_TAKEN"]
    paid = (2 * (100 - not_paid) * g["PAID"] + kept) // (2 * kept) if kept else 0
    return {"PAID": paid, "ACTION_TAKEN": 100 - not_paid - paid, "NOT_PAID": not_paid, "commitment": 100 - not_paid}
