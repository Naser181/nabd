"""Nabd scoring engine: signals -> scorecard probability -> tier, scenario, reason codes, priority.

Nabd works BEFORE the collection phase: it watches customers with no overdue payment and predicts
who will miss a scheduled payment within the next [60] days, so staff can help before the due date.

Pure functions, no database access, so the logic can be tested and validated on its own.
All weights and thresholds come from `settings` (editable by the credit risk team).
Default values are ILLUSTRATIVE PLACEHOLDERS until the model build fits them on bank data.
"""
import hashlib
import json
import math
from datetime import date, timedelta

# code: (signal name, reason shown to collectors)
SIGNALS = {
    "INC1": ("Salary missing", "Salary not received this month"),
    "INC5": ("Salary later than usual", "Salary arrived later than usual"),
    "INC2": ("Salary reduced", "Salary lower than usual"),
    "INC4": ("Total inflows falling", "Less money coming into the account"),
    "BAL1": ("Low balance before due date", "Balance may not cover next payment"),
    "PAY1": ("Paying closer to the due date", "Paying closer to the due date than before"),
    "PAY2": ("Partial payments", "Recent partial payments"),
    "PAY3": ("Failed direct debits", "Automatic payment failed"),
    "CRD1": ("Card near limit", "Credit card close to its limit"),
    "CRD2": ("Minimum payments only", "Paying only the card minimum"),
    "CRD3": ("Cash withdrawals on card", "New cash withdrawals on credit card"),
    "OD1": ("Overdraft use rising", "Using overdraft more"),
    "CCP1": ("Card payments shrinking", "Paying less of the card bill than before"),
    "CCP2": ("Card paid late or from overdraft", "Card bill paid late or with overdraft"),
    "RC1": ("Returned cheque", "Cheque returned unpaid"),
    "STM1": ("Spending above income", "Spending more than income"),
    "STM2": ("New repayments to other lenders", "New regular payments to other lenders"),
    "STM3": ("Cash withdrawals rising", "More cash withdrawals than usual"),
    "STM4": ("Fixed costs squeezing the budget", "Fixed costs taking more of income"),
    # Read straight from the Retail DATA sheet (retail.snapshot_signals)
    "OVD1": ("Installment unpaid on the report date", "An amount fell due and is unpaid (OVERDUE amounts > 0, 0 days past due)"),
    "MAT1": ("Still owing after maturity", "Balance still owed after MATURITY_DATE"),
    "WCH1": ("On the bank's watch list", "CIF_STATUS is WACH (watch list)"),
}

TIERS = ["High", "Medium", "Watch", "Low"]  # most to least urgent
LOAN_TYPES = {"Personal Loans", "Car Loans", "Housing Loans"}

# Customer behaviour scenarios: the collector playbook. Options marked [per bank policy] need the bank's
# approved list; nothing here is a commitment to the customer.
SCENARIOS = {
    "salary": {
        "title": "Salary late or missing",
        "signals": ["INC1", "INC5"],
        "meaning": "The salary did not arrive, or arrived later than usual. Often an employer delay, sometimes a job change or loss.",
        "steps": ["Call before the next due date; open with a friendly check-in, not the debt",
                  "Ask whether the salary is delayed or has changed",
                  "Short delay: agree to pay once the salary arrives, and send a reminder that day",
                  "Recurring mismatch: offer to move the due date to after salary day [per bank policy]",
                  "Job change or loss: explain support options and refer to the team lead"],
        "offer": ["Due-date move to match salary day [per bank policy]", "Reminder on salary day"],
        "escalate": "Income has stopped or the customer has lost their job",
    },
    "income": {
        "title": "Income reduced",
        "signals": ["INC2", "INC4"],
        "meaning": "Less money is coming in than the customer's usual pattern.",
        "steps": ["Call before the next due date", "Ask whether the lower income is temporary or lasting",
                  "Temporary: agree a plan for the next payment", "Lasting: refer to the team lead for rescheduling options"],
        "offer": ["Rescheduling, with team lead approval [per bank policy]"],
        "escalate": "The reduction is lasting and the installment no longer fits the income",
    },
    "card": {
        "title": "Card under pressure",
        "signals": ["CRD1", "CRD2", "CRD3", "CCP1", "CCP2"],
        "meaning": "The card is close to its limit, paid at the minimum, paid late or from overdraft, or used for cash.",
        "steps": ["Call or send an SMS before the card due date", "Explain the cost of paying only the minimum, without judgement",
                  "Offer to turn the balance into fixed installments", "Agree an amount for the next payment"],
        "offer": ["Card balance installment plan [per bank policy]"],
        "escalate": "Card use keeps rising after a plan is agreed",
    },
    "cashflow": {
        "title": "Tight monthly budget",
        "signals": ["BAL1", "STM1", "STM4", "OD1", "STM3"],
        "meaning": "Spending or fixed costs are taking more of income, the balance is low before the due date, or overdraft and cash use are rising.",
        "steps": ["Send a reminder a few days before the due date", "If the balance is still low, call",
                  "Talk through the timing of income and payments", "Offer a due-date move if payments fall before salary"],
        "offer": ["Due-date move [per bank policy]", "Payment reminders"],
        "escalate": "The customer cannot cover the next payment even with a date change",
    },
    "bounced": {
        "title": "Payments bouncing",
        "signals": ["RC1", "PAY3", "PAY2", "PAY1"],
        "meaning": "A cheque was returned, an automatic payment failed, a payment was partial, or payments are made closer to the due date each month.",
        "steps": ["Call promptly; a returned cheque can have serious consequences for the customer",
                  "Check what happened: a technical error, or not enough funds",
                  "Not enough funds: agree how the next payment will be covered", "Refer to the team lead if more than one item has been returned"],
        "offer": ["Payment plan for the next installment [per bank policy]"],
        "escalate": "More than one returned cheque or failed payment",
    },
    "debt": {
        "title": "Borrowing elsewhere",
        "signals": ["STM2"],
        "meaning": "New regular payments to other lenders have started.",
        "steps": ["Call before the next due date", "Ask, gently, whether total repayments are still manageable",
                  "If not: refer to the team lead for a full review"],
        "offer": ["Review of all repayments with the team lead"],
        "escalate": "Total repayments no longer fit the customer's income",
    },
    "unpaid": {
        "title": "Installment unpaid today",
        "signals": ["OVD1"],
        "meaning": "An installment fell due and has not been paid, but no day has passed yet: the last moment before the client becomes late.",
        "steps": ["Call today, before it becomes 1 day late; open with a friendly check-in",
                  "Check whether it is an oversight, a timing gap before salary, or a real difficulty",
                  "Oversight or timing: agree when it will be paid and send a reminder that day",
                  "Real difficulty: talk through options on the approved list and refer to the team lead"],
        "offer": ["Due-date move to match salary day [per bank policy]", "Payment reminder"],
        "escalate": "The client cannot pay this installment or the next one",
    },
    "schedule": {
        "title": "Repayment behind schedule",
        "signals": ["MAT1", "WCH1"],
        "meaning": "A balance is still owed after the maturity date, or the client is on the bank's watch list.",
        "steps": ["Call before the next installment; ask how repayments are going",
                  "Check in the core system whether a rescheduling or deferral explains the gap",
                  "If repayments have become hard, talk through options on the approved list",
                  "Past maturity: agree how the remaining balance will be settled, with the team lead"],
        "offer": ["Rescheduling, with team lead approval [per bank policy]", "Payment reminders"],
        "escalate": "The balance keeps rising, or the loan is past maturity with no agreed plan",
    },
}
SIGNAL_SCENARIO = {code: key for key, sc in SCENARIOS.items() for code in sc["signals"]}

# Rules for every contact, whatever the scenario. Bank and CBJ rules take precedence.
CONTACT_RULES = [
    "Open with support, never with the debt or the score. Never say \"our system says you will default\".",
    "No threats, pressure or mention of legal action. Nabd customers have not missed a payment.",
    "Speak only to the customer; never discuss the account with family, employer or other third parties.",
    "Contact only within the bank's permitted hours [hours] and within the contact limit.",
    "Offer only options on the bank's approved list; anything else goes to the team lead.",
    "Record every contact and its outcome in Nabd.",
]

# Alert status, derived from the latest contact outcome.
STATUS_BY_OUTCOME = {
    "Paid - resolved": "Resolved",
    "Reached - plan agreed": "Plan agreed",
    "Reached - will pay on time": "Monitoring",
    "Reached - declined support": "Monitoring",
    "Reached - needs follow-up": "Follow up",
    "No answer": "Follow up",
    "Wrong number": "Follow up",
    "Referred to team lead": "Escalated",
}

TIER_ACTION = {
    "High": "Personal supportive call before the next due date",
    "Medium": "Reminder, then a call if the next payment looks at risk",
    "Watch": "No contact; re-scored daily",
    "Low": "None",
}

# Default settings: key -> (value, label, group). PLACEHOLDERS for the bank to calibrate.
DEFAULTS = {
    "tier_high": (0.30, "High tier: probability at or above", "Tiers"),
    "tier_medium": (0.15, "Medium tier: probability at or above", "Tiers"),
    "tier_watch": (0.07, "Watch tier: probability at or above", "Tiers"),
    "hard_alert_salary": (1, "Missing salary forces High tier (1 = on, 0 = off)", "Tiers"),
    "hard_alert_overdue": (1, "OVD1 (installment unpaid on the report date) forces High tier (1 = on, 0 = off)", "Tiers"),
    "urgent_days": (10, "Alert must be worked when the due date is within N days", "Tiers"),
    "salary_late_days": (3, "INC5: salary credited N+ days after the usual day", "Signal thresholds"),
    "salary_drop_pct": (80, "INC2: salary below % of 3-month average", "Signal thresholds"),
    "inflow_drop_pct": (30, "INC4: inflows down by % vs 3-month average", "Signal thresholds"),
    "card_util_pct": (90, "CRD1: card utilization above %", "Signal thresholds"),
    "min_payment_pct": (5, "CRD2: card payment at or below % of statement (minimum payment)", "Signal thresholds"),
    "cash_up_pct": (50, "STM3: cash withdrawals up % vs 3-month average", "Signal thresholds"),
    "fixed_cost_pct": (60, "STM4: fixed costs above % of monthly inflows", "Signal thresholds"),
    "max_contacts_30d": (3, "Contact limit: maximum Nabd contacts per customer in 30 days", "Contact rules"),
    "pause_days_after_plan": (30, "Pause alerts for N days after a plan is agreed", "Contact rules"),
    "intercept": (-4.0, "Scorecard intercept (log-odds)", "Scorecard weights"),
    # ROI assumptions: PLACEHOLDERS for Finance to confirm; the control group's measured effect replaces the uplift.
    "roi_uplift": (0.15, "Uplift: share of would-be-late clients a contact keeps on time, vs no contact", "ROI assumptions"),
    "roi_paid_without_contact": (0.65, "Share of due installments paid on time with no contact (compared with the "
                                       "early-warning results)", "ROI assumptions"),
    "roi_cost_collection_case": (120, "Cost of one collections case (JOD): staff time, letters, follow-up", "ROI assumptions"),
    "roi_roll_rate": (0.05, "Share of early-late cases that end in default (90+ days)", "ROI assumptions"),
    "roi_lgd": (0.45, "Loss given default (share of the balance lost)", "ROI assumptions"),
    "roi_cost_ai_call": (0.30, "Cost of one Awn AI call (JOD)", "ROI assumptions"),
    "roi_cost_human_call": (3.0, "Cost of one staff call (JOD): collector time for a Medium alert", "ROI assumptions"),
    "roi_platform_month": (1500, "Platform running cost per month (JOD)", "ROI assumptions"),
    "roi_build_cost": (30000, "One-off build cost (JOD)", "ROI assumptions"),
    "roi_build_months": (36, "Months over which the build cost is spread", "ROI assumptions"),
    "roi_confirmed": (0, "Finance has confirmed the ROI assumptions (1 = yes: show the ROI on the Dashboard)", "ROI assumptions"),
    "awn_call_tiers": (2, "Awn calls 7 working days before the due date: 1 = High risk only, 2 = High and Medium", "Awn (AI agent)"),
    "awn_sms_no_funds": (1, "Kind WhatsApp reminder when the balance can't cover the installment (1 = on, 0 = off)", "Awn (AI agent)"),
    "control_on": (0, "Control group: hold back a stable random share of alerted clients from any contact (1 = on, 0 = off)", "Control group"),
    "control_share": (0.05, "Control group share of alerted clients (0 to 0.5)", "Control group"),
    "promise_days": (7, "Promise to pay with no date given: check the payment after N days", "Follow-up"),
    "retry_days": (2, "No answer: call again after N days", "Follow-up"),
    # Kill switch: changed only by its own Settings card (app.kill_switch), never by the settings form.
    "model_on": (1, "Kill switch: model predictions and automated actions (1 = on, 0 = off: nothing new runs)", "Kill switch"),
}
CONTROL_SALT = "nabd-control-2025"  # fixed: changing it reshuffles every client between the groups
_W = {"INC1": 2.0, "INC5": 1.2, "INC2": 1.0, "INC4": 0.8, "BAL1": 0.9, "PAY1": 1.0, "PAY2": 1.2, "PAY3": 1.1,
      "CRD1": 0.7, "CRD2": 0.8, "CRD3": 0.6, "OD1": 0.7, "CCP1": 0.8, "CCP2": 0.9, "RC1": 1.5,
      "STM1": 0.9, "STM2": 0.8, "STM3": 0.5, "STM4": 0.6,
      # From the sheet: log-odds of early arrears measured on the 31/12/2025 Retail DATA (OVD1: due and unpaid)
      "OVD1": 2.5, "MAT1": 1.6, "WCH1": 1.4}
DEFAULTS.update({"w_" + c: (w, f"{c} weight: {SIGNALS[c][0]}", "Scorecard weights") for c, w in _W.items()})


def in_control(customer_no, s):
    """Control group: a stable share of clients, by a hash of CUSTOMER_NO + a fixed salt (same group every month)."""
    if not s.get("control_on"):
        return False
    h = int(hashlib.sha256(f"{CONTROL_SALT}:{customer_no}".encode()).hexdigest()[:8], 16) / 0x100000000
    return h < s.get("control_share", 0)


def default_settings():
    return {k: v[0] for k, v in DEFAULTS.items()}


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else 0.0


def signals(hist, products, s, salary_transfer=True):
    """Return the signal codes triggered for one customer.

    hist: list of monthly dicts, oldest first, last = current month (needs >= 4 months).
    products: list of product dicts. s: settings dict.
    """
    if len(hist) < 4:
        return []
    cur, prev3, last2, last3 = hist[-1], hist[-4:-1], hist[-2:], hist[-3:]
    has_card = any(p["SUB_TYPE"] == "Cards" for p in products)
    installments = sum(p["instalment"] or 0 for p in products if p["SUB_TYPE"] in LOAN_TYPES)
    out = []

    sal_avg = _avg([m["salary"] for m in prev3])
    if salary_transfer and sal_avg > 0 and not cur["salary"]:
        out.append("INC1")
    usual_days = sorted(m["salary_day"] for m in prev3 if m["salary_day"])
    if cur["salary"] and cur["salary_day"] and len(usual_days) == 3 and \
            cur["salary_day"] >= usual_days[1] + s["salary_late_days"]:
        out.append("INC5")
    if cur["salary"] and sal_avg > 0 and cur["salary"] < s["salary_drop_pct"] / 100 * sal_avg:
        out.append("INC2")
    in_avg = _avg([m["inflows"] for m in prev3])
    if in_avg > 0 and cur["inflows"] < (1 - s["inflow_drop_pct"] / 100) * in_avg:
        out.append("INC4")
    if installments > 0 and cur["min_balance"] < installments:
        out.append("BAL1")
    lead = [m["pay_lead_days"] for m in hist[-4:]]
    if all(x is not None for x in lead) and lead[0] > lead[1] > lead[2] > lead[3]:
        out.append("PAY1")
    if any(m["partial_payments"] for m in last3):
        out.append("PAY2")
    if any(m["failed_debits"] for m in last3):
        out.append("PAY3")
    if has_card:
        utils = [m["card_util"] for m in last2]
        if all(u is not None and u * 100 > s["card_util_pct"] for u in utils):
            out.append("CRD1")
        ratios = [m["card_paid_ratio"] for m in last3]
        if all(r is not None and r <= s["min_payment_pct"] / 100 for r in ratios):
            out.append("CRD2")
        if cur["card_cash_advance"] and not any(m["card_cash_advance"] for m in prev3):
            out.append("CRD3")
        if all(r is not None for r in ratios) and ratios[0] > ratios[1] > ratios[2]:
            out.append("CCP1")
        if sum(1 for m in last3 if m["card_paid_late"] or m["card_paid_from_od"]) >= 2:
            out.append("CCP2")
    od = [m["od_days"] for m in last3]
    if od[2] > 0 and od[0] < od[1] < od[2]:
        out.append("OD1")
    if sum(m["nsf_cheques"] for m in last3) >= 1:
        out.append("RC1")
    if all(m["debits"] > m["inflows"] for m in last2):
        out.append("STM1")
    if cur["other_lender_payments"] > 0 and all(m["other_lender_payments"] == 0 for m in prev3):
        out.append("STM2")
    cash_avg = _avg([m["cash_withdrawals"] for m in prev3])
    if cash_avg > 0 and cur["cash_withdrawals"] > (1 + s["cash_up_pct"] / 100) * cash_avg:
        out.append("STM3")
    if cur["inflows"] > 0 and cur["fixed_costs"] > s["fixed_cost_pct"] / 100 * cur["inflows"]:
        out.append("STM4")
    return out


FEATURES = ["salary_ratio", "salary_missing", "salary_delay_days", "inflow_ratio", "balance_cover",
            "lead_days", "lead_trend", "partial_3m", "failed_debits_3m", "returned_cheques_3m",
            "card_util", "card_util_2m", "card_paid_ratio", "card_paid_trend", "card_late_or_od_3m",
            "card_cash_advance", "od_days", "od_trend", "spend_ratio", "spend_ratio_2m", "new_other_lender",
            "other_lender_ratio", "cash_ratio", "fixed_cost_ratio", "has_card", "has_loan", "salary_transfer"]


def features(hist, products, salary_transfer=True):
    """Numeric ML features for one customer at the latest month of `hist` (oldest first, >= 4 months).

    Every feature compares the customer with their own recent pattern or with their obligations.
    No protected attributes (gender, age, nationality...) and no customer identifiers are used.
    """
    cur, prev3, last2, last3 = hist[-1], hist[-4:-1], hist[-2:], hist[-3:]
    has_card = any(p["SUB_TYPE"] == "Cards" for p in products)
    installments = sum(p["instalment"] or 0 for p in products if p["SUB_TYPE"] in LOAN_TYPES)
    sal_avg, in_avg = _avg([m["salary"] for m in prev3]), _avg([m["inflows"] for m in prev3])
    days = sorted(m["salary_day"] for m in prev3 if m["salary_day"])
    lead = [m["pay_lead_days"] for m in hist[-4:]]
    ratios = [m["card_paid_ratio"] for m in last3]
    cash_avg = _avg([m["cash_withdrawals"] for m in prev3])
    f = {
        "salary_ratio": cur["salary"] / sal_avg if sal_avg else 1.0,
        "salary_missing": float(bool(salary_transfer and sal_avg and not cur["salary"])),
        "salary_delay_days": float(cur["salary_day"] - days[len(days) // 2]) if cur["salary_day"] and days else 0.0,
        "inflow_ratio": cur["inflows"] / in_avg if in_avg else 1.0,
        "balance_cover": min(5.0, cur["min_balance"] / installments) if installments else 5.0,
        "lead_days": float(lead[-1]) if lead[-1] is not None else 15.0,
        "lead_trend": float(lead[-1] - lead[0]) if None not in lead else 0.0,
        "partial_3m": float(sum(m["partial_payments"] for m in last3)),
        "failed_debits_3m": float(sum(m["failed_debits"] for m in last3)),
        "returned_cheques_3m": float(sum(m["nsf_cheques"] for m in last3)),
        "card_util": cur["card_util"] if has_card and cur["card_util"] is not None else -1.0,
        "card_util_2m": _avg([m["card_util"] for m in last2]) if has_card else -1.0,
        "card_paid_ratio": ratios[-1] if has_card and ratios[-1] is not None else -1.0,
        "card_paid_trend": ratios[-1] - ratios[0] if has_card and None not in ratios else 0.0,
        "card_late_or_od_3m": float(sum(1 for m in last3 if m["card_paid_late"] or m["card_paid_from_od"])),
        "card_cash_advance": float(cur["card_cash_advance"]),
        "od_days": float(cur["od_days"]),
        "od_trend": float(cur["od_days"] - hist[-3]["od_days"]),
        "spend_ratio": cur["debits"] / cur["inflows"] if cur["inflows"] else 2.0,
        "spend_ratio_2m": _avg([m["debits"] / m["inflows"] if m["inflows"] else 2.0 for m in last2]),
        "new_other_lender": float(cur["other_lender_payments"] > 0 and all(m["other_lender_payments"] == 0 for m in prev3)),
        "other_lender_ratio": cur["other_lender_payments"] / cur["inflows"] if cur["inflows"] else 0.0,
        "cash_ratio": cur["cash_withdrawals"] / cash_avg if cash_avg else 1.0,
        "fixed_cost_ratio": cur["fixed_costs"] / cur["inflows"] if cur["inflows"] else 1.0,
        "has_card": float(has_card),
        "has_loan": float(installments > 0),
        "salary_transfer": float(bool(salary_transfer)),
    }
    return [float(f[k]) for k in FEATURES]


def tier_for(p, s):
    if p >= s["tier_high"]:
        return "High"
    if p >= s["tier_medium"]:
        return "Medium"
    if p >= s["tier_watch"]:
        return "Watch"
    return "Low"


def next_payment(products, today, s):
    """(date, amount) of the nearest upcoming scheduled payment across loans and cards."""
    best = (None, 0)
    for p in products:
        if p["SUB_TYPE"] == "Overdrawn" or not p["due_day"]:
            continue
        day = min(p["due_day"], 28)  # ponytail: due days capped at 28, real calendars need the core system's schedule
        d = today.replace(day=day)
        if d < today:
            d = (today.replace(day=1) + timedelta(days=32)).replace(day=day)
        amount = p["instalment"] if p["SUB_TYPE"] in LOAN_TYPES else abs(p["JOD"]) * s["min_payment_pct"] / 100
        if best[0] is None or d < best[0]:
            best = (d, amount or 0)
        elif d == best[0]:
            best = (d, best[1] + (amount or 0))
    return best


def scenario_for(codes):
    """Primary behaviour scenario: the one holding the strongest triggered signal."""
    return SIGNAL_SCENARIO.get(codes[0]) if codes else None


def score(hist, products, s, salary_transfer=True, today=None, p_model=None):
    """Score one customer. Returns probability, tier, ranked codes, reasons, scenario, next payment.

    p_model: the trained ML model's probability, when one is deployed; otherwise the rule scorecard decides.
    The rule scorecard's probability is always returned too (`p_rule`), as the Eval Agent's second opinion.
    """
    today = today or date.today()
    due, amount = next_payment(products, today, s)
    if any((p["NUMBER_OF_DUEDAY"] or 0) >= 1 for p in products):
        # Already late: in the collection phase, handled by standard collections, not Nabd.
        return {"in_scope": False, "probability": None, "p_rule": None, "tier": None, "codes": [], "reasons": [],
                "scenario": None, "next_due": due, "next_amount": amount}
    codes = signals(hist, products, s, salary_transfer)
    return {**decide(codes, s, p_model), "next_due": due, "next_amount": amount}


def decide(codes, s, p_model=None):
    """Rule scorecard + deployed model -> probability, tier, ranked reasons, scenario (customer up to date)."""
    logit = s["intercept"] + sum(s.get("w_" + c, 0) for c in codes)
    p_rule = 1 / (1 + math.exp(-logit))
    p = p_model if p_model is not None else p_rule
    tier = tier_for(p, s)
    # Hard alerts: a missing salary, or an installment due and unpaid, is never below High.
    if ("INC1" in codes and s.get("hard_alert_salary", 1)) or ("OVD1" in codes and s.get("hard_alert_overdue", 1)):
        tier = "High"
    ranked = sorted(codes, key=lambda c: s.get("w_" + c, 0), reverse=True)
    return {"in_scope": True, "probability": p, "p_rule": p_rule, "tier": tier, "codes": ranked,
            "reasons": [SIGNALS[c][1] for c in ranked[:3]], "scenario": scenario_for(ranked)}


def suggested_action(tier, scenario):
    """First step for the alert list: the scenario's opening step for alerts, else the tier default."""
    if tier in ("High", "Medium") and scenario:
        return SCENARIOS[scenario]["steps"][0]
    return TIER_ACTION.get(tier or "", "Standard collections (payment already overdue)")


def status_for(last_outcome):
    return STATUS_BY_OUTCOME.get(last_outcome, "New") if last_outcome else "New"


def summary(row):
    """One line for staff, built only from a stored `scores` row: tier, probability, top AI and rule reasons, unpaid amount.

    Never invents anything and never says the client is late: they are up to date. The Retail DATA model has no time window.
    """
    head = f"{row['override_tier'] or row['tier']} risk, {row['probability']:.0%} chance of slipping behind" + \
        ("" if "Retail DATA" in (row["model"] or "") else " in the next 60 days")
    unpaid = not row["next_due"] and (row["next_amount"] or 0) > 0
    drivers = [f"{a['input']} ({a['value']})" for a in json.loads(row["ai_reasons"] or "[]")[:2]] + \
        [SIGNALS[c][1] for c in json.loads(row["codes"] or "[]") if not (unpaid and c == "OVD1")][:2]  # OVD1: said below
    if drivers:
        head += ": driven by " + (", ".join(drivers[:-1]) + " and " if len(drivers) > 1 else "") + drivers[-1]
    elif not unpaid:
        head += ": no single signal; the model sees a risky overall pattern"
    if unpaid:
        head += f"; installment of {row['next_amount']:,.0f} JOD unpaid on the report date"
    return head + "."


def priority_key(row, today):
    """Sort key for the daily alert list: tier, days to due date, newly flagged, then balance."""
    days = (row["next_due"] - today).days if row.get("next_due") else 999
    newly = 0 if row.get("newly_flagged") else 1
    return (TIERS.index(row["tier"]), days, newly, -(row.get("balance") or 0))
