"""Self-check for Nabd. Run: python test_nabd.py  (uses a temporary database, never instance/nabd.db)."""
import os
import re
import tempfile
from datetime import date

tmp = tempfile.mkdtemp()
os.environ["NABD_DB"] = os.path.join(tmp, "test.db")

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

# 11. One-line summary: built only from the stored score row, no forbidden wording, no time window for Retail DATA.
import json  # noqa: E402
ROW = dict(tier="Medium", override_tier="High", probability=0.34, model="Gradient boosting (Retail DATA)",
           ai_reasons=json.dumps([{"input": "Commercial sector", "value": "Yes", "pts": 9},
                                  {"input": "Owed above the repayment schedule", "value": "+18% vs the schedule", "pts": 5},
                                  {"input": "Third input", "value": "z", "pts": 1}]),
           codes=json.dumps(["OVD1", "WCH1"]), next_due=None, next_amount=420.0)
line = scoring.summary(ROW)
print("summary example:", line)
assert line.startswith("High risk, 34% chance") and "Commercial sector (Yes)" in line, line      # override tier, model's p
assert "Third input" not in line and "CIF_STATUS is WACH" in line and line.count("unpaid") == 1, line   # top 2 AI, OVD1 once
assert "installment of 420 JOD unpaid on the report date" in line and "60 days" not in line and "next" not in line, line
assert not re.search(r"default|missed|legal|court|penalt", line, re.I), line
syn = scoring.summary(dict(ROW, override_tier=None, model="Gradient boosting", ai_reasons=None, codes='["INC1"]',
                           next_due="2026-12-01", next_amount=200))
assert syn == "Medium risk, 34% chance of slipping behind in the next 60 days: driven by Salary not received this month.", syn
assert "no single signal" in scoring.summary(dict(ROW, ai_reasons=None, codes="[]", next_amount=0)), "no reasons said plainly"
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
# Brand: the bank's symbol with the pulsing ring (CSS diamond when the file is missing); the brand gradient token.
import app as _appmod  # noqa: E402
if _appmod.HAS_LOGO:  # static/brand/ is kept out of the public repository
    assert re.search(r'<span class="brand-pulse"><img class="brand-mark-img" src="/static/brand/mark.png" width="143" height="141" alt="Bank al Etihad">', nav)
_appmod.app.jinja_env.globals["HAS_LOGO"] = False
page = coll.get("/").get_data(as_text=True)
assert 'class="brand-mark"' in page and "brand-mark-img" not in page and "Nabd <span" in page
_appmod.app.jinja_env.globals["HAS_LOGO"] = _appmod.HAS_LOGO
css = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "style.css"), encoding="utf-8").read()
assert "--brand-gradient: linear-gradient(90deg, #F47B5C 0%, #FC6536 25%, #EE4A03 45%, #C6311D 65%, #9A2336 85%, #8C213B 100%)" in css
assert 'id="g-brand"' in nav and "@keyframes heartbeat" in css and "animation: heartbeat" in css  # the symbol itself beats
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
stale = app.test_client().post("/login?next=/insights", data={"username": "x", "password": "y", "csrf": "old"})  # expired form
assert stale.status_code == 302 and "/login" in stale.headers["Location"] and "insights" in stale.headers["Location"]
resp = coll.post(f"/customer/{high}/contact", data={"csrf": tok, "outcome": "Referred to team lead",
                                                    "action": "Referred to team lead", "notes": "test"})
assert resp.status_code == 302
assert high in coll.get("/alerts?tiers=escalated").get_data(as_text=True)
resp = coll.post(f"/customer/{high}/override", data={"csrf": tok, "tier": "Watch", "reason": "Employer delayed all salaries"})
assert resp.status_code == 302
assert con.execute("SELECT override_tier FROM scores WHERE CUSTOMER_NO = ?", (high,)).fetchone()[0] == "Watch"

# Eval Agent lives in Settings -> Eval Agent: every role; collectors get only that sub-tab.
assert coll.get("/eval?show=models").headers["Location"].endswith("/settings?tab=eval&show=models")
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

# Case briefs are gone; the one-line summary shows on the customer page and the Alerts list.
import markupsafe  # noqa: E402
for url in (f"/customer/{high}/brief", "/briefs/run", "/briefs/1/review"):
    assert coll.post(url, data={"csrf": tok}).status_code == 404, url
line = str(markupsafe.escape(scoring.summary(con.execute("SELECT * FROM scores WHERE CUSTOMER_NO = ?", (high,)).fetchone())))
page = coll.get(f"/customer/{high}").get_data(as_text=True)
assert line in page and "Case brief" not in page and "Scenario forecasts" in page, line
assert line in coll.get("/alerts?tiers=all").get_data(as_text=True), "summary on the Alerts list"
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
resp = risk.get("/monitoring")                                     # old tab: now the Portfolio health card
assert resp.status_code == 302 and resp.headers["Location"].endswith("/insights#health")
assert "tip-monitoring" not in risk.get("/").get_data(as_text=True)                # no Monitoring top tab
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
assert "Conclusions" not in page and "Decisions needed" not in page and page.count("<svg class=\"chart\"") >= 5, "insights"
assert page.count("Show as table") == page.count("<svg class=\"chart\""), "every chart has a table view"
assert 'id="health"' in page and "Portfolio health" in page and "Signals firing" in page
assert coll.get("/insights").status_code == 403
assert "Is each output right?" in risk.get("/settings?tab=eval&show=all").get_data(as_text=True)
page = risk.get("/settings?tab=eval&show=models").get_data(as_text=True)
assert "Missed payment (main model)" in page and "Salary late or missing" in page, "model accuracy"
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
sms = awn.send_whatsapp(ctx)
assert "120 JOD" in sms["text"] and "دينار" in sms["text"] and sms["mode"] == "simulation" and sms == awn.send_whatsapp(ctx)
assert all(b in sms["text"] for pair in awn.REPLY_BUTTONS.values() for b in pair) and sms["reply"] in ("pay", "human", None)
_r = [awn.send_whatsapp({**ctx, "customer_ref": str(i)})["reply"] for i in range(400)]      # all three replies happen
assert {"pay", "human", None} == set(_r) and 0.4 < _r.count("pay") / 400 < 0.6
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

# Action Log: a run logs actions + contacts, never acts twice for the same installment, respects roles.
before = con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0]
assert risk.post("/actions/run", data={"csrf": tok, "window": "week"}).status_code == 302
acts = con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0] - before
assert acts > 0, "Awn found nobody to act on in the next 7 days"
awn_id = con.execute("SELECT id FROM users WHERE username = 'awn'").fetchone()[0]
assert con.execute("SELECT COUNT(*) FROM contacts WHERE user_id = ?", (awn_id,)).fetchone()[0] >= acts
assert con.execute("SELECT COUNT(*) FROM action_log a JOIN scores s ON s.CUSTOMER_NO = a.CUSTOMER_NO "
                   "WHERE s.in_scope = 1 AND a.channel = 'call' AND COALESCE(s.override_tier, s.tier) NOT IN ('High', 'Medium')").fetchone()[0] == 0  # High and Medium
risk.post("/actions/run", data={"csrf": tok, "window": "week"})
assert con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0] - before == acts       # no double action
assert "Run Awn now" in risk.get("/actions", follow_redirects=True).get_data(as_text=True)   # now Follow-up -> Awn calls
ctok = re.search(r'name="csrf" value="([^"]+)"', coll.get("/").get_data(as_text=True)).group(1)
assert coll.post("/actions/run", data={"csrf": ctok, "window": "week"}).status_code == 403
cl_page = coll.get("/followups?tab=awn").get_data(as_text=True)
others = [r[0] for r in con.execute("SELECT a.CUSTOMER_NO FROM action_log a JOIN customers c ON c.CUSTOMER_NO = a.CUSTOMER_NO "
                                    "JOIN users u ON u.id = c.assigned_to WHERE u.username != 'collector1'")]
assert not any(f">{o}<" in cl_page for o in others)                                       # own customers only
anon = app.test_client()                                                                   # the Awn account can't sign in
atok = re.search(r'name="csrf" value="([^"]+)"', anon.get("/login").get_data(as_text=True)).group(1)
for pw in ("disabled", "", "awn"):
    assert anon.post("/login", data={"username": "awn", "password": pw, "csrf": atok}).status_code == 200  # re-shown, not 302
risk.post("/settings/awn", data={"csrf": tok, "action": "save", "url": "http://not-https", "api_key": "abcdefghijkl"})
assert awn.mode() == "simulation"                                                          # http:// refused

# ROI: only the extra effect of contacting counts; arithmetic consistent; cautious < base; break-even is where net = 0.
import roi as _roi  # noqa: E402
from app import load_settings  # noqa: E402
st = load_settings(con)
assert "roi_cure_promise" not in st and st["roi_uplift"] == 0.15 and st["roi_roll_rate"] == 0.05   # old cure rates gone
R = _roi.compute(con, st)
assert abs(R["net"] - (R["benefit"] - R["cost"])) < 1e-6 and abs(R["roi"] - R["net"] / R["cost"]) < 1e-9
assert abs(R["benefit"] - sum(R["benefits"].values())) < 1e-6 and abs(R["cost"] - sum(R["costs"].values())) < 1e-6
assert abs(R["kept"] - R["late"] * 0.15) < 1e-9 and R["roi_cautious"] < R["roi"] and not R["measured"]
assert abs(_roi.compute(con, st, R["break_even"])["net"]) < 1e-6                         # break-even effect: net exactly 0
assert _roi.compute(con, st, 0.3)["measured"] and _roi.compute(con, st, 0.3)["roi"] > R["roi"]  # a measured effect replaces it
assert abs(_roi.measured_uplift({"ready": True, "small": False, "diff": 0.02, "control": {"rate": 0.10}}) - 0.2) < 1e-9
assert _roi.measured_uplift({"ready": True, "small": True, "diff": 0.02, "control": {"rate": 0.10}}) is None  # too few
# Early-warning results as the effect: 77% paid or action after contact vs 65% with none -> (77-65)/(1-65) of would-be-late.
_ew = {"overall": {"total": 200, "commitment_pct": 0.77}, "channels": [("WhatsApp", {"total": 120, "commitment_pct": 0.70}),
                                                                       ("Promised to pay", None)]}
_real_an, _roi.workflow.analytics = _roi.workflow.analytics, lambda con: _ew
_u = _roi.results_uplift(con, st)
assert abs(_u["uplift"] - 0.12 / 0.35) < 1e-9 and _u["n"] == 200 and _u["channels"] == [("WhatsApp", 120, 0.70)]
_ew["overall"]["total"] = 99
assert _roi.results_uplift(con, st) is None                                                  # too few results: not used
_ew["overall"].update(total=200, commitment_pct=0.5)
assert _roi.results_uplift(con, st)["uplift"] == 0                                           # worse than no contact: no benefit
_ew["overall"]["commitment_pct"] = 0.77
import app as _appm  # noqa: E402
from flask import render_template as _rt  # noqa: E402
with _appm.app.test_request_context():
    _rd = _appm._roi_data(con)
    page = _rt("_roi.html", roi=_rd, user={"role": "risk"})
_roi.workflow.analytics = _real_an
assert _rd["source"] == "results" and abs(_rd["r"]["uplift"] - 0.12 / 0.35) < 1e-9
assert "contact keeps <b>34%</b> of would-be-late clients" in page and "Extra vs no contact (65%)" in page and "+5 pts" in page
assert "simulated until core banking is connected" in page                                    # core banking not live
assert "Return on investment" not in risk.get("/").get_data(as_text=True)                 # roi_confirmed = 0: not on the Dashboard
page = risk.get("/insights").get_data(as_text=True)                                         # on Insights: open, an estimate
assert re.search(r'<details class="card roi-estimate" open>\s*<summary[^>]*>Return on investment \(estimate', page), "ROI on Insights"
assert "How this is calculated" in page.split('class="card roi-estimate"')[1] and "return on cost" in page
form = dict(load_settings(con), csrf=tok, roi_confirmed="1")                                 # Finance confirms, through Settings
assert risk.post("/settings", data=form).status_code == 302 and load_settings(con)["roi_confirmed"] == 1
page = risk.get("/").get_data(as_text=True)
assert "Return on investment" in page and "return on cost" in page and "How this is calculated" in page
assert "confirmed by Finance" in page and ", estimate" not in page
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
            "MOBILE_NO": {1: "079 123 4567", 2: "+962-78-765-4321", 3: "06 555 1234"}.get(i, ""),
            "OVERDUE_PRINCIPAL_LCY": "120" if i % 50 == 0 else "",
            "NUMBER_OF_DUEDAY": str(45 if rnd.random() < tenor / 400 else 12 if rnd.random() < tenor / 600 + 0.03 else 0)})
out = runner.invoke(args=["import-retail", path])
assert out.exit_code == 0 and "Imported 3,000 rows" in out.output, out.output
# MOBILE_NO: a valid Jordanian mobile becomes the client's real number; a landline or empty keeps a 070 test number.
assert [retail.jordan_mobile(v) for v in ("0791234567", "791234567", "00962 77 123 4567", "+962791234567", "0612345678", "07912345", "")]     == ["+962791234567", "+962791234567", "+962771234567", "+962791234567", None, None, None]
_mob = dict((c, (m, d)) for c, m, d in con.execute("SELECT CUSTOMER_NO, mobile, mobile_demo FROM customers "
                                                   "WHERE CUSTOMER_NO IN ('100000001', '100000002', '100000003', '100000004')"))
assert _mob["100000001"] == ("+962791234567", 0) and _mob["100000002"] == ("+962787654321", 0), _mob
assert all(_mob[c][1] == 1 and _mob[c][0].startswith("070") for c in ("100000003", "100000004") if c in _mob), _mob
assert con.execute('SELECT COUNT(*) FROM retail_accounts WHERE "CUSTOMER_NO" = ?', ("100000005",)).fetchone()[0] == 1
assert con.execute("SELECT COUNT(*) FROM retail_scores WHERE is_new = 1").fetchone()[0] > 0
assert not con.execute('SELECT 1 FROM retail_scores s JOIN retail_accounts a USING ("REPORT_DATE", "ACCOUNT") '
                       'WHERE a."SUB_TYPE" = \'Overdrawn\'').fetchone()  # no installments: not scored
resp = lead.get("/new-clients?band=Medium")                     # old tab: now Insights -> New lenders
assert resp.status_code == 302 and resp.headers["Location"].endswith("/insights?band=Medium#new-lenders")
page = lead.get("/insights").get_data(as_text=True)
assert 'id="new-lenders"' in page and "New lenders" in page and page.index('id="portfolio"') < page.index('id="new-lenders"')
assert "tip-new_clients" not in page                                    # no New clients top tab any more
assert "new clients in the last 12 months" in page and "Fairness check" in page, page[:300]
assert "Ready to act on?" not in page and "seg seg-high" in page and "db-" in page
assert "What the data says" not in page and "Read with care" not in page              # boxes replaced by diagrams
cno = con.execute("SELECT \"CUSTOMER_NO\" FROM retail_scores WHERE is_new = 1 LIMIT 1").fetchone()[0]
page = lead.get(f"/retail/{cno}").get_data(as_text=True)
assert all(c in page for c in ("CUSTOMER_NO", "AMOUNT_DISBURSED_LCY", "Fairness check only")), page[:300]
col, _ = client_for("collector1")
assert col.get("/new-clients").status_code == 403 and col.get(f"/retail/{cno}").status_code == 403

# 21. The sheet's clients are Nabd's customers on every tab, scored from the sheet only (nothing invented).
assert con.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 3000
assert con.execute("SELECT COUNT(*) FROM customer_month").fetchone()[0] == 0          # no invented behaviour
demo_n = con.execute("SELECT COUNT(*) FROM customers WHERE mobile_demo = 1 AND mobile LIKE '070%' AND length(mobile) = 10")
assert demo_n.fetchone()[0] == 2998                                                       # no valid MOBILE_NO: 070 test numbers
assert con.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 3000
row = con.execute("SELECT * FROM products WHERE ACCOUNT = 'A000050'").fetchone()
assert row["OVERDUE_PRINCIPAL_LCY"] == 120 and retail.parse_date(row["START_DATE"]), dict(row)
sc = con.execute("SELECT * FROM scores WHERE CUSTOMER_NO = '100000050'").fetchone()
if row["NUMBER_OF_DUEDAY"] == 0 and row["SUB_TYPE"] != "Overdrawn":
    assert sc["tier"] == "High" and "OVD1" in sc["codes"] and sc["next_amount"] == 120, dict(sc)   # unpaid today: High
assert "Retail DATA" in con.execute("SELECT model FROM scores WHERE in_scope = 1 LIMIT 1").fetchone()[0]
assert not con.execute("SELECT 1 FROM scores WHERE in_scope = 1 AND CUSTOMER_NO IN "
                       "(SELECT CUSTOMER_NO FROM products WHERE NUMBER_OF_DUEDAY > 0)").fetchone()  # late: collections
for page in ("/", "/alerts", "/alerts?tiers=all", "/settings?tab=eval", "/insights", "/settings?tab=model", "/followups", "/followups?tab=awn"):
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

# 22. Due-date calendar: estimated installment day, statuses read from the sheet's arrears, day/month/year pages.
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
assert duecal.loan(dict(P, SUB_TYPE="Cards"), R, retail.parse_date) is None                 # no fixed installment
for v in ("month", "year", "day"):
    page = lead.get(f"/calendar?view={v}").get_data(as_text=True)
    assert "Due-date calendar" in page and "By type of loan" in page and "moved to collections" in page, v
assert lead.get("/calendar?view=month&y=2025&m=13").status_code == 200                     # clamped, no crash
assert lead.get("/calendar?y=abc").status_code == 400
page = col.get("/calendar?view=day&y=2025&m=12&d=13").get_data(as_text=True)                 # collectors: own only
assert all(con.execute("SELECT u.username FROM customers c JOIN users u ON u.id = c.assigned_to WHERE c.CUSTOMER_NO = ?",
                       (m,)).fetchone()[0] == "collector1" for m in re.findall(r"/customer/(\d+)", page))
assert "Trained on the Retail DATA sheet" in lead.get("/settings?tab=model").get_data(as_text=True)
# Executive dashboard (leads and credit risk), first sheet: every section, no fake deltas, computed sentences.
page = lead.get("/").get_data(as_text=True)
assert "Key insights and risks" not in page and "Recommended actions" not in page                 # removed on request
for part in ('class="hero exec-hero"', 'class="kpis"',
             "Where the risk is: branches", "Product mix"):
    assert part in page, part
assert "Outcome funnel" not in page and "Risk mix" not in page and "Outcome of alerts" not in page and "pie-s" not in page  # removed on request
assert "Good to see you" not in page and "Last scored" not in page                         # greeting line removed on request
_hero = page[page.index('class="hero exec-hero"'):page.index("</section>", page.index('class="hero exec-hero"'))]
assert 'name="branch"' in _hero and 'name="rm"' not in _hero and 'class="kpis"' in _hero    # Branch only; numbers beside it
for _u in ("/alerts", "/calendar", "/followups", "/insights"):                               # no RM filter on any tab
    _h = lead.get(_u).get_data(as_text=True)
    assert 'name="branch"' in _h and 'name="rm"' not in _h, _u
kpi_blocks = re.findall(r'<a class="kpi[^"]*" href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)
assert len(kpi_blocks) == 2 and "no comparison" not in page and "Promise-kept rate" not in page, kpi_blocks[:1]   # removed on request
assert not any(w in body for _, body in kpi_blocks for w in ("Clients watched", "High + Medium alerts", "Unpaid today"))  # removed on request
assert "First sheet: no trend yet" not in page and "Trend across monthly sheets" not in page and 'class="chart sm"' not in page                    # trend chart removed on request
assert not re.search(r'class="delta d-(good|bad|flat)"', page)
assert "How Nabd works" not in page and "fl-node" not in page and "Work these first" not in page   # redundant parts removed
assert page.count("Show as table") >= 2 and ' style="' not in page and "<script>" not in page    # CSP: nothing inline
n_al = con.execute("SELECT COUNT(*) FROM scores WHERE in_scope = 1 AND COALESCE(override_tier, tier) IN ('High', 'Medium')").fetchone()[0]
n_up = con.execute("SELECT COUNT(*) FROM scores WHERE in_scope = 1 AND next_due IS NULL AND next_amount > 0").fetchone()[0]
assert n_al and n_up and "clients need a call within 7 working days" in page and f"{n_up:,} installments are unpaid today" in page
page = col.get("/").get_data(as_text=True)                                                     # collectors: their work, no BI
assert "exec-hero" not in page and 'class="kpis"' not in page and "Recommended actions" not in page
assert "Work these first" in page and "Follow-ups due today" in page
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
cands = __import__("app").awn_candidates(con, load_settings(con), window="tomorrow")    # OVD1: unpaid on the report date
_after, _upto = __import__("workflow").due_window()                                       # or due in 7 working days
assert cands and all(r["mobile_demo"] and ((r["unpaid"] and r["next_due"] == "2025-12-31")
                                           or _after < date.fromisoformat(r["next_due"]) <= _upto) for r in cands), cands[:1]
assert any(r["unpaid"] for r in cands)

# 23. One-click outcomes on the Alerts list, then the monthly upload in Settings (history kept, risk movement shown).
import io, time as _time  # noqa: E401, E402
import app as _app  # noqa: E402
lead, ltok = client_for("lead1")
target = con.execute("SELECT CUSTOMER_NO FROM scores WHERE in_scope = 1 AND tier IN ('High', 'Medium') LIMIT 1").fetchone()[0]
resp = lead.post(f"/customer/{target}/contact", data={"csrf": ltok, "outcome": "Paid - resolved", "action": "Supportive call",
                                                    "next": "/alerts?tiers=all#c-" + target})
assert resp.status_code == 302 and resp.headers["Location"].endswith("/alerts?tiers=all#c-" + target)
resp = lead.post(f"/customer/{target}/contact", data={"csrf": ltok, "outcome": "No answer", "action": "Supportive call",
                                                    "next": "https://evil.example/"})
assert resp.headers["Location"].endswith(f"/customer/{target}")                         # only our own pages
assert lead.post(f"/customer/{target}/contact", data={"csrf": ltok, "outcome": "Paid - resolved", "action": "Supportive call",
                                                    "next": "/alerts"}).status_code == 302
page = lead.get("/alerts?tiers=all").get_data(as_text=True)
assert "q-paid" in page and 'name="outcome" value="Paid - resolved"' in page
assert 's-resolved">Resolved' in lead.get(f"/customer/{target}").get_data(as_text=True)   # status follows the click
assert f'id="c-{target}"' not in page[:page.index("Paused")] if "Paused" in page else True  # paid: sorted below the call list
risk, rtok = client_for("risk1")
assert "q-paid" not in risk.get("/alerts").get_data(as_text=True)                        # risk can't log contacts
owner = con.execute("SELECT assigned_to FROM customers WHERE CUSTOMER_NO = ?", (target,)).fetchone()[0]
n_contacts = con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
before = {c: t for c, t in con.execute("SELECT CUSTOMER_NO, COALESCE(tier, 'Already late') FROM scores")}
# Next month's sheet: same clients, a later REPORT_DATE, some fall behind and some catch up.
src = list(_csv.DictReader(open(path, encoding="utf-8")))
buf = io.StringIO()
w = _csv.DictWriter(buf, retail.COLUMNS)
w.writeheader()
for i, r in enumerate(src):
    dpd = int(r["NUMBER_OF_DUEDAY"] or 0)
    dpd = 0 if dpd == 12 and i % 3 else 12 if dpd == 0 and i % 7 == 0 else dpd  # some catch up, some slip; 30+ stay late
    w.writerow(dict(r, REPORT_DATE="1/31/2026", NUMBER_OF_DUEDAY=str(dpd)))
data = buf.getvalue().encode()
assert lead.post("/settings/import", data={"csrf": ltok, "sheet": (io.BytesIO(data), "m.csv")},
                 content_type="multipart/form-data").status_code == 403                       # credit risk only
risk.post("/settings/import", data={"csrf": rtok, "sheet": (io.BytesIO(b"x"), "m.xlsx")}, content_type="multipart/form-data")
assert not _app.IMPORT_JOB["running"]                                                       # not a .csv: refused
resp = risk.post("/settings/import", data={"csrf": rtok, "sheet": (io.BytesIO(data), "January sheet.csv")},
                 content_type="multipart/form-data")
assert resp.status_code == 302 and resp.headers["Location"].endswith("/settings#import")
assert 'http-equiv="refresh"' in risk.get("/settings").get_data(as_text=True) or not _app.IMPORT_JOB["running"]
for _ in range(240):
    if not _app.IMPORT_JOB["running"]:
        break
    _time.sleep(0.5)
assert not _app.IMPORT_JOB["running"] and not _app.IMPORT_JOB["error"], _app.IMPORT_JOB
assert "31/01/2026" in _app.IMPORT_JOB["done"]
assert not os.listdir(os.path.join(tmp, "uploads"))                                         # upload file removed
assert con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == n_contacts               # history kept
assert con.execute("SELECT assigned_to FROM customers WHERE CUSTOMER_NO = ?", (target,)).fetchone()[0] == owner
assert {r[0] for r in con.execute("SELECT DISTINCT report_date FROM scores")} == {"1/31/2026"}
moved = con.execute("SELECT CUSTOMER_NO, COALESCE(tier, 'Already late'), prev_tier FROM scores").fetchall()
assert all(p == before.get(c) for c, _, p in moved if c in before), "prev_tier = last sheet's level"
assert any(t != p for _, t, p in moved)                                                     # some risk moved
page = risk.get("/settings").get_data(as_text=True)
assert "Retail DATA: daily load" in page and "31/01/2026" in page and "31/12/2025" not in page  # only the sheet in use
risk.post("/rescore", data={"csrf": rtok})                                                  # same sheet: keeps "last month"
assert {c: p for c, _, p in con.execute("SELECT CUSTOMER_NO, tier, prev_tier FROM scores")} == {c: p for c, _, p in moved}
page = lead.get("/alerts?tiers=all").get_data(as_text=True)
assert " from " in page or "back up to date" in page
# Second sheet: the KPI cards show only their value; no change line vs the previous sheet (removed on request).
import insights as _ins  # noqa: E402
page = lead.get("/").get_data(as_text=True)
kpi_blocks = re.findall(r'<a class="kpi[^"]*" href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)
assert "First sheet" not in page and 'class="chart sm"' not in page and "Trend across monthly sheets" not in page
assert 'class="delta' not in page and "no change" not in page
st = _ins.sheet_stats(con)
assert [x["report"] for x in st] == ["12/31/2025", "1/31/2026"]
_sp = lead.get("/settings").get_data(as_text=True)                                          # Settings lists only the sheet in use
assert re.search(r"31/01/2026\s*<span class=\"badge\">In use", _sp) and "31/12/2025" not in _sp, re.findall(r"\d\d/\d\d/20\d\d", _sp)[:5]
late_now = con.execute("SELECT COUNT(*) FROM scores WHERE in_scope = 0").fetchone()[0]
assert late_now == st[-1]["late"]                                                             # same definition as the scoring
late_kpi = kpi_blocks[1][1]
assert f"{late_now:,}" in late_kpi and "Clients past due" in page, late_kpi
assert "Risk mix" not in page                                                                      # risk mix removed

# 24. Branch filter on Alerts, Calendar and Insights: narrows, bad values ignored, collectors stay limited.
from datetime import timedelta as _td  # noqa: E402
lead, ltok = client_for("lead1")
col, ctok = client_for("collector1")
risk, rtok = client_for("risk1")
mine1 = {c for (c,) in con.execute("SELECT c.CUSTOMER_NO FROM customers c JOIN users u ON u.id = c.assigned_to "
                                   "WHERE u.username = 'collector1'")}
zq = [c for (c,) in con.execute("SELECT CUSTOMER_NO FROM scores WHERE in_scope = 1 AND tier IN ('High', 'Medium') "
                                "ORDER BY CUSTOMER_NO LIMIT 3")]
con.execute(f"UPDATE customers SET BRANCH_NAME = 'Zarqa', RM_DESC = '=HYPERLINK(1)' WHERE CUSTOMER_NO IN ({','.join('?' * 3)})", zq)
con.commit()
shown = lambda html: set(re.findall(r'id="c-(\d+)"', html))  # noqa: E731
page = lead.get("/alerts?tiers=call&branch=Zarqa").get_data(as_text=True)
assert shown(page) == set(zq) and "selected>Zarqa<" in page, shown(page)
assert re.search(r'href="[^"]*tiers=watch[^"]*branch=Zarqa', page), "tier links keep the filter"
everyone = shown(lead.get("/alerts?tiers=call").get_data(as_text=True))
assert shown(lead.get("/alerts?tiers=call&rm=%3DHYPERLINK(1)").get_data(as_text=True)) == everyone   # old RM links: ignored
assert shown(lead.get("/alerts?tiers=call&branch=Nope'%20OR%201=1--").get_data(as_text=True)) == everyone   # ignored
page = col.get("/alerts?tiers=all&branch=Zarqa").get_data(as_text=True)
assert shown(page) and shown(page) <= mine1                                                       # still own only
cal = lambda q: int(re.search(r'class="tile"[^>]*><b>([\d,]+)</b>', lead.get("/calendar?view=year" + q).get_data(as_text=True))
                    .group(1).replace(",", ""))  # noqa: E731
assert cal("&branch=Zarqa") < cal("")
page = lead.get("/calendar?view=month&branch=Zarqa").get_data(as_text=True)
assert re.search(r'aria-label="Previous"', page) and re.search(r'href="[^"]*branch=Zarqa[^"]*" aria-label="Previous"', page)
page = lead.get("/insights?branch=Zarqa").get_data(as_text=True)
assert ">3 watched<" in page and "Not filtered" in page and "Not filtered" not in lead.get("/insights").get_data(as_text=True)
page = lead.get("/?branch=Zarqa").get_data(as_text=True)                                       # Dashboard: filtered, links keep it
kpi_blocks = re.findall(r'<a class="kpi[^"]*" href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)
assert "selected>Zarqa<" in page and "<b>3</b><span>High/Medium Clients Flagged</span>" in page
assert all("branch=Zarqa" in href for href, _ in kpi_blocks), [h for h, _ in kpi_blocks]
assert re.search(r'<a class="hit" href="/alerts\?[^"]*branch=Zarqa', page)                   # a branch bar opens its alerts
page = lead.get("/").get_data(as_text=True)
assert re.search(r'<a class="hit" href="/alerts\?[^"]*branch=Zarqa[^"]*"', page) and re.search(r'href="/alerts\?[^"]*branch=Test(\+|%20)Branch', page)
assert lead.get("/?branch=Nope").status_code == 200 and col.get("/?branch=Zarqa").status_code == 200

# 25. CSV call list: every matching row, the sheet's columns, formula injection neutralised, role limit, audit entry.
assert [_app._csv_cell(v) for v in ("=1", "+1", "-1", "@x", "\tx", "\rx", "ok", None, 5)] == \
    ["'=1", "'+1", "'-1", "'@x", "'\tx", "'\rx", "ok", "", "5"]
resp = lead.get("/alerts/export.csv?tiers=all")
assert resp.status_code == 200 and resp.mimetype == "text/csv"
assert resp.headers["Content-Disposition"] == f'attachment; filename="nabd-call-list-{date.today().isoformat()}.csv"'
body = resp.get_data(as_text=True)
assert body.startswith("﻿"), "UTF-8 BOM for Excel"
rows = list(_csv.reader(io.StringIO(body[1:])))
n_in = con.execute("SELECT COUNT(*) FROM scores WHERE in_scope = 1").fetchone()[0]
assert rows[0] == _app.CSV_COLUMNS and len(rows) - 1 == n_in and n_in > _app.QUEUE_LIMIT, (len(rows), n_in)  # all, not 300
zrow = next(r for r in rows if r[0] == zq[0])
assert zrow[2] == "Zarqa" and zrow[3] == "'=HYPERLINK(1)" and zrow[4] in scoring.TIERS and zrow[5].isdigit(), zrow
last = con.execute("SELECT user_id, detail FROM audit WHERE action = 'export call list' ORDER BY id DESC LIMIT 1").fetchone()
assert _json.loads(last[1])["rows"] == n_in and last[0] == con.execute("SELECT id FROM users WHERE username = 'lead1'").fetchone()[0]
rows = list(_csv.reader(io.StringIO(lead.get("/alerts/export.csv?tiers=call&branch=Zarqa").get_data(as_text=True)[1:])))
assert {r[0] for r in rows[1:]} == set(zq) and _json.loads(con.execute(
    "SELECT detail FROM audit WHERE action = 'export call list' ORDER BY id DESC LIMIT 1").fetchone()[0])["branch"] == "Zarqa"
rows = list(_csv.reader(io.StringIO(col.get("/alerts/export.csv?tiers=all").get_data(as_text=True)[1:])))
assert rows[1:] and {r[0] for r in rows[1:]} <= mine1                                              # collectors: own only
assert anon.get("/alerts/export.csv").status_code == 302                                         # sign-in needed

# 26. Arabic / English switch: right-to-left, translated labels, field names kept, safe redirect.
import i18n  # noqa: E402
assert i18n.t("Alerts", "ar") == "التنبيهات" and i18n.t("No such text", "ar") == "No such text" and i18n.t("Alerts", "en") == "Alerts"
resp = lead.get("/lang/ar?next=/alerts?tiers=all")
assert resp.status_code == 302 and resp.headers["Location"].endswith("/alerts?tiers=all")
page = lead.get("/alerts").get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in page and ">التنبيهات<" in page and "تسجيل الخروج" in page and "تصدير قائمة الاتصال" in page
assert "CUSTOMER_NO" in page and ">مرتفع<" in page and ">الفرع" in page                         # sheet field names stay
assert "لوحة المعلومات" in lead.get("/calendar").get_data(as_text=True)
assert lead.get("/lang/xx").status_code == 404
assert not lead.get("/lang/en?next=//evil.example/").headers["Location"].startswith("//evil")
page = lead.get("/alerts").get_data(as_text=True)
assert '<html lang="en" dir="ltr"' in page and ">Alerts<" in page and "التنبيهات" not in page

# 27. Daily digest: content, preview, validation, masking, no send when off, a mocked send when on.
import digest as _dg  # noqa: E402
d = _dg.digest(con, "https://nabd.test/")
hm = con.execute("SELECT SUM(COALESCE(override_tier, tier) = 'High'), SUM(COALESCE(override_tier, tier) = 'Medium') "
                 "FROM scores WHERE in_scope = 1").fetchone()
unpaid = con.execute("SELECT COUNT(*) FROM scores WHERE in_scope = 1 AND next_due IS NULL AND next_amount > 0").fetchone()[0]
assert f"High alerts: {hm[0]:,} · Medium alerts: {hm[1]:,}" in d["text"] and f"{unpaid:,} clients" in d["text"], d["text"]
assert "New High alerts since the previous sheet" in d["text"] and "Top branches by High alerts" in d["text"]
assert "resolved (paid)" in d["text"] and d["text"].endswith("Open Nabd: https://nabd.test/") and "Open Nabd" in d["html"]
sent_mail = []


class FakeSMTP:
    def __init__(self, host, port, timeout): sent_mail.append({"host": host, "port": port})
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self, context=None): sent_mail[-1]["tls"] = True
    def login(self, u, p): sent_mail[-1]["login"] = (u, p)
    def send_message(self, m): sent_mail[-1]["msg"] = m


real_smtp, _dg.smtplib.SMTP = _dg.smtplib.SMTP, FakeSMTP
out = runner.invoke(args=["digest"])                                                    # nothing configured: printed only
assert out.exit_code == 0 and "Not sent" in out.output and "High alerts" in out.output and not sent_mail
page = lead.get("/settings?preview=digest").get_data(as_text=True)                       # leads can preview, not edit
assert 'class="digest-preview"' in page and "Open Nabd" in page and 'name="host"' not in page
assert lead.post("/settings/digest", data={"csrf": ltok, "action": "test"}).status_code == 403
assert re.search(r'<button class="secondary" disabled[^>]*>Send test', risk.get("/settings").get_data(as_text=True))
conf_file = os.path.join(tmp, "digest.json")
smtp_form = {"csrf": rtok, "action": "save", "on": "1", "method": "smtp", "host": "smtp.bank.test", "port": "587",
             "starttls": "1", "username": "nabd", "password": "S3cret-PW-9876", "sender": "nabd@bank.test",
             "to": "lead@bank.test, risk@bank.test", "link": "https://nabd.bank.test/"}
for bad in ({"to": "not-an-email"}, {"sender": "x@y\r\nBcc: z@w.com"}, {"port": "99999"}, {"host": "smtp bank"}):
    risk.post("/settings/digest", data=dict(smtp_form, **bad))
    assert not os.path.exists(conf_file), bad                                           # rejected, nothing saved
risk.post("/settings/digest", data=dict(smtp_form, on="0"))
out = runner.invoke(args=["digest"])
assert "Not sent" in out.output and not sent_mail                                       # configured but off: no send
risk.post("/settings/digest", data=dict(smtp_form, password=""))                        # blank password keeps the saved one
assert _dg.config()["password"] == "S3cret-PW-9876" and _dg.config()["on"] is True
page = risk.get("/settings").get_data(as_text=True)
assert "S3cret-PW-9876" not in page and "Saved: leave blank" in page and "S3cret" not in str(con.execute("SELECT * FROM audit").fetchall())
out = runner.invoke(args=["digest"])
assert out.exit_code == 0 and "Digest sent by smtp" in out.output, out.output
m = sent_mail[-1]
assert m["host"] == "smtp.bank.test" and m["tls"] and m["login"] == ("nabd", "S3cret-PW-9876")
assert m["msg"]["To"] == "lead@bank.test, risk@bank.test" and "https://nabd.bank.test/" in m["msg"].get_body(("plain",)).get_content()
risk.post("/settings/digest", data={"csrf": rtok, "action": "test"})
assert len(sent_mail) == 2 and sent_mail[-1]["msg"]["Subject"].startswith("[Test] ")
# Email only: Microsoft Teams was removed on request; a form still posting "teams" saves email delivery.
page = risk.get("/settings").get_data(as_text=True)
assert "Teams" not in page and 'name="webhook"' not in page and 'name="method"' not in page
risk.post("/settings/digest", data=dict(smtp_form, method="teams", webhook="https://hook.test/x"))
assert _dg.config()["method"] == "smtp" and "webhook" not in _dg.config()
risk.post("/settings/digest", data={"csrf": rtok, "action": "clear"})
assert not os.path.exists(conf_file)
_dg.smtplib.SMTP = real_smtp

# 28. Control group: stable hash assignment, badge, no buttons or contact form, contact blocked, Awn skips, Insights card.
import insights as _ins  # noqa: E402
on = {"control_on": 1, "control_share": 0.05}
assert not scoring.in_control("100000001", {"control_on": 0, "control_share": 0.05})
assert all(scoring.in_control(str(c), on) == scoring.in_control(str(c), on) for c in range(100000000, 100000200))
share = sum(scoring.in_control(str(c), on) for c in range(100000000, 100020000)) / 20000
assert 0.04 < share < 0.06, share
assert 'Needs control on and two monthly sheets.' in lead.get("/insights").get_data(as_text=True)
risk.post("/settings", data=dict(load_settings(con), csrf=rtok, control_share="0.9"))
assert load_settings(con)["control_on"] == 0                                             # share above 0.5: refused
risk.post("/settings", data=dict(load_settings(con), csrf=rtok, control_on="1", control_share="0.2"))
st = load_settings(con)
assert st["control_on"] == 1 and st["control_share"] == 0.2
inscope = [c for (c,) in con.execute("SELECT sc.CUSTOMER_NO FROM scores sc WHERE sc.in_scope = 1 AND NOT EXISTS "
                                     "(SELECT 1 FROM contacts ct WHERE ct.CUSTOMER_NO = sc.CUSTOMER_NO) ORDER BY 1")]
ctl = next(c for c in inscope if scoring.in_control(c, st))
nonctl = next(c for c in inscope if not scoring.in_control(c, st))
page = lead.get("/alerts?tiers=all").get_data(as_text=True)
assert f'id="c-{ctl}"' in page or len(shown(page)) == _app.QUEUE_LIMIT
if f'id="c-{ctl}"' in page:
    row = page.split(f'id="c-{ctl}"')[1].split("</tr>")[0]
    assert "Control group: do not contact" in row and 'name="outcome"' not in row
page = lead.get(f"/customer/{ctl}").get_data(as_text=True)
assert "Control group: do not contact" in page and "Save contact" not in page
assert "Save contact" in lead.get(f"/customer/{nonctl}").get_data(as_text=True)
before = con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
resp = lead.post(f"/customer/{ctl}/contact", data={"csrf": ltok, "outcome": "No answer", "action": "Supportive call"},
                 follow_redirects=True)
assert "is in the control group: do not contact" in resp.get_data(as_text=True)
assert con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == before                # blocked
tomorrow = (date.today() + _td(days=1)).isoformat()
for c in (ctl, nonctl):
    con.execute("UPDATE scores SET next_due = ?, next_amount = 100 WHERE CUSTOMER_NO = ?", (tomorrow, c))
    con.execute("UPDATE customers SET mobile = '+962 70 000 0000', CIF_STATUS = 'NORM' WHERE CUSTOMER_NO = ?", (c,))
con.commit()
cands = {r["CUSTOMER_NO"] for r in _app.awn_candidates(con, st, "week")}
assert nonctl in cands and ctl not in cands, (ctl, nonctl)                                 # Awn skips control clients
con.execute(f"UPDATE scores SET next_due = NULL WHERE CUSTOMER_NO IN ('{ctl}', '{nonctl}')")
con.execute(f"UPDATE customers SET mobile = NULL WHERE CUSTOMER_NO IN ('{ctl}', '{nonctl}')")
treated = next(c for (c,) in con.execute("SELECT CUSTOMER_NO FROM scores WHERE prev_tier IN ('High', 'Medium') ORDER BY 1")
               if not scoring.in_control(c, st))
con.execute("INSERT INTO contacts (CUSTOMER_NO, user_id, at, outcome, action) VALUES (?, (SELECT id FROM users WHERE username = 'lead1'), '2026-01-15T10:00:00', "
            "'Reached - will pay on time', 'Supportive call')", (treated,))  # a contacted client, whatever the hash
con.commit()
e = _ins.control_effect(con, st, 2)
assert e["ready"] and e["contacted"]["n"] >= 1 and e["control"]["n"] >= 1, e
for grp in ("contacted", "control"):
    assert 0 <= e[grp]["late"] <= e[grp]["n"] and abs(e[grp]["rate"] - e[grp]["late"] / e[grp]["n"]) < 1e-12
assert abs(e["diff"] - (e["control"]["rate"] - e["contacted"]["rate"])) < 1e-12
assert not _ins.control_effect(con, st, 1)["ready"] and not _ins.control_effect(con, dict(st, control_on=0), 2)["ready"]
page = lead.get("/insights").get_data(as_text=True)
assert 'id="effect"' in page and "Contacted: became past due" in page and "Difference (points)" in page
assert ("Small sample" in page) == e["small"]

# 29. Follow-up: tasks from every outcome, Paid closes them, contact limit escalates, control none, roles, tab, tiles,
#     the monthly sheet closes kept / broken, demo phones, Awn live never dials a demo number, OVD1 candidates, Arabic.
import followups as _fu  # noqa: E402
from datetime import datetime as _dt  # noqa: E402
st = load_settings(con)
lead, ltok = client_for("lead1")
col, ctok = client_for("collector1")
risk, rtok = client_for("risk1")
today = date.today()
free = [c for (c,) in con.execute(
    "SELECT sc.CUSTOMER_NO FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO JOIN users u ON u.id = c.assigned_to "
    "WHERE sc.in_scope = 1 AND u.username = 'collector1' AND NOT EXISTS (SELECT 1 FROM contacts ct WHERE ct.CUSTOMER_NO = sc.CUSTOMER_NO) "
    "AND NOT EXISTS (SELECT 1 FROM action_log al WHERE al.CUSTOMER_NO = sc.CUSTOMER_NO) ORDER BY 1") if not scoring.in_control(c, st)]
fa, fb, fc, fd, fe, ff = free[:6]
log = lambda cl, tok, cid, outcome, **kw: cl.post(f"/customer/{cid}/contact", data=dict(  # noqa: E731
    {"csrf": tok, "outcome": outcome, "action": "Supportive call"}, **kw))
opened = lambda cid: [(k, d) for k, d in con.execute(  # noqa: E731
    "SELECT kind, due_date FROM followups WHERE CUSTOMER_NO = ? AND status = 'open' ORDER BY id", (cid,))]
day = lambda n: (today + _td(days=n)).isoformat()  # noqa: E731
log(col, ctok, fa, "Reached - will pay on time", promise_date=day(5))
assert opened(fa) == [("promise", day(5))], opened(fa)                                     # promised date from the form
log(col, ctok, fb, "Reached - will pay on time", next="/alerts")                            # one-click Promised: + promise_days
assert opened(fb) == [("promise", day(7))], opened(fb)
log(col, ctok, fc, "No answer")
assert opened(fc) == [("retry", day(2))], opened(fc)
log(col, ctok, fd, "Reached - plan agreed")
assert opened(fd) == [("plan_check", day(1))], opened(fd)
log(col, ctok, fa, "Referred to team lead")
assert opened(fa) == [("promise", day(5)), ("escalation", day(0))], opened(fa)
log(col, ctok, fa, "Paid - resolved")
assert not opened(fa) and {r for (r,) in con.execute("SELECT result FROM followups WHERE CUSTOMER_NO = ?", (fa,))} == {"resolved"}
n_before = con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
log(col, ctok, ff, "Reached - will pay on time", promise_date=day(-1))                     # past date: refused, nothing logged
assert con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == n_before and not opened(ff)
for _ in range(3):                                                                          # contact limit (3 in 30 days)
    log(col, ctok, fe, "No answer")
assert opened(fe) == [("escalation", day(0))], opened(fe)                                  # 3rd no-answer: the lead decides
assert con.execute("SELECT COUNT(*) FROM followups WHERE CUSTOMER_NO = ? AND result IN ('superseded', 'contacted')",
                   (fe,)).fetchone()[0] == 2                                                # earlier retries closed, not piled up
lead_id = con.execute("SELECT id FROM users WHERE username = 'lead1'").fetchone()[0]
assert _fu.on_contact(con, ctl, "No answer", lead_id) is None                              # control group: never a task
assert not con.execute("SELECT 1 FROM followups WHERE CUSTOMER_NO = ?", (ctl,)).fetchone()
other2 = next(c for (c,) in con.execute(
    "SELECT sc.CUSTOMER_NO FROM scores sc JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO JOIN users u ON u.id = c.assigned_to "
    "WHERE sc.in_scope = 1 AND u.username = 'collector2' ORDER BY 1") if not scoring.in_control(c, st))
log(lead, ltok, other2, "Reached - will pay on time")
fid = lambda cid, kind: con.execute("SELECT id FROM followups WHERE CUSTOMER_NO = ? AND kind = ? AND status = 'open'",  # noqa: E731
                                    (cid, kind)).fetchone()[0]
page = col.get("/followups?tab=upcoming").get_data(as_text=True)
assert fb in page and other2 not in page                                                    # collectors: own clients only
assert other2 in lead.get("/followups?tab=upcoming").get_data(as_text=True) and fe in lead.get("/followups").get_data(as_text=True)
close = lambda cl, tok, f, result, **kw: cl.post(f"/followups/{f}/close", data=dict(  # noqa: E731
    {"csrf": tok, "result": result, "next": "/followups?tab=upcoming"}, **kw))
assert close(col, ctok, fid(other2, "promise"), "kept").status_code == 403                 # not their client
assert close(risk, rtok, fid(fb, "promise"), "kept").status_code == 403                    # risk: view only
assert close(col, ctok, fid(fb, "promise"), "done").status_code == 400                     # not a result for a promise
assert close(col, ctok, fid(fe, "escalation"), "done").status_code == 403                  # escalations: team lead
resp = close(col, ctok, fid(fb, "promise"), "kept")
assert resp.status_code == 302 and resp.headers["Location"].endswith("/followups?tab=upcoming")
assert con.execute("SELECT result, closed_by FROM followups WHERE CUSTOMER_NO = ? AND kind = 'promise'", (fb,)).fetchone()[0] == "kept"
assert con.execute("SELECT detail FROM audit WHERE action = 'close follow-up' ORDER BY id DESC LIMIT 1").fetchone()[0] == f"{fb}: promise -> kept"
assert close(lead, ltok, fid(fe, "escalation"), "done", note="Agreed a call on Sunday").status_code == 302
assert con.execute("SELECT note FROM followups WHERE CUSTOMER_NO = ? AND kind = 'escalation'", (fe,)).fetchone()[0] == "Agreed a call on Sunday"
con.execute("UPDATE followups SET due_date = ? WHERE CUSTOMER_NO = ? AND kind = 'retry'", (day(0), fc))
con.commit()
assert fc in col.get("/followups").get_data(as_text=True)                                   # due today: on Today
close(col, ctok, fid(fc, "retry"), "later")
assert opened(fc) == [("retry", day(2))]                                                    # moved on, still open
close(col, ctok, fid(fd, "plan_check"), "confirmed")
log(lead, ltok, ff, "Reached - will pay on time")
close(lead, ltok, fid(ff, "promise"), "broken")                                            # broken: back on the call list
page = lead.get("/alerts?tiers=all").get_data(as_text=True)
assert re.search(r'id="c-(\d+)"', page).group(1) == ff and "s-promise-broken" in page.split(f'id="c-{ff}"')[1].split("</tr>")[0]
assert "Promise broken" in lead.get(f"/customer/{ff}").get_data(as_text=True)
kept, brk = (con.execute(f"SELECT COUNT(*) FROM followups WHERE kind = 'promise' AND result = '{r}'").fetchone()[0] for r in ("kept", "broken"))
assert (kept, brk) == (1, 1) and _fu.rate(3, 1) == 0.75 and _fu.rate(0, 0) is None
S2 = _fu.stats(con)
assert S2["kept_rate"] == 0.5 and S2["plans_ok"] == 1 and S2["plans_broken"] == 0 and S2["avg_days"] is not None, S2
assert S2["due_today"] == con.execute("SELECT COUNT(*) FROM followups WHERE status = 'open' AND due_date = ?", (day(0),)).fetchone()[0]
for tab in ("today", "upcoming", "closed", "awn"):                                           # sub-tabs and tiles render
    page = lead.get(f"/followups?tab={tab}").get_data(as_text=True)
    assert all(x in page for x in ("Promise-kept rate", "Average days to close", "Plans on track", "Awn calls",
                                   'class="tabs"', 'class="filter-bar"')), tab
    assert ">50%<" in page, tab
page = lead.get("/followups?tab=closed").get_data(as_text=True)
assert "Kept" in page and "Broken" in page and 'class="tab on"' in page and "tip-followups_page" in page and "tip-actions_page" not in page
page = col.get("/followups?tab=upcoming").get_data(as_text=True)
assert f'/followups/{fid(fc, "retry")}/close' in page and 'name="csrf"' in page and "Try again later" in page
assert "Run Awn now" in lead.get("/followups?tab=awn").get_data(as_text=True) and "Run Awn now" not in col.get("/followups?tab=awn").get_data(as_text=True)
page = col.get(f"/customer/{fc}").get_data(as_text=True)
assert "Open follow-ups" in page and "Call again" in page and 'name="promise_date"' in page and 'id="log-contact"' in page
assert "Follow-ups due today" in col.get("/").get_data(as_text=True)
assert "promise-kept rate" in lead.get("/insights").get_data(as_text=True)
resp = lead.get("/followups/export.csv?tab=closed")
body = resp.get_data(as_text=True)
assert resp.status_code == 200 and body.startswith("﻿") and list(_csv.reader(io.StringIO(body[1:])))[0] == _app.FU_CSV
assert _json.loads(con.execute("SELECT detail FROM audit WHERE action = 'export follow-ups' ORDER BY id DESC LIMIT 1").fetchone()[0])["tab"] == "closed"
rows = list(_csv.reader(io.StringIO(col.get("/followups/export.csv?tab=upcoming").get_data(as_text=True)[1:])))[1:]
assert rows and {r[0] for r in rows} <= mine1                                               # collectors: own only
resp = lead.get("/actions?show=sms")                                                         # old Action Log: the Awn sub-tab
assert resp.status_code == 302 and resp.headers["Location"].endswith("/followups?tab=awn&show=sms")
assert lead.get("/actions").headers["Location"].endswith("/followups?tab=awn")
# The monthly sheet closes what it can check: only tasks made before its REPORT_DATE (1/31/2026).
sc_of = {c: (i, nd, na) for c, i, nd, na in con.execute("SELECT CUSTOMER_NO, in_scope, next_due, next_amount FROM scores")}
ok_c = next(c for c, (i, nd, na) in sc_of.items() if i and not na and not con.execute("SELECT 1 FROM followups WHERE CUSTOMER_NO = ?", (c,)).fetchone())
unpaid_c = next(c for c, (i, nd, na) in sc_of.items() if i and not nd and (na or 0) > 0 and c not in (ctl, nonctl))  # real OVD1
late_c = next(c for c, (i, nd, na) in sc_of.items() if not i)
con.execute("INSERT INTO customers (CUSTOMER_NO, RM_SEGMENT) VALUES ('999999990', 'Retail')")  # no longer owing: not in scores
old, new_ = "2026-01-10T10:00:00", _dt.now().isoformat(timespec="seconds")
seeded = {(ok_c, "promise", "2026-01-20", old): "kept", (unpaid_c, "promise", "2026-01-20", old): "broken",
          (late_c, "promise", "2026-01-20", old): "broken", (ok_c, "plan_check", "2026-01-11", old): "on_track",
          ("999999990", "retry", "2026-01-12", old): "resolved", (unpaid_c, "plan_check", "2026-01-11", old): "broken",
          (late_c, "retry", "2026-01-12", old): None,                                            # still owing: stays open
          (ok_c, "escalation", "2026-02-15", old): None, (unpaid_c, "retry", "2026-01-20", new_): None}  # made after REPORT_DATE
ids = {k: con.execute("INSERT INTO followups (CUSTOMER_NO, kind, due_date, created_at) VALUES (?, ?, ?, ?)", k).lastrowid for k in seeded}
promise_later = con.execute("INSERT INTO followups (CUSTOMER_NO, kind, due_date, created_at) VALUES (?, 'promise', '2026-02-15', ?)",
                            (unpaid_c, old)).lastrowid                                       # not yet due on the sheet: open
con.commit()
assert risk.post("/rescore", data={"csrf": rtok}).status_code == 302                        # the same hook as the monthly upload
for k, want in seeded.items():
    got = con.execute("SELECT status, result, closed_by FROM followups WHERE id = ?", (ids[k],)).fetchone()
    assert (got[1] if want else got[0]) == (want or "open") and got[2] is None, (k, tuple(got))
assert con.execute("SELECT status FROM followups WHERE id = ?", (promise_later,)).fetchone()[0] == "open"
assert "kept" in con.execute("SELECT detail FROM audit WHERE action = 'follow-ups closed by the monthly sheet' ORDER BY id DESC").fetchone()[0]
assert "Promise broken" in lead.get(f"/customer/{unpaid_c}").get_data(as_text=True)
# Demo phones: 10 digits starting 070, stable across runs, never over a real mobile.
dm = _app.demo_mobile("100000001")
assert len(dm) == 10 and dm.isdigit() and dm.startswith("070") and dm == _app.demo_mobile("100000001") != _app.demo_mobile("100000002")
con.execute("UPDATE customers SET mobile = '+962 79 123 4567', mobile_demo = 0 WHERE CUSTOMER_NO = ?", (fa,))
con.execute("UPDATE customers SET mobile = NULL WHERE CUSTOMER_NO = ?", (fb,))
_app.fill_demo_phones(con)
con.commit()
assert tuple(con.execute("SELECT mobile, mobile_demo FROM customers WHERE CUSTOMER_NO = ?", (fa,)).fetchone()) == ("+962 79 123 4567", 0)
assert tuple(con.execute("SELECT mobile, mobile_demo FROM customers WHERE CUSTOMER_NO = ?", (fb,)).fetchone()) == (_app.demo_mobile(fb), 1)
page = col.get(f"/customer/{fb}").get_data(as_text=True)
assert "demo-badge" in page and "070 is not issued in Jordan" in page and _app.demo_mobile(fb) in page
assert "demo-badge" not in col.get(f"/customer/{fa}").get_data(as_text=True)
# Awn live: never dials or texts a demo number (mocked API, nothing leaves the machine).
real_c = next(r["CUSTOMER_NO"] for r in _app.awn_candidates(con, st) if r["unpaid"])
con.execute("UPDATE customers SET mobile = '+962 79 000 0001', mobile_demo = 0 WHERE CUSTOMER_NO = ?", (real_c,))
con.commit()
awn.save_config("https://awn.test.internal", "awn-test-key-123456")
dialled = []
awn.urllib.request.urlopen = lambda req, timeout: dialled.append(_json.loads(req.data)["to"]) or FakeResp(
    b'{"call_id": "C-2", "status": "completed", "outcome": "promise_to_pay", "summary": "Will pay", "transcript": []}')
assert awn.mode() == "live" and all(not r["mobile_demo"] for r in _app.awn_candidates(con, st))
_app.run_awn(con)
awn.urllib.request.urlopen = real_urlopen
awn.clear_config()
assert dialled and set(dialled) == {"+962 79 000 0001"}, dialled                            # only the real number
assert opened(real_c) == [("promise", day(7))]                                              # unpaid: + promise_days
# Awn in simulation finds the OVD1 clients (due today, the report date as installment date); transfers become hand-offs.
cands = _app.awn_candidates(con, st)
assert any(r["unpaid"] for r in cands) and all(r["next_due"] == "2026-01-31" for r in cands if r["unpaid"])
real_call = awn.place_call
awn.place_call = lambda ctx: {"ref": "SIM-CALL-1", "answered": True, "intent": "asked_for_human", "feedback": "A person, please",
                              "solution": "Transferred", "outcome": "transferred", "transcript": [], "mode": "simulation"}
counts = _app.run_awn(con)
awn.place_call = real_call
called = [r for r in cands if (r["override_tier"] or r["tier"]) in ("High", "Medium")]                  # Awn calls these
assert counts.get("transferred") == len(called), (counts, len(called))
# Low-risk clients short of funds (not called) get a tracked WhatsApp reminder: each one waits for its due date or, after
# "I need to speak to a person", becomes a branch task; every branch task has its answer at once.
assert counts.get("whatsapp", 0) == counts.get("branch_task", 0) - counts["transferred"] + counts.get("waiting_due_date", 0), counts
assert counts.get("branch_resolved", 0) == counts.get("branch_task", 0), counts
for r in called:                                                                            # the branch task replaces the call-back
    assert ("awn_handoff", day(0)) not in opened(r["CUSTOMER_NO"]), r["CUSTOMER_NO"]
assert con.execute("SELECT COUNT(*) FROM action_log WHERE due_date = '2026-01-31' AND mode = 'simulation'").fetchone()[0] >= sum(r["unpaid"] for r in cands)
assert all(tuple(con.execute("SELECT channel, state IN ('PAID', 'ACTION_TAKEN', 'NOT_PAID'), resolved_by LIKE 'Branch %' FROM workflows "
                             "WHERE CUSTOMER_NO = ? AND due_date = ?", (r["CUSTOMER_NO"], r["next_due"])).fetchone())
           == ("branch", 1, 1) for r in called)                                             # transferred -> the branch, in Appian -> result
_rows = con.execute("SELECT a.status, a.next_step, w.task_ref FROM action_log a JOIN workflows w ON w.call_ref = a.ref AND w.CUSTOMER_NO = a.CUSTOMER_NO "
                    "WHERE a.channel = 'call' AND a.outcome = 'transferred' AND a.due_date = '2026-01-31'").fetchall()
assert _rows and all(st == "Sent to branch" and ref in nxt and "in Appian; resolve by" in nxt for st, nxt, ref in _rows), [tuple(x) for x in _rows[:2]]
assert not _app.awn_candidates(con, st)                                                     # actioned: not twice for this installment
h1 = called[0]["CUSTOMER_NO"]                                                               # the call-back is replaced
a1, res1 = con.execute("SELECT source_id, result FROM followups WHERE CUSTOMER_NO = ? AND kind = 'awn_handoff'", (h1,)).fetchone()
assert res1 == "superseded" and con.execute("SELECT status FROM action_log WHERE id = ?", (a1,)).fetchone()[0] == "Sent to branch"
assert lead.post(f"/actions/{a1}/handled", data={"csrf": ltok, "outcome": "Reached - will pay on time"}).status_code == 404
# An older hand-off still open (before the workflow): the daily job moves it to a branch task in Appian.
con.execute("DELETE FROM workflows WHERE CUSTOMER_NO = ?", (h1,))
con.execute("UPDATE followups SET status = 'open', result = NULL WHERE source_id = ? AND kind = 'awn_handoff'", (a1,))
con.execute("UPDATE action_log SET status = 'Awaiting human', next_step = 'A colleague calls the customer back today' WHERE id = ?", (a1,))
con.commit()
assert _app.handoffs_to_branch(con) == 1 and _app.handoffs_to_branch(con) == 0                  # once
assert con.execute("SELECT state FROM workflows WHERE CUSTOMER_NO = ?", (h1,)).fetchone()[0] == "BRANCH_TASK"
assert "in Appian" in con.execute("SELECT next_step FROM action_log WHERE id = ?", (a1,)).fetchone()[0]
con.commit()
# Arabic labels on the Follow-up tab.
lead.get("/lang/ar?next=/followups")
page = lead.get("/followups").get_data(as_text=True)
assert all(x in page for x in (">المتابعة<", "نسبة الوفاء بالوعود", "مكالمات عون", "متوسط أيام الإغلاق", "تصدير (CSV)")), "Arabic"
lead.get("/lang/en?next=/followups")

# 30. Appearance: Light by default, Dark as a per-user choice in Settings -> Appearance (every role).
c30, tok30 = client_for("collector1")
assert 'data-theme="light"' in c30.get("/").get_data(as_text=True)
page = c30.get("/settings?tab=appearance").get_data(as_text=True)
assert page.count('name="theme"') == 2 and "Appearance" in page
assert c30.post("/settings/theme", data={"csrf": tok30, "theme": "neon"}).status_code == 400
assert c30.post("/settings/theme", data={"csrf": tok30, "theme": "dark"}).status_code == 302
assert 'data-theme="dark"' in c30.get("/alerts").get_data(as_text=True)
assert 'data-theme="light"' in client_for("lead1")[0].get("/").get_data(as_text=True)   # one user's choice only
c30.post("/settings/theme", data={"csrf": tok30, "theme": "light"})
css = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "style.css"), encoding="utf-8").read()
assert ':root[data-theme="light"]' in css and "--chart-high: #C6311D" in css

# 31. Audit log: AI explanation per row (plain words + why it matters) and an anomaly review with reasons.
import auditai  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
assert auditai.explain("re-score", "risk1", '{"Low": 30372, "High": 3454}') == "risk1 re-scored every client: 3,454 High, 30,372 Low."
assert "tier_high 0.3 → 0.35" in auditai.explain("change settings", "risk1", '{"tier_high": [0.3, 0.35]}')
assert auditai.explain("login", "risk1", "") == "risk1 signed in to Nabd."
assert auditai.explain("something new", None, "x").startswith("The system: something new")      # unknown actions still read
base_t = datetime(2026, 11, 2, 9, 0)
hist = [{"id": i, "at": (base_t + timedelta(hours=3 * i)).isoformat(), "username": ["lead1", "risk1", "collector1"][i % 3],
         "action": ["view customer", "log contact", "login"][i % 3], "detail": "999000001"} for i in range(60)]
burst_at = base_t + timedelta(days=9, hours=2)
hist += [{"id": 100 + k, "at": (burst_at + timedelta(seconds=13 * k)).isoformat(), "username": "risk1", "action": "login",
          "detail": ""} for k in range(5)]
hist += [{"id": 200 + k, "at": (burst_at + timedelta(minutes=30, seconds=20 * k)).isoformat(), "username": None,
          "action": "login failed", "detail": "admin"} for k in range(3)]
v = auditai.review(hist)
assert v[104][0] == "Unusual" and "sign-ins by risk1" in v[104][1], v[104]              # 5 sign-ins in about a minute
assert v[202][0] == "Unusual" and "3 failed sign-ins" in v[202][1], v[202]
assert sum(v[i][0] == "Unusual" for i in range(60)) <= 6                                  # ordinary days stay Normal
assert auditai.review([]) == {} and auditai.review(hist[:5])[0][0] in ("Normal", "Unusual")  # tiny logs still work
r31, _ = client_for("risk1")
page = r31.get("/settings?tab=audit").get_data(as_text=True)
assert "AI explanation" in page and "AI review" in page and "signed in to Nabd." in page
assert r31.get("/settings?tab=audit&ai=unusual").status_code == 200
assert client_for("lead1")[0].get("/settings?tab=audit").status_code == 403

# 32. Follow-up with nothing created yet: explain why and offer the next step (not an empty list of zeros).
con.execute("DELETE FROM followups"); con.commit()
r32, rtok32 = client_for("risk1")
page = r32.get("/followups").get_data(as_text=True)
assert "No follow-ups yet on this data" in page and 'name="next" value="followups"' in page and "Credit risk cannot log calls" in page
cpage = client_for("collector1")[0].get("/followups").get_data(as_text=True)
assert "Open my call list" in cpage and 'name="next" value="followups"' not in cpage      # collectors: to Alerts, no Awn
resp = r32.post("/actions/run", data={"csrf": rtok32, "window": "week", "next": "followups"})
assert resp.status_code == 302 and resp.headers["Location"].endswith("/followups?tab=today"), resp.headers["Location"]
if con.execute("SELECT COUNT(*) FROM followups").fetchone()[0]:                         # Awn found clients: empty state gone
    assert "No follow-ups yet on this data" not in r32.get("/followups").get_data(as_text=True)
assert r32.post("/actions/run", data={"csrf": rtok32}).headers["Location"].endswith("tab=awn")  # Awn tab button unchanged

# 33. Jev provider: a freellmapi- key goes to the local FreeLLMAPI proxy (same decisions API) with clef; others to Jev.
assert evalagent.endpoint("freellmapi-" + "0" * 20) == (evalagent.FREELLMAPI_URL, "clef")
assert evalagent.endpoint("ts-" + "0" * 20) == (evalagent.JEV_URL, "jev-latest")
assert evalagent.provider("freellmapi-x") == "FreeLLMAPI" and evalagent.provider("ts-x") == "Jev"

# 34. Retrain now: works on every press, reports what it did, refuses a parallel run, never a 500 page.
import app as app_mod  # noqa: E402
r34, tok34 = client_for("risk1")
assert 'data-busy="Retraining' in r34.get("/settings?tab=model").get_data(as_text=True)
resp = r34.post("/model/train", data={"csrf": tok34}, follow_redirects=True)
assert resp.status_code == 200 and "Retrained at" in resp.get_data(as_text=True) and "clients:" in resp.get_data(as_text=True)
assert "Retrained at" in r34.post("/model/train", data={"csrf": tok34}, follow_redirects=True).get_data(as_text=True)  # again
app_mod.TRAIN_LOCK.acquire()
assert "already running" in r34.post("/model/train", data={"csrf": tok34}, follow_redirects=True).get_data(as_text=True)
app_mod.TRAIN_LOCK.release()
_orig = app_mod.run_training
app_mod.run_training = lambda con: (_ for _ in ()).throw(RuntimeError("disk full"))
resp = r34.post("/model/train", data={"csrf": tok34}, follow_redirects=True)
assert resp.status_code == 200 and "Retrain failed, the previous model is still in use: disk full" in resp.get_data(as_text=True)
app_mod.run_training = _orig
assert not app_mod.TRAIN_LOCK.locked()                                                  # released after a failure
c34, ctok34 = client_for("collector1")
assert c34.post("/model/train", data={"csrf": ctok34}).status_code == 403

# 35. A long write (retrain, import, nightly job) makes other writers wait, not fail with "database is locked".
import threading  # noqa: E402
import sqlite3  # noqa: E402
blocker = sqlite3.connect(app_mod.DB_PATH, check_same_thread=False); blocker.execute("BEGIN IMMEDIATE")
threading.Timer(6, blocker.commit).start()                                            # longer than SQLite's 5 s default
_r = r34.post("/settings/theme", data={"csrf": tok34, "theme": "light"}); assert _r.status_code == 302, (_r.status_code, _r.get_data(as_text=True)[-600:])
assert connect().execute("PRAGMA journal_mode").fetchone()[0] == "wal"
# Scenario forecasts on the Retail DATA sheet: trained with the main model and filled in per client.
_b = app_mod.ml.load(app_mod.MODEL_PATH)
if _b and _b.get("kind") == "snapshot":
    assert set(_b["meta"]["scenarios"]) == {"unpaid", "schedule"}, _b["meta"]["scenarios"]
    filled = connect().execute("SELECT COUNT(*) FROM scores WHERE in_scope = 1 AND scenario_probs IS NOT NULL").fetchone()[0]
    assert filled > 0 and filled == connect().execute("SELECT COUNT(*) FROM scores WHERE in_scope = 1").fetchone()[0]
    print("scenario models:", {k: round(v.get("auc", 0), 3) if "auc" in v else v for k, v in _b["meta"]["scenarios"].items()})

# 36. Dashboard headline: calls within 7 working days, high-risk count and exposure, unpaid today, portfolio at risk.
import insights  # noqa: E402
from datetime import date as _d  # noqa: E402
assert insights.working_days_end(_d(2026, 12, 6)) == _d(2026, 12, 14)          # Sunday: Sun-Thu, then Sun, Mon
assert insights.working_days_end(_d(2026, 12, 10)) == _d(2026, 12, 20)         # Thursday: skips Fri/Sat twice
assert insights.working_days_end(_d(2026, 12, 11)) == _d(2026, 12, 21)         # Friday is off: starts Sunday
assert insights.working_days_end(_d(2026, 12, 6), 5) == _d(2026, 12, 10)
import duecal  # noqa: E402
_ln = {"day": 25, "start": _d(2024, 1, 25), "end": _d(2027, 1, 25)}
assert duecal.next_due(_ln, _d(2026, 12, 6)) == _d(2026, 12, 25) and duecal.next_due(_ln, _d(2026, 12, 26)) == _d(2027, 1, 25)
assert duecal.next_due(_ln, _d(2027, 1, 26)) is None                              # past maturity
page = client_for("risk1")[0].get("/").get_data(as_text=True)
assert "alerts unpaid today or due by" not in page and "Risk exposure" not in page and " JOD of " not in page  # removed on request
for words in ("clients need a call within 7 working days", "high-risk clients", "installments unpaid today",
              "High/Medium Clients Flagged"):
    assert words in page, words
assert "portfolio at risk" not in page
# Clients Flagged is by balance: High + Medium balance ÷ balance of every watched client.
_rows = [r for r in con.execute("SELECT COALESCE(sc.override_tier, sc.tier) AS t, (SELECT SUM(ABS(JOD)) FROM products p "
                                "WHERE p.CUSTOMER_NO = sc.CUSTOMER_NO) AS b FROM scores sc WHERE sc.in_scope = 1")]
_share = sum(b or 0 for t, b in _rows if t in ("High", "Medium")) / sum(b or 0 for _, b in _rows)
assert f"{_share * 100:.1f}%" in page, _share                                   # the ring and its tip stay by balance
_hm = sum(1 for t, _ in _rows if t in ("High", "Medium"))
assert f"<b>{_hm:,}</b><span>High/Medium Clients Flagged</span>" in page, _hm   # the big number is the client count
assert "instalment" not in page.lower().replace("installment", "")              # spelling: installment
# Customer Experience Index: the average of the parts that have data; each part moves the way its formula says.
import insights as _ins  # noqa: E402
assert 'id="cx-title"' in page and "Customer Experience Index" in page
assert page.index('id="wfr-title"') < page.index('id="cx-title"') < page.index('id="br-title"')  # below Early-warning results
cx0 = _ins.cx_index(con)
_have = [p["pct"] for p in cx0["parts"] if p["pct"] is not None]
assert _have and cx0["score"] == round(sum(_have) / len(_have)) and 0 <= cx0["score"] <= 100
_cxhtml = page[page.index('id="cx-title"'):page.index("</section>", page.index('id="cx-title"'))]
assert _cxhtml.count('class="donut cx-donut"') == len(_have) and 'class="chart bars"' not in _cxhtml   # four rings, no bars
_cx_id = con.execute("SELECT CUSTOMER_NO FROM customers WHERE CUSTOMER_NO NOT IN (SELECT CUSTOMER_NO FROM action_log) "
                     "AND CUSTOMER_NO NOT IN (SELECT CUSTOMER_NO FROM contacts) LIMIT 1").fetchone()[0]
_now = date.today().isoformat() + "T10:00:00"
con.executemany("INSERT INTO action_log (CUSTOMER_NO, at, channel, status, trigger, outcome, mode) VALUES (?, ?, ?, ?, 'cx test', ?, 'simulation')",
                [(_cx_id, _now, "call", "No answer", "no_answer")] + [(_cx_id, _now, "sms", "Delivered", "sent")] * 3)
cx1 = {p["label"]: p for p in _ins.cx_index(con)["parts"]}
_p0 = {p["label"]: p for p in cx0["parts"]}
assert (cx1["Reached"]["den"], cx1["Reached"]["num"]) == (_p0["Reached"]["den"] + 1, _p0["Reached"]["num"])  # an unanswered call
assert cx1["Good outcome"]["den"] == _p0["Good outcome"]["den"]                                             # not reached: not judged
assert (cx1["Not over-contacted"]["den"], cx1["Not over-contacted"]["num"]) == (_p0["Not over-contacted"]["den"] + 1,
                                                                                _p0["Not over-contacted"]["num"])  # 4 touches
con.execute("DELETE FROM action_log WHERE trigger = 'cx test'"); con.commit()
assert _ins.cx_index(con) == cx0
assert client_for("risk1")[0].get("/alerts?tiers=high").status_code == 200

# 37. "Other Loans" is shown as "Credit Card Loans" on every page and in CSV exports; the stored data keeps SUB_TYPE.
assert app_mod.shown("Other Loans: 12") == "Credit Card Loans: 12" and app_mod.shown(5) == 5
assert app_mod._csv_cell("Other Loans") == "Credit Card Loans"
with app.test_request_context():
    from flask import render_template_string  # noqa: E402
    assert render_template_string("{{ x }}", x="Other Loans") == "Credit Card Loans"

# 38. One date format on every screen: DD/MM/YYYY, HH:MM when there is a time.
from datetime import datetime as _dtm  # noqa: E402
assert app_mod.show_date("2026-12-06") == "06/12/2026" and app_mod.show_date("2026-12-06T14:04:16") == "06/12/2026 14:04"
assert app_mod.show_date("12/31/2025") == "31/12/2025" and app_mod.show_date("1/5/2026") == "05/01/2026"            # sheet m/d/yyyy in
assert app_mod.show_date(_d(2026, 12, 10)) == "10/12/2026" and app_mod.show_date(_dtm(2026, 1, 2, 3, 4)) == "02/01/2026 03:04"
assert app_mod.show_date(None) is None and app_mod.show_date("not a date") == "not a date"
for url in ("/", "/alerts", "/followups", "/calendar", "/settings?tab=audit"):
    html = client_for("risk1")[0].get(url).get_data(as_text=True)
    shown_text = re.sub(r'<[^>]+>|value="[^"]*"', " ", html)                     # visible text only, not inputs/links
    assert not re.search(r"20\d\d-\d\d-\d\d", shown_text), (url, re.search(r".{30}20\d\d-\d\d-\d\d.{10}", shown_text))

# 39. Early-warning workflow (flowchart): 7-working-day trigger, three call branches, branch SLA, analytics, webhooks.
import workflow as W  # noqa: E402
NOHOL = set()
assert W.add_working_days(_d(2026, 12, 10), 2, NOHOL) == _d(2026, 12, 14)                 # Thu + 2 -> skips Fri/Sat
assert W.add_working_days(_d(2026, 12, 10), 2, {_d(2026, 12, 13)}) == _d(2026, 12, 15)    # a holiday is skipped too
assert W.add_working_days(_d(2025, 12, 31), 1, NOHOL) == _d(2026, 1, 4)                   # 1 Jan is a fixed holiday
assert W.due_window(_d(2026, 12, 6), NOHOL) == (_d(2026, 12, 14), _d(2026, 12, 15))       # Sunday: due Tue 15th
assert W.due_window(_d(2026, 12, 10), NOHOL)[1] == _d(2026, 12, 21)
_pay = {}
W.payment_status = lambda wf: (_pay.get(wf["CUSTOMER_NO"], False), "test")                # core banking, scripted
wcon = connect()
wcon.execute("DELETE FROM workflows")
def wf_new(cid, due="2026-12-15"):
    return W.start(wcon, cid, due, 250.0, "101")
# Branch 1A: answered, paid -> verified -> PAID (Awn direct)
_pay["W1"] = True
assert W.on_call(wcon, wf_new("W1"), "paid")["state"] == "PAID"
assert wf_new("W1") is None                                                                 # one workflow per installment
# Branch 1A, not yet visible in core banking -> treated as a promise until the due date
assert W.on_call(wcon, wf_new("W1b"), "paid")["channel"] == "promise"
# Branch 1B: promised -> waiting -> due date -> PAID / NOT_PAID
w2 = W.on_call(wcon, wf_new("W2", "2026-12-07"), "promise_to_pay")
assert (w2["state"], w2["channel"]) == ("WAITING_DUE_DATE", "promise")
# Branch 2: no answer -> WhatsApp -> waiting
w3 = W.on_call(wcon, wf_new("W3", "2026-12-07"), "no_answer", send_sms=lambda: "SMS-1")
assert (w3["state"], w3["channel"], w3["sms_ref"]) == ("WAITING_DUE_DATE", "sms", "SMS-1")
_pay["W2"] = True
assert W.evaluate_due(wcon, _d(2026, 12, 6)) == {"PAID": 0, "NOT_PAID": 0}                 # not due yet
assert W.evaluate_due(wcon, _d(2026, 12, 7)) == {"PAID": 1, "NOT_PAID": 1}                 # W2 paid, W3 not
assert W.get(wcon, w3["id"])["state"] == "NOT_PAID"
# Branch 3: human interaction -> Appian task, 2-working-day SLA, five resolutions, grace <= 15
w4 = W.on_call(wcon, wf_new("W4"), "transferred", today=_d(2026, 12, 10))
assert (w4["state"], w4["channel"], w4["sla_deadline"]) == ("BRANCH_TASK", "branch", "2026-12-14")
assert w4["task_ref"].startswith("SIM-APPIAN-") or W.mode("appian") == "live"
for bad in (dict(outcome="ACTION_TAKEN", action_type="GRACE_PERIOD", grace_days=16), dict(outcome="ACTION_TAKEN", action_type="GRACE_PERIOD"),
            dict(outcome="ACTION_TAKEN", action_type="WAIVE"), dict(outcome="MAYBE")):
    try:
        W.resolve_branch(wcon, w4, **bad)
        raise AssertionError(bad)
    except W.Invalid:
        pass
assert W.sla_monitor(wcon, _d(2026, 12, 14)) == 0 and W.sla_monitor(wcon, _d(2026, 12, 15)) == 1   # overdue the day after
assert W.sla_monitor(wcon, _d(2026, 12, 16)) == 0                                                  # flagged once
w4 = W.resolve_branch(wcon, W.get(wcon, w4["id"]), "ACTION_TAKEN", "GRACE_PERIOD", "15", by="Branch 101")
assert (w4["state"], w4["action_type"], w4["grace_days"]) == ("ACTION_TAKEN", "GRACE_PERIOD", 15)
for cid, args, want in (("W5", ("ACTION_TAKEN", "PAID"), "PAID"), ("W6", ("NOT_PAID",), "NOT_PAID"),
                        ("W7", ("ACTION_TAKEN", "RESCHEDULE", 30), "ACTION_TAKEN")):        # grace_days ignored for others
    w = W.resolve_branch(wcon, W.on_call(wcon, wf_new(cid), "declined"), *args)
    assert w["state"] == want and (w["grace_days"] is None)
try:                                                                                        # no transition out of a result
    W.on_call(wcon, W.get(wcon, w4["id"]), "paid")
    raise AssertionError("terminal state moved")
except W.Invalid:
    pass
wcon.commit()
A = W.analytics(wcon)
assert A["overall"]["total"] == 7 and A["overall"]["PAID"] == 3 and A["overall"]["ACTION_TAKEN"] == 2 and A["overall"]["NOT_PAID"] == 2
assert abs(A["overall"]["commitment_pct"] - 5 / 7) < 1e-9 and A["by_channel"]["WhatsApp"]["NOT_PAID"] == 1
assert A["by_branch"]["101"]["total"] == 7 and A["open"] == {"WAITING_DUE_DATE": 1}
# Webhooks: token required; invalid input is a 422 and changes nothing
anon = app.test_client()
tok_hdr = {"X-Nabd-Token": W.api_token()}
w8 = W.on_call(wcon, wf_new("W8"), "transferred"); wcon.commit()
assert anon.post(f"/api/appian/tasks/{w8['task_ref']}/resolve", json={"outcome": "NOT_PAID"}).status_code == 401
r = anon.post(f"/api/appian/tasks/{w8['task_ref']}/resolve", json={"outcome": "ACTION_TAKEN", "action_type": "GRACE_PERIOD", "grace_days": 20}, headers=tok_hdr)
assert r.status_code == 422 and "15" in r.get_json()["error"] and W.get(connect(), w8["id"])["state"] == "BRANCH_TASK"
r = anon.post(f"/api/appian/tasks/{w8['task_ref']}/resolve", json={"outcome": "ACTION_TAKEN", "action_type": "POSTPONE", "employee": "E1"}, headers=tok_hdr)
assert r.status_code == 200 and r.get_json()["state"] == "ACTION_TAKEN"
W.start(wcon, "W9", "2026-12-20", 100, "102", call_ref="CALL-9"); wcon.commit()
r = anon.post("/api/awn/calls/CALL-9/outcome", json={"outcome": "promise_to_pay"}, headers=tok_hdr)
assert r.status_code == 200 and r.get_json()["state"] == "WAITING_DUE_DATE"
assert anon.post("/api/awn/calls/NOPE/outcome", json={"outcome": "paid"}, headers=tok_hdr).status_code == 404
assert anon.get("/api/nabd/analytics").status_code == 401 and anon.get("/api/nabd/analytics", headers=tok_hdr).get_json()["overall"]["total"] == 8
assert client_for("risk1")[0].get("/api/nabd/analytics").status_code == 200
for _c, _ref in (("W10", "WA-10"), ("W11", "WA-11")):                                    # WhatsApp reply buttons, from Awn
    W.on_call(wcon, W.start(wcon, _c, "2026-12-20", 100, "102"), "no_answer", send_sms=lambda r=_ref: r)
wcon.commit()
_wa = lambda ref: connect().execute("SELECT * FROM workflows WHERE sms_ref = ?", (ref,)).fetchone()  # noqa: E731
assert anon.post("/api/awn/messages/WA-10/reply", json={"reply": "pay"}).status_code == 401
r = anon.post("/api/awn/messages/WA-10/reply", json={"reply": "maybe"}, headers=tok_hdr)
assert r.status_code == 422 and _wa("WA-10")["wa_reply"] is None
r = anon.post("/api/awn/messages/WA-10/reply", json={"reply": "pay"}, headers=tok_hdr)
assert r.status_code == 200 and r.get_json()["state"] == "WAITING_DUE_DATE" and _wa("WA-10")["wa_reply"] == "pay"
r = anon.post("/api/awn/messages/WA-11/reply", json={"reply": "human"}, headers=tok_hdr)
assert r.status_code == 200 and r.get_json()["channel"] == "branch" and r.get_json()["task_ref"]
assert _wa("WA-11")["state"] in W.TERMINAL                                                 # the branch answer is in at once
assert anon.post("/api/awn/messages/WA-10/reply", json={"reply": "human"}, headers=tok_hdr).status_code == 422   # one reply only
page = client_for("lead1")[0].get("/followups?tab=branch").get_data(as_text=True)
assert "Appian branch tasks" in page and "Deadline (2 working days)" in page
for url in ("/followups?tab=awn", "/followups?tab=branch", "/followups", "/settings"):          # no "simulation" wording on screen
    shown_txt = re.sub(r"<[^>]+>", " ", client_for("risk1")[0].get(url).get_data(as_text=True)).lower()
    assert "simulat" not in shown_txt and "محاكاة" not in shown_txt and not re.search(r"\bsms\b", shown_txt), url
assert "Nabd risk analysis: payment commitment" in client_for("risk1")[0].get("/insights").get_data(as_text=True)
wcon.execute("DELETE FROM workflows"); wcon.commit()
assert app_mod.run_workflow(connect(), _d(2026, 12, 11))["awn"] == "not a working day"                # Friday: no calls
_hol = {_d(2026, 12, 14)}                                                                          # windows chain over a holiday
assert W.due_window(_d(2026, 12, 10), _hol)[1] == W.due_window(_d(2026, 12, 13), _hol)[0] and W.due_window(_d(2026, 12, 13), _hol)[1] == W.due_window(_d(2026, 12, 15), _hol)[0]

# 40. Appian not connected yet: every branch task gets the branch's answer as soon as it opens; results feed the analytics as
#     whole percentages that add up to 100 and match on the Dashboard card, Insights and the Appian branch tasks tab.
for i in range(400):                                                                      # only valid, seeded outcomes
    fake = {"CUSTOMER_NO": f"D{i}", "due_date": "2026-12-15"}
    pick = W.demo_branch_resolution(fake)
    assert pick == W.demo_branch_resolution(fake)
    outcome, kind, grace = pick
    assert (outcome, kind) == ("NOT_PAID", None) or (outcome == "ACTION_TAKEN" and kind in W.ACTIONS), pick
    assert (1 <= grace <= W.MAX_GRACE) if kind == "GRACE_PERIOD" else grace is None, pick
wcon.execute("DELETE FROM workflows")
opened = [W.on_call(wcon, wf_new(f"B{i}", "2026-12-20"), "transferred", today=_d(2026, 12, 10)) for i in range(60)]
assert {w["sla_deadline"] for w in opened} == {"2026-12-14"}                              # Thu + 2 working days = Mon
_real_mode = W.mode
W.mode = lambda name: "live"                                                              # Appian live: the branch answers there
assert W.demo_branch_resolution(opened[0]) is None and W.demo_resolve(wcon) == {}
W.mode = _real_mode
got = W.demo_resolve(wcon)                                                                # opened today: answered now
assert sum(got.values()) == 60 and set(got) <= {"PAID", "NOT_PAID", *W.ACTIONS} and "PAID" in got and "NOT_PAID" in got, got
rows = wcon.execute("SELECT * FROM workflows").fetchall()
assert all(r["state"] in W.TERMINAL and r["resolved_by"] == "Branch 101" and r["closed_at"] for r in rows)
assert all((r["action_type"] == "GRACE_PERIOD") == (r["grace_days"] is not None) for r in rows)
assert all(1 <= r["grace_days"] <= 15 for r in rows if r["grace_days"] is not None)
assert all(r["sla_breached"] == 0 for r in rows)                                         # answered inside the 2-day SLA
before = [tuple(r) for r in rows]
assert W.demo_resolve(wcon) == {}                                                        # idempotent: never resolved twice
assert [tuple(r) for r in wcon.execute("SELECT * FROM workflows").fetchall()] == before
_late = W.on_call(wcon, wf_new("B99", "2026-12-21"), "transferred", today=_d(2026, 12, 10))
assert W.sla_monitor(wcon, _d(2026, 12, 15)) == 1 and sum(W.demo_resolve(wcon).values()) == 1   # missed run: overdue, then answered
W.on_call(wcon, wf_new("B98", "2026-12-21"), "no_answer", send_sms=lambda: "S")         # other channels: SMS, promise
_pay["B98"] = True; W.evaluate_due(wcon, _d(2026, 12, 21))
# WhatsApp replies: 1 "will pay on time" -> promise checked on the due date; 2 "a person" -> stage 3, an Appian branch task
_wp = W.on_call(wcon, wf_new("B97", "2026-12-21"), "message_only", send_sms=lambda: "S97")   # Low risk short of funds: no call
assert (_wp["state"], _wp["channel"], _wp["wa_reply"]) == ("WAITING_DUE_DATE", "sms", None)
_wp = W.on_reply(wcon, _wp, "pay")
assert (_wp["state"], _wp["channel"], _wp["wa_reply"]) == ("WAITING_DUE_DATE", "sms", "pay")
for _bad in (lambda: W.on_reply(wcon, _wp, "human"), lambda: W.on_reply(wcon, wf_new("B95", "2026-12-21"), "pay")):
    try:
        _bad(); raise AssertionError("one reply per waiting reminder")
    except W.Invalid:
        pass
_wh = W.on_reply(wcon, W.on_call(wcon, wf_new("B96", "2026-12-21"), "no_answer", send_sms=lambda: "S96"), "human", today=_d(2026, 12, 10))
assert (_wh["state"], _wh["channel"], _wh["wa_reply"], _wh["sla_deadline"]) == ("BRANCH_TASK", "branch", "human", "2026-12-14") and _wh["task_ref"]
assert sum(W.demo_resolve(wcon).values()) == 1 and W.get(wcon, _wh["id"])["state"] in W.TERMINAL
_pay["B97"] = False; W.evaluate_due(wcon, _d(2026, 12, 21))
assert W.get(wcon, _wp["id"])["state"] == "NOT_PAID"                                     # promised, not paid: not paid
wcon.execute("DELETE FROM workflows WHERE CUSTOMER_NO = 'B95'")
wcon.commit()
# Whole percentages: always add up to 100, Commitment = Paid + Action taken, each part within 1 point of the exact share.
for p_ in range(8):
    for a_ in range(8):
        for n_ in range(8):
            g_ = {"PAID": p_, "ACTION_TAKEN": a_, "NOT_PAID": n_}
            w_ = W.whole_pcts(g_)
            tot = p_ + a_ + n_
            if not tot:
                assert w_ == {"PAID": 0, "ACTION_TAKEN": 0, "NOT_PAID": 0, "commitment": 0}
                continue
            assert w_["PAID"] + w_["ACTION_TAKEN"] + w_["NOT_PAID"] == 100 and w_["commitment"] == w_["PAID"] + w_["ACTION_TAKEN"], g_
            assert all(abs(w_[k] - 100 * g_[k] / tot) < 1 for k in g_) and min(w_.values()) >= 0, (g_, w_)
            assert w_["NOT_PAID"] == int(100 * n_ / tot + 0.5 + 1e-9)                       # rounded half up
assert W.whole_pcts({"PAID": 1, "ACTION_TAKEN": 1, "NOT_PAID": 1}) == {"PAID": 34, "ACTION_TAKEN": 33, "NOT_PAID": 33, "commitment": 67}
A = W.analytics(wcon)
o = A["overall"]
assert o["total"] == 64 == o["PAID"] + o["ACTION_TAKEN"] + o["NOT_PAID"] and abs(o["paid_pct"] + o["action_pct"] + o["not_paid_pct"] - 1) < 1e-9
for g_ in [o, *A["by_channel"].values(), *A["by_branch"].values()]:
    assert sum(g_["pct"][k] for k in ("PAID", "ACTION_TAKEN", "NOT_PAID")) == 100
    assert abs(g_["commitment_pct"] - (g_["PAID"] + g_["ACTION_TAKEN"]) / g_["total"]) < 1e-9
assert sum(g_["total"] for g_ in A["by_channel"].values()) == o["total"] == sum(g_["total"] for g_ in A["by_branch"].values())
_rp = dict(A["wa_replies"])
assert [k for k, _ in A["wa_replies"]] == list(W.REPLIES.values()) and _rp["Will pay on time"]["NOT_PAID"] == 1
assert _rp["Asked for a person"]["total"] == 1 and _rp["No reply"]["PAID"] == 1
assert _rp["Will pay on time"]["total"] + _rp["No reply"]["total"] == A["by_channel"]["WhatsApp"]["total"]
assert A["by_channel"]["WhatsApp"]["NOT_PAID"] == 1 and [k for k, _ in A["channels"]] == list(W.CHANNELS.values())
assert sum(a["n"] for a in A["actions"].values()) == o["ACTION_TAKEN"] and "PAID" not in A["actions"]
if "GRACE_PERIOD" in A["actions"]:
    assert 1 <= A["actions"]["GRACE_PERIOD"]["avg_grace"] <= 15
lead = client_for("lead1")[0]
dash = lead.get("/").get_data(as_text=True)
card = dash[dash.index('class="card chart-card wf-card"'):]
card = card[:card.index("</section>")]
assert f"<b>{o['pct']['commitment']}%</b>" in card and all(f"{o['pct'][k]}%" in card for k in ("PAID", "ACTION_TAKEN", "NOT_PAID"))          # hero and bar
assert "Show as table" in card and 'data-tip="' in card and "style=" not in card
assert f"{A['by_channel']['Branch resolution']['pct']['commitment']}%" in card
ins = lead.get("/insights").get_data(as_text=True)
assert f"<b>{o['pct']['commitment']}%</b>" in ins and f"<b>{o['pct']['NOT_PAID']}%</b>" in ins          # same numbers
br = lead.get("/followups?tab=branch").get_data(as_text=True)
assert f"Commitment {A['by_channel']['Branch resolution']['pct']['commitment']}%" in br                # tab summary line
_cid = wcon.execute("SELECT CUSTOMER_NO FROM customers LIMIT 1").fetchone()[0]           # the client page shows the workflow
W.resolve_branch(wcon, W.on_call(wcon, W.start(wcon, _cid, "2026-12-22", 90.0, "101"), "declined", today=_d(2026, 12, 10)),
                 "ACTION_TAKEN", "GRACE_PERIOD", 9, by="Branch 101"); wcon.commit()
cpage = lead.get(f"/customer/{_cid}").get_data(as_text=True)
assert "Branch 101" in lead.get("/followups?tab=branch").get_data(as_text=True)      # each client's branch outcome
assert 'id="workflow"' in cpage and "Grace Period · 9 days" in cpage and "22/12/2026" in cpage and "Branch resolution" in cpage
for url in ("/", "/insights", "/followups?tab=branch"):                                    # no "simulation" wording
    shown_txt = re.sub(r"<[^>]+>", " ", lead.get(url).get_data(as_text=True)).lower()
    assert "simulat" not in shown_txt and "محاكاة" not in shown_txt, url
ar = client_for("lead1")[0]
ar.get("/lang/ar")
assert "نتائج الإنذار المبكر" in ar.get("/").get_data(as_text=True)
wcon.execute("DELETE FROM workflows"); wcon.commit()
assert "branch_resolved" in app_mod.run_workflow(connect(), _d(2026, 12, 11))
for url in ("/", "/followups?tab=awn", "/followups?tab=branch", "/followups", "/settings", "/insights"):   # no "demo" on screen
    seen = re.sub(r"<[^>]+>", " ", client_for("risk1")[0].get(url).get_data(as_text=True))
    assert not re.search(r"(?i)demo|تجريبي", seen.replace("إرسال تجريبي", "")), url

# 41. No answer -> WhatsApp -> core banking checks the payment on the due date (new calls and earlier ones).
nc = connect()
cid41 = nc.execute("SELECT CUSTOMER_NO FROM customers LIMIT 1").fetchone()[0]
nc.execute("DELETE FROM workflows WHERE CUSTOMER_NO = ?", (cid41,))
def _act(channel, outcome, ref):
    return nc.execute("INSERT INTO action_log (CUSTOMER_NO, at, channel, status, trigger, due_date, amount, outcome, next_step, ref, mode) "
                      "VALUES (?, '2026-12-01T10:00:00', ?, 'No answer', 't', '2026-12-03', 90, ?, 'Kind SMS sent if funds are short; collector follows up', ?, 'simulation')",
                      (cid41, channel, outcome, ref)).lastrowid
c_old, c_new = _act("call", "no_answer", "CALL-41a"), _act("call", "no_answer", "CALL-41b")
_act("sms", "sent", "SMS-41")
nc.execute("INSERT INTO followups (CUSTOMER_NO, kind, due_date, created_at, source_type, source_id) VALUES (?, 'retry', '2026-12-03', '2026-12-01', 'action', ?)", (cid41, c_new))
nc.commit()
assert app_mod.no_answers_to_due_check(nc) == 1 and app_mod.no_answers_to_due_check(nc) == 0       # one per installment, once
w41 = nc.execute("SELECT * FROM workflows WHERE CUSTOMER_NO = ? AND due_date = '2026-12-03'", (cid41,)).fetchone()
assert (w41["state"], w41["channel"], w41["sms_ref"], w41["call_ref"]) == ("WAITING_DUE_DATE", "sms", "SMS-41", "CALL-41b")  # no second reminder
steps = [r[0] for r in nc.execute("SELECT next_step FROM action_log WHERE id IN (?, ?)", (c_old, c_new))]
assert all(x == "WhatsApp sent (SMS-41); core banking checks the payment on the due date, 03/12/2026" for x in steps), steps
assert nc.execute("SELECT status, result FROM followups WHERE source_id = ? AND kind = 'retry'", (c_new,)).fetchone()[:] == ("closed", "superseded")
W.payment_status = lambda wf: (False, "test")
assert W.evaluate_due(nc, _d(2026, 12, 3))["NOT_PAID"] >= 1 and W.get(nc, w41["id"])["state"] == "NOT_PAID"     # checked on the due date
nc.execute("DELETE FROM workflows WHERE CUSTOMER_NO = ?", (cid41,)); nc.execute("DELETE FROM action_log WHERE ref LIKE '%-41%'"); nc.commit()
assert "no_answers_to_due_check" in app_mod.run_workflow(connect(), _d(2026, 12, 11))

# 42. Daily load: IT's newest export in the daily folder at 07:00; the risk move stays "since last month-end".
dcon, _daily = connect(), os.path.join(tmp, "daily")
assert _app.daily_import(dcon, _daily, say=lambda m: None) is None                     # IT's file not there yet: no change
jan = {c: t for c, t in dcon.execute("SELECT CUSTOMER_NO, COALESCE(tier, 'Already late') FROM scores")}
open(os.path.join(_daily, "older.csv"), "w").write("not read")                          # an unread older export
_time.sleep(0.05)
with open(path, encoding="utf-8") as f:                                                 # 1 Feb: December's figures
    open(os.path.join(_daily, "retail_20260201.csv"), "w", encoding="utf-8", newline="").write(f.read().replace("12/31/2025", "2/1/2026"))
assert _app.daily_import(dcon, _daily, say=lambda m: None) == ["2/1/2026"]
assert sorted(os.listdir(_daily)) == ["done"] and len(os.listdir(os.path.join(_daily, "done"))) == 2   # both moved to done/
_pv = dict(dcon.execute("SELECT CUSTOMER_NO, prev_tier FROM scores").fetchall())
assert _pv == jan                                                                       # new month: vs 31 Jan
feb1 = {c: t for c, t in dcon.execute("SELECT CUSTOMER_NO, COALESCE(tier, 'Already late') FROM scores")}
assert feb1 != jan                                                                       # the levels did move
open(os.path.join(_daily, "retail_20260202.csv"), "wb").write(data.replace(b"1/31/2026", b"2/2/2026"))
assert _app.daily_import(dcon, _daily, say=lambda m: None) == ["2/2/2026"]
assert {c: p for c, p in dcon.execute("SELECT CUSTOMER_NO, prev_tier FROM scores")}.items() <= jan.items()   # same month: still vs 31 Jan
assert "daily import" in dcon.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0]
# No export today + --redate: the sheet is loaded with REPORT_DATE = today; the source file is untouched; once a day.
_src = open(path, "rb").read()
_td = _d.today()
_today = f"{_td.month}/{_td.day}/{_td.year}"
assert _app.daily_import(dcon, _daily, say=lambda m: None, redate=path) == [_today]
assert open(path, "rb").read() == _src and sorted(os.listdir(_daily)) == ["done"]
assert "re-dated copy" in dcon.execute("SELECT detail FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0]
_left = {r[0] for r in dcon.execute('SELECT DISTINCT "REPORT_DATE" FROM retail_accounts')}
assert _today in _left and "2/1/2026" not in _left and "2/2/2026" in _left                 # re-dated: month-ends only
assert _app.daily_import(dcon, _daily, say=lambda m: None, redate=path) is None             # already today's: not again
# Retention: every day of the last 31 days, plus each month's last REPORT_DATE.
import sqlite3  # noqa: E402
pcon = sqlite3.connect(":memory:"); retail.ensure_tables(pcon)
_days = ["1/15/2026", "1/30/2026", "2/10/2026", "2/27/2026", "3/1/2026", "3/20/2026", "3/31/2026"]
pcon.executemany('INSERT INTO retail_accounts ("REPORT_DATE", "ACCOUNT") VALUES (?, ?)', [(d, f"A{i}") for i, d in enumerate(_days)])
assert retail.prune_reports(pcon) == ["1/15/2026", "2/10/2026"]                          # 30 Jan and 27 Feb end their months
assert sorted(r[0] for r in pcon.execute('SELECT "REPORT_DATE" FROM retail_accounts')) == sorted(["1/30/2026", "2/27/2026", "3/1/2026", "3/20/2026", "3/31/2026"])

# 43. Kill switch: credit risk turns the model off; every model run and automated action is refused in the backend.
risk43, rt43 = client_for("risk1")
lead43, lt43 = client_for("lead1")
assert 'id="kill"' in risk43.get("/settings").get_data(as_text=True) and "Model ON" in risk43.get("/settings").get_data(as_text=True)
assert lead43.post("/settings/kill-switch", data={"csrf": lt43, "model_on": "0"}).status_code == 403    # not credit risk
assert risk43.post("/settings/kill-switch", data={"model_on": "0"}).status_code == 400                  # no CSRF token
assert risk43.post("/settings/kill-switch", data={"csrf": rt43, "model_on": "x"}).status_code == 400
assert _app.model_on(connect())
pw43 = creds["risk1"]                                                                     # the user re-enters their password
assert 'type="password" name="password"' in risk43.get("/settings").get_data(as_text=True)
ok43 = {"approver": "lead1", "approver_password": creds["lead1"]}                         # dual control: a second person
assert 'name="approver"' in risk43.get("/settings").get_data(as_text=True)
for bad, msg in ((dict(ok43, password="wrong-password"), "Wrong password"),                  # every failure: nothing changes
                 (dict(ok43, password=""), "Wrong password"),
                 (dict(ok43, password=pw43, approver="risk1", approver_password=pw43), "must be a different"),  # yourself
                 (dict(ok43, password=pw43, approver="collector1", approver_password=creds["collector1"]), "must be a different"),
                 (dict(ok43, password=pw43, approver="nobody"), "must be a different"),
                 (dict(ok43, password=pw43, approver_password="wrong"), "approver&#39;s password is wrong"),
                 ({"password": pw43}, "must be a different")):                               # no second approver at all
    page = risk43.post("/settings/kill-switch", data={"csrf": rt43, "model_on": "0", **bad},
                       follow_redirects=True).get_data(as_text=True)
    assert msg in page and "kill switch is unchanged" in page and "kill-off" not in page and _app.model_on(connect()), msg
assert connect().execute("SELECT COUNT(*) FROM audit WHERE action = 'kill switch: refused'").fetchone()[0] == 7
page = risk43.post("/settings/kill-switch", data={"csrf": rt43, "model_on": "0", "password": pw43, **ok43}, follow_redirects=True).get_data(as_text=True)
assert "Model OFF: no scoring" in page and 'class="flash kill-off"' in page and ' style="' not in page
assert not _app.model_on(connect())                                                       # saved: a fresh connection sees it
_det43 = connect().execute("SELECT detail FROM audit WHERE action = 'kill switch' ORDER BY id DESC").fetchone()[0]
assert "model OFF" in _det43 and "approved by" in _det43 and "(lead)" in _det43               # who approved, in the log
assert 'class="flash kill-off"' in lead43.get("/alerts").get_data(as_text=True)         # the banner, on every page
risk43.post("/settings", data=dict(load_settings(connect()), csrf=rt43))                  # the settings form leaves it alone
assert not _app.model_on(connect())
k43 = connect()
for fn in (lambda: _app.run_scoring(k43), lambda: _app.run_training(k43), lambda: _app.run_awn(k43),
           lambda: _app.run_workflow(k43, _d(2026, 12, 10)), lambda: _app.run_retail(k43, "none.csv"),
           lambda: _app.daily_import(k43, _daily, redate=path)):
    try:
        fn()
        raise AssertionError("ran while the model was off")
    except _app.ModelOff:
        pass
assert os.listdir(_daily) == ["done"]                                                     # no re-dated copy left behind
assert k43.execute("SELECT COUNT(*) FROM audit WHERE action = 'kill switch: blocked'").fetchone()[0] >= 6
before43 = k43.execute("SELECT MAX(scored_at) FROM scores").fetchone()[0]
assert "switched off" in risk43.post("/rescore", data={"csrf": rt43}, follow_redirects=True).get_data(as_text=True)
assert "switched off" in risk43.post("/model/train", data={"csrf": rt43}, follow_redirects=True).get_data(as_text=True)
assert "switched off" in lead43.post("/actions/run", data={"csrf": lt43}, follow_redirects=True).get_data(as_text=True)
assert connect().execute("SELECT MAX(scored_at) FROM scores").fetchone()[0] == before43   # nothing re-scored
jev43 = []
evalagent.urllib.request.urlopen, os.environ["TYPESAFE_API_KEY"] = (lambda req, timeout: jev43.append(req)), "test-key-43-xxxx"
risk43.post("/eval/jev-connection", data={"csrf": rt43, "action": "test"})
risk43.post("/eval/ANY/jev", data={"csrf": rt43})
assert jev43 == []                                                                         # no LLM request left Nabd
del os.environ["TYPESAFE_API_KEY"]
evalagent.urllib.request.urlopen = real_urlopen
# A save that fails shows the real, unchanged state, never the one asked for.
k43.execute("DELETE FROM settings WHERE key = 'model_on'"); k43.commit()                 # missing row: the UPDATE saves nothing
page = risk43.post("/settings/kill-switch", data={"csrf": rt43, "model_on": "0", "password": pw43, **ok43}, follow_redirects=True).get_data(as_text=True)
assert "Not saved: the kill switch is unchanged." in page and "kill-off" not in page and _app.model_on(connect())
_app.init_db(k43)                                                                          # restores the default: on
k43.execute("UPDATE settings SET value = 0 WHERE key = 'model_on'"); k43.commit()
# Back on: normal operation resumes with nothing else to reset.
page = risk43.post("/settings/kill-switch", data={"csrf": rt43, "model_on": "1", "password": pw43, **ok43}, follow_redirects=True).get_data(as_text=True)
assert "Model ON: scoring" in page and "kill-off" not in page and _app.model_on(connect())
assert isinstance(_app.run_scoring(connect()), dict) and isinstance(_app.run_awn(connect()), dict)
assert "Re-scored" in risk43.post("/rescore", data={"csrf": rt43}, follow_redirects=True).get_data(as_text=True)

print("All Nabd checks passed.")
