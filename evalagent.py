"""Eval Agent: a second opinion on every Nabd decision.

1. Local check (always on, nothing leaves the bank): compares the deployed model's risk level with the
   independent rule scorecard and with the evidence, and flags decisions a person should look at.
2. Jev (typesafe.ai, optional): only when TYPESAFE_API_KEY is set. Sends an ANONYMISED summary (ratios and
   signal names, no customer ID, name or amounts) to https://api.typesafe.ai/v1/systemone and asks whether
   the assigned risk level fits. Real customer data must not be sent without bank, privacy and CBJ approval.
"""
import json
import os
import urllib.error
import urllib.request

import scoring

JEV_URL = "https://api.typesafe.ai/v1/systemone"
STRONG_SIGNS = {"INC1", "RC1", "PAY3", "PAY2"}
RISK_LEVELS = ["Very unlikely", "Unlikely", "Possible", "Likely", "Very likely"]


def local_check(tier, p_model, p_rule, codes, override_tier, s):
    """Return (verdict, findings). verdict: Agree / Review / Disagree."""
    rule_tier = scoring.tier_for(p_rule, s)
    gap = abs(scoring.TIERS.index(tier) - scoring.TIERS.index(rule_tier))
    findings = []
    if gap >= 2:
        findings.append(("Disagree", f"Model says {tier}, rule scorecard says {rule_tier}."))
    elif gap == 1:
        findings.append(("Note", f"Model says {tier}, rule scorecard says {rule_tier} (one level apart)."))
    if tier in ("High", "Medium") and not codes:
        findings.append(("Review", "High risk with no visible change: check the data before contacting."))
    strong = sorted(STRONG_SIGNS & set(codes))
    if tier in ("Watch", "Low") and strong:
        names = ", ".join(scoring.SIGNALS[c][0].lower() for c in strong)
        findings.append(("Review", f"Strong warning sign ({names}) but a low risk level."))
    if override_tier and override_tier != tier:
        findings.append(("Note", f"Staff override in place: {override_tier}."))
    levels = {f[0] for f in findings}
    verdict = "Disagree" if "Disagree" in levels else "Review" if "Review" in levels else "Agree"
    return verdict, findings


def jev_state(tier, p_model, p_rule, codes, feature_values):
    """The anonymised summary sent to Jev: no ID, name, amounts or dates."""
    return {
        "context": "Retail bank early-warning check. The customer is up to date on all payments today.",
        "assigned_risk_level": tier,
        "model_probability_missed_payment_60_days": round(p_model, 3),
        "rule_scorecard_probability": round(p_rule, 3),
        "changes_detected": [scoring.SIGNALS[c][0] for c in codes],
        "behaviour_ratios": {k: round(v, 2) for k, v in zip(scoring.FEATURES, feature_values)},
    }


def ask_jev(state, api_key, timeout=30):
    """Call Jev. Returns dict(verdict, confidence, risk_score) or raises RuntimeError with a readable message."""
    body = {
        "model": "jev-latest",
        "state": state,
        "questions": {
            "risk_level": {"type": "score", "criteria": RISK_LEVELS,
                           "instructions": "How likely is this customer to miss a scheduled payment in the next 60 days?"},
            "decision_check": {"type": "choice",
                               "instructions": "Does assigned_risk_level fit the evidence in the state?",
                               "criteria": {"right": "The assigned level fits the evidence",
                                            "too_high": "The evidence points to lower risk",
                                            "too_low": "The evidence points to higher risk"}},
        },
    }
    req = urllib.request.Request(JEV_URL, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            answers = json.loads(resp.read())["answers"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Jev returned HTTP {e.code}: {e.read()[:200].decode(errors='replace')}") from e
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as e:
        raise RuntimeError(f"Could not reach Jev: {e}") from e
    check = answers.get("decision_check", {})
    return {"verdict": check.get("choice"), "confidence": check.get("confidence"),
            "risk_score": answers.get("risk_level", {}).get("score")}


def model_grade(auc):
    """Plain-language grade for a model's out-of-time AUC (0.5 = coin toss, 1.0 = perfect ranking)."""
    if auc is None:
        return "Not trained", "review"
    if auc >= 0.80:
        return "Strong", "agree"
    if auc >= 0.70:
        return "Good", "agree"
    if auc >= 0.60:
        return "Weak", "review"
    return "Not useful", "disagree"


# ---------- brief accuracy check (local, deterministic) ----------

import re  # noqa: E402

FORBIDDEN = [  # wording a brief must never contain about an up-to-date customer
    (r"\bdefault(s|ed|er)?\b", "says 'default'"),
    (r"\b(has|have|had|already)\s+(been\s+)?(missed|missing|late|overdue)\b", "claims a payment was already missed"),
    (r"\bmissed (their|his|her|the|a) (next |last )?(payment|instalment)\b", "claims a payment was already missed"),
    (r"(?<!chance of )\b(is|are|was|were)\s+(now\s+|already\s+)?(missing|behind on|late on|late with)\b",
     "claims a payment was already missed"),
    (r"\b(behind|in arrears)\b", "claims a payment was already missed"),
    (r"\b(legal|lawsuit|court|police|penalt(y|ies)|sue)\b", "mentions legal action or penalties"),
    (r"\b(blacklist|bad (customer|payer))\b", "uses judgemental language"),
]
# Topic words: if the brief mentions one, the facts must mention it too.
TOPICS = ["salary", "cheque", "card", "overdraft", "cash", "lender", "partial", "debit", "income", "spending",
          "fixed cost", "balance", "rent", "school", "job", "employer"]


def check_brief(text, f):
    """Check a brief against the facts it was written from.

    Returns dict(score 0-100, verdict Accurate / Needs review / Inaccurate, issues [str], checked [str]).
    Catches invented numbers, wrong risk level, topics not in the facts, forbidden wording and missing essentials.
    It cannot judge every subtle misattribution between true facts: those still need a human read.
    """
    from briefs import fact_lines  # local import: briefs imports scoring only
    facts_text = " ".join(fact_lines(f)).lower()
    low = text.lower()
    issues, score = [], 100

    allowed = {f["chance_pct"], f["next_amount"], 60, 3, 4}
    if f["days_left"] is not None:
        allowed.add(f["days_left"])
    allowed |= {int(n) for n in re.findall(r"\d+", facts_text)}
    for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        v = float(n.replace(",", ""))
        if v.is_integer() and int(v) in allowed:
            continue
        issues.append(f"Number not in the facts: {n}")
        score -= 30

    for word in ("high", "medium", "watch", "low"):
        if re.search(rf"\b{word}\b(?=\s+(risk|level|tier))", low) and word != f["tier"].lower():
            issues.append(f"Wrong risk level: says {word.title()}, facts say {f['tier']}")
            score -= 40

    for topic in TOPICS:
        if topic in low and topic not in facts_text:
            issues.append(f"Mentions '{topic}', which is not in the facts")
            score -= 25

    for why in dict.fromkeys(why for pattern, why in FORBIDDEN if re.search(pattern, low)):
        issues.append(f"Forbidden wording: {why}")
        score -= 50

    checked = []
    musts = [(str(f["chance_pct"]) + "%" in text or f"{f['chance_pct']} %" in text, "the chance of missing a payment"),
             (f["tier"].lower() in low, "the risk level")]
    if f["next_due"]:
        musts.append((str(f["next_amount"]) in text or f["next_due"].lower() in low, "the next payment"))
    stop = {"the", "and", "for", "with", "before", "their", "about", "next", "then", "that", "this", "from", "when"}
    step_words = [w for w in re.findall(r"[a-z]{3,}", f["first_step"].lower()) if w not in stop]
    hits = sum(w in re.findall(r"[a-z]{3,}", low) for w in step_words)
    musts.append((hits >= max(1, -(-len(step_words) * 3 // 5)) if step_words else f["first_step"].lower() in low,
                  "the recommended first step"))
    for ok, what in musts:
        if ok:
            checked.append(what)
        else:
            issues.append(f"Leaves out {what}")
            score -= 10

    score = max(0, score)
    # Strict grading: anything invented, wrong or forbidden is Inaccurate; anything missing is Needs review;
    # Accurate means the check found nothing at all.
    bad = any(i.startswith(("Number", "Wrong", "Forbidden", "Mentions")) for i in issues)
    verdict = "Inaccurate" if bad else "Needs review" if issues else "Accurate"
    return {"score": score, "verdict": verdict, "issues": issues, "checked": checked}


KEY_FILE = None  # set by app.py: instance/jev_key, never inside the code folder or the database

# A fixed, made-up case for "Test connection": no real customer is ever sent by the test.
SAMPLE_STATE = {
    "context": "TEST CASE, not a real customer. Retail bank early-warning check; the customer is up to date today.",
    "assigned_risk_level": "High",
    "model_probability_missed_payment_60_days": 0.62,
    "rule_scorecard_probability": 0.41,
    "changes_detected": ["Salary missing", "Returned cheque", "Low balance before due date"],
    "behaviour_ratios": {"salary_ratio": 0.0, "balance_cover": 0.1, "returned_cheques_3m": 1.0, "spend_ratio": 1.2},
}


def jev_key():
    """The key in use: the TYPESAFE_API_KEY environment variable wins, then the key saved from the app."""
    if os.environ.get("TYPESAFE_API_KEY"):
        return os.environ["TYPESAFE_API_KEY"]
    if KEY_FILE and os.path.exists(KEY_FILE):
        with open(KEY_FILE) as f:
            return f.read().strip() or None
    return None


def key_source():
    if os.environ.get("TYPESAFE_API_KEY"):
        return "environment"
    return "saved" if KEY_FILE and os.path.exists(KEY_FILE) else None


def masked_key():
    key = jev_key()
    return f"••••••••{key[-4:]}" if key and len(key) > 8 else ("••••" if key else None)


def valid_key(key):
    return 10 <= len(key) <= 512 and not any(c.isspace() for c in key)


def save_key(key):
    with open(KEY_FILE, "w") as f:
        f.write(key)
    try:
        os.chmod(KEY_FILE, 0o600)  # owner-only where the OS supports it
    except OSError:
        pass


def clear_key():
    if KEY_FILE and os.path.exists(KEY_FILE):
        os.remove(KEY_FILE)
