"""Nabd web application: early alerts for customers BEFORE the collection phase.

Run:  flask --app app seed      (create the database with SYNTHETIC demo data and demo users)
      flask --app app run       (open http://127.0.0.1:5000)
"""
import json
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps

import click
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import threading

import calendar

import awn
import briefs
import duecal
import evalagent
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
evalagent.KEY_FILE = os.path.join(os.path.dirname(DB_PATH), "jev_key")
awn.CONF_FILE = os.path.join(os.path.dirname(DB_PATH), "awn.json")
briefs.MODEL_FILE = os.environ.get("NABD_SLM", os.path.join(INSTANCE, "models", "qwen2.5-0.5b-instruct-q4_k_m.gguf"))
HAS_LOGO = os.path.exists(os.path.join(BASE, "static", "brand", "logo.svg"))

OUTCOMES = list(scoring.STATUS_BY_OUTCOME)
ACTIONS = ["Supportive call", "SMS reminder", "Due-date move discussed", "Card instalment plan discussed",
           "Rescheduling discussed", "Referred to team lead", "No action"]
FEATURE_LABELS = {
    "salary_ratio": "Salary vs 3-month average", "salary_missing": "Salary missing",
    "salary_delay_days": "Days salary was late", "inflow_ratio": "Inflows vs 3-month average",
    "balance_cover": "Lowest balance / instalments due", "lead_days": "Days paid before due date",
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
DATA_TABLES = ["action_log", "accounts", "brief_reviews", "briefs", "jev_reviews", "contacts", "score_history", "scores", "customer_month", "products", "customers",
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
                  PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
app.jinja_env.globals.update(SIGNALS=scoring.SIGNALS, HAS_LOGO=HAS_LOGO,
                             SCENARIOS=scoring.SCENARIOS,
                             due_in=lambda n: "today" if n == 0 else ("in 1 day" if n == 1 else f"in {n} days"))


# ---------- database ----------

def connect(path=DB_PATH):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


app.jinja_env.filters["fromjson"] = lambda s: json.loads(s) if s else []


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


MIGRATIONS = [  # columns added after a table first shipped: (table, column, definition)
    ("briefs", "first_score", "INTEGER"), ("briefs", "first_verdict", "TEXT"), ("briefs", "attempts", "INTEGER"),
    ("briefs", "replaced", "INTEGER NOT NULL DEFAULT 0"),
    ("products", "OVERDUE_PRINCIPAL_LCY", "REAL"), ("products", "OVERDUE_INT_COMM_LCY", "REAL"),
    ("scores", "ai_reasons", "TEXT"),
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
    con.commit()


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
    s, stamp = load_settings(con), now()
    prev = {r["CUSTOMER_NO"]: r["tier"] for r in con.execute("SELECT CUSTOMER_NO, tier FROM scores")}
    per = {}  # one facility per client in today's sheet; with several, the riskiest decides
    for cid, in_scope, p, codes, overdue, why in retail.score_portfolio(con, bundle, explain_from=s["tier_watch"]):
        c = per.setdefault(cid, {"in_scope": True, "p": None, "codes": set(), "overdue": 0.0, "why": []})
        c["in_scope"] &= in_scope
        if p is not None and (c["p"] is None or p > c["p"]):
            c["p"], c["why"] = p, why
        c["codes"] |= set(codes)
        c["overdue"] += overdue
    counts, rows, hist = {}, [], []
    for cid, c in per.items():
        res = scoring.decide(sorted(c["codes"]), s, c["p"]) if c["in_scope"] else \
            {"in_scope": False, "probability": None, "p_rule": None, "tier": None, "codes": [], "scenario": None}
        counts[res["tier"] or "Already late"] = counts.get(res["tier"] or "Already late", 0) + 1
        rows.append((cid, stamp, int(res["in_scope"]), res["probability"], res["p_rule"],
                     bundle["meta"]["winner"] if res["in_scope"] else None, res["tier"], prev.get(cid),
                     json.dumps(res["codes"]), res["scenario"], None, None, round(c["overdue"], 3) or None,
                     json.dumps(c["why"]) if res["in_scope"] and c["why"] else None))
        hist.append((cid, stamp, res["probability"], res["tier"]))
    con.executemany(SCORE_UPSERT, rows)
    con.executemany("INSERT INTO score_history VALUES (?, ?, ?, ?)", hist)
    con.commit()
    return counts


def run_scoring(con, today=None):
    """Score every customer with the deployed model and store the result. Returns tier counts."""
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


def write_brief(con, cid, s):
    """Write one customer's brief with the local language model, check it with the Eval Agent, store both."""
    sc = con.execute("SELECT * FROM scores WHERE CUSTOMER_NO = ? AND in_scope = 1", (cid,)).fetchone()
    if not sc:
        return None
    f = briefs.facts(sc, s)
    text, generator, ms = briefs.write(f)
    check = evalagent.check_brief(text, f)
    first, attempts, replaced = check, 1, 0
    if check["verdict"] != "Accurate" and not generator.startswith("Template"):
        attempts = 2
        # One guided rewrite: the Eval Agent's findings go back to the model; keep the better-scoring version.
        text2, _, ms2 = briefs.write(f, previous=text, problems=check["issues"])
        check2 = evalagent.check_brief(text2, f)
        ms += ms2
        if check2["score"] > check["score"]:
            text, check = text2, check2
            generator += ", rewritten after Eval Agent check"
        if check["verdict"] == "Inaccurate":
            # Still wrong after the rewrite: never show staff a brief that contradicts the facts.
            text = briefs.template_brief(f)
            check = evalagent.check_brief(text, f)
            check["issues"].insert(0, "Model drafts failed the check twice; replaced with the template brief")
            generator, replaced = "Template (model drafts failed the Eval Agent check)", 1
    model_written = not generator.startswith("Template") or replaced
    con.execute("INSERT INTO briefs (CUSTOMER_NO, at, generator, text, facts, ms, score, verdict, issues, first_score, "
                "first_verdict, attempts, replaced) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, now(), generator, text, json.dumps(f), ms, check["score"], check["verdict"],
                 json.dumps(check["issues"]), first["score"] if model_written else None,
                 first["verdict"] if model_written else None, attempts if model_written else 0, replaced))
    return check


BRIEF_JOB = {"running": False, "done": 0, "total": 0, "error": None}
BRIEF_BATCH = 50  # ponytail: the local model writes ~1 brief a second; a full portfolio needs a nightly job


def _brief_job(ids, user_id):
    con = connect()
    try:
        s = load_settings(con)
        for cid in ids:
            write_brief(con, cid, s)
            con.commit()
            BRIEF_JOB["done"] += 1
        audit(con, "write briefs", f"{len(ids)} alerts", user_id=user_id)
        con.commit()
    except Exception as e:  # shown on the Eval Agent page; the briefs already written are kept
        BRIEF_JOB["error"] = str(e)[:200]
    finally:
        BRIEF_JOB["running"] = False
        con.close()


def start_brief_job(con, user_id):
    if BRIEF_JOB["running"]:
        return False
    ids = [r["CUSTOMER_NO"] for r in con.execute(
        "SELECT CUSTOMER_NO FROM scores WHERE in_scope = 1 AND COALESCE(override_tier, tier) IN ('High', 'Medium') "
        "ORDER BY COALESCE(override_tier, tier) = 'High' DESC, probability DESC LIMIT ?", (BRIEF_BATCH,))]
    BRIEF_JOB.update(running=True, done=0, total=len(ids), error=None)
    threading.Thread(target=_brief_job, args=(ids, user_id), daemon=True).start()
    return True


# ---------- Awn: the AI agents that call and message customers ----------

AWN_OUTCOME = {  # Awn outcome -> (contact outcome for the contact history, action taken, Action Log status)
    "promise_to_pay": ("Reached - will pay on time", "Supportive call", "Completed"),
    "plan_agreed": ("Reached - plan agreed", "Due-date move discussed", "Completed"),
    "transferred": ("Referred to team lead", "Referred to team lead", "Awaiting human"),
    "declined": ("Reached - declined support", "Supportive call", "Completed"),
    "no_answer": ("No answer", "Supportive call", "No answer"),
}
NEXT_STEP = {
    "promise_to_pay": "Check the payment on the due date",
    "plan_agreed": "Staff confirm the agreed option in the core system",
    "transferred": "A colleague calls the customer back today",
    "declined": "No further contact unless the risk rises",
    "no_answer": "Kind SMS sent if funds are short; collector follows up",
}


def awn_user(con):
    """The Awn agent's own user row, so its contacts appear in histories. It cannot sign in (no password)."""
    row = con.execute("SELECT id FROM users WHERE username = 'awn'").fetchone()
    if row:
        return row["id"]
    con.execute("INSERT INTO users (username, name, role, password_hash) VALUES ('awn', 'Awn (AI agent)', 'collector', 'disabled')")
    return con.execute("SELECT id FROM users WHERE username = 'awn'").fetchone()["id"]


def awn_candidates(con, s, window="tomorrow", today=None):
    """Customers Awn should act on: watched, payment due in the window, not paused, active file, not yet actioned."""
    today = today or date.today()
    days = {int(s["awn_days_before"])} if window == "tomorrow" else set(range(0, 8))
    since = (datetime.now() - timedelta(days=30)).isoformat()
    plan_cut = (datetime.now() - timedelta(days=s["pause_days_after_plan"])).isoformat()
    out = []
    for r in con.execute(
            """SELECT sc.*, c.CUSTOMER_NAME1, c.mobile, c.CIF_STATUS, c.CUSTOMER_DORMANT,
                      (SELECT JOD FROM accounts a WHERE a.CUSTOMER_NO = c.CUSTOMER_NO AND a.type = 'current' LIMIT 1) AS balance,
                      (SELECT COUNT(*) FROM contacts ct WHERE ct.CUSTOMER_NO = c.CUSTOMER_NO AND ct.at >= ?) AS recent,
                      (SELECT MAX(at) FROM contacts ct WHERE ct.CUSTOMER_NO = c.CUSTOMER_NO AND ct.plan_agreed = 1) AS plan_at
               FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO
               WHERE sc.in_scope = 1 AND sc.next_due IS NOT NULL""", (since,)):
        due = date.fromisoformat(r["next_due"])
        if (due - today).days not in days or (r["CIF_STATUS"] or "NORM") != "NORM" or r["CUSTOMER_DORMANT"] == "Y" \
                or not r["mobile"]:  # no number on file (the Retail DATA sheet has none): Awn cannot reach them
            continue
        if (r["recent"] or 0) >= s["max_contacts_30d"] or (r["plan_at"] or "") >= plan_cut:
            continue  # contact limits and agreed plans are respected by Awn exactly as by staff
        if con.execute("SELECT 1 FROM action_log WHERE CUSTOMER_NO = ? AND due_date = ?", (r["CUSTOMER_NO"], r["next_due"])).fetchone():
            continue  # already actioned for this instalment
        calls = scoring.TIERS.index(r["override_tier"] or r["tier"]) < int(s["awn_call_tiers"])
        short = (r["balance"] or 0) < (r["next_amount"] or 0) and s["awn_sms_no_funds"]
        if calls or short:  # only customers Awn will actually call or message
            out.append(r)
    return out


def _log_action(con, r, channel, status, trigger, res, outcome, next_step, solution=None):
    con.execute("""INSERT INTO action_log (CUSTOMER_NO, at, channel, status, trigger, due_date, amount, balance, feedback,
                   solution, outcome, next_step, transcript, ref, mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (r["CUSTOMER_NO"], now(), channel, status, trigger, r["next_due"], r["next_amount"], r["balance"],
                 res.get("feedback"), solution or res.get("solution"), outcome, next_step,
                 json.dumps(res.get("transcript") or []), res.get("ref"), res.get("mode", awn.mode())))


def run_awn(con, window="tomorrow", today=None):
    """One Awn pass: call the High-risk customers due in the window, send kind SMS reminders when funds are short,
    hand complex cases to a person. Returns counts by action."""
    s, aid, counts = load_settings(con), awn_user(con), {}
    bump = lambda k: counts.__setitem__(k, counts.get(k, 0) + 1)  # noqa: E731
    for r in awn_candidates(con, s, window, today):
        tier = r["override_tier"] or r["tier"]
        funds_ok = (r["balance"] or 0) >= (r["next_amount"] or 0)
        trigger = (f"{tier} risk ({r['probability']:.0%}); {r['next_amount']:,.0f} JOD due {r['next_due']}; "
                   f"balance {r['balance'] or 0:,.0f} JOD" + ("" if funds_ok else " (not enough to cover it)"))
        ctx = {"customer_ref": r["CUSTOMER_NO"], "name": (r["CUSTOMER_NAME1"] or "customer").split()[0], "phone": r["mobile"],
               "language": "ar", "product": "loan", "amount": f"{r['next_amount']:,.0f}", "due": r["next_due"],
               "scenario": r["scenario"], "funds_ok": funds_ok,
               "options": scoring.SCENARIOS[r["scenario"]]["offer"] if r["scenario"] else []}
        sms_needed = not funds_ok and s["awn_sms_no_funds"]
        try:
            if scoring.TIERS.index(tier) < int(s["awn_call_tiers"]):
                res = awn.place_call(ctx)
                c_out, c_act, status = AWN_OUTCOME[res["outcome"]]
                _log_action(con, r, "call", status, trigger, res, res["outcome"], NEXT_STEP[res["outcome"]])
                con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action, plan_agreed, notes) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)", (r["CUSTOMER_NO"], aid, now(), c_out, c_act,
                                                             int(res["outcome"] == "plan_agreed"),
                                                             f"Awn call {res['ref']}: {res.get('feedback') or 'no answer'}"))
                bump("calls")
                bump(res["outcome"])
                sms_needed = sms_needed and res["outcome"] in ("no_answer", "declined")
            if sms_needed:
                res = awn.send_sms(ctx)
                _log_action(con, r, "sms", "Delivered" if res["status"] in ("sent", "delivered") else res["status"].title(),
                            trigger, res, "sent", "Check the payment on the due date", solution=res["text"])
                con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action, notes) VALUES (?, ?, ?, ?, ?, ?)",
                            (r["CUSTOMER_NO"], aid, now(), "No answer", "SMS reminder", f"Awn SMS {res['ref']}: kind reminder, funds short"))
                bump("sms")
        except RuntimeError as e:  # Awn unreachable: log it, keep going with the next customer
            _log_action(con, r, "call", "Failed", trigger, {"mode": awn.mode()}, "failed", "Retry or call manually",
                        solution=str(e)[:300])
            bump("failed")
        con.commit()
    audit(con, "Awn run", f"{window}: {json.dumps(counts)}", user_id=aid)
    con.commit()
    return counts


def run_training(con, data_source="synthetic"):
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
    if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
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
    return {"csrf": session["csrf"], "user": g.get("user")}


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
            session.clear()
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

def _alerts(con, today):
    """Every in-scope customer for the signed-in user, with status, scenario and pause flag."""
    s = load_settings(con)
    sql = """SELECT sc.*, c.CUSTOMER_NAME1, c.assigned_to, u.name AS collector,
                    (SELECT SUM(ABS(JOD)) FROM products p WHERE p.CUSTOMER_NO = c.CUSTOMER_NO) AS balance
             FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO LEFT JOIN users u ON u.id = c.assigned_to
             WHERE sc.in_scope = 1"""
    args = []
    if g.user["role"] == "collector":
        sql += " AND c.assigned_to = ?"
        args.append(g.user["id"])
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
    rows = []
    for r in con.execute(sql, args):
        tier = r["override_tier"] or r["tier"]
        st = stats.get(r["CUSTOMER_NO"])
        codes = json.loads(r["codes"])
        due = date.fromisoformat(r["next_due"]) if r["next_due"] else None
        prev = r["prev_tier"] or "Low"
        rows.append(dict(
            CUSTOMER_NO=r["CUSTOMER_NO"], tier=tier, overridden=bool(r["override_tier"]), probability=r["probability"],
            codes=codes, reasons=[scoring.SIGNALS[c][1] for c in codes[:3]], scenario=r["scenario"],
            next_due=due, next_amount=r["next_amount"] or 0, days_left=(due - today).days if due else None,
            urgent=bool(due and (due - today).days <= s["urgent_days"]), balance=r["balance"],
            collector=r["collector"], CUSTOMER_NAME1=r["CUSTOMER_NAME1"], last_contact=st["last_at"][:10] if st else None,
            status=scoring.status_for(st["last_outcome"] if st else None),
            paused=bool(st and ((st["recent"] or 0) >= s["max_contacts_30d"] or (st["plan_at"] or "") >= plan_cutoff)),
            newly_flagged=scoring.TIERS.index(tier) < scoring.TIERS.index(prev),
            action=scoring.suggested_action(tier, r["scenario"]),
            ai_reasons=json.loads(r["ai_reasons"]) if r["ai_reasons"] else [], model=r["model"],
            new_p=new.get(r["CUSTOMER_NO"], (None, None))[0], new_band=new.get(r["CUSTOMER_NO"], (None, None))[1]))
    return rows


def _scored_at(con):
    return con.execute("SELECT MAX(scored_at) FROM scores").fetchone()[0]


# ---------- pages ----------

@app.route("/")
@login_required()
def dashboard():
    con, today = db(), date.today()
    rows = _alerts(con, today)
    alerts = [r for r in rows if r["tier"] in ("High", "Medium")]
    open_alerts = [r for r in alerts if r["status"] not in ("Plan agreed", "Monitoring")]
    scen = {}
    for r in alerts:
        scen[r["scenario"]] = scen.get(r["scenario"], 0) + 1
    statuses = {}
    for r in alerts:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    urgent = sorted([r for r in open_alerts if r["urgent"] and not r["paused"]],
                    key=lambda x: scoring.priority_key(x, today))[:8]
    late = con.execute("SELECT COUNT(*) FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO WHERE sc.in_scope = 0"
                       + (" AND c.assigned_to = ?" if g.user["role"] == "collector" else ""),
                       (g.user["id"],) if g.user["role"] == "collector" else ()).fetchone()[0]
    tiers = {t: sum(1 for r in rows if r["tier"] == t) for t in scoring.TIERS}
    roi_data = overview = None
    if g.user["role"] in ("lead", "risk"):
        s = load_settings(con)
        base = roi.compute(con, s)
        sens = [(label, roi.compute(con, s, k)["roi"]) for label, k in
                (("Cautious: cure rates halved", 0.5), ("Base assumptions", 1.0), ("Optimistic: cure rates +25%", 1.25))]
        sens.append(("Operational savings only", base["roi_ops"]))
        roi_data = {"r": base, "chart": roi.waterfall(base), "sens": roi.sensitivity(sens), "sens_rows": sens}
        # The decision maker's picture: the whole client base, where Nabd acts, and what it is for.
        total = con.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        owing = con.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
        overview = {"flow": insights.portfolio_flow(total, owing, len(rows), late, tiers), "total": total,
                    "alerts": len(alerts), "expected": sum(r["probability"] or 0 for r in alerts),
                    "exposure": sum(r["balance"] or 0 for r in alerts), "late": late, "watched": len(rows),
                    "prevented": base["avoided"], "net": base["net"]}
    return render_template(
        "dashboard.html", roi=roi_data, watched=len(rows), alerts=len(alerts), open_alerts=len(open_alerts),
        urgent_count=sum(1 for r in open_alerts if r["urgent"]), urgent=urgent, late=late,
        at_risk=sum(r["next_amount"] for r in alerts if r["days_left"] is not None and r["days_left"] <= 30),
        unpaid_n=sum(1 for r in open_alerts if r["next_due"] is None and r["next_amount"]),  # Retail DATA: OVD1
        unpaid_amount=sum(r["next_amount"] for r in open_alerts if r["next_due"] is None and r["next_amount"]),
        scen=sorted(scen.items(), key=lambda x: -x[1]), statuses=statuses, today=today, scored_at=_scored_at(con),
        tiers=tiers, overview=overview)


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


@app.route("/alerts")
@login_required()
def queue():
    con, today = db(), date.today()
    show = request.args.get("tiers", "call")
    rows = _alerts(con, today)
    counts = {t: sum(1 for r in rows if r["tier"] == t) for t in scoring.TIERS}
    new_n = sum(1 for r in rows if r["new_p"] is not None and r["new_band"] in ("High", "Medium"))
    if show == "escalated":
        rows = [r for r in rows if r["status"] == "Escalated"]
    elif show == "new":  # new lenders the AI expects to struggle once their financing seasons: welcome them early
        rows = sorted((r for r in rows if r["new_p"] is not None and r["new_band"] in ("High", "Medium")),
                      key=lambda x: -x["new_p"])
    else:
        wanted = {"call": ["High", "Medium"], "watch": ["Watch"], "all": scoring.TIERS}.get(show, ["High", "Medium"])
        rows = [r for r in rows if r["tier"] in wanted]
    if show != "new":
        rows.sort(key=lambda x: (x["paused"],) + scoring.priority_key(x, today))
    return render_template("queue.html", rows=rows[:QUEUE_LIMIT], total=len(rows), counts=counts, show=show, today=today,
                           scored_at=_scored_at(con), new_n=new_n)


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
    evaluation = evalagent.local_check(tier, sc["probability"], sc["p_rule"], codes, sc["override_tier"], s) \
        if sc and sc["in_scope"] else None
    jev = con.execute("SELECT * FROM jev_reviews WHERE CUSTOMER_NO = ? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    brief = con.execute("SELECT * FROM briefs WHERE CUSTOMER_NO = ? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    position = _position(con, cid)
    probs = json.loads(sc["scenario_probs"]) if sc and sc["scenario_probs"] else {}
    forecasts = sorted(((scoring.SCENARIOS[k]["title"], k, v) for k, v in probs.items()), key=lambda x: -x[2])
    others = sorted({x["scenario"] for x in signals if x["scenario"] and x["scenario"] != (sc and sc["scenario"])})
    return render_template(
        "customer.html", c=c, sc=sc, tier=tier, signals=signals, today=date.today(), urgent_days=s["urgent_days"],
        scenario=scoring.SCENARIOS.get(sc["scenario"]) if sc and sc["scenario"] else None, other_scenarios=others,
        status=scoring.status_for(contacts[0]["outcome"] if contacts else None), rules=scoring.CONTACT_RULES,
        next_due=date.fromisoformat(sc["next_due"]) if sc and sc["next_due"] else None,
        products=con.execute("SELECT * FROM products WHERE CUSTOMER_NO = ?", (cid,)).fetchall(),
        months=con.execute("SELECT * FROM customer_month WHERE CUSTOMER_NO = ? ORDER BY month", (cid,)).fetchall()[-12:],
        contacts=contacts, outcomes=OUTCOMES, actions=ACTIONS, tiers=scoring.TIERS, evaluation=evaluation, jev=jev,
        brief=brief, brief_issues=json.loads(brief["issues"]) if brief else [], forecasts=forecasts, position=position,
        slm_on=briefs.available(), slm_name=briefs.MODEL_NAME,
        in_sheet=bool(con.execute('SELECT 1 FROM retail_accounts WHERE "CUSTOMER_NO" = ?', (cid,)).fetchone()),
        ai_reasons=json.loads(sc["ai_reasons"]) if sc and sc["ai_reasons"] else [],
        new_lender=con.execute('SELECT probability, band FROM retail_scores WHERE "CUSTOMER_NO" = ? AND is_new = 1 '
                               'ORDER BY rowid DESC LIMIT 1', (cid,)).fetchone(),
        jev_on=bool(evalagent.jev_key()), rule_tier=scoring.tier_for(sc["p_rule"], s) if sc and sc["in_scope"] else None)


@app.post("/customer/<cid>/contact")
@login_required("collector", "lead")
def log_contact(cid):
    con = db()
    _customer_or_404(con, cid)
    f = request.form
    if f.get("outcome") not in OUTCOMES or f.get("action") not in ACTIONS:
        abort(400)
    disputed = f.get("disputed_reason") or None
    if disputed and disputed not in scoring.SIGNALS:
        abort(400)
    con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action, plan_agreed, disputed_reason, notes) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, g.user["id"], now(), f["outcome"], f["action"], int(f["outcome"] == "Reached - plan agreed"),
                 disputed, f.get("notes", "").strip()[:1000]))
    audit(con, "log contact", f"{cid}: {f['outcome']}")
    con.commit()
    flash("Contact logged.")
    return redirect(url_for("customer", cid=cid))


@app.post("/customer/<cid>/brief")
@login_required()
def customer_brief(cid):
    con = db()
    _customer_or_404(con, cid)
    check = write_brief(con, cid, load_settings(con))
    if check:
        audit(con, "write brief", f"{cid}: {check['verdict']} ({check['score']})")
        flash(f"Brief written. Eval Agent: {check['verdict']} ({check['score']}/100).")
    con.commit()
    return redirect(url_for("customer", cid=cid) + "#brief")


@app.post("/briefs/run")
@login_required("lead", "risk")
def briefs_run():
    con = db()
    flash("Writing briefs for every High and Medium alert in the background. This page shows the progress."
          if start_brief_job(con, g.user["id"]) else "Briefs are already being written.")
    return redirect(url_for("settings", tab="eval", show="briefs"))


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
    if g.user["role"] == "collector":  # collectors' Settings holds the Eval Agent only
        if tab or request.method == "POST":
            abort(403)
        return redirect(url_for("settings", tab="eval"))
    if request.method == "POST":
        if g.user["role"] != "risk":
            abort(403)
        old = load_settings(con)
        try:
            new = {k: float(request.form[k]) for k in scoring.DEFAULTS}
        except (KeyError, ValueError):
            flash("Every setting must be a number.")
            return redirect(url_for("settings"))
        if not 0 < new["tier_watch"] < new["tier_medium"] < new["tier_high"] < 1:
            flash("Tier thresholds must satisfy 0 < Watch < Medium < High < 1.")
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
        rows = con.execute("SELECT a.*, u.username FROM audit a LEFT JOIN users u ON u.id = a.user_id "
                           "ORDER BY a.id DESC LIMIT 300").fetchall()
        return render_template("settings.html", tab="audit", rows=rows)
    groups = {}
    for r in con.execute("SELECT * FROM settings"):
        groups.setdefault(r["grp"], []).append(r)
    return render_template("settings.html", groups=groups, jev_on=bool(evalagent.jev_key()),
                           awn_mode=awn.mode(), awn_url=awn.config().get("url"), awn_key=awn.masked_key(),
                           jev_masked=evalagent.masked_key(), jev_source=evalagent.key_source(),
                           jev_test=session.pop("jev_test", None))


@app.post("/rescore")
@login_required("risk")
def rescore():
    con = db()
    counts = run_scoring(con)
    audit(con, "re-score", json.dumps(counts))
    con.commit()
    flash("Re-scored: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return redirect(url_for("monitoring"))


@app.route("/monitoring")
@login_required("lead", "risk")
def monitoring():
    con = db()
    scores = con.execute("SELECT * FROM scores").fetchall()
    in_scope = [r for r in scores if r["in_scope"]]
    tiers = {t: sum(1 for r in in_scope if (r["override_tier"] or r["tier"]) == t) for t in scoring.TIERS}
    freq = {}
    for r in in_scope:
        for c in json.loads(r["codes"]):
            freq[c] = freq.get(c, 0) + 1
    since = (datetime.now() - timedelta(days=30)).isoformat()
    outcomes = con.execute("SELECT outcome, COUNT(*) n FROM contacts WHERE at >= ? GROUP BY outcome ORDER BY n DESC",
                           (since,)).fetchall()
    disputes = con.execute("SELECT disputed_reason code, COUNT(*) n FROM contacts WHERE disputed_reason IS NOT NULL "
                           "GROUP BY disputed_reason ORDER BY n DESC").fetchall()
    return render_template(
        "monitoring.html", total=len(scores), in_scope=len(in_scope), tiers=tiers,
        out_scope=len(scores) - len(in_scope), overrides=sum(1 for r in in_scope if r["override_tier"]),
        freq=sorted(freq.items(), key=lambda x: -x[1]), outcomes=outcomes, disputes=disputes,
        scored_at=_scored_at(con),
        months=con.execute("SELECT MIN(month), MAX(month), COUNT(DISTINCT month) FROM customer_month").fetchone())


@app.route("/insights")
@login_required("lead", "risk")
def insights_page():
    con = db()
    bundle = ml.load(MODEL_PATH)
    data = insights.build(con, _alerts(con, date.today()), bundle["meta"] if bundle else None, load_settings(con))
    return render_template("insights.html", d=data, scored_at=_scored_at(con), nl=_new_lenders(con),
                           sheet_date=lambda iso: retail.sheet_date(date.fromisoformat(iso)))


@app.route("/model")
@login_required("lead", "risk")
def model_page():
    return redirect(url_for("settings", tab="model"))


@app.post("/model/train")
@login_required("risk")
def model_train():
    con = db()
    try:
        meta, counts = run_training(con)
        flash(f"Trained. Winner: {meta['winner']} (out-of-time AUC {meta['deployed_oot']['auc']:.3f}). Re-scored.")
    except ValueError as e:
        flash(str(e))
    con.commit()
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


def _honest_rates(con, brief_rows):
    """Brief accuracy without the safety nets: first drafts, after rewrite, replacements, and human spot-checks."""
    model = [b for b in brief_rows if b["first_verdict"] is not None]  # briefs the language model actually wrote
    n = len(model)
    pct = lambda k: round(100 * k / n) if n else None  # noqa: E731
    first_ok = sum(b["first_verdict"] == "Accurate" for b in model)
    after_ok = sum(b["verdict"] == "Accurate" and not b["replaced"] for b in model)
    replaced = sum(b["replaced"] for b in model)
    # Human ratings count for every brief ever reviewed (rewriting briefs must not erase the spot-check history).
    customers = {b["CUSTOMER_NO"] for b in brief_rows}
    reviews = [r for r in con.execute("SELECT r.correct, r.useful, b.verdict, b.CUSTOMER_NO FROM brief_reviews r "
                                      "JOIN briefs b ON b.id = r.brief_id") if r["CUSTOMER_NO"] in customers]
    h = len(reviews)
    return {
        "model_n": n, "first_ok": first_ok, "first_pct": pct(first_ok), "after_ok": after_ok, "after_pct": pct(after_ok),
        "replaced": replaced, "replaced_pct": pct(replaced),
        "shown_n": len(brief_rows), "shown_ok": sum(b["verdict"] == "Accurate" for b in brief_rows),
        "human_n": h, "human_yes": sum(r["correct"] == "yes" for r in reviews),
        "human_partly": sum(r["correct"] == "partly" for r in reviews), "human_no": sum(r["correct"] == "no" for r in reviews),
        "human_pct": round(100 * sum(r["correct"] == "yes" for r in reviews) / h) if h else None,
        "useful_pct": round(100 * sum(r["useful"] for r in reviews) / h) if h else None,
        "missed": sum(r["verdict"] == "Accurate" and r["correct"] != "yes" for r in reviews),
    }


def _spot_sample(con, brief_rows, size=5):
    """Up to 5 briefs nobody has reviewed yet, a fresh random pick each day (the same all day, so it can be shared)."""
    import random
    reviewed = {r[0] for r in con.execute("SELECT brief_id FROM brief_reviews")}
    pool = [b for b in brief_rows if b["id"] not in reviewed]
    random.Random(date.today().isoformat()).shuffle(pool)
    return pool[:size]


@app.post("/briefs/<int:bid>/review")
@login_required("lead", "risk")
def brief_review(bid):
    con = db()
    if not con.execute("SELECT 1 FROM briefs WHERE id = ?", (bid,)).fetchone():
        abort(404)
    correct, useful = request.form.get("correct"), request.form.get("useful")
    if correct not in ("yes", "partly", "no") or useful not in ("1", "0"):
        abort(400)
    con.execute("INSERT INTO brief_reviews (brief_id, user_id, at, correct, useful, note) VALUES (?, ?, ?, ?, ?, ?)",
                (bid, g.user["id"], now(), correct, int(useful), request.form.get("note", "").strip()[:500]))
    audit(con, "spot-check brief", f"brief {bid}: correct={correct}, useful={useful}")
    con.commit()
    flash("Spot-check saved.")
    return redirect(url_for("settings", tab="eval", show="briefs") + "#spot")


@app.route("/eval")
@login_required()
def eval_page():
    """The Eval Agent lives in Settings -> Eval Agent; old links land there."""
    return redirect(url_for("settings", tab="eval", **({"show": request.args["show"]} if "show" in request.args else {})))


def _eval_context(con):
    show = request.args.get("show", "flagged")
    rows = _eval_rows(con)
    mine = {r["CUSTOMER_NO"] for r in rows}  # customers this user can see
    counts = {v: sum(1 for r in rows if r["verdict"] == v) for v in ("Agree", "Review", "Disagree")}
    if show == "flagged":
        rows = [r for r in rows if r["verdict"] != "Agree"]
    order = {"Disagree": 0, "Review": 1, "Agree": 2}
    rows.sort(key=lambda r: (order[r["verdict"]], scoring.TIERS.index(r["tier"]), -(r["p"] or 0)))
    # Briefs: the latest one per customer this user can see, worst first
    brief_rows = [b for b in con.execute(
        "SELECT * FROM briefs WHERE id IN (SELECT MAX(id) FROM briefs GROUP BY CUSTOMER_NO) ORDER BY score, at DESC")
        if b["CUSTOMER_NO"] in mine]
    brief_counts = {v: sum(1 for b in brief_rows if b["verdict"] == v) for v in ("Accurate", "Needs review", "Inaccurate")}
    honest = _honest_rates(con, brief_rows)
    spot = _spot_sample(con, brief_rows) if g.user["role"] in ("lead", "risk") else []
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
                jev_on=bool(evalagent.jev_key()), brief_rows=brief_rows, brief_counts=brief_counts, honest=honest, spot=spot,
                job=BRIEF_JOB, models=models, meta=meta, slm_on=briefs.available(), slm_name=briefs.MODEL_NAME)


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
                res = evalagent.ask_jev(evalagent.SAMPLE_STATE, key)
                ms = int((datetime.now() - start).total_seconds() * 1000)
                session["jev_test"] = {"ok": True, "ms": ms, "verdict": res["verdict"],
                                       "confidence": res["confidence"], "risk_score": res["risk_score"]}
                audit(con, "Jev connection test", f"ok in {ms} ms: {res['verdict']}")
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
    con, show = db(), request.args.get("show", "all")
    sql = ("SELECT a.*, c.CUSTOMER_NAME1, c.assigned_to, u.name AS handler FROM action_log a JOIN customers c ON c.CUSTOMER_NO = a.CUSTOMER_NO "
           "LEFT JOIN users u ON u.id = a.handled_by")
    args = ()
    if g.user["role"] == "collector":
        sql += " WHERE c.assigned_to = ?"
        args = (g.user["id"],)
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
               "human": lambda r: r["status"] in ("Awaiting human", "Handled"), "awaiting": lambda r: r["status"] == "Awaiting human"}
    if show in filters:
        rows = [r for r in rows if filters[show](r)]
    s = load_settings(con)
    preview = {w: len(awn_candidates(con, s, w)) for w in ("tomorrow", "week")} if g.user["role"] in ("lead", "risk") else {}
    return render_template("actions.html", rows=rows, stats=stats, show=show, mode=awn.mode(), preview=preview,
                           days_before=int(s["awn_days_before"]), outcomes=OUTCOMES)


@app.post("/actions/run")
@login_required("lead", "risk")
def actions_run():
    con = db()
    window = "week" if request.form.get("window") == "week" else "tomorrow"
    counts = run_awn(con, window)
    flash(f"Awn ({awn.mode()}) finished: " + (", ".join(f"{k.replace('_', ' ')} {v}" for k, v in counts.items())
                                              or "no customers to contact in this window") + ".")
    return redirect(url_for("actions_page"))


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
    con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action, plan_agreed, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (a["CUSTOMER_NO"], g.user["id"], now(), outcome, "Supportive call", int(outcome == "Reached - plan agreed"),
                 f"Call-back after Awn transfer: {note}"))
    audit(con, "Awn hand-off handled", f"{a['CUSTOMER_NO']}: {outcome}")
    con.commit()
    flash("Hand-off marked as handled and logged in the contact history.")
    return redirect(url_for("actions_page", show="awaiting"))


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
        flash("Awn connection removed: back to simulation mode.")
    else:
        abort(400)
    con.commit()
    return redirect(url_for("settings") + "#awn")


def run_retail(con, path):
    """Import a Retail DATA sheet, retrain the new-client model on it and score every financed client."""
    n, dates = retail.import_csv(con, path)
    meta = retail.train(con, RETAIL_MODEL_PATH)
    new, total = retail.score(con, RETAIL_MODEL_PATH)
    # The sheet's clients become Nabd's customers on every tab (the demo customers and their history go).
    con.executescript("PRAGMA foreign_keys = OFF;" + "".join(f"DROP TABLE IF EXISTS {t};" for t in DATA_TABLES if t != "settings")
                      + "PRAGMA foreign_keys = ON;")
    init_db(con)
    collectors = [r[0] for r in con.execute("SELECT id FROM users WHERE role = 'collector' AND username != 'awn' ORDER BY id")]
    retail.load_into_nabd(con, collectors)
    ew = retail.train_early_warning(con, MODEL_PATH)
    run_scoring(con)
    click.echo(f"Early-warning model on the portfolio: AUC {ew['deployed_oot']['auc']:.3f} on held-out clients "
               f"(benchmark {ew['candidates'][next(k for k in ew['candidates'] if k.startswith('Benchmark'))]['auc']:.3f}).")
    audit(con, "import retail data", f"{n:,} rows, report {', '.join(dates)}; new-client model AUC "
          f"{meta['test']['auc']:.3f} on {meta['test_year']} starts", user_id=g.user["id"] if g.get("user") else 0)
    con.commit()
    return n, dates, meta, new, total


@app.route("/calendar")
@login_required()
def due_calendar():
    """Due-date calendar (day / month / year): lenders due, amounts, loan types, resolved vs moved to collections."""
    con = db()
    report = retail.latest_report(con)
    rep = retail.parse_date(report) if report else date.today()
    own = " WHERE c.assigned_to = ?" if g.user["role"] == "collector" else ""
    loans = [x for x in (duecal.loan(p, rep, retail.parse_date) for p in con.execute(
        "SELECT p.*, c.CUSTOMER_NAME1, COALESCE(sc.override_tier, sc.tier) AS tier FROM products p "
        "JOIN customers c ON c.CUSTOMER_NO = p.CUSTOMER_NO LEFT JOIN scores sc ON sc.CUSTOMER_NO = p.CUSTOMER_NO" + own,
        (g.user["id"],) if own else ())) if x]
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
    n, dates, meta, new, total = run_retail(con, path)
    t = meta["test"]
    click.echo(f"Imported {n:,} rows (report {', '.join(dates)}). Learned from {meta['rows']:,} clients who started "
               f"{meta['train_years'][0]}-{meta['test_year']}; tested on {meta['test_year']} starts: AUC {t['auc']:.3f} "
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
    click.echo(f"Demo logins (new users only) saved to {users_file}")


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


@app.cli.command("briefs")
def briefs_cmd():
    """Write and check a brief for every High and Medium alert (run after the daily score)."""
    con = connect()
    s = load_settings(con)
    ids = [r["CUSTOMER_NO"] for r in con.execute(
        "SELECT CUSTOMER_NO FROM scores WHERE in_scope = 1 AND COALESCE(override_tier, tier) IN ('High', 'Medium') "
        "ORDER BY COALESCE(override_tier, tier) = 'High' DESC, probability DESC LIMIT ?", (BRIEF_BATCH,))]
    counts = {}
    for i, cid in enumerate(ids, 1):
        v = write_brief(con, cid, s)["verdict"]
        counts[v] = counts.get(v, 0) + 1
        con.commit()
        click.echo(f"{i}/{len(ids)} {cid}: {v}")
    audit(con, "write briefs", json.dumps(counts), user_id=0)
    con.commit()
    click.echo(f"Briefs: {counts}")


@app.cli.command("awn-run")
@click.option("--window", default="tomorrow", type=click.Choice(["tomorrow", "week"]))
def awn_run_cmd(window):
    """Daily Awn pass (schedule after `score`): AI calls, SMS reminders, hand-offs. Simulation until connected."""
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