"""Nabd web application: early alerts for customers BEFORE the collection phase.

Run:  flask --app app seed      (create the database with SYNTHETIC demo data and demo users)
      flask --app app run       (open http://127.0.0.1:5000)
"""
import csv
import hashlib
import io
import json
import re
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps

import click
from flask import (Flask, Response, abort, flash, g, has_request_context, redirect, render_template, request, session,
                   url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import calendar
import threading

import auditai
import awn
import digest
import duecal
import evalagent
import followups
import workflow
import i18n
import insights
import retail
import roi
import ml
import scoring
import seed

BASE = os.path.dirname(os.path.abspath(__file__))
INSTANCE = os.path.join(BASE, "instance")
os.makedirs(INSTANCE, exist_ok=True)
DB_PATH = os.environ.get("NABD_DB", os.path.join(INSTANCE, "nabd.db"))
MODEL_PATH = os.path.join(os.path.dirname(DB_PATH), "model.joblib")
RETAIL_MODEL_PATH = os.path.join(os.path.dirname(DB_PATH), "retail_model.joblib")
# IT's nightly export of the Retail DATA sheet lands here; `flask daily-import` loads the newest one at 07:00.
DAILY_DIR = os.environ.get("NABD_DAILY_DIR", os.path.join(os.path.dirname(DB_PATH), "daily"))
TRAIN_LOCK = threading.Lock()  # one Retrain now at a time in this server
evalagent.KEY_FILE = os.path.join(os.path.dirname(DB_PATH), "jev_key")
awn.CONF_FILE = os.path.join(os.path.dirname(DB_PATH), "awn.json")
workflow.CONF_FILE = os.path.join(os.path.dirname(DB_PATH), "integrations.json")   # core banking, Appian, API token
workflow.HOLIDAYS_FILE = os.path.join(os.path.dirname(DB_PATH), "holidays.txt")
digest.CONF_FILE = os.path.join(os.path.dirname(DB_PATH), "digest.json")
HAS_LOGO = os.path.exists(os.path.join(BASE, "static", "brand", "mark.png"))  # the bank's symbol; else the CSS diamond

OUTCOMES = list(scoring.STATUS_BY_OUTCOME)
ACTIONS = ["Supportive call", "SMS reminder", "Due-date move discussed", "Card installment plan discussed",
           "Rescheduling discussed", "Referred to team lead", "No action"]
FEATURE_LABELS = {
    "salary_ratio": "Salary vs 3-month average", "salary_missing": "Salary missing",
    "salary_delay_days": "Days salary was late", "inflow_ratio": "Inflows vs 3-month average",
    "balance_cover": "Lowest balance / installments due", "lead_days": "Days paid before due date",
    "lead_trend": "Change in days paid early", "partial_3m": "Partial payments (3 months)",
    "failed_debits_3m": "Failed direct debits (3 months)", "returned_cheques_3m": "Returned cheques (3 months)",
    "card_util": "Card utilization", "card_util_2m": "Card utilization (2-month average)",
    "card_paid_ratio": "Share of card bill paid", "card_paid_trend": "Change in share of card bill paid",
    "card_late_or_od_3m": "Card paid late or from overdraft (3 months)", "card_cash_advance": "Cash withdrawal on card",
    "od_days": "Days in overdraft", "od_trend": "Change in overdraft days", "spend_ratio": "Spending / income",
    "spend_ratio_2m": "Spending / income (2 months)", "new_other_lender": "New payments to other lenders",
    "other_lender_ratio": "Payments to other lenders / income", "cash_ratio": "Cash withdrawals vs usual",
    "fixed_cost_ratio": "Fixed costs / income", "has_card": "Has a credit card", "has_loan": "Has a loan",
    "salary_transfer": "Salary transferred to the bank",
}
DATA_TABLES = ["workflows", "followups", "action_log", "accounts", "brief_reviews", "briefs", "jev_reviews", "contacts", "score_history", "scores", "customer_month", "products", "customers",
               "settings"]


def _secret_key():
    if os.environ.get("NABD_SECRET_KEY"):
        return os.environ["NABD_SECRET_KEY"]
    path = os.path.join(INSTANCE, "secret_key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


app = Flask(__name__)
app.config.update(SECRET_KEY=_secret_key(), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                  MAX_CONTENT_LENGTH=200 * 1024 * 1024)  # the monthly Retail DATA sheet (~30 MB today); larger is refused
QUICK_OUTCOMES = [  # one-click outcomes on the Alerts list: (button, contact outcome, class, tooltip)
    ("Paid", "Paid - resolved", "q-paid", "The installment is paid: resolved, and the alert is paused"),
    ("Promised", "Reached - will pay on time", "", "Reached; the client will pay on time: keep monitoring"),
    ("Plan", "Reached - plan agreed", "", "Reached; an approved plan was agreed: alerts pause"),
    ("No answer", "No answer", "", "Not reached: follow up later"),
]
app.jinja_env.globals.update(QUICK_OUTCOMES=QUICK_OUTCOMES, TIERS_ORDER=scoring.TIERS,
                             SIGNALS=scoring.SIGNALS, HAS_LOGO=HAS_LOGO,
                             SCENARIOS=scoring.SCENARIOS,
                             due_in=lambda n: "today" if n == 0 else ("in 1 day" if n == 1 else f"in {n} days"))


# ---------- database ----------

def connect(path=DB_PATH):
    # A retrain or monthly import holds the write lock for ~15-40 s: other writers wait (not "database is locked"),
    # and WAL lets every page keep reading meanwhile.
    con = sqlite3.connect(path, timeout=120)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


DEMO_TIP = "Test number (070 is not issued in Jordan): replace with the core system's mobile before going live"
app.jinja_env.globals.update(DEMO_TIP=DEMO_TIP, CHANNELS=workflow.CHANNELS, WA_REPLIES=workflow.REPLIES, FU_KINDS=followups.KINDS, FU_CLOSE=followups.CLOSE,
                             FU_RESULTS=followups.RESULTS)
app.jinja_env.filters["fromjson"] = lambda s: json.loads(s) if s else []
# Product names as the bank wants them shown. Display only: the stored sheet and the model keep the original SUB_TYPE,
# so the mapping can be undone. Applied to every page value and every CSV cell.
SHOW_AS = {"Other Loans": "Credit Card Loans"}


def shown(v):
    if isinstance(v, str):
        for old, new in SHOW_AS.items():
            v = v.replace(old, new)
    return v


app.jinja_env.finalize = shown


show_date = retail.show_date


app.jinja_env.filters["dt"] = show_date
# Stored texts (Awn triggers, SMS, next steps) written before DD/MM/YYYY: show their ISO dates the same way.
app.jinja_env.filters["dt_text"] = lambda s: re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", r"\3/\2/\1", s) if isinstance(s, str) else s


@app.teardown_appcontext
def _close(_exc):
    con = g.pop("db", None)
    if con:
        con.close()


def now():
    return datetime.now().isoformat(timespec="seconds")


def audit(con, action, detail="", user_id=None):
    uid = user_id if user_id is not None else (g.user["id"] if g.get("user") else None)
    con.execute("INSERT INTO audit (at, user_id, action, detail) VALUES (?, ?, ?, ?)", (now(), uid, action, detail))


def load_settings(con):
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM settings")}


class ModelOff(click.ClickException):
    """The kill switch is off. A ClickException, so a CLI/scheduled run exits 1 with the message, never a traceback."""


def model_on(con):
    return bool(load_settings(con).get("model_on", 1))


def require_model(con, what, user_id=None):
    """Backend half of the kill switch: while it is off, refuse to start `what` and record the refusal."""
    if model_on(con):
        return
    audit(con, "kill switch: blocked", what, user_id=user_id if user_id is not None else
          (g.user["id"] if has_request_context() and g.get("user") else 0))
    con.commit()
    raise ModelOff(f"The model is switched off (Settings > Kill switch): {what} did not run.")


MIGRATIONS = [  # columns added after a table first shipped: (table, column, definition)
    ("products", "OVERDUE_PRINCIPAL_LCY", "REAL"), ("products", "OVERDUE_INT_COMM_LCY", "REAL"),
    ("scores", "ai_reasons", "TEXT"), ("scores", "report_date", "TEXT"),
    ("users", "theme", "TEXT"),  # Settings -> Appearance: light (default) or dark
    ("customers", "mobile_demo", "INTEGER NOT NULL DEFAULT 0"),
    ("workflows", "wa_reply", "TEXT CHECK (wa_reply IN ('pay', 'human'))"),  # WhatsApp reply: will pay / needs a person
]


def init_db(con):
    if "id" in {r[1] for r in con.execute("PRAGMA table_info(customers)")}:
        # Pre-sheet layout (customers.id, products.type...): its data is synthetic, so drop it; `seed` refills it.
        con.executescript("PRAGMA foreign_keys = OFF;" + "".join(f"DROP TABLE IF EXISTS {t};" for t in DATA_TABLES if t != "settings")
                          + "PRAGMA foreign_keys = ON;")
    with open(os.path.join(BASE, "schema.sql")) as f:
        con.executescript(f.read())
    for table, col, definition in MIGRATIONS:  # upgrade an existing database in place, keeping its data
        if col not in {r[1] for r in con.execute(f"PRAGMA table_info({table})")}:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
    retail.ensure_tables(con)  # the bank's Retail DATA sheet; never dropped by `seed`
    con.executemany("INSERT OR IGNORE INTO settings (key, value, label, grp) VALUES (?, ?, ?, ?)",
                    [(k, v, label, grp) for k, (v, label, grp) in scoring.DEFAULTS.items()])
    # Settings the code no longer uses go; labels follow the code.
    con.execute(f"DELETE FROM settings WHERE key NOT IN ({','.join('?' * len(scoring.DEFAULTS))})", list(scoring.DEFAULTS))
    con.executemany("UPDATE settings SET label = ?, grp = ? WHERE key = ?",
                    [(label, grp, k) for k, (_, label, grp) in scoring.DEFAULTS.items()])

    fill_demo_phones(con)
    con.commit()


def demo_mobile(customer_no):
    """A stable 10-digit demo number from CUSTOMER_NO: 070 + 7 digits. 070 is not issued to Jordanian mobile
    networks, so it can never reach a real person."""
    return "070" + f"{int(hashlib.sha256(f'nabd-demo-phone:{customer_no}'.encode()).hexdigest(), 16) % 10 ** 7:07d}"


def fill_demo_phones(con):
    """Give every client with no mobile a demo number (flagged mobile_demo = 1). A real mobile is never overwritten."""
    con.executemany("UPDATE customers SET mobile = ?, mobile_demo = 1 WHERE CUSTOMER_NO = ? AND (mobile IS NULL OR mobile = '')",
                    [(demo_mobile(c), c) for (c,) in con.execute(
                        "SELECT CUSTOMER_NO FROM customers WHERE mobile IS NULL OR mobile = ''").fetchall()])


def customer_data(con, cid=None):
    """{CUSTOMER_NO: (months oldest first, products, salary_transfer)} for one or all customers."""
    where, args = (" WHERE CUSTOMER_NO = ?", (cid,)) if cid else ("", ())
    out = {r["CUSTOMER_NO"]: ([], [], bool(r["salary_transfer"])) for r in con.execute(
        "SELECT CUSTOMER_NO, salary_transfer FROM customers" + where, args)}
    for r in con.execute("SELECT * FROM customer_month" + where + " ORDER BY month", args):
        out[r["CUSTOMER_NO"]][0].append(dict(r))
    for r in con.execute("SELECT * FROM products" + where, args):
        out[r["CUSTOMER_NO"]][1].append(dict(r))
    return out


SCORE_UPSERT = """INSERT INTO scores (CUSTOMER_NO, scored_at, in_scope, probability, p_rule, model, tier, prev_tier, codes,
                                   scenario, scenario_probs, next_due, next_amount, ai_reasons)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(CUSTOMER_NO) DO UPDATE SET scored_at=excluded.scored_at, in_scope=excluded.in_scope,
                 probability=excluded.probability, p_rule=excluded.p_rule, model=excluded.model, tier=excluded.tier,
                 prev_tier=excluded.prev_tier, codes=excluded.codes, scenario=excluded.scenario,
                 scenario_probs=excluded.scenario_probs, next_due=excluded.next_due, next_amount=excluded.next_amount,
                 ai_reasons=excluded.ai_reasons"""


def _score_snapshot(con, bundle):
    """Score the Retail DATA portfolio: the early-warning model plus the sheet's own signals, per CUSTOMER_NO."""
    s, stamp, report = load_settings(con), now(), retail.latest_report(con)
    # "Last month": the level on the last sheet of the previous month. Daily sheets within the same month keep it;
    # the first sheet of a new month moves it on to the level the month ended with.
    rep_m = (lambda d: d and (d.year, d.month))(retail.parse_date(report))
    prev = {r["CUSTOMER_NO"]: (r["tier"] or "Already late")
            if (lambda d: d and (d.year, d.month))(retail.parse_date(r["report_date"])) != rep_m else r["prev_tier"]
            for r in con.execute("SELECT CUSTOMER_NO, tier, prev_tier, report_date FROM scores")}
    per = {}  # one facility per client in today's sheet; with several, the riskiest decides
    for cid, in_scope, p, codes, overdue, why, scen in retail.score_portfolio(con, bundle, explain_from=s["tier_watch"]):
        c = per.setdefault(cid, {"in_scope": True, "p": None, "codes": set(), "overdue": 0.0, "why": [], "scen": {}})
        for k, v in scen.items():  # several facilities: the highest chance per scenario
            c["scen"][k] = max(v, c["scen"].get(k, 0.0))
        c["in_scope"] &= in_scope
        if p is not None and (c["p"] is None or p > c["p"]):
            c["p"], c["why"] = p, why
        c["codes"] |= set(codes)
        c["overdue"] += overdue
    # Next installment per client (earliest over their loans), estimated like the Calendar: the sheet has no schedule.
    rep_d, today, nxt = retail.parse_date(report) or date.today(), date.today(), {}
    for p in con.execute("SELECT p.*, c.CUSTOMER_NAME1, NULL AS tier FROM products p JOIN customers c ON c.CUSTOMER_NO = p.CUSTOMER_NO"):
        ln = duecal.loan(p, rep_d, retail.parse_date)
        d = ln and duecal.next_due(ln, today)
        if d and (p["CUSTOMER_NO"] not in nxt or d < nxt[p["CUSTOMER_NO"]][0]):
            nxt[p["CUSTOMER_NO"]] = (d, ln["amount"])
    counts, rows, hist = {}, [], []
    for cid, c in per.items():
        res = scoring.decide(sorted(c["codes"]), s, c["p"]) if c["in_scope"] else \
            {"in_scope": False, "probability": None, "p_rule": None, "tier": None, "codes": [], "scenario": None}
        counts[res["tier"] or "Already late"] = counts.get(res["tier"] or "Already late", 0) + 1
        rows.append((cid, stamp, int(res["in_scope"]), res["probability"], res["p_rule"],
                     bundle["meta"]["winner"] if res["in_scope"] else None, res["tier"], prev.get(cid),
                     json.dumps(res["codes"]), res["scenario"],
                     json.dumps(c["scen"]) if res["in_scope"] and c["scen"] else None,
                     # unpaid today (OVD1): no date, the overdue amount; others: the next estimated installment
                     *((None, round(c["overdue"], 3) or None) if "OVD1" in res["codes"] or cid not in nxt
                       else (nxt[cid][0].isoformat(), nxt[cid][1])),
                     json.dumps(c["why"]) if res["in_scope"] and c["why"] else None))
        hist.append((cid, stamp, res["probability"], res["tier"]))
    con.executemany(SCORE_UPSERT, rows)
    con.execute("UPDATE scores SET report_date = ? WHERE scored_at = ?", (report, stamp))
    con.execute("DELETE FROM scores WHERE scored_at != ?", (stamp,))  # no longer owes the bank in the latest sheet
    con.executemany("INSERT INTO score_history VALUES (?, ?, ?, ?)", hist)
    if report:  # the new sheet answers the promises and plan checks made before its REPORT_DATE
        closed = followups.check_sheet(con, retail.parse_date(report))
        if closed:
            audit(con, "follow-ups closed by the monthly sheet", f"{report}: {json.dumps(closed)}", user_id=0)
    con.commit()
    return counts


def run_scoring(con, today=None):
    """Score every customer with the deployed model and store the result. Returns tier counts."""
    require_model(con, "scoring")
    bundle = ml.load(MODEL_PATH)
    if bundle and bundle.get("kind") == "snapshot":
        return _score_snapshot(con, bundle)
    today = today or date.today()
    s = load_settings(con)
    stamp = now()
    prev = {r["CUSTOMER_NO"]: r["tier"] for r in con.execute("SELECT CUSTOMER_NO, tier FROM scores")}
    data = customer_data(con)
    p_ml = {}
    if bundle:
        ids = [cid for cid, (hist, prods, _) in data.items()
               if len(hist) >= ml.MIN_HISTORY and not any(p["NUMBER_OF_DUEDAY"] for p in prods)]
        rows = [scoring.features(data[cid][0], data[cid][1], data[cid][2]) for cid in ids]
        p_ml = dict(zip(ids, ml.predict(bundle, rows)))
        scen = ml.predict_scenarios(bundle, rows)
        p_scen = {cid: {k: round(float(v[i]), 4) for k, v in scen.items()} for i, cid in enumerate(ids)}
    else:
        p_scen = {}
    model_name = bundle["meta"]["winner"] if bundle else "Rule scorecard"
    counts = {}
    for cid, (hist, prods, transfer) in data.items():
        res = scoring.score(hist, prods, s, transfer, today, p_model=p_ml.get(cid))
        key = res["tier"] or "Already late"
        counts[key] = counts.get(key, 0) + 1
        con.execute(
            SCORE_UPSERT,
            (cid, stamp, int(res["in_scope"]), res["probability"], res["p_rule"],
             model_name if cid in p_ml else "Rule scorecard", res["tier"], prev.get(cid), json.dumps(res["codes"]),
             res["scenario"], json.dumps(p_scen[cid]) if cid in p_scen and res["in_scope"] else None,
             res["next_due"].isoformat() if res["next_due"] else None, res["next_amount"], None))
        con.execute("INSERT INTO score_history VALUES (?, ?, ?, ?)", (cid, stamp, res["probability"], res["tier"]))
    con.commit()
    return counts


# ---------- Awn: the AI agents that call and message customers ----------

AWN_OUTCOME = {  # Awn outcome -> (contact outcome for the contact history, action taken, Action Log status)
    "paid": ("Paid - resolved", "Supportive call", "Completed"),
    "promise_to_pay": ("Reached - will pay on time", "Supportive call", "Completed"),
    "plan_agreed": ("Reached - plan agreed", "Due-date move discussed", "Completed"),
    "transferred": ("Referred to team lead", "Referred to team lead", "Awaiting human"),
    "declined": ("Reached - declined support", "Supportive call", "Completed"),
    "no_answer": ("No answer", "Supportive call", "No answer"),
}
NEXT_STEP = {
    "paid": "Nabd confirms the payment in core banking",
    "promise_to_pay": "Check the payment on the due date",
    "plan_agreed": "Staff confirm the agreed option in the core system",
    "transferred": "Task sent to the client's branch in Appian (2 working days)",
    "declined": "No further contact unless the risk rises",
    "no_answer": "WhatsApp reminder sent; core banking checks the payment on the due date",
}


def awn_user(con):
    """The Awn agent's own user row, so its contacts appear in histories. It cannot sign in (no password)."""
    row = con.execute("SELECT id FROM users WHERE username = 'awn'").fetchone()
    if row:
        return row["id"]
    con.execute("INSERT INTO users (username, name, role, password_hash) VALUES ('awn', 'Awn (AI agent)', 'collector', 'disabled')")
    return con.execute("SELECT id FROM users WHERE username = 'awn'").fetchone()["id"]


def awn_candidates(con, s, window="tomorrow", today=None):
    """Customers Awn should act on: watched, payment due in the window, not paused, active file, not yet actioned.

    An installment unpaid on the report date (Retail DATA: next_due empty, next_amount > 0, signal OVD1) counts as due
    today, in every window, with the report date as its installment date. In live mode demo numbers are skipped."""
    today = today or date.today()
    after, upto = workflow.due_window(today)  # daily run: installments due exactly 7 working days ahead
    since = (datetime.now() - timedelta(days=30)).isoformat()
    plan_cut = (datetime.now() - timedelta(days=s["pause_days_after_plan"])).isoformat()
    live, out = awn.mode() == "live", []
    for r in con.execute(
            """SELECT sc.*, c.CUSTOMER_NAME1, c.mobile, c.mobile_demo, c.CIF_STATUS, c.CUSTOMER_DORMANT, c.BRANCH_CODE,
                      (SELECT JOD FROM accounts a WHERE a.CUSTOMER_NO = c.CUSTOMER_NO AND a.type = 'current' LIMIT 1) AS balance,
                      (SELECT COUNT(*) FROM contacts ct WHERE ct.CUSTOMER_NO = c.CUSTOMER_NO AND ct.at >= ?) AS recent,
                      (SELECT MAX(at) FROM contacts ct WHERE ct.CUSTOMER_NO = c.CUSTOMER_NO AND ct.plan_agreed = 1) AS plan_at
               FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO
               WHERE sc.in_scope = 1 AND (sc.next_due IS NOT NULL OR sc.next_amount > 0)""", (since,)):
        r = dict(r)
        r["unpaid"] = not r["next_due"]
        if r["unpaid"]:  # OVD1: due on the report date and still unpaid
            r["next_due"] = (retail.parse_date(r["report_date"]) or today).isoformat()
        elif not (after < date.fromisoformat(r["next_due"]) <= upto if window == "tomorrow"
                  else 0 <= (date.fromisoformat(r["next_due"]) - today).days <= 7):
            continue
        if (r["CIF_STATUS"] or "NORM") != "NORM" or r["CUSTOMER_DORMANT"] == "Y" or not r["mobile"]:
            continue
        if live and r["mobile_demo"]:
            continue  # never dial or text a generated demo number for real
        if (r["recent"] or 0) >= s["max_contacts_30d"] or (r["plan_at"] or "") >= plan_cut:
            continue  # contact limits and agreed plans are respected by Awn exactly as by staff
        if con.execute("SELECT 1 FROM action_log WHERE CUSTOMER_NO = ? AND due_date = ?", (r["CUSTOMER_NO"], r["next_due"])).fetchone():
            continue  # already actioned for this installment
        if scoring.in_control(r["CUSTOMER_NO"], s):
            continue  # control group: no contact of any kind, so Nabd's real effect can be measured
        calls = scoring.TIERS.index(r["override_tier"] or r["tier"]) < int(s["awn_call_tiers"])
        short = (r["balance"] or 0) < (r["next_amount"] or 0) and s["awn_sms_no_funds"]
        if calls or short:  # only customers Awn will actually call or message
            out.append(r)
    return out


def _log_action(con, r, channel, status, trigger, res, outcome, next_step, solution=None):
    return con.execute("""INSERT INTO action_log (CUSTOMER_NO, at, channel, status, trigger, due_date, amount, balance, feedback,
                   solution, outcome, next_step, transcript, ref, mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (r["CUSTOMER_NO"], now(), channel, status, trigger, r["next_due"], r["next_amount"], r["balance"],
                 res.get("feedback"), solution or res.get("solution"), outcome, next_step,
                 json.dumps(res.get("transcript") or []), res.get("ref"), res.get("mode", awn.mode()))).lastrowid


def _sent_to_branch(con, action_id, wf, user_id):
    """A call that needs a person: the call record points to the branch task in Appian, and the branch task replaces
    the old "a colleague calls back today" hand-off, so nobody gets two tasks for one client."""
    branch = con.execute("SELECT BRANCH_NAME FROM customers WHERE CUSTOMER_NO = ?", (wf["CUSTOMER_NO"],)).fetchone()
    con.execute("UPDATE action_log SET status = 'Sent to branch', next_step = ? WHERE id = ?",
                (f"Branch task {wf['task_ref']} sent to {(branch and branch[0]) or 'branch ' + str(wf['branch_code'] or '?')} "
                 f"in Appian; resolve by {show_date(wf['sla_deadline'])} (2 working days)", action_id))
    con.execute("UPDATE followups SET status = 'closed', result = 'superseded', closed_at = ?, closed_by = ?, "
                "note = 'Replaced by the branch task in Appian' WHERE status = 'open' AND kind = 'awn_handoff' "
                "AND source_type = 'action' AND source_id = ?", (now(), user_id, action_id))


WA_OUTCOME = {"pay": "will_pay", "human": "asked_for_human"}  # action_log outcome for each WhatsApp reply button
WA_FEEDBACK = {"pay": "Replied: Yes, I will pay on time", "human": "Replied: I need to speak to a person"}


def _whatsapp_reply(con, wf, reply, action_id, user_id, today=None):
    """The client's WhatsApp reply (workflow.on_reply), shown on the reminder's row in the Awn tab."""
    wf = workflow.on_reply(con, wf, reply, today)
    if wf["state"] == "BRANCH_TASK":
        _sent_to_branch(con, action_id, wf, user_id)
    else:
        con.execute("UPDATE action_log SET next_step = ? WHERE id = ?",
                    (f"Will pay on time: core banking checks the payment on the due date, {show_date(wf['due_date'])}", action_id))
    con.execute("UPDATE action_log SET outcome = ?, feedback = ? WHERE id = ?", (WA_OUTCOME[reply], WA_FEEDBACK[reply], action_id))
    return wf


def _sms_then_due_check(con, action_id, wf, user_id):
    """No answer: the WhatsApp reminder has gone and core banking checks the payment on the due date. Awn's "call again"
    task for the client would contradict that, so it closes (a collector's own tasks stay)."""
    con.execute("UPDATE action_log SET next_step = ? WHERE id = ?",
                (f"WhatsApp sent ({wf['sms_ref'] or 'reminder'}); core banking checks the payment on the due date, "
                 f"{show_date(wf['due_date'])}", action_id))
    con.execute("UPDATE followups SET status = 'closed', result = 'superseded', closed_at = ?, closed_by = ?, "
                "note = 'Replaced by the due-date payment check' WHERE status = 'open' AND kind = 'retry' "
                "AND source_type = 'action' AND CUSTOMER_NO = ?", (now(), user_id, wf["CUSTOMER_NO"]))


def no_answers_to_due_check(con):
    """Awn's no-answer calls from before the workflow: each client's installment gets its WhatsApp-then-due-date workflow,
    with the reminder already sent (none is sent again). Run by the daily job; safe to repeat. Returns how many clients."""
    moved, aid = 0, awn_user(con)
    for a in con.execute("""SELECT a.id, a.CUSTOMER_NO, a.due_date, a.amount, a.ref, c.BRANCH_CODE,
                                   (SELECT s.ref FROM action_log s WHERE s.channel = 'sms' AND s.CUSTOMER_NO = a.CUSTOMER_NO
                                     AND s.due_date = a.due_date ORDER BY s.id DESC LIMIT 1) AS sms_ref
                            FROM action_log a JOIN customers c ON c.CUSTOMER_NO = a.CUSTOMER_NO
                            WHERE a.channel = 'call' AND a.outcome = 'no_answer' AND NOT EXISTS (
                                SELECT 1 FROM workflows w WHERE w.CUSTOMER_NO = a.CUSTOMER_NO AND w.due_date = a.due_date)
                            ORDER BY a.id DESC""").fetchall():
        wf = workflow.start(con, a["CUSTOMER_NO"], a["due_date"], a["amount"], a["BRANCH_CODE"], a["ref"])
        if wf:  # the latest call per installment opens it; older calls for the same installment just point to it
            workflow.on_call(con, wf, "no_answer", send_sms=lambda ref=a["sms_ref"]: ref)
            moved += 1
    for a in con.execute("""SELECT a.id, w.* FROM action_log a JOIN workflows w ON w.CUSTOMER_NO = a.CUSTOMER_NO
                            AND w.due_date = a.due_date WHERE a.channel = 'call' AND a.outcome = 'no_answer'
                            AND w.channel = 'sms' AND a.next_step NOT LIKE 'WhatsApp sent (%'""").fetchall():
        _sms_then_due_check(con, a["id"], a, aid)
    return moved


def handoffs_to_branch(con, today=None):
    """Awn hand-offs still open from before the workflow (a colleague was to call back): each becomes a branch task in
    Appian. Run by the daily job; safe to repeat. Returns how many moved."""
    moved, aid = 0, awn_user(con)
    for f in con.execute("""SELECT f.CUSTOMER_NO, a.id AS action_id, a.due_date, a.amount, a.ref, c.BRANCH_CODE
                            FROM followups f JOIN action_log a ON a.id = f.source_id JOIN customers c ON c.CUSTOMER_NO = f.CUSTOMER_NO
                            WHERE f.status = 'open' AND f.kind = 'awn_handoff' AND f.source_type = 'action'""").fetchall():
        wf = workflow.start(con, f["CUSTOMER_NO"], f["due_date"], f["amount"], f["BRANCH_CODE"], f["ref"])
        if wf:  # an installment that already has a workflow keeps it
            wf = workflow.on_call(con, wf, "transferred", today=today)
            _sent_to_branch(con, f["action_id"], wf, aid)
            moved += 1
    return moved


def run_awn(con, window="tomorrow", today=None):
    """One Awn pass: call the clients due in the window (7 working days ahead on the daily run), send a WhatsApp reminder to
    the ones who do not answer (and to Low-risk clients short of funds, who are not called), hand the rest to their branch
    (Appian). Each call or reminder opens a workflow (workflow.py). Returns counts by action."""
    require_model(con, f"Awn run ({window})", user_id=awn_user(con))
    s, aid, counts = load_settings(con), awn_user(con), {}
    bump = lambda k: counts.__setitem__(k, counts.get(k, 0) + 1)  # noqa: E731
    for r in awn_candidates(con, s, window, today):
        tier = r["override_tier"] or r["tier"]
        funds_ok = (r["balance"] or 0) >= (r["next_amount"] or 0)
        trigger = (f"{tier} risk ({r['probability']:.0%}); {r['next_amount']:,.0f} JOD "
                   + ("unpaid on the report date " if r["unpaid"] else "due ") + f"{show_date(r['next_due'])}; "
                   f"balance {r['balance'] or 0:,.0f} JOD" + ("" if funds_ok else " (not enough to cover it)"))
        ctx = {"customer_ref": r["CUSTOMER_NO"], "name": (r["CUSTOMER_NAME1"] or "customer").split()[0], "phone": r["mobile"],
               "language": "ar", "product": "loan", "amount": f"{r['next_amount']:,.0f}", "due": show_date(r["next_due"]),
               "scenario": r["scenario"], "funds_ok": funds_ok,
               "options": scoring.SCENARIOS[r["scenario"]]["offer"] if r["scenario"] else []}
        sms_needed, wf, outcome, sms_ref, reply, call_act = not funds_ok and s["awn_sms_no_funds"], None, None, None, None, None
        try:
            if scoring.TIERS.index(tier) < int(s["awn_call_tiers"]):
                res = awn.place_call(ctx)
                outcome = res["outcome"]  # None: a live call still in progress; Awn's webhook brings the outcome
                wf = workflow.start(con, r["CUSTOMER_NO"], r["next_due"], r["next_amount"], r["BRANCH_CODE"], res["ref"])
                if outcome is None:
                    bump("calls")
                    con.commit()
                    continue
                c_out, c_act, status = AWN_OUTCOME[res["outcome"]]
                act = call_act = _log_action(con, r, "call", status, trigger, res, res["outcome"], NEXT_STEP[res["outcome"]])
                con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action, plan_agreed, notes) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)", (r["CUSTOMER_NO"], aid, now(), c_out, c_act,
                                                             int(res["outcome"] == "plan_agreed"),
                                                             f"Awn call {res['ref']}: {res.get('feedback') or 'no answer'}"))
                followups.on_contact(con, r["CUSTOMER_NO"], c_out, aid, source=("action", act), promise_date=None
                                     if r["unpaid"] else date.fromisoformat(r["next_due"]))  # promise: check on the due date
                bump("calls")
                bump(res["outcome"])
                sms_needed = res["outcome"] == "no_answer" or (sms_needed and res["outcome"] == "declined")
            if sms_needed:
                res = awn.send_whatsapp(ctx)
                reply = res.get("reply") if outcome in (None, "no_answer") else None  # a declined call already went to the branch
                act = _log_action(con, r, "sms", "Delivered" if res["status"] in ("sent", "delivered") else res["status"].title(),
                                  trigger, {**res, "feedback": WA_FEEDBACK.get(reply)}, WA_OUTCOME.get(reply, "sent"),
                                  "Check the payment on the due date", solution=res["text"])
                con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action, notes) VALUES (?, ?, ?, ?, ?, ?)",
                            (r["CUSTOMER_NO"], aid, now(), "No answer", "WhatsApp reminder", f"Awn WhatsApp {res['ref']}: kind reminder"))
                followups.on_contact(con, r["CUSTOMER_NO"], "No answer", aid, source=("action", act))
                sms_ref = res["ref"]
                bump("whatsapp")
                if not wf:  # a Low-risk client short of funds: not called, but the reminder is tracked to a result
                    wf, outcome = workflow.start(con, r["CUSTOMER_NO"], r["next_due"], r["next_amount"], r["BRANCH_CODE"]), "message_only"
                    call_act = act
            if wf:  # the workflow moves on: paid, waiting for the due date, or a branch task in Appian
                wf = workflow.on_call(con, wf, outcome, send_sms=lambda: sms_ref)
                if wf["channel"] == "sms":
                    _sms_then_due_check(con, call_act, wf, aid)
                    if reply:  # the client tapped a button: will pay on time, or needs a person (stage 3)
                        wf = _whatsapp_reply(con, wf, reply, act, aid)
                if wf["state"] == "BRANCH_TASK" and wf["wa_reply"] != "human":
                    _sent_to_branch(con, call_act, wf, aid)
                bump(wf["state"].lower())
        except RuntimeError as e:  # Awn unreachable: log it, keep going with the next customer
            _log_action(con, r, "call", "Failed", trigger, {"mode": awn.mode()}, "failed", "Retry or call manually",
                        solution=str(e)[:300])
            bump("failed")
        con.commit()
    if counts.get("branch_task"):  # Appian not connected yet: the branch's answer for the tasks just opened
        counts["branch_resolved"] = sum(workflow.demo_resolve(con).values())
    audit(con, "Awn run", f"{window}: {json.dumps(counts)}", user_id=aid)
    con.commit()
    return counts


def run_training(con, data_source="synthetic"):
    require_model(con, "retraining")
    if not con.execute("SELECT 1 FROM customer_month LIMIT 1").fetchone() and retail.latest_report(con):
        meta = retail.train_early_warning(con, MODEL_PATH)  # customers come from the Retail DATA sheet
    else:
        meta = ml.train(con, MODEL_PATH, data_source, load_settings(con))
    audit(con, "train model", f"{meta['winner']}, out-of-time AUC {meta['deployed_oot']['auc']:.3f}",
          user_id=g.user["id"] if g.get("user") else 0)
    counts = run_scoring(con)
    return meta, counts


# ---------- auth, CSRF, headers ----------

@app.before_request
def _before():
    uid = session.get("uid")
    g.user = db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone() if uid else None
    if request.method == "POST" and request.form.get("csrf") != session.get("csrf") and not request.path.startswith("/api/"):
        if request.endpoint in ("login", "logout"):  # a sign-in page left open past the session: just start again
            flash("Your session expired. Please sign in again.")
            return redirect(url_for("login", next=request.args.get("next", "")) if request.endpoint == "login"
                            else url_for("login"))
        abort(400, "Invalid form token. Reload the page and try again.")


@app.after_request
def _headers(resp):
    resp.headers.update({"X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
                         "Referrer-Policy": "same-origin", "Content-Security-Policy": "default-src 'self'",
                         "Cache-Control": "no-store"})
    return resp


@app.context_processor
def _ctx():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    lang = session.get("lang", "en")
    u = g.get("user")
    theme = (u["theme"] if u and "theme" in u.keys() and u["theme"] in THEMES else "light")
    return {"csrf": session["csrf"], "user": u, "lang": lang, "theme": theme, "t": lambda s: i18n.t(s, lang),
            "model_off": bool(u) and not model_on(db()),  # the kill switch banner on every page
            "filt": g.get("filt"), "filter_opts": g.get("filter_opts"),
            "keep": {k: v for k, v in (g.get("filt") or {}).items() if v}}  # branch/rm to carry on links


@app.route("/lang/<code>")
def set_lang(code):
    """AR | EN switch: stored in the session; back to the same page (own paths only)."""
    if code not in ("ar", "en"):
        abort(404)
    session["lang"] = code
    nxt = request.args.get("next", "")
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt else url_for("dashboard"))


def login_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not g.user:
                return redirect(url_for("login", next=request.path))
            if roles and g.user["role"] not in roles:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        con = db()
        name = request.form.get("username", "").strip()
        u = con.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
        if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
            lang = session.get("lang")
            session.clear()
            if lang:
                session["lang"] = lang
            session.permanent = True
            session["uid"] = u["id"]
            audit(con, "login", user_id=u["id"])
            con.commit()
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
        audit(con, "login failed", name[:50], user_id=0)
        con.commit()
        flash("Wrong username or password.")
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- alert data ----------

def _own(alias="c"):
    """SQL fragment + args that keep collectors to their own clients (customers table alias `alias`)."""
    return (f" AND {alias}.assigned_to = ?", [g.user["id"]]) if g.user["role"] == "collector" else ("", [])


def _filters(con):
    """Branch / RM filter from ?branch= and ?rm=, checked against the real distinct values the user can see.
    Anything else is ignored. Sets g.filt and g.filter_opts for the filter bar."""
    own, args = _own()
    opts = {col: [r[0] for r in con.execute(
        f"SELECT DISTINCT {col} FROM customers c WHERE {col} IS NOT NULL AND {col} != ''{own} ORDER BY 1", args)]
        for col in ("BRANCH_NAME", "RM_DESC")}  # fixed column names, never user input
    b, rm = request.args.get("branch", ""), request.args.get("rm", "")
    g.filt = {"branch": b if b in opts["BRANCH_NAME"] else "", "rm": rm if rm in opts["RM_DESC"] else ""}
    g.filter_opts = opts
    return g.filt


def _cust_where(filt):
    """SQL fragment + args for the customers table (alias c): own clients for collectors, plus the Branch / RM filter."""
    where, args = _own()
    if filt and filt.get("branch"):
        where, args = where + " AND c.BRANCH_NAME = ?", args + [filt["branch"]]
    if filt and filt.get("rm"):
        where, args = where + " AND c.RM_DESC = ?", args + [filt["rm"]]
    return where, args


def _alerts(con, today, filt=None):
    """Every in-scope customer for the signed-in user (narrowed by the Branch / RM filter), with status, scenario,
    pause and control-group flags."""
    s = load_settings(con)
    where, args = _cust_where(filt)
    # Only the columns used below (and by scoring.summary), most used first: ~100k rows on the real portfolio.
    sql = """SELECT sc.CUSTOMER_NO, sc.tier, sc.override_tier, sc.codes, sc.next_due, sc.prev_tier, sc.scenario,
                    sc.probability, sc.next_amount, sc.ai_reasons, sc.model, c.BRANCH_NAME, c.RM_DESC, c.CUSTOMER_NAME1,
                    u.name AS collector, (SELECT SUM(ABS(JOD)) FROM products p WHERE p.CUSTOMER_NO = c.CUSTOMER_NO) AS balance
             FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO LEFT JOIN users u ON u.id = c.assigned_to
             WHERE sc.in_scope = 1""" + where
    since = (datetime.now() - timedelta(days=30)).isoformat()
    stats = {r["CUSTOMER_NO"]: r for r in con.execute(
        """SELECT CUSTOMER_NO, MAX(at) AS last_at, SUM(at >= ?) AS recent,
                  MAX(CASE WHEN plan_agreed = 1 THEN at END) AS plan_at,
                  (SELECT outcome FROM contacts c2 WHERE c2.CUSTOMER_NO = c1.CUSTOMER_NO ORDER BY at DESC, id DESC LIMIT 1)
                      AS last_outcome
           FROM contacts c1 GROUP BY CUSTOMER_NO""", (since,))}
    plan_cutoff = (datetime.now() - timedelta(days=s["pause_days_after_plan"])).isoformat()
    # New lenders (started in the last 12 months): the new-client model's chance of 30+ days late once seasoned
    new = {r[0]: (r[1], r[2]) for r in con.execute(
        'SELECT "CUSTOMER_NO", probability, band FROM retail_scores WHERE is_new = 1 AND "REPORT_DATE" = ?',
        (retail.latest_report(con),))}
    broken = followups.broken(con)  # a promise or plan found broken after the last contact: back on the call list
    rows, rank, none = [], {t: i for i, t in enumerate(scoring.TIERS)}, (None, None)
    for r in con.execute(sql, args):
        cid, raw, ovr, prev_t, due_s, scen, ai = r[0], r[1], r[2], r[5], r[4], r[6], r[9]
        tier = ovr or raw
        st = stats.get(cid)
        b = broken.get(cid)
        codes = json.loads(r[3]) if r[3] != "[]" else []
        due = date.fromisoformat(due_s) if due_s else None
        nl = new.get(cid, none)
        rows.append(dict(
            CUSTOMER_NO=cid, tier=tier, overridden=bool(ovr), probability=r[7],
            codes=codes, reasons=[scoring.SIGNALS[c][1] for c in codes[:3]], scenario=scen,
            next_due=due, next_amount=r[8] or 0, days_left=(due - today).days if due else None,
            urgent=bool(due and (due - today).days <= s["urgent_days"]), balance=r[15],
            collector=r[14], CUSTOMER_NAME1=r[13], last_contact=st["last_at"][:10] if st else None,
            status="Promise broken" if b and (not st or b >= st["last_at"]) else scoring.status_for(st["last_outcome"] if st else None),
            paused=bool(st and ((st["recent"] or 0) >= s["max_contacts_30d"] or (st["plan_at"] or "") >= plan_cutoff
                                or (st["last_outcome"] == "Paid - resolved" and st["last_at"] >= plan_cutoff))),
            was=prev_t if prev_t and prev_t != raw else None,  # level on the previous sheet
            newly_flagged=rank[tier] < rank.get(prev_t, 3),  # "Already late" last sheet is not a tier: counts as Low
            action=scoring.suggested_action(tier, scen),
            ai_reasons=json.loads(ai) if ai else [], model=r[10], row=r,  # one-line summary: scoring.summary(row), for the rows shown
            BRANCH_NAME=r[11], RM_DESC=r[12], control=scoring.in_control(cid, s), new_p=nl[0], new_band=nl[1]))
    return rows


def _scored_at(con):
    return con.execute("SELECT MAX(scored_at) FROM scores").fetchone()[0]


# ---------- pages ----------

@app.route("/")
@login_required()
def dashboard():
    """Leads and credit risk: the executive BI page (Branch / RM filter). Collectors: their own work for today."""
    con, today = db(), date.today()
    executive = g.user["role"] in ("lead", "risk")
    filt = _filters(con) if executive else None
    where, args = _cust_where(filt)
    rows = _alerts(con, today, filt)  # once: everything below reuses these rows or aggregates in SQL
    s, fu = load_settings(con), followups.stats(con, where, args, today)
    if executive:
        bi = insights.executive(con, rows, s, fu, where, args, keep={k: v for k, v in filt.items() if v})
        return render_template("dashboard.html", bi=bi, fu=fu, scored_at=_scored_at(con), wfa=workflow.analytics(con),
                               roi=_roi_data(con) if s.get("roi_confirmed") else None)  # placeholders stay on Insights
    alerts = [r for r in rows if r["tier"] in ("High", "Medium")]
    open_alerts = [r for r in alerts if r["status"] not in ("Plan agreed", "Monitoring", "Resolved")]
    urgent = sorted([r for r in open_alerts if r["urgent"] and not r["paused"] and not r["control"]],
                    key=lambda x: scoring.priority_key(x, today))[:8]
    late = con.execute("SELECT COUNT(*) FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO "
                       "WHERE sc.in_scope = 0" + where, args).fetchone()[0]
    unpaid = [r for r in open_alerts if r["next_due"] is None and r["next_amount"]]  # Retail DATA: OVD1
    return render_template(
        "dashboard.html", bi=None, fu=fu, watched=len(rows), alerts=len(alerts), urgent=urgent, late=late,
        urgent_count=sum(1 for r in open_alerts if r["urgent"]),
        at_risk=sum(r["next_amount"] for r in alerts if r["days_left"] is not None and r["days_left"] <= 30),
        unpaid_n=len(unpaid), unpaid_amount=sum(r["next_amount"] for r in unpaid), scored_at=_scored_at(con))


def _roi_data(con):
    """Whole portfolio. The effect: the control group's once reliable, else the early-warning results, else Settings."""
    s = load_settings(con)
    sheets = con.execute('SELECT COUNT(DISTINCT "REPORT_DATE") FROM retail_accounts').fetchone()[0]
    measured, res = roi.measured_uplift(insights.control_effect(con, s, sheets)), roi.results_uplift(con, s)
    source = "control" if measured is not None else "results" if res else "assumption"
    uplift = measured if measured is not None else res["uplift"] if res else None
    return {"r": roi.compute(con, s, uplift), "confirmed": bool(s.get("roi_confirmed")), "source": source, "res": res,
            "simulated": workflow.mode("core_banking") != "live"}


@app.route("/search")
@login_required()
def search():
    """Search by CUSTOMER_NO: exact match on a watched customer, then the Retail DATA sheet, then partial matches."""
    q = request.args.get("q", "").strip()[:40]
    if not q:
        return redirect(url_for("dashboard"))
    con, target = db(), q.replace(" ", "")
    own = " AND c.assigned_to = ?" if g.user["role"] == "collector" else ""
    args = (g.user["id"],) if own else ()
    exact = con.execute(f"SELECT c.CUSTOMER_NO FROM customers c WHERE c.CUSTOMER_NO = ?{own}", (target, *args)).fetchone()
    if exact:
        return redirect(url_for("customer", cid=exact["CUSTOMER_NO"]))
    if target.isdigit() and g.user["role"] in ("lead", "risk") and con.execute(
            'SELECT 1 FROM retail_accounts WHERE "CUSTOMER_NO" = ?', (target,)).fetchone():
        return redirect(url_for("retail_record", customer_no=target))  # a CUSTOMER_NO from the Retail DATA sheet
    like = target.replace("%", "").replace("_", "")
    rows = con.execute(
        f"""SELECT c.CUSTOMER_NO, c.RM_SEGMENT, sc.in_scope, COALESCE(sc.override_tier, sc.tier) AS tier, sc.scenario
            FROM customers c LEFT JOIN scores sc ON sc.CUSTOMER_NO = c.CUSTOMER_NO
            WHERE c.CUSTOMER_NO LIKE ?{own} ORDER BY c.CUSTOMER_NO LIMIT 25""", (f"%{like}%", *args)).fetchall()
    if len(rows) == 1:
        return redirect(url_for("customer", cid=rows[0]["CUSTOMER_NO"]))
    return render_template("search.html", q=q, rows=rows)


def _queue_rows(con, today, show, filt):
    """The Alerts list for one tier filter, priority order, plus the tier counts and the new-lender count."""
    rows = _alerts(con, today, filt)
    counts = {t: sum(1 for r in rows if r["tier"] == t) for t in scoring.TIERS}
    new_n = sum(1 for r in rows if r["new_p"] is not None and r["new_band"] in ("High", "Medium"))
    if show == "escalated":
        rows = [r for r in rows if r["status"] == "Escalated"]
    elif show == "new":  # new lenders the AI expects to struggle once their financing seasons: welcome them early
        rows = sorted((r for r in rows if r["new_p"] is not None and r["new_band"] in ("High", "Medium")),
                      key=lambda x: -x["new_p"])
    else:
        wanted = {"call": ["High", "Medium"], "high": ["High"], "watch": ["Watch"], "all": scoring.TIERS}.get(show, ["High", "Medium"])
        rows = [r for r in rows if r["tier"] in wanted]
    if show != "new":
        rows.sort(key=lambda x: (x["paused"], x["status"] != "Promise broken") + scoring.priority_key(x, today))
    return rows, counts, new_n


@app.route("/alerts")
@login_required()
def queue():
    con, today = db(), date.today()
    show = request.args.get("tiers", "call")
    rows, counts, new_n = _queue_rows(con, today, show, _filters(con))
    for r in rows[:QUEUE_LIMIT]:
        r["summary"] = scoring.summary(r["row"])
    return render_template("queue.html", rows=rows[:QUEUE_LIMIT], total=len(rows), counts=counts, show=show, today=today,
                           scored_at=_scored_at(con), new_n=new_n)


def _csv_cell(v):
    """Spreadsheet formula injection: a cell starting with = + - @, a tab or a CR is prefixed with a single quote."""
    s = shown("" if v is None else str(v))
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


CSV_COLUMNS = ["CUSTOMER_NO", "CUSTOMER_NAME1", "BRANCH_NAME", "RM_DESC", "Risk tier", "AI chance %", "Summary",
               "What changed (rules)", "Next payment or unpaid amount", "Status", "Last contact", "Collector"]


@app.route("/alerts/export.csv")
@login_required()
def export_alerts():
    """Every row of the current Alerts filter (not only the first page), as a CSV call list. Collectors: own clients."""
    con, today = db(), date.today()
    show = request.args.get("tiers", "call")[:20]
    filt = _filters(con)
    rows, _, _ = _queue_rows(con, today, show, filt)
    control_on = bool(load_settings(con).get("control_on"))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS + (["Control group"] if control_on else []))
    for r in rows:
        p = r["new_p"] if show == "new" else r["probability"]
        nxt = (f"{r['next_due']} · {r['next_amount']:,.0f} JOD" if r["next_due"] else
               f"Unpaid on REPORT_DATE: {r['next_amount']:,.3f} JOD" if r["next_amount"] else "")
        w.writerow([_csv_cell(v) for v in [
            r["CUSTOMER_NO"], r["CUSTOMER_NAME1"], r["BRANCH_NAME"], r["RM_DESC"], r["tier"],
            f"{p * 100:.0f}" if p is not None else "", scoring.summary(r["row"]), "; ".join(r["reasons"]), nxt,
            ("Paused: " if r["paused"] else "") + r["status"], r["last_contact"], r["collector"]]
            + (["Control group: do not contact" if r["control"] else ""] if control_on else [])])
    audit(con, "export call list", json.dumps({"tiers": show, **filt, "rows": len(rows)}))
    con.commit()
    name = f"nabd-call-list-{today.isoformat()}.csv"  # our own name: nothing from the request
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",  # BOM: Excel reads the Arabic names as UTF-8
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


QUEUE_LIMIT = 300  # ponytail: one page of the list; a real portfolio needs paging or per-branch views


def _customer_or_404(con, cid):
    c = con.execute("SELECT c.*, u.name AS collector FROM customers c LEFT JOIN users u ON u.id = c.assigned_to "
                    "WHERE c.CUSTOMER_NO = ?", (cid,)).fetchone()
    if not c:
        abort(404)
    if g.user["role"] == "collector" and c["assigned_to"] != g.user["id"]:
        abort(403)
    return c


def _position(con, cid):
    """Summary of everything the customer holds: one line per group, plus deposit and borrowing totals."""
    accs = con.execute("SELECT * FROM accounts WHERE CUSTOMER_NO = ? ORDER BY id", (cid,)).fetchall()
    prods = con.execute("SELECT * FROM products WHERE CUSTOMER_NO = ?", (cid,)).fetchall()
    of = lambda kind: [a for a in accs if a["type"] in kind]  # noqa: E731
    jd = lambda v: f"{v:,.0f} JOD"  # noqa: E731
    casa, td, cd, cards = of(("current", "savings")), of(("td",)), of(("cd",)), of(("debit_card",))
    loans = [p for p in prods if p["SUB_TYPE"] not in ("Cards", "Overdrawn")]  # every loan SUB_TYPE in the sheet
    od = [p for p in prods if p["SUB_TYPE"] == "Overdrawn"]
    cc = [p for p in prods if p["SUB_TYPE"] == "Cards"]
    owed = lambda ps: -sum(p["JOD"] for p in ps)  # noqa: E731  (the sheet signs money owed to the bank negative)
    rows = [
        ("CASA", [f"{a['type'].title()} {a['ACCOUNT']}" for a in casa], sum(a["JOD"] or 0 for a in casa), "JOD"),
        ("Term deposits (TD)", [f"{a['ACCOUNT']} · {a['CREDIT_INTEREST_RATE']}% · MATURITY_DATE {a['MATURITY_DATE']}" for a in td],
         sum(a["JOD"] or 0 for a in td), "JOD"),
        ("Certificates of deposit (CD)", [f"{a['ACCOUNT']} · {a['CREDIT_INTEREST_RATE']}% · MATURITY_DATE {a['MATURITY_DATE']}" for a in cd],
         sum(a["JOD"] or 0 for a in cd), "JOD"),
        ("Loans", [f"{p['SUB_TYPE']} · {p['ACCOUNT']} · AMOUNT_DISBURSED_LCY {p['AMOUNT_DISBURSED_LCY'] or 0:,.0f} · JOD "
                   f"{p['JOD']:,.0f}" + (f" · {p['instalment']:,.0f} JOD a month" if p["instalment"] else "")
                   + f" · START_DATE {p['START_DATE'] or '–'}" for p in loans],
         owed(loans), "outstanding"
         + (f" of {sum(p['AMOUNT_DISBURSED_LCY'] or 0 for p in loans):,.0f} JOD disbursed" if any(p["AMOUNT_DISBURSED_LCY"] for p in loans) else "")),
        ("Overdraft (Overdrawn)", [f"{p['ACCOUNT']} · {p['GL_DESC']}" + (f" · limit {p['credit_limit']:,.0f} JOD" if p["credit_limit"] else "")
                                   for p in od], owed(od), "used"),
        ("Visa Electron (debit)", [f"Card {a['ACCOUNT']} · {a['status']}" for a in cards], None, ""),
        ("Credit cards (Cards)", [f"{p['ACCOUNT']}" + (f" · limit {p['credit_limit']:,.0f} JOD" if p["credit_limit"] else "")
                                  for p in cc], owed(cc), "used"),
    ]
    deposits = sum(a["JOD"] or 0 for a in casa + td + cd)
    borrowing = owed(loans + od + cc)
    return {"rows": [(g, items, jd(v) if v is not None and items else "", what) for g, items, v, what in rows],
            "deposits": jd(deposits), "borrowing": jd(borrowing)}


@app.route("/customer/<cid>")
@login_required()
def customer(cid):
    con = db()
    c = _customer_or_404(con, cid)
    s = load_settings(con)
    sc = con.execute("SELECT sc.*, u.name AS override_name FROM scores sc LEFT JOIN users u ON u.id = sc.override_by "
                     "WHERE CUSTOMER_NO = ?", (cid,)).fetchone()
    codes = json.loads(sc["codes"]) if sc else []
    signals = [dict(code=k, name=scoring.SIGNALS[k][0], reason=scoring.SIGNALS[k][1], weight=s.get("w_" + k, 0),
                    scenario=scoring.SIGNAL_SCENARIO.get(k)) for k in codes]
    contacts = con.execute("SELECT ct.*, u.name FROM contacts ct JOIN users u ON u.id = ct.user_id "
                           "WHERE CUSTOMER_NO = ? ORDER BY at DESC, ct.id DESC", (cid,)).fetchall()
    audit(con, "view customer", cid)
    con.commit()
    tier = (sc["override_tier"] or sc["tier"]) if sc else None
    b = followups.broken(con, cid).get(cid)
    last = contacts[0] if contacts else None
    status = "Promise broken" if b and (not last or b >= last["at"]) else scoring.status_for(last and last["outcome"])
    evaluation = evalagent.local_check(tier, sc["probability"], sc["p_rule"], codes, sc["override_tier"], s) \
        if sc and sc["in_scope"] else None
    jev = con.execute("SELECT * FROM jev_reviews WHERE CUSTOMER_NO = ? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    position = _position(con, cid)
    probs = json.loads(sc["scenario_probs"]) if sc and sc["scenario_probs"] else {}
    forecasts = sorted(((scoring.SCENARIOS[k]["title"], k, v) for k, v in probs.items()), key=lambda x: -x[2])
    others = sorted({x["scenario"] for x in signals if x["scenario"] and x["scenario"] != (sc and sc["scenario"])})
    return render_template(
        "customer.html", c=c, sc=sc, tier=tier, signals=signals, today=date.today(), urgent_days=s["urgent_days"],
        scenario=scoring.SCENARIOS.get(sc["scenario"]) if sc and sc["scenario"] else None, other_scenarios=others,
        status=status, rules=scoring.CONTACT_RULES,
        open_fu=con.execute(FU_SQL + " AND f.status = 'open' AND f.CUSTOMER_NO = ? ORDER BY f.due_date", (cid,)).fetchall(),
        next_due=date.fromisoformat(sc["next_due"]) if sc and sc["next_due"] else None,
        products=con.execute("SELECT * FROM products WHERE CUSTOMER_NO = ?", (cid,)).fetchall(),
        months=con.execute("SELECT * FROM customer_month WHERE CUSTOMER_NO = ? ORDER BY month", (cid,)).fetchall()[-12:],
        contacts=contacts, outcomes=OUTCOMES, actions=ACTIONS, tiers=scoring.TIERS, evaluation=evaluation, jev=jev,
        forecasts=forecasts, position=position, summary=scoring.summary(sc) if sc and sc["in_scope"] else None,
        in_sheet=bool(con.execute('SELECT 1 FROM retail_accounts WHERE "CUSTOMER_NO" = ?', (cid,)).fetchone()),
        ai_reasons=json.loads(sc["ai_reasons"]) if sc and sc["ai_reasons"] else [],
        new_lender=con.execute('SELECT probability, band FROM retail_scores WHERE "CUSTOMER_NO" = ? AND is_new = 1 '
                               'ORDER BY rowid DESC LIMIT 1', (cid,)).fetchone(),
        jev_on=bool(evalagent.jev_key()), rule_tier=scoring.tier_for(sc["p_rule"], s) if sc and sc["in_scope"] else None,
        control=scoring.in_control(cid, s),
        workflows=con.execute("SELECT * FROM workflows WHERE CUSTOMER_NO = ? ORDER BY due_date DESC LIMIT 3", (cid,)).fetchall())


@app.post("/customer/<cid>/contact")
@login_required("collector", "lead")
def log_contact(cid):
    con = db()
    _customer_or_404(con, cid)
    if scoring.in_control(cid, load_settings(con)):
        flash(f"{cid} is in the control group: do not contact. No contact was logged.")
        return redirect(url_for("customer", cid=cid))
    f = request.form
    if f.get("outcome") not in OUTCOMES or f.get("action") not in ACTIONS:
        abort(400)
    disputed = f.get("disputed_reason") or None
    if disputed and disputed not in scoring.SIGNALS:
        abort(400)
    promised = None
    if f.get("promise_date"):  # optional, customer page: the date the client promised to pay
        try:
            promised = date.fromisoformat(f["promise_date"])
        except ValueError:
            abort(400)
        if not 0 <= (promised - date.today()).days <= 90:
            flash("Choose a promised date from today up to 90 days ahead. No contact was logged.")
            return redirect(url_for("customer", cid=cid))
    cur = con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action, plan_agreed, disputed_reason, notes) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      (cid, g.user["id"], now(), f["outcome"], f["action"], int(f["outcome"] == "Reached - plan agreed"),
                       disputed, f.get("notes", "").strip()[:1000]))
    followups.on_contact(con, cid, f["outcome"], g.user["id"], promised, source=("contact", cur.lastrowid))
    audit(con, "log contact", f"{cid}: {f['outcome']}")
    con.commit()
    back = f.get("next", "")
    if back.startswith("/alerts"):  # one-click outcome from the Alerts list: stay on the list (own paths only)
        flash(f"{cid}: {scoring.status_for(f['outcome'])} ({f['outcome']}).")
        return redirect(back)
    flash("Contact logged.")
    return redirect(url_for("customer", cid=cid))


@app.post("/customer/<cid>/override")
@login_required("collector", "lead")
def override(cid):
    con = db()
    _customer_or_404(con, cid)
    to, reason = request.form.get("tier") or None, request.form.get("reason", "").strip()
    if to and (to not in scoring.TIERS or len(reason) < 5):
        flash("Choose a tier and give a reason of at least 5 characters.")
        return redirect(url_for("customer", cid=cid))
    con.execute("UPDATE scores SET override_tier = ?, override_reason = ?, override_by = ? WHERE CUSTOMER_NO = ?",
                (to, reason if to else None, g.user["id"] if to else None, cid))
    audit(con, "override tier" if to else "clear override", f"{cid}: {to or '-'} ({reason})")
    con.commit()
    flash("Tier override saved." if to else "Override cleared.")
    return redirect(url_for("customer", cid=cid))


@app.route("/settings", methods=["GET", "POST"])
@login_required()
def settings():
    con, tab = db(), request.args.get("tab")
    if tab == "eval":  # every role: collectors see their own customers only
        return render_template("settings.html", tab="eval", **_eval_context(con))
    if tab == "appearance":  # every role: a personal choice
        return render_template("settings.html", tab="appearance")
    if g.user["role"] == "collector":  # collectors' Settings holds the Eval Agent only
        if tab or request.method == "POST":
            abort(403)
        return redirect(url_for("settings", tab="eval"))
    if request.method == "POST":
        if g.user["role"] != "risk":
            abort(403)
        old = load_settings(con)
        try:
            new = {k: float(request.form[k]) for k in scoring.DEFAULTS if k != "model_on"}  # kill switch: own card
        except (KeyError, ValueError):
            flash("Every setting must be a number.")
            return redirect(url_for("settings"))
        if not 0 < new["tier_watch"] < new["tier_medium"] < new["tier_high"] < 1:
            flash("Tier thresholds must satisfy 0 < Watch < Medium < High < 1.")
            return redirect(url_for("settings"))
        if new["control_on"] not in (0, 1) or not 0 <= new["control_share"] <= 0.5:
            flash("Control group: on must be 0 or 1, and the share between 0 and 0.5.")
            return redirect(url_for("settings"))
        if not (1 <= new["promise_days"] <= 90 and 1 <= new["retry_days"] <= 30):
            flash("Follow-up: promise days must be 1 to 90 and retry days 1 to 30.")
            return redirect(url_for("settings"))
        changed = {k: (old[k], v) for k, v in new.items() if old.get(k) != v}
        for k, (_, v) in changed.items():
            con.execute("UPDATE settings SET value = ? WHERE key = ?", (v, k))
        audit(con, "change settings", json.dumps(changed))
        con.commit()
        flash(f"Saved {len(changed)} change(s). Re-score to apply them.")
        return redirect(url_for("settings"))
    if request.args.get("tab") == "model":
        bundle = ml.load(MODEL_PATH)
        return render_template("settings.html", tab="model", meta=bundle["meta"] if bundle else None,
                               feature_labels=FEATURE_LABELS)
    if request.args.get("tab") == "audit":
        if g.user["role"] != "risk":
            abort(403)
        rows = auditai.annotate(con, con.execute("SELECT a.*, u.username FROM audit a LEFT JOIN users u ON u.id = a.user_id "
                                                 "ORDER BY a.id DESC LIMIT 300").fetchall())
        unusual = sum(r["verdict"] == "Unusual" for r in rows)
        if request.args.get("ai") == "unusual":
            rows = [r for r in rows if r["verdict"] == "Unusual"]
        return render_template("settings.html", tab="audit", rows=rows, unusual=unusual, only=request.args.get("ai"))
    groups = {}
    for r in con.execute("SELECT * FROM settings WHERE key != 'model_on'"):
        groups.setdefault(r["grp"], []).append(r)
    sheets = sorted(((d, n) for d, n in con.execute(
        'SELECT "REPORT_DATE", COUNT(*) FROM retail_accounts GROUP BY 1')), key=lambda x: retail.parse_date(x[0]) or date.min)
    return render_template("settings.html", groups=groups, jev_on=bool(evalagent.jev_key()),
                           awn_mode=awn.mode(), awn_url=awn.config().get("url"), awn_key=awn.masked_key(),
                           jev_masked=evalagent.masked_key(), jev_source=evalagent.key_source(),
                           jev_via=(evalagent.provider(evalagent.jev_key()), evalagent.endpoint(evalagent.jev_key())[1]) if evalagent.jev_key() else None,
                           jev_test=session.pop("jev_test", None), sheets=sheets, job=IMPORT_JOB, daily_dir=DAILY_DIR,
                           daily_last=con.execute("SELECT at, action, detail FROM audit WHERE action LIKE 'daily import%' "
                                                  "ORDER BY id DESC LIMIT 1").fetchone(),
                           dg=digest.public_config(), dg_ready=digest.configured(digest.config()),
                           dg_preview=digest.digest(con, request.url_root) if request.args.get("preview") == "digest" else None)


@app.post("/settings/digest")
@login_required("risk")
def digest_settings():
    """Save, test or remove the daily digest delivery. Passwords and webhook URLs are never shown back or logged."""
    con, action = db(), request.form.get("action")
    if action == "save":
        conf, err = digest.from_form(request.form, digest.config())
        if err:
            flash(err)
        else:
            digest.save_config(conf)
            audit(con, "digest settings saved", f"{conf['method']}, {'on' if conf['on'] else 'off'}")
            flash("Daily digest settings saved." + ("" if conf["on"] else " It is off: nothing is sent."))
    elif action == "test":
        conf = digest.config()
        if not digest.configured(conf):
            flash("Configure SMTP or a Teams webhook first.")
        else:
            try:
                digest.send(conf, digest.digest(con, request.url_root), test=True)
                audit(con, "digest test sent", conf["method"])
                flash("Test digest sent.")
            except RuntimeError as e:
                audit(con, "digest test failed", str(e)[:120])
                flash(f"Test failed: {e}")
    elif action == "clear":
        digest.clear_config()
        audit(con, "digest settings removed")
        flash("Daily digest delivery removed.")
    else:
        abort(400)
    con.commit()
    return redirect(url_for("settings") + "#digest")


THEMES = ("light", "dark")


@app.post("/settings/theme")
@login_required()
def set_theme():
    """Settings -> Appearance: each user's own choice, saved to their account (Light is the default)."""
    choice = request.form.get("theme")
    if choice not in THEMES:
        abort(400)
    con = db()
    con.execute("UPDATE users SET theme = ? WHERE id = ?", (choice, g.user["id"]))
    audit(con, "appearance", choice)
    con.commit()
    flash(i18n.t("Appearance saved.", session.get("lang", "en")))
    return redirect(url_for("settings", tab="appearance"))


@app.post("/settings/kill-switch")
@login_required("risk")
def kill_switch():
    """Settings -> Kill switch: credit risk stops (0) or resumes (1) the model's predictions and automated actions at once.
    Dual control: the signed-in Credit Risk user re-enters their password and a second, different Credit Risk user or
    Team Lead approves with theirs. The page always shows the state read back from the database, so a failed save never
    shows a state that wasn't saved."""
    want = request.form.get("model_on")
    if want not in ("0", "1"):
        abort(400)
    con, lang = db(), session.get("lang", "en")
    me = con.execute("SELECT password_hash FROM users WHERE id = ?", (g.user["id"],)).fetchone()
    second = con.execute("SELECT id, name, role, password_hash FROM users WHERE username = ?",
                         (request.form.get("approver", "").strip(),)).fetchone()
    if not check_password_hash(me["password_hash"], request.form.get("password", "")):
        refused, why = "Wrong password: the kill switch is unchanged.", "your password was wrong"
    elif not second or second["id"] == g.user["id"] or second["role"] not in ("risk", "lead"):
        refused, why = ("The second approver must be a different Credit Risk user or Team Lead: the kill switch is unchanged.",
                        "no valid second approver")
    elif not check_password_hash(second["password_hash"], request.form.get("approver_password", "")):
        refused, why = "The second approver's password is wrong: the kill switch is unchanged.", "second approver's password wrong"
    else:
        refused = None
    if refused:  # one message for every failure; the audit row says which check failed (never the passwords)
        audit(con, "kill switch: refused", why)
        con.commit()
        flash(i18n.t(refused, lang) + " " + i18n.t("Model ON" if model_on(con) else "Model OFF", lang))
        return redirect(url_for("settings") + "#kill")
    try:
        if con.execute("UPDATE settings SET value = ? WHERE key = 'model_on'", (int(want),)).rowcount != 1:
            raise sqlite3.Error("the kill switch setting is missing")
        audit(con, "kill switch", ("model ON: predictions and automated actions resume" if want == "1"
                                   else "model OFF: predictions and automated actions stopped")
              + f"; approved by {second['name']} ({second['role']})")
        con.commit()
        flash(i18n.t("Model ON: scoring, retraining, Awn and Jev run again." if want == "1" else
                     "Model OFF: no scoring, retraining, Awn calls, WhatsApp reminders or Jev requests will start.", lang))
    except sqlite3.Error as e:
        con.rollback()
        app.logger.exception("Kill switch not saved")
        flash(i18n.t("Not saved: the kill switch is unchanged.", lang) + f" ({e}) "
              + i18n.t("Model ON" if model_on(con) else "Model OFF", lang))
    return redirect(url_for("settings") + "#kill")


@app.post("/settings/import")
@login_required("risk")
def import_sheet():
    """Monthly upload of the Retail DATA sheet (CSV with the sheet's own columns), imported in the background."""
    f = request.files.get("sheet")
    if not model_on(db()):  # run_retail refuses too; this keeps the file from being saved for nothing
        flash("The model is switched off (Settings > Kill switch): no import was started.")
    elif IMPORT_JOB["running"]:
        flash("An import is already running; wait for it to finish.")
    elif not f or not f.filename.lower().endswith(".csv"):
        flash("Choose the Retail DATA sheet saved as CSV (.csv).")
    else:
        folder = os.path.join(os.path.dirname(DB_PATH), "uploads")  # beside the database in use, never in the web root
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"retail-{datetime.now():%Y%m%d-%H%M%S}.csv")  # our name, never theirs
        f.save(path)
        con = db()
        audit(con, "upload retail data", f"{os.path.getsize(path):,} bytes")
        con.commit()
        IMPORT_JOB.update(running=True, step="Starting…", error=None, done=None, by=g.user["name"])
        threading.Thread(target=_import_job, args=(path, g.user["id"]), daemon=True).start()
        flash("Upload received. Nabd is importing, retraining and re-scoring in the background (about a minute).")
    return redirect(url_for("settings") + "#import")


@app.post("/rescore")
@login_required("risk")
def rescore():
    con = db()
    try:
        counts = run_scoring(con)
    except ModelOff as e:
        flash(e.message)
        return redirect(url_for("settings") + "#kill")
    audit(con, "re-score", json.dumps(counts))
    con.commit()
    flash("Re-scored: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return redirect(url_for("insights_page") + "#health")


@app.route("/monitoring")
@login_required("lead", "risk")
def monitoring():
    """The Monitoring tab is now the Portfolio health card on Insights; old links land there."""
    return redirect(url_for("insights_page") + "#health")


def _health(con, rows, where="", args=()):
    """Portfolio health: tier mix, signals firing, contact outcomes (30 days), overrides and disputes.
    rows: the in-scope clients from _alerts; where/args: the same customers filter for the contact counts."""
    freq = {}
    for r in rows:
        for c in r["codes"]:
            freq[c] = freq.get(c, 0) + 1
    since = (datetime.now() - timedelta(days=30)).isoformat()
    mine = f"CUSTOMER_NO IN (SELECT c.CUSTOMER_NO FROM customers c WHERE 1 = 1{where})"
    return {"in_scope": len(rows),
            "tiers": {t: sum(1 for r in rows if r["tier"] == t) for t in scoring.TIERS},
            "signals": sorted(freq.items(), key=lambda x: -x[1])[:5],
            "outcomes": con.execute(f"SELECT outcome, COUNT(*) n FROM contacts WHERE at >= ? AND {mine} "
                                    "GROUP BY outcome ORDER BY n DESC", (since, *args)).fetchall(),
            "overrides": sum(1 for r in rows if r["overridden"]),
            "disputes": con.execute(f"SELECT COUNT(*) FROM contacts WHERE disputed_reason IS NOT NULL AND {mine}",
                                    args).fetchone()[0]}


@app.route("/insights")
@login_required("lead", "risk")
def insights_page():
    con = db()
    s, filt = load_settings(con), _filters(con)
    where, args = _cust_where(filt)
    rows = _alerts(con, date.today(), filt)
    bundle = ml.load(MODEL_PATH)
    data = insights.build(con, rows, bundle["meta"] if bundle else None, s, scope=(where, args))
    sheets = con.execute('SELECT COUNT(DISTINCT "REPORT_DATE") FROM retail_accounts').fetchone()[0]
    return render_template("insights.html", d=data, scored_at=_scored_at(con), nl=_new_lenders(con),
                           health=_health(con, rows, where, args), roi=_roi_data(con), fu=followups.stats(con, where, args),
                           effect=insights.control_effect(con, s, sheets, where, args), wfa=workflow.analytics(con),
                           sheet_date=lambda iso: retail.sheet_date(date.fromisoformat(iso)))


@app.route("/model")
@login_required("lead", "risk")
def model_page():
    return redirect(url_for("settings", tab="model"))


@app.post("/model/train")
@login_required("risk")
def model_train():
    if not TRAIN_LOCK.acquire(blocking=False):  # a second press, or another tab, while a retrain runs
        flash("A retrain is already running. Wait for it to finish, then reload this page.")
        return redirect(url_for("settings", tab="model"))
    con, t0 = db(), datetime.now()
    try:
        meta, counts = run_training(con)
        con.commit()
        order = ["High", "Medium", "Watch", "Low", "Already late"]
        flash(f"Retrained at {t0:%H:%M} in {(datetime.now() - t0).total_seconds():.0f} s. Winner: {meta['winner']} "
              f"(out-of-time AUC {meta['deployed_oot']['auc']:.3f}). Re-scored {sum(counts.values()):,} clients: "
              + ", ".join(f"{counts[k]:,} {k}" for k in order if k in counts) + ".")
    except ModelOff as e:
        flash(e.message)
    except Exception as e:  # never a 500 page: say what failed; the previous model stays deployed
        con.rollback()
        app.logger.exception("Retrain failed")
        flash(f"Retrain failed, the previous model is still in use: {e}")
    finally:
        TRAIN_LOCK.release()
    return redirect(url_for("settings", tab="model"))


def _eval_rows(con):
    s = load_settings(con)
    sql = ("SELECT sc.*, c.assigned_to FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO "
           "WHERE sc.in_scope = 1")
    args = ()
    if g.user["role"] == "collector":
        sql += " AND c.assigned_to = ?"
        args = (g.user["id"],)
    jev = {r["CUSTOMER_NO"]: r for r in con.execute(
        "SELECT * FROM jev_reviews WHERE id IN (SELECT MAX(id) FROM jev_reviews GROUP BY CUSTOMER_NO)")}
    rows = []
    for r in con.execute(sql, args):
        tier = r["override_tier"] or r["tier"]
        codes = json.loads(r["codes"])
        verdict, findings = evalagent.local_check(tier, r["probability"], r["p_rule"], codes, r["override_tier"], s)
        rows.append(dict(CUSTOMER_NO=r["CUSTOMER_NO"], tier=tier, p=r["probability"], p_rule=r["p_rule"],
                         rule_tier=scoring.tier_for(r["p_rule"], s), model=r["model"], verdict=verdict,
                         findings=findings, jev=jev.get(r["CUSTOMER_NO"])))
    return rows


@app.route("/eval")
@login_required()
def eval_page():
    """The Eval Agent lives in Settings -> Eval Agent; old links land there."""
    return redirect(url_for("settings", tab="eval", **({"show": request.args["show"]} if "show" in request.args else {})))


def _eval_context(con):
    show = request.args.get("show", "flagged")
    rows = _eval_rows(con)
    counts = {v: sum(1 for r in rows if r["verdict"] == v) for v in ("Agree", "Review", "Disagree")}
    if show == "flagged":
        rows = [r for r in rows if r["verdict"] != "Agree"]
    order = {"Disagree": 0, "Review": 1, "Agree": 2}
    rows.sort(key=lambda r: (order[r["verdict"]], scoring.TIERS.index(r["tier"]), -(r["p"] or 0)))
    # Model accuracy: the main model and each scenario model, graded on unseen months
    bundle = ml.load(MODEL_PATH)
    meta = bundle["meta"] if bundle else None
    models = []
    if meta:
        models.append(("Early arrears, from the Retail DATA sheet (main model)" if meta.get("kind") == "snapshot" else
                       "Missed payment (main model)", meta["deployed_oot"]["auc"], meta["deployed_oot"]["capture_top10"],
                       *evalagent.model_grade(meta["deployed_oot"]["auc"])))
        for k, m in meta.get("scenarios", {}).items():
            auc = m.get("auc")
            models.append((scoring.SCENARIOS[k]["title"], auc, m.get("capture_top10"), *evalagent.model_grade(auc)))
    return dict(rows=rows[:QUEUE_LIMIT], counts=counts, show=show, total=sum(counts.values()),
                jev_on=bool(evalagent.jev_key()), models=models, meta=meta)


@app.post("/eval/jev-connection")
@login_required("risk")
def jev_connection():
    """Save, test or remove the Jev API key. The key itself is never shown, logged or sent anywhere but Jev."""
    con, action = db(), request.form.get("action")
    if action == "save":
        key = request.form.get("api_key", "").strip()
        if not evalagent.valid_key(key):
            flash("That doesn't look like an API key (10-512 characters, no spaces).")
        else:
            evalagent.save_key(key)
            audit(con, "Jev key saved", f"ending {key[-4:]}")
            flash("Jev key saved. Use Test connection to check it.")
    elif action == "clear":
        evalagent.clear_key()
        audit(con, "Jev key removed")
        flash("Saved Jev key removed." + (" The server environment key is still in use."
                                          if evalagent.key_source() == "environment" else ""))
    elif action == "test":
        key = evalagent.jev_key()
        if not key:
            flash("No Jev key yet. Paste one and save it first.")
        else:
            start = datetime.now()
            try:
                require_model(con, "Jev connection test")
                res = evalagent.ask_jev(evalagent.SAMPLE_STATE, key)
                ms = int((datetime.now() - start).total_seconds() * 1000)
                session["jev_test"] = {"ok": True, "ms": ms, "verdict": res["verdict"],
                                       "confidence": res["confidence"], "risk_score": res["risk_score"]}
                audit(con, "Jev connection test", f"ok in {ms} ms: {res['verdict']}")
            except ModelOff as e:
                flash(e.message)
            except RuntimeError as e:
                session["jev_test"] = {"ok": False, "error": str(e)[:300]}
                audit(con, "Jev connection test", f"failed: {str(e)[:120]}")
    else:
        abort(400)
    con.commit()
    return redirect(url_for("settings") + "#jev")


@app.post("/eval/<cid>/jev")
@login_required("lead", "risk")
def eval_jev(cid):
    con = db()
    key = evalagent.jev_key()
    if not key:
        flash("Jev is not connected. Credit risk can connect it in Settings.")
        return redirect(request.referrer or url_for("settings", tab="eval"))
    try:
        require_model(con, f"Jev review of {cid}")
    except ModelOff as e:
        flash(e.message)
        return redirect(request.referrer or url_for("settings", tab="eval"))
    sc = con.execute("SELECT * FROM scores WHERE CUSTOMER_NO = ? AND in_scope = 1", (cid,)).fetchone()
    if not sc:
        abort(404)
    hist, prods, transfer = customer_data(con, cid)[cid]
    if len(hist) < ml.MIN_HISTORY or con.execute('SELECT 1 FROM retail_accounts WHERE "CUSTOMER_NO" = ?', (cid,)).fetchone():
        flash("Jev stays off for real clients from the Retail DATA sheet: their data must not leave the bank without "
              "bank, privacy and CBJ approval.")
        return redirect(request.referrer or url_for("settings", tab="eval"))
    state = evalagent.jev_state(sc["override_tier"] or sc["tier"], sc["probability"], sc["p_rule"],
                                json.loads(sc["codes"]), scoring.features(hist, prods, transfer))
    try:
        res, err = evalagent.ask_jev(state, key), None
    except RuntimeError as e:
        res, err = {}, str(e)
    con.execute("INSERT INTO jev_reviews (CUSTOMER_NO, at, user_id, sent, verdict, confidence, risk_score, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (cid, now(), g.user["id"], json.dumps(state), res.get("verdict"),
                                                    res.get("confidence"), res.get("risk_score"), err))
    audit(con, "Jev review", f"{cid}: {res.get('verdict') or err}")
    con.commit()
    flash(f"Jev: {res['verdict']}" if res else err)
    return redirect(request.referrer or url_for("settings", tab="eval"))


@app.route("/actions")
@login_required()
def actions_page():
    """The Action Log is now Follow-up -> Awn calls (simulated); old links land there."""
    return redirect(url_for("followups_page", tab="awn", **({"show": request.args["show"]} if "show" in request.args else {})))


def _awn_context(con, where, args):
    """Everything the Awn calls sub-tab shows: Awn's calls, WhatsApp reminders and hand-offs for the user's clients (where/args)."""
    show = request.args.get("show", "all")
    sql = ("SELECT a.*, c.CUSTOMER_NAME1, c.assigned_to, u.name AS handler FROM action_log a JOIN customers c ON c.CUSTOMER_NO = a.CUSTOMER_NO "
           "LEFT JOIN users u ON u.id = a.handled_by WHERE 1 = 1" + where)
    rows = con.execute(sql + " ORDER BY a.id DESC LIMIT 500", args).fetchall()
    n = lambda f: sum(1 for r in rows if f(r))  # noqa: E731
    calls = [r for r in rows if r["channel"] == "call" and r["status"] != "Failed"]
    answered = [r for r in calls if r["outcome"] != "no_answer"]
    stats = {"total": len(rows), "calls": len(calls), "answered": len(answered),
             "answer_pct": round(100 * len(answered) / len(calls)) if calls else None,
             "resolved": n(lambda r: r["outcome"] in ("promise_to_pay", "plan_agreed")),
             "sms": n(lambda r: r["channel"] == "sms"), "awaiting": n(lambda r: r["status"] == "Awaiting human"),
             "handled": n(lambda r: r["status"] == "Handled"), "failed": n(lambda r: r["status"] == "Failed")}
    filters = {"calls": lambda r: r["channel"] == "call", "sms": lambda r: r["channel"] == "sms",
               "human": lambda r: r["status"] in ("Awaiting human", "Handled", "Sent to branch"), "awaiting": lambda r: r["status"] == "Awaiting human"}
    if show in filters:
        rows = [r for r in rows if filters[show](r)]
    s = load_settings(con)
    preview = {w: len(awn_candidates(con, s, w)) for w in ("tomorrow", "week")} if g.user["role"] in ("lead", "risk") else {}
    return dict(rows=rows, stats=stats, show=show, mode=awn.mode(), preview=preview,
                due_by=workflow.due_window()[1], outcomes=OUTCOMES)


FU_TABS = ("today", "upcoming", "closed", "awn", "branch")
FU_SQL = """SELECT f.*, c.CUSTOMER_NAME1, c.BRANCH_NAME, c.RM_DESC, sc.in_scope, COALESCE(sc.override_tier, sc.tier) AS tier,
                   cb.name AS by_name, xb.name AS closer,
                   COALESCE(ct.outcome, 'Awn: ' || REPLACE(al.outcome, '_', ' ')) AS src_outcome
            FROM followups f JOIN customers c ON c.CUSTOMER_NO = f.CUSTOMER_NO
            LEFT JOIN scores sc ON sc.CUSTOMER_NO = f.CUSTOMER_NO
            LEFT JOIN users cb ON cb.id = f.created_by LEFT JOIN users xb ON xb.id = f.closed_by
            LEFT JOIN contacts ct ON f.source_type = 'contact' AND ct.id = f.source_id
            LEFT JOIN action_log al ON f.source_type = 'action' AND al.id = f.source_id
            WHERE 1 = 1"""


def _followup_rows(con, tab, where, args, today):
    """Today: open and due today or overdue (overdue first). Upcoming: open, due later. Closed: the last 30 days."""
    day = today.isoformat()
    cond, order, extra = {
        "today": (" AND f.status = 'open' AND f.due_date <= ?", "f.due_date, f.id", [day]),
        "upcoming": (" AND f.status = 'open' AND f.due_date > ?", "f.due_date, f.id", [day]),
        "closed": (" AND f.status = 'closed' AND f.closed_at >= ?", "f.closed_at DESC, f.id DESC",
                   [(datetime.now() - timedelta(days=30)).isoformat()]),
    }[tab]
    # ponytail: one page of 500 tasks; a big team needs paging or per-branch views
    return con.execute(f"{FU_SQL}{cond}{where} ORDER BY {order} LIMIT 500", extra + list(args)).fetchall()


@app.route("/followups")
@login_required()
def followups_page():
    """Follow-up: every promise, call-back, plan check and escalation until it is kept, broken or done."""
    con, today = db(), date.today()
    tab = request.args.get("tab") if request.args.get("tab") in FU_TABS else "today"
    where, args = _cust_where(_filters(con))
    if tab == "awn":
        ctx = _awn_context(con, where, args)
    elif tab == "branch":  # the workflow's branch tasks (Appian): open first, overdue on top, then the last 30 days closed
        ctx = {"rows": con.execute(
            "SELECT w.*, c.CUSTOMER_NAME1, c.BRANCH_NAME FROM workflows w JOIN customers c ON c.CUSTOMER_NO = w.CUSTOMER_NO "
            "WHERE w.channel = 'branch' AND (w.state = 'BRANCH_TASK' OR w.closed_at >= ?)" + where +
            " ORDER BY w.state != 'BRANCH_TASK', w.sla_breached DESC, CASE WHEN w.state = 'BRANCH_TASK' THEN w.sla_deadline END, "
            "w.closed_at DESC LIMIT 500",
            ((today - timedelta(days=30)).isoformat(), *args)).fetchall(), "appian_mode": workflow.mode("appian"),
            "wfb": workflow.analytics(con)["by_channel"].get(workflow.CHANNELS["branch"]),
            "actions": workflow.ACTIONS, "max_grace": workflow.MAX_GRACE}
    else:
        ctx = {"rows": _followup_rows(con, tab, where, args, today)}
    # Nothing has ever created a task (no call outcome logged, Awn not run on this data): explain why and offer the
    # next step, instead of an empty list of zeros.
    started = con.execute("SELECT 1 FROM followups LIMIT 1").fetchone() is not None
    last_awn = con.execute("SELECT at, detail FROM audit WHERE action = 'Awn run' ORDER BY id DESC LIMIT 1").fetchone()
    own = " AND c.assigned_to = ?" if g.user["role"] == "collector" else ""
    to_call = con.execute("SELECT COUNT(*) FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO WHERE sc.in_scope = 1 "
                          "AND COALESCE(sc.override_tier, sc.tier) IN ('High', 'Medium')" + own,
                          (g.user["id"],) if own else ()).fetchone()[0]
    return render_template("followups.html", tab=tab, today=today.isoformat(), fu=followups.stats(con, where, args, today),
                           started=started, last_awn=last_awn, to_call=to_call, awn_mode=awn.mode(), **ctx)


FU_CSV = ["CUSTOMER_NO", "CUSTOMER_NAME1", "BRANCH_NAME", "RM_DESC", "Task", "What to do", "Due date", "Status", "Result",
          "From (outcome)", "By", "Created", "Closed", "Risk tier"]


@app.route("/followups/export.csv")
@login_required()
def export_followups():
    """The current Follow-up list as CSV (same escaping, BOM and audit as the Alerts export). Collectors: own clients."""
    con, today = db(), date.today()
    tab = request.args.get("tab") if request.args.get("tab") in FU_TABS[:3] else "today"
    filt = _filters(con)
    rows = _followup_rows(con, tab, *_cust_where(filt), today)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(FU_CSV)
    for r in rows:
        w.writerow([_csv_cell(v) for v in [
            r["CUSTOMER_NO"], r["CUSTOMER_NAME1"], r["BRANCH_NAME"], r["RM_DESC"], followups.KINDS[r["kind"]][0],
            followups.KINDS[r["kind"]][1], r["due_date"], r["status"], followups.RESULTS.get(r["result"], r["result"] or ""),
            r["src_outcome"], r["by_name"], r["created_at"], r["closed_at"], r["tier"] or ("Past due" if r["in_scope"] == 0 else "")]])
    audit(con, "export follow-ups", json.dumps({"tab": tab, **filt, "rows": len(rows)}))
    con.commit()
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="nabd-follow-ups-{today.isoformat()}.csv"'})


@app.post("/followups/<int:fid>/close")
@login_required("collector", "lead")
def followup_close(fid):
    """Staff close a task with the result its kind allows. Collectors: own clients only; escalations: team leads."""
    con = db()
    f = con.execute("SELECT * FROM followups WHERE id = ? AND status = 'open'", (fid,)).fetchone()
    if not f:
        abort(404)
    _customer_or_404(con, f["CUSTOMER_NO"])
    result, note = request.form.get("result"), request.form.get("note", "").strip()[:500] or None
    if result not in followups.CLOSE[f["kind"]] or (f["kind"] == "escalation" and g.user["role"] != "lead"):
        abort(400 if result not in followups.CLOSE[f["kind"]] else 403)
    if result == "later":  # retry: not reached again, try in retry_days
        due = (date.today() + timedelta(days=int(load_settings(con)["retry_days"]))).isoformat()
        con.execute("UPDATE followups SET due_date = ?, note = COALESCE(?, note) WHERE id = ?", (due, note, fid))
        audit(con, "follow-up moved", f"{f['CUSTOMER_NO']}: {f['kind']} to {due}")
        flash(f"{f['CUSTOMER_NO']}: call again on {due}.")
    else:
        con.execute("UPDATE followups SET status = 'closed', result = ?, closed_at = ?, closed_by = ?, note = COALESCE(?, note) "
                    "WHERE id = ?", (result, now(), g.user["id"], note, fid))
        if f["kind"] == "awn_handoff" and f["source_type"] == "action":  # keep the Awn log in step
            con.execute("UPDATE action_log SET status = 'Handled', handled_by = ?, handled_at = ?, handled_note = ? "
                        "WHERE id = ? AND status = 'Awaiting human'", (g.user["id"], now(), note, f["source_id"]))
        audit(con, "close follow-up", f"{f['CUSTOMER_NO']}: {f['kind']} -> {result}")
        flash(f"{f['CUSTOMER_NO']}: {followups.KINDS[f['kind']][0]} closed ({followups.RESULTS[result]}).")
    con.commit()
    back = request.form.get("next", "")
    return redirect(back if back.startswith("/followups") else url_for("followups_page"))


@app.post("/actions/run")
@login_required("lead", "risk")
def actions_run():
    con = db()
    window = "week" if request.form.get("window") == "week" else "tomorrow"
    try:
        counts = run_awn(con, window)
    except ModelOff as e:
        flash(e.message)
        return redirect(url_for("followups_page", tab="awn"))
    made = con.execute("SELECT COUNT(*) FROM followups WHERE status = 'open'").fetchone()[0]
    flash("Awn finished: " + (", ".join(f"{k.replace('_', ' ')} {v}" for k, v in counts.items())
                                              or "no customers to contact in this window") + f". Open follow-ups: {made:,}.")
    # From the Follow-up empty state: land on the tasks it just created
    return redirect(url_for("followups_page", tab="today" if request.form.get("next") == "followups" else "awn"))


@app.post("/actions/<int:aid>/handled")
@login_required("collector", "lead")
def action_handled(aid):
    con = db()
    a = con.execute("SELECT * FROM action_log WHERE id = ? AND status = 'Awaiting human'", (aid,)).fetchone()
    if not a:
        abort(404)
    _customer_or_404(con, a["CUSTOMER_NO"])  # collectors: own customers only
    outcome = request.form.get("outcome")
    if outcome not in OUTCOMES:
        abort(400)
    note = request.form.get("note", "").strip()[:500]
    con.execute("UPDATE action_log SET status = 'Handled', handled_by = ?, handled_at = ?, handled_note = ? WHERE id = ?",
                (g.user["id"], now(), note, aid))
    cur = con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action, plan_agreed, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (a["CUSTOMER_NO"], g.user["id"], now(), outcome, "Supportive call", int(outcome == "Reached - plan agreed"),
                       f"Call-back after Awn transfer: {note}"))
    con.execute("UPDATE followups SET status = 'closed', result = 'done', closed_at = ?, closed_by = ?, note = ? "
                "WHERE status = 'open' AND source_type = 'action' AND source_id = ?", (now(), g.user["id"], note or None, aid))
    followups.on_contact(con, a["CUSTOMER_NO"], outcome, g.user["id"], source=("contact", cur.lastrowid))
    audit(con, "Awn hand-off handled", f"{a['CUSTOMER_NO']}: {outcome}")
    con.commit()
    flash("Hand-off marked as handled and logged in the contact history.")
    return redirect(url_for("followups_page", tab="awn", show="awaiting"))


@app.post("/settings/awn")
@login_required("risk")
def awn_settings():
    con, action = db(), request.form.get("action")
    if action == "save":
        url, key = request.form.get("url", "").strip(), request.form.get("api_key", "").strip()
        if not url.startswith("https://") or not evalagent.valid_key(key):
            flash("Enter the Awn API address (starting https://) and a valid key (10-512 characters, no spaces).")
        else:
            awn.save_config(url, key)
            audit(con, "Awn connection saved", f"{url} key ending {key[-4:]}")
            flash("Awn connected. Its next run will place real calls and send real messages.")
    elif action == "clear":
        awn.clear_config()
        audit(con, "Awn connection removed")
        flash("Awn connection removed: Awn is not connected to the call centre.")
    else:
        abort(400)
    con.commit()
    return redirect(url_for("settings") + "#awn")


def run_retail(con, path, user_id=0, say=click.echo):
    """Import a Retail DATA sheet, retrain both models on it and score every financed client.

    First sheet after demo data: the sheet's clients replace the demo customers (and their history).
    Every later sheet (the monthly upload): clients are updated in place, so contact history, overrides, collector
    assignments and last month's risk level are kept, and each alert shows how its risk moved since the last sheet.
    """
    require_model(con, "Retail DATA import (retrain and re-score)", user_id=user_id)
    say("Reading the sheet…")
    had_sheet = retail.latest_report(con)  # a later sheet (daily or monthly) never replaces anyone's history
    n, dates = retail.import_csv(con, path)
    say("Training the new-lender model…")
    meta = retail.train(con, RETAIL_MODEL_PATH)
    new, total = retail.score(con, RETAIL_MODEL_PATH)
    demo = con.execute("SELECT 1 FROM customer_month LIMIT 1").fetchone() or not had_sheet and con.execute(
        'SELECT 1 FROM customers c WHERE NOT EXISTS (SELECT 1 FROM retail_accounts r WHERE r."CUSTOMER_NO" = c.CUSTOMER_NO) '
        'LIMIT 1').fetchone()
    if demo:  # demo customers and their history go; the sheet's clients take their place
        con.executescript("PRAGMA foreign_keys = OFF;" + "".join(f"DROP TABLE IF EXISTS {t};" for t in DATA_TABLES if t != "settings")
                          + "PRAGMA foreign_keys = ON;")
        init_db(con)
    collectors = [r[0] for r in con.execute("SELECT id FROM users WHERE role = 'collector' AND username != 'awn' ORDER BY id")]
    say("Updating clients and facilities…")
    retail.load_into_nabd(con, collectors)
    fill_demo_phones(con)  # clients without a valid MOBILE_NO in the sheet: stable 070 test numbers, never dialled live
    real_mobiles = con.execute("SELECT COUNT(*) FROM customers WHERE mobile_demo = 0 AND COALESCE(mobile, '') != ''").fetchone()[0]
    say("Training the early-warning model…")
    ew = retail.train_early_warning(con, MODEL_PATH)
    say("Scoring every client…")
    run_scoring(con)
    say(f"Early-warning model on the portfolio: AUC {ew['deployed_oot']['auc']:.3f} on held-out clients "
        f"(benchmark {ew['candidates'][next(k for k in ew['candidates'] if k.startswith('Benchmark'))]['auc']:.3f}).")
    audit(con, "import retail data", f"{n:,} rows, report {', '.join(dates)}{' (replaced sample data)' if demo else ''}; "
          f"{real_mobiles:,} clients with a real mobile; "
          f"new-client model AUC {meta['test']['auc']:.3f} on {meta['test_year']} starts", user_id=user_id)
    con.commit()
    return n, dates, meta, new, total


IMPORT_JOB = {"running": False, "step": "", "error": None, "done": None, "by": None}


def _import_job(path, user_id):
    """The monthly upload, in the background: the page stays usable and shows progress."""
    con = connect()
    try:
        n, dates, *_ = run_retail(con, path, user_id=user_id, say=lambda m: IMPORT_JOB.update(step=m))
        IMPORT_JOB.update(done=f"Imported {n:,} rows for REPORT_DATE {', '.join(show_date(d) for d in dates)}: retrained and re-scored.")
    except Exception as e:  # shown in Settings; the previous month's data stays in place
        IMPORT_JOB.update(error=str(e)[:300])
    finally:
        IMPORT_JOB["running"] = False
        con.close()
        try:
            os.remove(path)
        except OSError:
            pass


@app.route("/calendar")
@login_required()
def due_calendar():
    """Due-date calendar (day / month / year): lenders due, amounts, loan types, resolved vs moved to collections."""
    con = db()
    report = retail.latest_report(con)
    rep = retail.parse_date(report) if report else date.today()
    where, args = _cust_where(_filters(con))
    loans = [x for x in (duecal.loan(p, rep, retail.parse_date) for p in con.execute(
        "SELECT p.*, c.CUSTOMER_NAME1, COALESCE(sc.override_tier, sc.tier) AS tier FROM products p "
        "JOIN customers c ON c.CUSTOMER_NO = p.CUSTOMER_NO LEFT JOIN scores sc ON sc.CUSTOMER_NO = p.CUSTOMER_NO "
        "WHERE 1 = 1" + where, args)) if x]
    view = request.args.get("view", "month") if request.args.get("view") in ("day", "month", "year") else "month"
    try:
        y = int(request.args.get("y", rep.year))
        m = min(12, max(1, int(request.args.get("m", rep.month))))
        dd = int(request.args.get("d", rep.day if (y, m) == (rep.year, rep.month) else 1))
        sel = date(y, m, min(max(1, dd), calendar.monthrange(y, m)[1]))
    except ValueError:
        abort(400)
    ctx = {"view": view, "sel": sel, "rep": rep, "report": report, "statuses": duecal.STATUSES, "labels": duecal.LABELS,
           "scheduled": len(loans)}
    if view == "year":
        ctx["months"], ctx["total"] = duecal.year(loans, sel.year, rep)
        top = max([a["amount"] for a in ctx["months"].values()] + [1])
        ctx["heat"] = {k: min(4, int(a["amount"] / top * 4.999)) for k, a in ctx["months"].items()}
        ctx["prev"], ctx["next"] = dict(view="year", y=sel.year - 1), dict(view="year", y=sel.year + 1)
    elif view == "day":
        ctx["total"], rows = duecal.day(loans, sel, rep)
        ctx["rows"], ctx["shown"] = rows[:200], len(rows)
        p, n = sel - timedelta(days=1), sel + timedelta(days=1)
        ctx["prev"], ctx["next"] = dict(view="day", y=p.year, m=p.month, d=p.day), dict(view="day", y=n.year, m=n.month, d=n.day)
    else:
        ctx["days"], ctx["total"] = duecal.month(loans, sel.year, sel.month, rep)
        ctx["weeks"] = duecal.weeks(sel.year, sel.month)
        top = max([a["amount"] for a in ctx["days"].values()] + [1])
        ctx["heat"] = {k: min(4, int(a["amount"] / top * 4.999)) for k, a in ctx["days"].items()}
        p, n = (sel.replace(day=1) - timedelta(days=1)), (sel.replace(day=28) + timedelta(days=4))
        ctx["prev"], ctx["next"] = dict(view="month", y=p.year, m=p.month), dict(view="month", y=n.year, m=n.month)
    for k in ("prev", "next"):
        ctx[k].update({k2: v for k2, v in g.filt.items() if v})  # keep the Branch / RM filter while paging
    return render_template("calendar.html", **ctx)


@app.route("/new-clients")
@login_required("lead", "risk")
def new_clients():
    """New lenders now live in Insights -> New lenders; old links land there."""
    return redirect(url_for("insights_page", **({"band": request.args["band"]} if "band" in request.args else {}))
                    + "#new-lenders")


def _new_lenders(con):
    """Everything the Insights -> New lenders section shows, or None before a Retail DATA sheet is imported."""
    bundle = retail.load(RETAIL_MODEL_PATH)
    report = retail.latest_report(con)
    if not bundle or not report:
        return None
    meta = bundle["meta"]
    rows = con.execute(
        """SELECT s.*, a."GL_DESC", a."SUB_TYPE", a."BRANCH_NAME", a."AMOUNT_DISBURSED_LCY", a."NUMBER_OF_DUEDAY"
           FROM retail_scores s JOIN retail_accounts a ON a."REPORT_DATE" = s."REPORT_DATE" AND a."ACCOUNT" = s."ACCOUNT"
           WHERE s."REPORT_DATE" = ? AND s.is_new = 1 ORDER BY s.probability DESC""", (report,)).fetchall()
    amount = lambda r: abs(retail.num(r["AMOUNT_DISBURSED_LCY"]) or 0)  # noqa: E731
    expected = sum(r["probability"] for r in rows)
    past = {k: v for k, v in con.execute(
        'SELECT a."SUB_TYPE", AVG(s.late) FROM retail_scores s JOIN retail_accounts a ON a."REPORT_DATE" = s."REPORT_DATE"'
        ' AND a."ACCOUNT" = s."ACCOUNT" WHERE s."REPORT_DATE" = ? AND s.months_on_book BETWEEN ? AND ? GROUP BY 1',
        (report, retail.SEASONED, retail.LOOKBACK - 1))}
    prod = {}
    for r in rows:
        p = prod.setdefault(r["SUB_TYPE"], {"n": 0, "exp": 0.0, "amount": 0.0})
        p["n"] += 1
        p["exp"] += r["probability"]
        p["amount"] += r["probability"] * amount(r)
    products = sorted(((k, v["n"], v["exp"] / v["n"], past.get(k), v["amount"]) for k, v in prod.items()), key=lambda x: -x[2])
    trend = retail.trend(con, report)
    rep = retail.parse_date(report)
    rate = expected / len(rows) if rows else 0
    cols = [(str(y), r) for y, _, r in trend] + ([(f"{rep.year} starts*", rate)] if rows else [])
    show = request.args.get("band", "High")
    listed = [r for r in rows if show == "All" or r["band"] == show][:100]
    top10 = rows[:max(1, len(rows) // 10)]
    t = meta["test"]
    pct = lambda v: f"{v:.1%}"  # noqa: E731
    d = {"meta": meta, "report": report, "n": len(rows), "expected": expected, "rate": rate,
         "at_risk": sum(r["probability"] * amount(r) for r in rows),
         "bands": {b: sum(r["band"] == b for r in rows) for b in ("High", "Medium", "Low")},
         "top10_share": sum(r["probability"] for r in top10) / expected if expected else 0,
         "products": products, "show": show, "listed": listed, "trend": trend,
         "chart": insights.columns(cols, pct), "chart_rows": [(a, pct(b)) for a, b in cols],
         "gain": insights.gain_chart(t["gains"]), "past_rate": meta["base_rate"],
         "gain_rows": [(f"{x['contacted']}%", f"{x['caught']:.0%}") for x in t["gains"]],
         "importance": [(i["feature"], i["drop_in_auc"]) for i in meta["importance"] if i["drop_in_auc"] > 0.001]}
    d["imp_rows"] = [(a, f"{b:.3f}") for a, b in d["importance"]]
    d["imp_chart"] = insights.hbars(d["importance"], lambda v: f"{v:.3f}") if d["importance"] else None
    # Decision-support diagrams: where the risk sits, which products moved, and is the model ready to act on.
    bands = [(b, sum(r["band"] == b for r in rows), sum(r["probability"] for r in rows if r["band"] == b))
             for b in ("High", "Medium", "Low")]
    d["band_rows"], d["band_chart"] = bands, insights.share_bars(bands)
    d["prod_chart"] = insights.dumbbell([(name, past, exp) for name, _, exp, past, _ in products])
    aucs = [f["auc"] for f in meta.get("fairness", []) if f["auc"]]
    fair = bool(aucs) and max(abs(a - t["auc"]) for a in aucs) <= 0.07
    d["gates"] = [
        ("pass" if t["auc"] > t["benchmark_auc"] else "caution", "Tested on a year it never saw",
         f"AUC {t['auc']:.2f} on {meta['test_year']} starts, against {t['benchmark_auc']:.2f} for the product-line benchmark"),
        ("pass" if fair else "caution", "Works equally across groups",
         f"AUC {min(aucs):.2f}–{max(aucs):.2f} by gender and nationality, which are never inputs" if aucs else "Not checked"),
        ("caution", "One report date only", "It learns who is late today; import each month's sheet to see change over time"),
        ("caution", "Closed and written-off loans are missing", "Past late rates may be understated"),
        ("pending", "Validation and model-risk sign-off", "Needed before a score drives approvals, limits or pricing"),
    ]
    return d


@app.route("/retail/<customer_no>")
@login_required("lead", "risk")
def retail_record(customer_no):
    con = db()
    recs = con.execute('SELECT * FROM retail_accounts WHERE "CUSTOMER_NO" = ?', (customer_no[:20],)).fetchall()
    if not recs:
        abort(404)
    recs = sorted(recs, key=lambda r: retail.parse_date(r["REPORT_DATE"]) or date.min, reverse=True)
    scores = {(s["REPORT_DATE"], s["ACCOUNT"]): s for s in con.execute(
        'SELECT * FROM retail_scores WHERE "CUSTOMER_NO" = ?', (customer_no[:20],))}
    bundle = retail.load(RETAIL_MODEL_PATH)
    audit(con, "view retail record", customer_no[:20])
    con.commit()
    role = {c: "Model input" for c in retail.FEATURES}
    role.update({"START_DATE": "Model input (tenor)", "MATURITY_DATE": "Model input (tenor)",
                 "NUMBER_OF_DUEDAY": "What the model learns (30+ days)"}, **{c: "Fairness check only" for c in retail.PROTECTED})
    dates = {c: True for c in ("REPORT_DATE", "START_DATE", "MATURITY_DATE")}
    return render_template("retail_record.html", recs=recs, scores=scores, cno=customer_no[:20], columns=retail.COLUMNS,
                           role=role, dates=dates, meta=bundle["meta"] if bundle else None,
                           read_date=lambda v: retail.sheet_date(retail.parse_date(v)))


@app.route("/audit")
@login_required("risk")
def audit_log():
    return redirect(url_for("settings", tab="audit"))


# ---------- command line ----------

# ---------- Early-warning workflow API: Awn and Appian call back here (header X-Nabd-Token) ----------

def _api_auth():
    token = request.headers.get("X-Nabd-Token", "")
    if not token or not secrets.compare_digest(token, workflow.api_token() or ""):
        abort(401)


def _api_wf(column, ref):
    wf = db().execute(f"SELECT * FROM workflows WHERE {column} = ?", (ref,)).fetchone()
    if not wf:
        abort(404)
    return wf


def _api_apply(fn, *a, **kw):
    """Run a transition; an invalid one is a 422 with the reason, never a half-applied change."""
    con = db()
    try:
        wf = fn(con, *a, **kw)
    except workflow.Invalid as e:
        con.rollback()
        return {"error": str(e)}, 422
    con.commit()
    return {"id": wf["id"], "state": wf["state"], "channel": wf["channel"], "task_ref": wf["task_ref"],
            "sla_deadline": wf["sla_deadline"], "action_type": wf["action_type"]}


@app.post("/api/awn/calls/<ref>/outcome")
def api_awn_outcome(ref):
    """Awn webhook, for calls that finish after Nabd placed them: {"outcome": "paid" | "promise_to_pay" | ...}."""
    _api_auth()
    wf, outcome = _api_wf("call_ref", ref), (request.get_json(silent=True) or {}).get("outcome")
    con = db()
    row = con.execute("SELECT c.CUSTOMER_NAME1, c.mobile, c.mobile_demo FROM customers c WHERE c.CUSTOMER_NO = ?",
                      (wf["CUSTOMER_NO"],)).fetchone()

    on = model_on(con)  # kill switch off: Awn's result is still recorded, but no new WhatsApp or branch answer starts

    def sms():
        if not on or not row or not row["mobile"] or (awn.mode() == "live" and row["mobile_demo"]):
            return None  # never text a generated demo number for real
        return awn.send_whatsapp({"customer_ref": wf["CUSTOMER_NO"], "name": (row["CUSTOMER_NAME1"] or "customer").split()[0],
                             "phone": row["mobile"], "amount": f"{wf['amount'] or 0:,.0f}", "due": show_date(wf["due_date"])})["ref"]
    result = _api_apply(workflow.on_call, workflow.get(con, wf["id"]), outcome, send_sms=sms)
    if on:
        workflow.demo_resolve(con)  # Appian not connected yet: a new branch task gets the branch's answer
    audit(con, "workflow: Awn outcome", f"{wf['CUSTOMER_NO']}: {outcome}")
    con.commit()
    return result


@app.post("/api/awn/messages/<ref>/reply")
def api_awn_reply(ref):
    """Awn webhook: the client tapped a WhatsApp reply button. {"reply": "pay" | "human"}"""
    _api_auth()
    wf, reply = _api_wf("sms_ref", ref), (request.get_json(silent=True) or {}).get("reply")
    con = db()
    act = con.execute("SELECT id FROM action_log WHERE channel = 'sms' AND ref = ? ORDER BY id DESC LIMIT 1", (ref,)).fetchone()
    result = _api_apply(lambda c, w, r: _whatsapp_reply(c, w, r, act and act["id"], awn_user(c)), wf, reply)
    if model_on(con):  # kill switch off: the reply is recorded, the simulated branch answer waits
        workflow.demo_resolve(con)  # Appian not connected yet: a new branch task gets the branch's answer
    audit(con, "workflow: WhatsApp reply", f"{wf['CUSTOMER_NO']}: {reply}")
    con.commit()
    return result


@app.post("/api/appian/tasks/<ref>/resolve")
def api_appian_resolve(ref):
    """Appian webhook: the branch closed its task.
    {"outcome": "ACTION_TAKEN", "action_type": "RESCHEDULE" | "CHANGE_DUE_DATE" | "POSTPONE" | "GRACE_PERIOD" | "PAID",
     "grace_days": 1-15 (GRACE_PERIOD only), "employee": "...", "note": "..."}  or  {"outcome": "NOT_PAID", ...}"""
    _api_auth()
    wf, b = _api_wf("task_ref", ref), request.get_json(silent=True) or {}
    result = _api_apply(workflow.resolve_branch, wf, b.get("outcome"), b.get("action_type"), b.get("grace_days"),
                        by=str(b.get("employee") or "Appian")[:120], note=str(b.get("note") or "")[:500] or None)
    con = db()
    audit(con, "workflow: branch task resolved", f"{wf['CUSTOMER_NO']}: {b.get('outcome')} {b.get('action_type') or ''}".strip())
    con.commit()
    return result


@app.get("/api/nabd/analytics")
def api_analytics():
    """Nabd risk analysis as JSON: for the token holder, or a signed-in team lead or credit risk."""
    if not (g.user and g.user["role"] in ("lead", "risk")):
        _api_auth()
    return workflow.analytics(db())


@app.post("/workflow/<int:wid>/resolve")
@login_required("lead", "risk")
def workflow_resolve(wid):
    """While Appian is not connected, a team lead or credit risk can close a branch task here (the daily job also gives a
    branch answer as soon as a task opens: workflow.demo_resolve)."""
    if workflow.mode("appian") == "live":
        abort(403, "Branch tasks are resolved in Appian.")
    con = db()
    wf = workflow.get(con, wid) or abort(404)
    try:
        workflow.resolve_branch(con, wf, request.form.get("outcome"), request.form.get("action_type") or None,
                                request.form.get("grace_days") or None, by=g.user["name"], note=request.form.get("note") or None)
        audit(con, "workflow: branch task resolved", f"{wf['CUSTOMER_NO']}: {request.form.get('outcome')} "
                                                     f"{request.form.get('action_type') or ''}".strip())
        con.commit()
        flash("Branch task closed.")
    except workflow.Invalid as e:
        con.rollback()
        flash(f"Not saved: {e}.")
    return redirect(url_for("followups_page", tab="branch"))


def run_workflow(con, today=None):
    """The daily job, in order: flag overdue branch tasks, answer branch tasks while Appian is not connected, settle installments whose due date has come, then start
    today's calls (installments due in 7 working days)."""
    require_model(con, "daily workflow run", user_id=0)
    moved = handoffs_to_branch(con, today)
    no_answer = no_answers_to_due_check(con)
    overdue = workflow.sla_monitor(con, today)
    # Appian not connected yet: every branch task gets the branch's answer (workflow.demo_resolve).
    branch = workflow.demo_resolve(con)
    settled = workflow.evaluate_due(con, today)
    con.commit()
    # No calls on a weekend or holiday. Nothing is missed: each working day's window starts where the last one ended.
    calls = run_awn(con, "tomorrow", today) if workflow.is_working_day(today or date.today()) else "not a working day"
    summary = {"handoffs_to_branch": moved, "no_answers_to_due_check": no_answer, "branch_overdue": overdue, "branch_resolved": branch, **{k.lower(): v for k, v in settled.items()}, "awn": calls}
    audit(con, "workflow run", json.dumps(summary), user_id=0)
    con.commit()
    return summary


@app.cli.command("workflow-run")
def workflow_run_cmd():
    """Daily early-warning workflow: SLA monitor, due-date check, 7-working-day Awn calls. Schedule once a day."""
    click.echo(f"Workflow ({awn.mode()} Awn, {workflow.mode('core_banking')} core banking, "
               f"{workflow.mode('appian')} Appian): {run_workflow(connect())}")


def redated_copy(source, folder, today=None):
    """A copy of the Retail DATA sheet `source` in `folder` with every REPORT_DATE set to today (m/d/yyyy, as the sheet
    writes it), so the daily load reads it as today's report. The source file is not changed. Returns the copy's path."""
    today = today or date.today()
    out = os.path.join(folder, f"redated-{today.isoformat()}.csv")
    with open(source, newline="", encoding="utf-8-sig") as f, open(out, "w", newline="", encoding="utf-8") as g:
        rows, w = csv.reader(f), csv.writer(g)
        head = next(rows)
        i = head.index("REPORT_DATE")
        w.writerow(head)
        stamp = f"{today.month}/{today.day}/{today.year}"
        w.writerows(r[:i] + [stamp] + r[i + 1:] for r in rows)
    return out


def daily_import(con, folder=None, say=click.echo, redate=None):
    """The daily load (07:00, before the 09:00 workflow): the newest Retail DATA export in DAILY_DIR is imported,
    retrained and re-scored like a manual upload, then moved to done/. Older unread exports are moved there too (only
    the newest matters for today's calls). Daily sheets older than 31 days go, except each month's last one.
    redate: a Retail DATA sheet to re-date to today and load when IT's export has not arrived (until the core banking
    export exists). Its balances and days past due stay those of the sheet; only REPORT_DATE moves.
    Returns the REPORT_DATEs imported, or None when IT's export has not arrived (yesterday's data stays)."""
    require_model(con, "daily import", user_id=0)  # before the re-dated copy, so no stray file is left for tomorrow
    folder = folder or DAILY_DIR
    done = os.path.join(folder, "done")
    os.makedirs(done, exist_ok=True)
    files = sorted((os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith(".csv")), key=os.path.getmtime)
    redated = not files and redate and retail.parse_date(retail.latest_report(con) or "") != date.today()
    if redated:
        files = [redated_copy(redate, folder)]
    if not files:
        audit(con, "daily import: no new file", f"Nothing in {folder}; Nabd keeps the last REPORT_DATE "
                                                f"{show_date(retail.latest_report(con)) if retail.latest_report(con) else '-'}", user_id=0)
        con.commit()
        return None
    n, dates, *_ = run_retail(con, files[-1], say=say)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for f in files:
        os.replace(f, os.path.join(done, f"{stamp}-{os.path.basename(f)}"))
    for f in os.listdir(done):  # the exports themselves: kept 31 days
        p = os.path.join(done, f)
        if os.path.getmtime(p) < datetime.now().timestamp() - 31 * 86400:
            os.remove(p)
    # ponytail: a re-dated copy repeats the same rows every day, so only each month's last one is kept (keep_days=0),
    # not 31 days of identical copies. IT's real export keeps the 31 days.
    gone = retail.prune_reports(con, keep_days=0 if redated else 31)
    audit(con, "daily import", (f"re-dated copy of {os.path.basename(redate)}: " if redated else "")
          + f"{n:,} rows, REPORT_DATE {', '.join(show_date(d) for d in dates)}"
          + (f"; {len(files) - 1} older export(s) skipped" if len(files) > 1 else "")
          + (f"; removed daily sheets {', '.join(show_date(d) for d in gone)}" if gone else ""), user_id=0)
    con.commit()
    return dates


@app.cli.command("daily-import")
@click.option("--redate", type=click.Path(exists=True, dir_okay=False),
              help="No export today? Load this Retail DATA sheet with REPORT_DATE set to today.")
def daily_import_cmd(redate):
    """Load the newest Retail DATA export from the daily folder (schedule at 07:00, before workflow-run)."""
    con = connect()
    init_db(con)
    dates = daily_import(con, redate=redate)
    click.echo(f"Daily import: REPORT_DATE {', '.join(dates)}" if dates else f"Daily import: no new file in {DAILY_DIR}")


@app.cli.command("init-db")
def init_db_cmd():
    """Create tables and default settings."""
    con = connect()
    init_db(con)
    click.echo(f"Database ready: {DB_PATH}")


@app.cli.command("import-retail")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
def import_retail_cmd(path):
    """Import the Retail DATA sheet (CSV, the sheet's own columns), retrain the new-client model and score."""
    con = connect()
    init_db(con)
    n, dates, meta, new, total = run_retail(con, path)  # noqa: the CLI path is the same as the Settings upload
    t = meta["test"]
    click.echo(f"Imported {n:,} rows (report {', '.join(dates)}). Learned from {meta['rows']:,} clients who started "
               f"{meta['train_years'][0]}–{str(meta['test_year']).split('–')[-1]}; tested on {meta['test_year']} starts: AUC {t['auc']:.3f} "
               f"(product-line benchmark {t['benchmark_auc']:.3f}). Scored {total:,} financed clients, {new:,} of them new.")


@app.cli.command("seed")
@click.option("--customers", default=600, help="Number of synthetic customers.")
def seed_cmd(customers):
    """Reset the database with SYNTHETIC customers and default settings, keep users, then score."""
    con = connect()
    con.executescript("".join(f"DROP TABLE IF EXISTS {t};" for t in DATA_TABLES))
    init_db(con)
    demo = [("collector1", "Collector One", "collector"), ("collector2", "Collector Two", "collector"),
            ("collector3", "Collector Three", "collector"), ("lead1", "Team Lead", "lead"),
            ("risk1", "Credit Risk Analyst", "risk")]
    lines = []
    for username, name, role in demo:
        if not con.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            pw = secrets.token_urlsafe(9)
            con.execute("INSERT INTO users (username, name, role, password_hash) VALUES (?, ?, ?, ?)",
                        (username, name, role, generate_password_hash(pw)))
            lines.append(f"{username}\t{role}\t{pw}")
    users_file = os.path.join(os.path.dirname(DB_PATH), "demo_users.txt")
    if lines:
        with open(users_file, "a") as f:
            f.write("\n".join(lines) + "\n")
    collectors = [r["id"] for r in con.execute(
        "SELECT id FROM users WHERE role = 'collector' AND username != 'awn' ORDER BY id")]
    taken = {r[0] for r in con.execute('SELECT DISTINCT "CUSTOMER_NO" FROM retail_accounts')}
    custs, prods, monthly, accounts = seed.generate(n=customers, taken=taken)
    for i, c in enumerate(custs):
        c["assigned_to"] = collectors[i % len(collectors)]
    ccols = list(custs[0])
    con.executemany(f"INSERT INTO customers ({', '.join(ccols)}) VALUES ({', '.join(':' + k for k in ccols)})", custs)
    for table, rows in (("accounts", accounts), ("products", prods), ("customer_month", monthly)):
        cols = list(rows[0])
        con.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(':' + k for k in cols)})", rows)
    audit(con, "seed synthetic data", f"{customers} customers", user_id=0)
    con.commit()
    try:
        meta, counts = run_training(con)
        click.echo(f"Trained {meta['winner']}: out-of-time AUC {meta['deployed_oot']['auc']:.3f}")
    except ValueError as e:
        click.echo(f"Model not trained ({e}); scoring with the rule scorecard.")
        counts = run_scoring(con)
    con.commit()
    click.echo(f"Seeded {customers} synthetic customers. Tiers: {counts}")
    click.echo(f"Sign-in details (new users only) saved to {users_file}")


@app.cli.command("train")
@click.option("--data-source", default="synthetic", type=click.Choice(["synthetic", "bank"]))
def train_cmd(data_source):
    """Train, compare and deploy the ML model, then re-score everyone."""
    con = connect()
    meta, counts = run_training(con, data_source)
    con.commit()
    w = meta["deployed_oot"]
    click.echo(f"Winner: {meta['winner']} | out-of-time AUC {w['auc']:.3f} | top-10% capture {w['capture_top10']:.0%}")
    click.echo(f"Tiers: {counts}")


@app.cli.command("awn-run")
@click.option("--window", default="tomorrow", type=click.Choice(["tomorrow", "week"]))
def awn_run_cmd(window):
    """Daily Awn pass (schedule after `score`): AI calls, WhatsApp reminders, hand-offs. Simulation until connected."""
    con = connect()
    click.echo(f"Awn ({awn.mode()}): {run_awn(con, window)}")


@app.cli.command("score")
def score_cmd():
    """Run the daily scoring job (schedule this after the overnight data load)."""
    con = connect()
    counts = run_scoring(con)
    audit(con, "scheduled score", json.dumps(counts), user_id=0)
    con.commit()
    click.echo(f"Scored. Tiers: {counts}")


@app.cli.command("digest")
def digest_cmd():
    """Daily digest (Windows Task Scheduler): sends it when on and configured in Settings, otherwise prints it."""
    con, conf = connect(), digest.config()
    d = digest.digest(con, conf.get("link") or "http://127.0.0.1:5000/")
    if not (conf.get("on") and digest.configured(conf)):
        click.echo(d["text"])
        click.echo("(Not sent: the daily digest is off or not configured in Settings.)")
        return
    try:
        digest.send(conf, d)
    except RuntimeError as e:
        audit(con, "digest failed", str(e)[:120], user_id=0)
        con.commit()
        raise click.ClickException(str(e))
    audit(con, "digest sent", conf["method"], user_id=0)
    con.commit()
    click.echo(f"Digest sent by {conf['method']}.")


@app.cli.command("add-user")
@click.argument("username")
@click.argument("name")
@click.argument("role", type=click.Choice(["collector", "lead", "risk"]))
@click.password_option()
def add_user_cmd(username, name, role, password):
    """Create a real user account."""
    con = connect()
    con.execute("INSERT INTO users (username, name, role, password_hash) VALUES (?, ?, ?, ?)",
                (username, name, role, generate_password_hash(password)))
    con.commit()
    click.echo(f"User {username} ({role}) created.")


# Create or upgrade the schema in place on start-up (new tables and columns); existing data is kept.
_con = connect()
init_db(_con)
_con.close()