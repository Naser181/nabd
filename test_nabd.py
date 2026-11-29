"""Self-check for Nabd. Run: python test_nabd.py  (uses a temporary database, never instance/nabd.db)."""
import os
import re
import tempfile
from datetime import date

tmp = tempfile.mkdtemp()
os.environ["NABD_DB"] = os.path.join(tmp, "test.db")
os.environ["NABD_SLM"] = os.path.join(tmp, "no-model.gguf")  # template briefs: fast, no model file needed

import scoring  # noqa: E402
from app import app, connect  # noqa: E402

S = scoring.default_settings()
TODAY = date(2026, 11, 18)


def month(**kw):
    m = dict(salary=1000, salary_day=25, inflows=1100, debits=950, min_balance=400, card_util=0.3,
             card_paid_ratio=1.0, card_paid_late=0, card_paid_from_od=0, card_cash_advance=0, od_days=0,
             cash_withdrawals=150, nsf_cheques=0, failed_debits=0, partial_payments=0, max_dpd=0, pay_lead_days=8,
             other_lender_payments=0, fixed_costs=400)
    m.update(kw)
    return m


LOAN = dict(SUB_TYPE="Personal Loans", JOD=-5000, instalment=200, due_day=25, NUMBER_OF_DUEDAY=0)
CARD = dict(SUB_TYPE="Cards", JOD=-800, instalment=None, due_day=10, NUMBER_OF_DUEDAY=0)

# 1. A stable customer triggers nothing and lands in Low.
stable = [month() for _ in range(6)]
r = scoring.score(stable, [LOAN, CARD], S, today=TODAY)
assert r["codes"] == [] and r["tier"] == "Low" and r["scenario"] is None, r

# 2. Missing salary (salary-transfer customer) forces High, in the "salary" scenario.
r = scoring.score(stable[:-1] + [month(salary=0, salary_day=None, inflows=100, min_balance=50)], [LOAN, CARD], S, today=TODAY)
assert "INC1" in r["codes"] and r["tier"] == "High" and r["scenario"] == "salary", r
assert r["reasons"][0] == "Salary not received this month", r
r = scoring.score(stable[:-1] + [month(salary=0, salary_day=None)], [LOAN], S, salary_transfer=False, today=TODAY)
assert "INC1" not in r["codes"], r

# 3. Salary later than usual (INC5): 3+ days after the usual day; 2 days late is not enough.
assert "INC5" in scoring.signals(stable[:-1] + [month(salary_day=28)], [LOAN], S)
assert "INC5" not in scoring.signals(stable[:-1] + [month(salary_day=27)], [LOAN], S)

# 4. Paying closer to the due date each month (PAY1), while still on time.
paying = stable[:2] + [month(pay_lead_days=d) for d in (10, 8, 5, 2)]
assert "PAY1" in scoring.signals(paying, [LOAN], S)
assert "PAY1" not in scoring.signals(stable[:2] + [month(pay_lead_days=d) for d in (10, 8, 8, 2)], [LOAN], S)

# 5. Card deterioration: shrinking payments, late/overdraft-funded, near limit -> card scenario.
card_hist = stable[:3] + [month(card_util=0.92, card_paid_ratio=0.8, card_paid_late=1),
                          month(card_util=0.95, card_paid_ratio=0.5, card_paid_from_od=1),
                          month(card_util=0.97, card_paid_ratio=0.2)]
r = scoring.score(card_hist, [LOAN, CARD], S, today=TODAY)
assert {"CCP1", "CCP2", "CRD1"} <= set(r["codes"]) and r["tier"] in ("High", "Medium"), r
assert r["scenario"] == "card", r

# 6. Returned cheque and statement signals.
r = scoring.score(stable[:4] + [month(debits=1200), month(debits=1300, nsf_cheques=1, other_lender_payments=150,
                                                          cash_withdrawals=400)], [LOAN], S, today=TODAY)
assert {"RC1", "STM1", "STM2", "STM3"} <= set(r["codes"]) and r["scenario"] == "bounced", r

# 7. Any overdue payment (even 1 day) = collection phase: out of Nabd's scope.
r = scoring.score(stable, [dict(LOAN, NUMBER_OF_DUEDAY=1)], S, today=TODAY)
assert not r["in_scope"] and r["tier"] is None, r

# 8. Tiers, priority order, next payment date and amount.
assert [scoring.tier_for(p, S) for p in (0.5, 0.2, 0.1, 0.01)] == ["High", "Medium", "Watch", "Low"]
a = dict(tier="High", next_due=date(2026, 11, 20), balance=100)
b = dict(tier="High", next_due=date(2026, 11, 30), balance=9000)
c = dict(tier="Medium", next_due=date(2026, 11, 19), balance=9000)
assert sorted([c, b, a], key=lambda x: scoring.priority_key(x, TODAY)) == [a, b, c]
assert scoring.next_payment([LOAN, CARD], TODAY, S) == (date(2026, 11, 25), 200)
assert scoring.status_for(None) == "New" and scoring.status_for("Referred to team lead") == "Escalated"
assert all(code in scoring.SIGNAL_SCENARIO for code in scoring.SIGNALS), "every signal needs a scenario"

# 9. ML features: one value per feature, own-pattern comparisons, and a deployed probability overrides the rules.
f = dict(zip(scoring.FEATURES, scoring.features(stable[:-1] + [month(salary=0, salary_day=None)], [LOAN], S)))
assert len(f) == len(scoring.FEATURES) and f["salary_missing"] == 1.0 and f["salary_ratio"] == 0.0, f
assert dict(zip(scoring.FEATURES, scoring.features(stable, [LOAN], S)))["balance_cover"] == 2.0
r = scoring.score(stable, [LOAN], S, today=TODAY, p_model=0.5)
assert r["tier"] == "High" and r["probability"] == 0.5 and r["p_rule"] < 0.07, r

# 10. Eval Agent local check, and the Jev payload carries no identifiers.
import evalagent  # noqa: E402
assert evalagent.local_check("High", 0.5, 0.02, [], None, S)[0] == "Disagree"           # 2+ levels apart
assert evalagent.local_check("Low", 0.03, 0.05, ["RC1"], None, S)[0] == "Review"        # strong sign, low level
assert evalagent.local_check("Medium", 0.2, 0.18, ["INC5"], None, S) == ("Agree", [])
state = evalagent.jev_state("High", 0.5, 0.2, ["RC1"], scoring.features(stable, [LOAN], S))
assert "CUST" not in str(state) and state["changes_detected"] == ["Returned cheque"], state


class FakeResp:
    def __init__(self, body): self.body = body
    def read(self): return self.body
    def __enter__(self): return self
    def __exit__(self, *a): return False


sent = {}
def fake_urlopen(req, timeout):  # noqa: E302
    sent.update(url=req.full_url, auth=req.headers["Authorization"], body=req.data)
    return FakeResp(b'{"answers": {"decision_check": {"type": "choice", "choice": "right", "confidence": 0.9},'
                    b' "risk_level": {"type": "score", "score": 3.1}}}')


evalagent.urllib.request.urlopen, real_urlopen = fake_urlopen, evalagent.urllib.request.urlopen
assert evalagent.ask_jev(state, "test-key") == {"verdict": "right", "confidence": 0.9, "risk_score": 3.1}
assert sent["url"] == "https://api.typesafe.ai/v1/systemone" and sent["auth"] == "Bearer test-key"
evalagent.urllib.request.urlopen = real_urlopen

# 11. Brief accuracy check: catches invented numbers, wrong level, unknown topics, forbidden wording, omissions.
BF = {"tier": "Medium", "chance_pct": 21, "changes": ["Paying only the card minimum", "Credit card close to its limit"],
      "scenario": "Card under pressure", "forecasts": [], "next_amount": 54, "next_due": "02 December",
      "days_left": 14, "first_step": "Call or send an SMS before the card due date"}
good = ("This customer is still up to date, but they are paying only the card minimum and the card is close to its "
        "limit. Nabd rates them Medium risk, with a 21% chance of missing a payment in the next 60 days. Their next "
        "payment of 54 JOD is due on 02 December, in 14 days. Recommended first step: call or send an SMS before the card due date.")
assert evalagent.check_brief(good, BF)["verdict"] == "Accurate"
r = evalagent.check_brief("The customer has missed their next payment. Medium risk, 21%. 54 JOD on 02 December. "
                          "Call or send an SMS before the card due date.", BF)
assert r["verdict"] == "Inaccurate" and any("already missed" in i for i in r["issues"]), r
r = evalagent.check_brief("High risk, 35% chance. Their salary was cut and a cheque bounced. They may default.", BF)
assert r["score"] == 0 and {"Number not in the facts: 35", "Wrong risk level: says High, facts say Medium",
                            "Forbidden wording: says 'default'"} <= set(r["issues"]), r
r = evalagent.check_brief("This customer is up to date. 54 JOD is due on 02 December. Call or send an SMS before the card due date.", BF)
assert r["verdict"] == "Needs review" and "Leaves out the risk level" in r["issues"], r
r = evalagent.check_brief(good.replace(" Recommended first step: call or send an SMS before the card due date.", ""), BF)
assert r["verdict"] == "Needs review", r            # strict: one missing essential is no longer 'Accurate'
r = evalagent.check_brief(good + " A cheque bounced.", BF)
assert r["verdict"] == "Inaccurate", r              # strict: one unsupported topic is Inaccurate, whatever the score
r = evalagent.check_brief("This customer is still up to date, but they are now missing a payment. " + good.split(". ", 1)[1], BF)
assert any("already missed" in i for i in r["issues"]), r                              # 'are now missing a payment'
assert not any("already missed" in i for i in evalagent.check_brief(good, BF)["issues"])  # 'chance of missing' is fine
import briefs  # noqa: E402
assert evalagent.check_brief(briefs.template_brief(BF), BF)["verdict"] == "Accurate"   # the fallback passes its own check
assert "(in 1 day)" in briefs.fixed_facts(dict(BF, days_left=1))

# 12. End to end: seed synthetic data, sign in, use every page, check role limits.
runner = app.test_cli_runner()
out = runner.invoke(args=["seed", "--customers", "250"])
assert out.exit_code == 0, out.output
assert "Trained" in out.output and os.path.exists(os.path.join(tmp, "model.joblib")), out.output
creds = {}
with open(os.path.join(tmp, "demo_users.txt")) as f:
    for line in f:
        u, _role, pw = line.strip().split("\t")
        creds[u] = pw


def client_for(username):
    cl = app.test_client()
    page = cl.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    resp = cl.post("/login", data={"username": username, "password": creds[username], "csrf": token})
    assert resp.status_code == 302, (username, resp.status_code)
    page = cl.get("/").get_data(as_text=True)  # sign-in resets the session, so take the new form token
    return cl, re.search(r'name="csrf" value="([^"]+)"', page).group(1)


con = connect()
assert con.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 250
assert con.execute("SELECT COUNT(*) FROM scores WHERE in_scope = 1 AND model = 'Rule scorecard'").fetchone()[0] == 0
import json as _json  # noqa: E402
probs = _json.loads(con.execute("SELECT scenario_probs FROM scores WHERE in_scope = 1 LIMIT 1").fetchone()[0])
assert probs and set(probs) <= set(scoring.SCENARIOS) and all(0 <= v <= 1 for v in probs.values()), probs
counts = dict(con.execute("SELECT COALESCE(tier, 'Late'), COUNT(*) FROM scores GROUP BY tier").fetchall())
assert counts.get("High", 0) > 0 and counts.get("Low", 0) > 0 and counts.get("Late", 0) > 0, counts
assert con.execute("SELECT COUNT(*) FROM scores sc JOIN products p ON p.CUSTOMER_NO = sc.CUSTOMER_NO "
                   "WHERE sc.in_scope = 1 AND p.NUMBER_OF_DUEDAY > 0").fetchone()[0] == 0, "late customers must be out of scope"

coll, tok = client_for("collector1")
assert "Work these first" in coll.get("/").get_data(as_text=True)
assert coll.get("/playbook").status_code == 404                   # Playbook tab removed
nav = coll.get("/").get_data(as_text=True)
assert "Playbook" not in nav and ">Model<" not in nav
page = coll.get("/alerts?tiers=all").get_data(as_text=True)
mine = set(re.findall(r"/customer/(\d{9})\b", page))
assert mine, "collector sees no customers"
high = con.execute("SELECT sc.CUSTOMER_NO FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO "
                   "JOIN users u ON u.id = c.assigned_to WHERE u.username = 'collector1' AND sc.tier = 'High' "
                   "LIMIT 1").fetchone()[0]
assert "Scenario:" in coll.get(f"/customer/{high}").get_data(as_text=True)
other = con.execute("SELECT c.CUSTOMER_NO FROM customers c JOIN users u ON u.id = c.assigned_to "
                    "WHERE u.username = 'collector2' LIMIT 1").fetchone()[0]
assert coll.get(f"/customer/{other}").status_code == 403          # only assigned customers
assert coll.get("/settings?tab=model").status_code == 403         # collectors: Settings holds the Eval Agent only
assert "Model settings" not in coll.get("/settings", follow_redirects=True).get_data(as_text=True)
assert "Model settings" in client_for("risk1")[0].get("/settings").get_data(as_text=True)   # the real page has it
assert coll.post(f"/customer/{high}/contact", data={"outcome": "No answer", "action": "Supportive call"}).status_code == 400  # CSRF
resp = coll.post(f"/customer/{high}/contact", data={"csrf": tok, "outcome": "Referred to team lead",
                                                    "action": "Referred to team lead", "notes": "test"})
assert resp.status_code == 302
assert high in coll.get("/alerts?tiers=escalated").get_data(as_text=True)
resp = coll.post(f"/customer/{high}/override", data={"csrf": tok, "tier": "Watch", "reason": "Employer delayed all salaries"})
assert resp.status_code == 302
assert con.execute("SELECT override_tier FROM scores WHERE CUSTOMER_NO = ?", (high,)).fetchone()[0] == "Watch"

# Eval Agent lives in Settings -> Eval Agent: every role; collectors get only that sub-tab.
assert coll.get("/eval?show=briefs").headers["Location"].endswith("/settings?tab=eval&show=briefs")
assert coll.get("/settings").headers["Location"].endswith("/settings?tab=eval")
assert coll.get("/settings?tab=audit").status_code == 403 and coll.post("/settings", data={"csrf": tok}).status_code == 403
page = coll.get("/settings?tab=eval").get_data(as_text=True)
assert "Is each output right?" in page and "tip-eval_page" not in page and ">Model</a>" not in page
assert coll.get("/settings?tab=eval").status_code == 200 and coll.get("/model").status_code == 403
assert coll.get("/settings?tab=model").status_code == 403

# Records in the Retail DATA sheet's format: field names, codes, m/d/yyyy dates, financing signed negative.
page = coll.get(f"/customer/{high}").get_data(as_text=True)
name, mobile = con.execute("SELECT CUSTOMER_NAME1, mobile FROM customers WHERE CUSTOMER_NO = ?", (high,)).fetchone()
assert "Customer Position" in page and name in page and "Visa Electron" in page and "Total deposits" in page
assert all(h in page for h in ("CUSTOMER_NO", "CUSTOMER_NAME1", "RM_DESC", "BRANCH_NAME", "CIF_STATUS", "SUB_TYPE",
                               "GL_DESC", "AMOUNT_DISBURSED_LCY", "NUMBER_OF_DUEDAY", "START_DATE", "MATURITY_DATE"))
assert page.index("Facilities") < page.index("Customer Position") < page.index("Last 12 months")
assert all(len(c) == 9 and c.isdigit() for (c,) in con.execute("SELECT CUSTOMER_NO FROM customers"))
assert {r[0] for r in con.execute("SELECT DISTINCT CIF_STATUS FROM customers")} <= {"NORM", "WACH", "SUBS", "DOUB", "LOSS", "WROF"}
assert {r[0] for r in con.execute("SELECT DISTINCT NATIONALITY FROM customers")} <= {"JO", "IQ", "PS", "SY", "EG", "LB"}
import retail  # noqa: E402
assert all(retail.parse_date(d) for (d,) in con.execute("SELECT START_DATE FROM products"))  # sheet format, readable
assert con.execute("SELECT COUNT(*) FROM products WHERE JOD > 0").fetchone()[0] == 0          # owed: negative, like the sheet
assert all(m.startswith("+962 70 ") for (m,) in con.execute("SELECT mobile FROM customers"))
assert con.execute("SELECT COUNT(*) FROM accounts WHERE type = 'current'").fetchone()[0] == 250   # one main account each
assert con.execute("SELECT COUNT(*) FROM products WHERE SUB_TYPE IN ('Personal Loans', 'Car Loans', 'Housing Loans') "
                   "AND (AMOUNT_DISBURSED_LCY IS NULL OR AMOUNT_DISBURSED_LCY < -JOD)").fetchone()[0] == 0  # disbursed >= outstanding
assert "disbursed" in page or "AMOUNT_DISBURSED_LCY 0" not in page
import seed as _seed  # noqa: E402
assert all(c["CUSTOMER_NO"] not in {"999000001", "999000002"}
           for c in _seed.generate(n=3, months=6, taken={"999000001", "999000002"})[0])  # real numbers are skipped

# Case briefs: written, checked by the Eval Agent, stored; collectors can't start the batch job.
assert coll.post(f"/customer/{high}/brief", data={"csrf": tok}).status_code == 302
b = con.execute("SELECT generator, verdict, score, facts FROM briefs WHERE CUSTOMER_NO = ?", (high,)).fetchone()
assert b and b[0].startswith("Template") and b[1] == "Accurate" and b[2] == 100, b
assert "Case brief" in coll.get(f"/customer/{high}").get_data(as_text=True)
assert "Scenario forecasts" in coll.get(f"/customer/{high}").get_data(as_text=True)
assert coll.post("/briefs/run", data={"csrf": tok}).status_code == 403

# Customer search on the home page by CUSTOMER_NO, own customers only for collectors.
assert 'role="search"' in coll.get("/").get_data(as_text=True)
resp = coll.get(f"/search?q={high}")
assert resp.status_code == 302 and resp.headers["Location"].endswith(f"/customer/{high}")   # exact: straight there
assert "No customer matches" in coll.get(f"/search?q={other}").get_data(as_text=True)     # not theirs: not found
page = coll.get("/search?q=9990").get_data(as_text=True)
assert "match" in page and other not in page                                               # partial: own only
assert "No customer matches" in coll.get("/search?q=zzz").get_data(as_text=True)
assert coll.post(f"/eval/{high}/jev", data={"csrf": tok}).status_code == 403   # collectors can't call Jev

risk, tok = client_for("risk1")
assert risk.get("/monitoring").status_code == 200
resp = risk.get("/audit")                                          # old link: redirects to Settings -> Audit
assert resp.status_code == 302 and resp.headers["Location"].endswith("/settings?tab=audit")
page = risk.get("/settings?tab=audit").get_data(as_text=True)
assert "Audit log" in page and "<td>login</td>" in page and "<td>log contact</td>" in page   # audit rows
assert ">Audit<" not in page.split("</header>")[0]                # no Audit top tab
assert coll.get("/settings?tab=audit").status_code == 403 and coll.get("/audit").status_code == 403
resp = risk.get("/model")                                          # old link: redirects to Settings -> Model
assert resp.status_code == 302 and resp.headers["Location"].endswith("/settings?tab=model")
page = risk.get("/settings?tab=model").get_data(as_text=True)
assert "Models compared" in page and 'class="tab on"' in page and ">Model<" in page   # Settings top tab highlighted
nav = page.split("</header>")[0]
assert ">Model<" not in nav and "Playbook" not in nav             # no Model or Playbook top tab
page = risk.get("/insights").get_data(as_text=True)
assert "Conclusions" in page and "Decisions needed" in page and page.count("<svg class=\"chart\"") >= 5, "insights"
assert page.count("Show as table") == page.count("<svg class=\"chart\""), "every chart has a table view"
assert coll.get("/insights").status_code == 403
assert "Is each output right?" in risk.get("/settings?tab=eval&show=all").get_data(as_text=True)
page = risk.get("/settings?tab=eval&show=models").get_data(as_text=True)
assert "Missed payment (main model)" in page and "Salary late or missing" in page, "model accuracy"
import time  # noqa: E402
from app import BRIEF_JOB  # noqa: E402
assert risk.post("/briefs/run", data={"csrf": tok}).status_code == 302
for _ in range(120):
    if not BRIEF_JOB["running"]:
        break
    time.sleep(0.25)
n_alerts = con.execute("SELECT COUNT(*) FROM scores WHERE in_scope = 1 AND COALESCE(override_tier, tier) IN ('High', 'Medium')").fetchone()[0]
assert BRIEF_JOB["done"] == n_alerts and not BRIEF_JOB["error"], BRIEF_JOB
page = risk.get("/settings?tab=eval&show=briefs").get_data(as_text=True)
assert "Honest accuracy" in page and "Today's spot-check" in page, "honest rates + spot-check"

# Honest rates: a known history of model-written briefs gives known numbers.
from app import _honest_rates  # noqa: E402
ids = [r[0] for r in con.execute("SELECT CUSTOMER_NO FROM scores WHERE in_scope = 1 LIMIT 4")]
hist = [("Accurate", "Accurate", 0), ("Needs review", "Accurate", 0), ("Inaccurate", "Inaccurate", 0), ("Inaccurate", "Accurate", 1)]
for cid, (first, final, repl) in zip(ids, hist):
    con.execute("INSERT INTO briefs (CUSTOMER_NO, at, generator, text, facts, ms, score, verdict, issues, first_score, "
                "first_verdict, attempts, replaced) VALUES (?, '2099-01-01', 'Qwen', 't', '{}', 1, 100, ?, '[]', 50, ?, 2, ?)",
                (cid, final, first, repl))
con.commit()
latest = con.execute("SELECT * FROM briefs WHERE id IN (SELECT MAX(id) FROM briefs GROUP BY CUSTOMER_NO) AND CUSTOMER_NO IN (?,?,?,?)", ids).fetchall()
hr = _honest_rates(con, latest)
assert (hr["model_n"], hr["first_ok"], hr["after_ok"], hr["replaced"], hr["shown_ok"]) == (4, 1, 2, 1, 3), hr

# Spot-check: leads and credit risk rate briefs; collectors can't; bad input refused; a missed error is counted.
bid = con.execute("SELECT id FROM briefs WHERE CUSTOMER_NO = ? ORDER BY id DESC LIMIT 1", (ids[1],)).fetchone()[0]
ctok = re.search(r'name="csrf" value="([^"]+)"', coll.get("/").get_data(as_text=True)).group(1)
assert coll.post(f"/briefs/{bid}/review", data={"csrf": ctok, "correct": "yes", "useful": "1"}).status_code == 403
assert risk.post(f"/briefs/{bid}/review", data={"csrf": tok, "correct": "maybe", "useful": "1"}).status_code == 400
assert risk.post(f"/briefs/{bid}/review", data={"csrf": tok, "correct": "no", "useful": "0", "note": "wrong scenario"}).status_code == 302
hr = _honest_rates(con, latest)
assert (hr["human_n"], hr["human_pct"], hr["missed"]) == (1, 0, 1), hr     # checker said Accurate, a person said No
assert str(bid) not in [str(b["id"]) for b in __import__("app")._spot_sample(con, latest)]   # reviewed: out of the sample
os.environ.pop("TYPESAFE_API_KEY", None)
risk.post(f"/eval/{high}/jev", data={"csrf": tok})                       # no key: nothing is sent
assert con.execute("SELECT COUNT(*) FROM jev_reviews").fetchone()[0] == 0
os.environ["TYPESAFE_API_KEY"] = "test-key"
evalagent.ask_jev, real_ask = (lambda st, key: {"verdict": "too_low", "confidence": 0.7, "risk_score": 3.0}), evalagent.ask_jev
risk.post(f"/eval/{high}/jev", data={"csrf": tok})
evalagent.ask_jev = real_ask
os.environ.pop("TYPESAFE_API_KEY")
row = con.execute("SELECT verdict, sent FROM jev_reviews WHERE CUSTOMER_NO = ?", (high,)).fetchone()
assert row[0] == "too_low" and high not in row[1], row

# Awn: simulation is deterministic and bilingual; the live connector calls the right endpoint with the key.
import awn  # noqa: E402
ctx = {"customer_ref": "999009999", "name": "Lina", "phone": "+962 70 111 2222", "language": "ar", "product": "loan",
       "amount": "120", "due": "2026-12-01", "scenario": "salary", "funds_ok": False, "options": []}
assert awn.mode() == "simulation" and awn.place_call(ctx) == awn.place_call(ctx)
sms = awn.send_sms(ctx)
assert "120 JOD" in sms["text"] and "دينار" in sms["text"] and sms["mode"] == "simulation"
awn.save_config("https://awn.test.internal", "awn-test-key-123456")
calls = {}
def fake_awn(req, timeout):  # noqa: E302
    calls.update(url=req.full_url, auth=req.headers["Authorization"], body=_json.loads(req.data))
    return FakeResp(b'{"call_id": "C-1", "status": "completed", "outcome": "promise_to_pay", "summary": "Will pay tomorrow",'
                    b' "resolution": "Confirmed", "intent": "will_pay", "transcript": [["Awn", "Hello"]]}')
awn.urllib.request.urlopen = fake_awn
r = awn.place_call(ctx)
awn.urllib.request.urlopen = real_urlopen
assert calls["url"] == "https://awn.test.internal/v1/calls" and calls["auth"] == "Bearer awn-test-key-123456"
assert "Bank al Etihad's virtual assistant" in calls["body"]["opening"] and r["outcome"] == "promise_to_pay" and r["mode"] == "live"
awn.clear_config()
assert awn.mode() == "simulation"

# Action Log: a run logs actions + contacts, never acts twice for the same instalment, respects roles.
before = con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0]
assert risk.post("/actions/run", data={"csrf": tok, "window": "week"}).status_code == 302
acts = con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0] - before
assert acts > 0, "Awn found nobody to act on in the next 7 days"
awn_id = con.execute("SELECT id FROM users WHERE username = 'awn'").fetchone()[0]
assert con.execute("SELECT COUNT(*) FROM contacts WHERE user_id = ?", (awn_id,)).fetchone()[0] >= acts
assert con.execute("SELECT COUNT(*) FROM action_log a JOIN scores s ON s.CUSTOMER_NO = a.CUSTOMER_NO "
                   "WHERE s.in_scope = 1 AND a.channel = 'call' AND COALESCE(s.override_tier, s.tier) != 'High'").fetchone()[0] == 0
risk.post("/actions/run", data={"csrf": tok, "window": "week"})
assert con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0] - before == acts       # no double action
assert "Action Log" in risk.get("/actions").get_data(as_text=True)
assert coll.post("/actions/run", data={"csrf": ctok, "window": "week"}).status_code == 403
cl_page = coll.get("/actions").get_data(as_text=True)
others = [r[0] for r in con.execute("SELECT a.CUSTOMER_NO FROM action_log a JOIN customers c ON c.CUSTOMER_NO = a.CUSTOMER_NO "
                                    "JOIN users u ON u.id = c.assigned_to WHERE u.username != 'collector1'")]
assert not any(f">{o}<" in cl_page for o in others)                                       # own customers only
anon = app.test_client()                                                                   # the Awn account can't sign in
atok = re.search(r'name="csrf" value="([^"]+)"', anon.get("/login").get_data(as_text=True)).group(1)
for pw in ("disabled", "", "awn"):
    assert anon.post("/login", data={"username": "awn", "password": pw, "csrf": atok}).status_code == 200  # re-shown, not 302
risk.post("/settings/awn", data={"csrf": tok, "action": "save", "url": "http://not-https", "api_key": "abcdefghijkl"})
assert awn.mode() == "simulation"                                                          # http:// refused

# ROI: the arithmetic is consistent, the waterfall lands on the net, scenarios are ordered, collectors don't see it.
import roi as _roi  # noqa: E402
from app import load_settings  # noqa: E402
st = load_settings(con)
R = _roi.compute(con, st)
assert abs(R["net"] - (R["total_benefit"] - R["total_cost"])) < 1e-6 and abs(R["roi"] - R["net"] / R["total_cost"]) < 1e-9
assert abs(R["total_benefit"] - sum(R["benefits"].values())) < 1e-6 and abs(R["total_cost"] - sum(R["costs"].values())) < 1e-6
assert abs(_roi.waterfall(R)["bars"][-1]["value"] - R["net"]) < 1e-6
assert _roi.compute(con, st, 0.5)["roi"] < R["roi"] < _roi.compute(con, st, 1.25)["roi"]
assert R["roi_ops"] < R["roi"]                                                           # credit-loss benefit adds on top
page = risk.get("/").get_data(as_text=True)
assert "Return on investment" in page and page.count('<svg class="chart"') >= 2 and "How this is calculated" in page
assert "Return on investment" not in coll.get("/").get_data(as_text=True)

# Jev connection panel: save (validated, never shown back), test, use, remove.
KEY = "tsk-demo-ABCDEFGH1234"
key_file = os.path.join(tmp, "jev_key")
risk.post("/eval/jev-connection", data={"csrf": tok, "action": "save", "api_key": "has space"})
assert not os.path.exists(key_file)                                        # invalid key rejected
risk.post("/eval/jev-connection", data={"csrf": tok, "action": "save", "api_key": KEY})
assert open(key_file).read() == KEY and evalagent.jev_key() == KEY
page = risk.get("/settings").get_data(as_text=True)
assert "jev-panel" not in risk.get("/settings?tab=eval").get_data(as_text=True)               # moved to Settings
assert "Connected" in page and "1234" in page and KEY not in page          # masked, never the full key
assert KEY not in str(con.execute("SELECT * FROM audit").fetchall())       # not in the audit log either
evalagent.ask_jev = lambda st, key: {"verdict": "right", "confidence": 0.8, "risk_score": 3.2} if key == KEY else 1 / 0
risk.post("/eval/jev-connection", data={"csrf": tok, "action": "test"})
assert "Jev answered in" in risk.get("/settings").get_data(as_text=True)
risk.post(f"/eval/{high}/jev", data={"csrf": tok})                         # saved key works per customer
assert con.execute("SELECT COUNT(*) FROM jev_reviews").fetchone()[0] == 2


def failing(st, key):
    raise RuntimeError("Jev returned HTTP 401: invalid key")


evalagent.ask_jev = failing
risk.post("/eval/jev-connection", data={"csrf": tok, "action": "test"})
assert "Test failed." in risk.get("/settings").get_data(as_text=True)
evalagent.ask_jev = real_ask
risk.post("/eval/jev-connection", data={"csrf": tok, "action": "clear"})
assert not os.path.exists(key_file) and evalagent.jev_key() is None
form = {k: str(v) for k, v in S.items()}
form.update(csrf=tok, tier_high="0.1", tier_medium="0.2")  # invalid order -> rejected
risk.post("/settings", data=form)
assert con.execute("SELECT value FROM settings WHERE key = 'tier_high'").fetchone()[0] == S["tier_high"]
form.update(tier_high="0.35", tier_medium="0.15")
risk.post("/settings", data=form)
assert con.execute("SELECT value FROM settings WHERE key = 'tier_high'").fetchone()[0] == 0.35
assert risk.post("/rescore", data={"csrf": tok}).status_code == 302

lead, tok = client_for("lead1")
assert lead.post("/settings", data=dict(form, csrf=tok)).status_code == 403  # leads can view, not change
assert lead.get("/settings?tab=audit").status_code == 403 and lead.get("/audit").status_code == 403  # audit: risk only
assert "tab=audit" not in lead.get("/settings").get_data(as_text=True)            # no Audit sub-tab for leads
assert lead.post("/eval/jev-connection", data={"csrf": tok, "action": "save", "api_key": KEY}).status_code == 403
waiting = con.execute("SELECT id, CUSTOMER_NO FROM action_log WHERE status = 'Awaiting human' LIMIT 1").fetchone()
if waiting:  # a team lead closes an Awn hand-off: status Handled + a contact in the history
    assert lead.post(f"/actions/{waiting[0]}/handled", data={"csrf": tok, "outcome": "Reached - plan agreed",
                                                             "note": "Due date moved"}).status_code == 302
    assert con.execute("SELECT status FROM action_log WHERE id = ?", (waiting[0],)).fetchone()[0] == "Handled"
assert "jev-panel" not in lead.get("/settings").get_data(as_text=True)          # panel is credit risk only

# 20. Retail DATA sheet: dates, import with the sheet's own fields, new-client model, pages, search, roles.
import csv as _csv, random as _random, retail  # noqa: E401, E402
from datetime import date as _d  # noqa: E402
serial = str((_d(2024, 5, 3) - _d(1899, 12, 30)).days)  # Excel's misreading of 3/5/2024 as 3 May
assert retail.parse_date(serial) == _d(2024, 3, 5) and retail.parse_date("3/25/2024") == _d(2024, 3, 25)
assert retail.parse_date("") is None and retail.parse_date("13/45/2024") is None and retail.sheet_date(_d(2024, 3, 5)) == "3/5/2024"
rnd, path = _random.Random(1), os.path.join(tmp, "retail.csv")
with open(path, "w", newline="", encoding="utf-8") as f:
    w = _csv.DictWriter(f, retail.COLUMNS)
    w.writeheader()
    for i in range(3000):  # synthetic rows only; longer tenors fall behind more often
        start = _d(rnd.choice([2021, 2022, 2023, 2024, 2025]), rnd.randint(1, 12), rnd.randint(13, 28))
        tenor = rnd.choice([12, 36, 60, 96])
        w.writerow({c: "" for c in retail.COLUMNS} | {
            "REPORT_DATE": "12/31/2025", "ACCOUNT": f"A{i:06d}", "CUSTOMER_NO": f"{100000000 + i}",
            "SUB_TYPE": rnd.choice(["Personal Loans", "Car Loans", "Overdrawn"]), "GL": rnd.choice(["1", "2"]),
            "BRANCH_CODE": rnd.choice(["001", "002", "003"]), "CCY": "JOD", "RESIDENT": "R", "GENDER": rnd.choice("MF"),
            "NATIONALITY": "JO", "START_DATE": retail.sheet_date(start),
            "MATURITY_DATE": retail.sheet_date(_d(start.year + tenor // 12, start.month, start.day)),
            "AMOUNT_DISBURSED_LCY": str(rnd.randint(1000, 30000)), "DEBIT_INTEREST_RATE": "8.5",
            "JOD": str(-rnd.randint(500, 20000)), "CIF_STATUS": "NORM", "CUSTOMER_NAME1": f"Test Client {i}",
            "RM_DESC": "TESTRM", "BRANCH_NAME": "Test Branch",
            "OVERDUE_PRINCIPAL_LCY": "120" if i % 50 == 0 else "",
            "NUMBER_OF_DUEDAY": str(45 if rnd.random() < tenor / 400 else 12 if rnd.random() < tenor / 600 + 0.03 else 0)})
out = runner.invoke(args=["import-retail", path])
assert out.exit_code == 0 and "Imported 3,000 rows" in out.output, out.output
assert con.execute('SELECT COUNT(*) FROM retail_accounts WHERE "CUSTOMER_NO" = ?', ("100000005",)).fetchone()[0] == 1
assert con.execute("SELECT COUNT(*) FROM retail_scores WHERE is_new = 1").fetchone()[0] > 0
assert not con.execute('SELECT 1 FROM retail_scores s JOIN retail_accounts a USING ("REPORT_DATE", "ACCOUNT") '
                       'WHERE a."SUB_TYPE" = \'Overdrawn\'').fetchone()  # no instalments: not scored
resp = lead.get("/new-clients?band=Medium")                     # old tab: now Insights -> New lenders
assert resp.status_code == 302 and resp.headers["Location"].endswith("/insights?band=Medium#new-lenders")
page = lead.get("/insights").get_data(as_text=True)
assert 'id="new-lenders"' in page and "New lenders" in page and page.index('id="portfolio"') < page.index('id="new-lenders"')
assert "tip-new_clients" not in page                                    # no New clients top tab any more
assert "new clients in the last 12 months" in page and "Fairness check" in page, page[:300]
assert "Ready to act on?" in page and page.count('class="gate ') == 6 and "seg seg-high" in page and "db-" in page
assert "What the data says" not in page and "Read with care" not in page              # boxes replaced by diagrams
cno = con.execute("SELECT \"CUSTOMER_NO\" FROM retail_scores WHERE is_new = 1 LIMIT 1").fetchone()[0]
page = lead.get(f"/retail/{cno}").get_data(as_text=True)
assert all(c in page for c in ("CUSTOMER_NO", "AMOUNT_DISBURSED_LCY", "Fairness check only")), page[:300]
col, _ = client_for("collector1")
assert col.get("/new-clients").status_code == 403 and col.get(f"/retail/{cno}").status_code == 403

# 21. The sheet's clients are Nabd's customers on every tab, scored from the sheet only (nothing invented).
assert con.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 3000
assert con.execute("SELECT COUNT(*) FROM customer_month").fetchone()[0] == 0          # no invented behaviour
assert con.execute("SELECT COUNT(*) FROM customers WHERE mobile IS NOT NULL").fetchone()[0] == 0
assert con.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 3000
row = con.execute("SELECT * FROM products WHERE ACCOUNT = 'A000050'").fetchone()
assert row["OVERDUE_PRINCIPAL_LCY"] == 120 and retail.parse_date(row["START_DATE"]), dict(row)
sc = con.execute("SELECT * FROM scores WHERE CUSTOMER_NO = '100000050'").fetchone()
if row["NUMBER_OF_DUEDAY"] == 0 and row["SUB_TYPE"] != "Overdrawn":
    assert sc["tier"] == "High" and "OVD1" in sc["codes"] and sc["next_amount"] == 120, dict(sc)   # unpaid today: High
assert "Retail DATA" in con.execute("SELECT model FROM scores WHERE in_scope = 1 LIMIT 1").fetchone()[0]
assert not con.execute("SELECT 1 FROM scores WHERE in_scope = 1 AND CUSTOMER_NO IN "
                       "(SELECT CUSTOMER_NO FROM products WHERE NUMBER_OF_DUEDAY > 0)").fetchone()  # late: collections
for page in ("/", "/alerts", "/alerts?tiers=all", "/settings?tab=eval", "/insights", "/settings?tab=model", "/monitoring", "/actions"):
    resp = lead.get(page)
    assert resp.status_code == 200, (page, resp.status_code)
assert 'class="banner"' not in lead.get("/").get_data(as_text=True)                       # banner removed
# AI prediction on the alerts: per-client reasons (occlusion), shown on the list and the customer page
why = [(r[0], _json.loads(r[1])) for r in con.execute("SELECT CUSTOMER_NO, ai_reasons FROM scores WHERE ai_reasons IS NOT NULL")]
assert why and all(1 <= len(w) <= 3 and all(a["pts"] > 0 and a["input"] and a["value"] for a in w) for _, w in why), why[:2]
assert all(w[0]["pts"] >= w[-1]["pts"] for _, w in why)                                   # strongest push first
low = con.execute("SELECT COUNT(*) FROM scores WHERE ai_reasons IS NOT NULL AND probability < ?",
                  (load_settings(con)["tier_watch"],)).fetchone()[0]
assert low == 0                                                                            # explained: alert tiers only
page = lead.get("/alerts?tiers=all").get_data(as_text=True)
assert "AI prediction" in page and "Why the AI flags them" in page and "ai-reasons" in page
assert why[0][1][0]["input"] in lead.get(f"/customer/{why[0][0]}").get_data(as_text=True)
assert lead.get("/alerts?tiers=new").status_code == 200

# 22. Due-date calendar: estimated instalment day, statuses read from the sheet's arrears, day/month/year pages.
import duecal  # noqa: E402
L = dict(CUSTOMER_NO="1", name="x", type="Car Loans", start=_d(2025, 1, 10), end=_d(2027, 1, 10), day=31, amount=100.0,
         dpd=0, overdue=0, tier=None)
R = _d(2025, 12, 31)
assert duecal.due_on(L, 2025, 2) == _d(2025, 2, 28) and duecal.due_on(L, 2027, 2) is None     # month end; after maturity
assert duecal.status(L, _d(2026, 1, 31), R) == "upcoming" and duecal.status(L, _d(2025, 12, 31), R) == "resolved"
assert duecal.status(dict(L, dpd=45), _d(2025, 12, 31), R) == "collections"                  # unpaid, past due
assert duecal.status(dict(L, dpd=45), _d(2025, 11, 30), R) == "collections"                  # 31 days before: still unpaid
assert duecal.status(dict(L, dpd=45), _d(2025, 10, 31), R) == "resolved"                     # before the arrears began
assert duecal.status(dict(L, overdue=120.0), _d(2025, 12, 31), R) == "unpaid"                # due today, 0 days
assert duecal.status(dict(L, overdue=120.0), _d(2025, 11, 30), R) == "resolved"
days, tot = duecal.month([L, dict(L, dpd=45, type="Personal Loans")], 2025, 12, R)
assert tot["n"] == 2 and tot["collections"] == 1 and tot["resolved"] == 1 and set(tot["types"]) == {"Car Loans", "Personal Loans"}
assert duecal.year([L], 2026, R)[1]["n"] == 12 and duecal.year([L], 2026, R)[1]["upcoming"] == 12
P = dict(START_DATE="1/10/2025", MATURITY_DATE="1/10/2027", SUB_TYPE="Car Loans", JOD=-2400.0, instalment=None, due_day=None,
         NUMBER_OF_DUEDAY=0, OVERDUE_PRINCIPAL_LCY=None, OVERDUE_INT_COMM_LCY=None, CUSTOMER_NO="1", CUSTOMER_NAME1="x", tier=None)
assert duecal.loan(P, R, retail.parse_date)["amount"] == round(2400 / 13, 3) and duecal.loan(P, R, retail.parse_date)["day"] == 10
assert duecal.loan(dict(P, JOD=0.0), R, retail.parse_date) is None                         # paid off: nothing due
assert duecal.loan(dict(P, SUB_TYPE="Cards"), R, retail.parse_date) is None                 # no fixed instalment
for v in ("month", "year", "day"):
    page = lead.get(f"/calendar?view={v}").get_data(as_text=True)
    assert "Due-date calendar" in page and "By type of loan" in page and "moved to collections" in page, v
assert lead.get("/calendar?view=month&y=2025&m=13").status_code == 200                     # clamped, no crash
assert lead.get("/calendar?y=abc").status_code == 400
page = col.get("/calendar?view=day&y=2025&m=12&d=13").get_data(as_text=True)                 # collectors: own only
assert all(con.execute("SELECT u.username FROM customers c JOIN users u ON u.id = c.assigned_to WHERE c.CUSTOMER_NO = ?",
                       (m,)).fetchone()[0] == "collector1" for m in re.findall(r"/customer/(\d+)", page))
assert "Trained on the Retail DATA sheet" in lead.get("/settings?tab=model").get_data(as_text=True)
page = lead.get("/").get_data(as_text=True)   # decision makers' diagram: whole base -> tiers -> objectives
assert "Keep every client up to date" in page and page.count('class="fl-node') == 9 and "three objectives" not in page
assert "Keep every client up to date" not in col.get("/").get_data(as_text=True)          # managers only
import joblib  # noqa: E402
ew = joblib.load(os.path.join(tmp, "model.joblib"))["meta"]
assert {"Logistic regression (scorecard) (Retail DATA)", "Random forest (Retail DATA)",
        "Gradient boosting (Retail DATA)"} <= set(ew["candidates"]) and ew["algorithm"] in retail.candidates()
best = max(retail.candidates(), key=lambda k: ew["candidates"][f"{k} (Retail DATA)"]["auc"])
assert ew["algorithm"] in (best, retail.LOGISTIC)                                           # the best test AUC is deployed
assert set(joblib.load(os.path.join(tmp, "retail_model.joblib"))["meta"]["candidates"]) == set(retail.candidates())
page = lead.get(f"/customer/{cno}").get_data(as_text=True)
assert "All 54 fields" in page and "Test Client" in page and "No monthly behaviour data" in page, page[:300]
assert lead.get(f"/search?q={cno}").headers["Location"].endswith(f"/customer/{cno}")
mine = re.findall(r"/customer/(\d+)", col.get("/alerts?tiers=all").get_data(as_text=True))
assert mine and all(con.execute("SELECT u.username FROM customers c JOIN users u ON u.id = c.assigned_to "
                                "WHERE c.CUSTOMER_NO = ?", (m,)).fetchone()[0] == "collector1" for m in mine)
assert not __import__("app").awn_candidates(con, load_settings(con), window="week")   # no phone numbers: Awn waits

print("All Nabd checks passed.")
