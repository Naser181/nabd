"""Eval Agent: a second opinion on every Nabd decision.

1. Local check (always on, nothing leaves the bank): compares the deployed model's risk level with the
   independent rule scorecard and with the evidence, and flags decisions a person should look at.
2. Jev (typesafe.ai, optional): only when TYPESAFE_API_KEY is set. Sends an ANONYMISED summary (ratios and
   signal names, no customer ID, name or amounts) to https://api.typesafe.ai/v1/systemone and asks whether
   the assigned risk level fits. Real customer data must not be sent without bank, privacy and CBJ approval.
   A FreeLLMAPI key ("freellmapi-...") routes the same request to the FreeLLMAPI proxy on this machine, which speaks the
   same decisions API (/v1/systemone) and forwards it to its free decision models (default: clef, the one that best
   told risky from calm cases in testing). JEV_URL / JEV_MODEL override the endpoint and model.
"""
import json
import os
import urllib.error
import urllib.request

import scoring

JEV_URL = "https://api.typesafe.ai/v1/systemone"
FREELLMAPI_URL = "http://localhost:3001/v1/systemone"


def endpoint(api_key):
    """(url, model) for this key: Jev itself, or FreeLLMAPI for a freellmapi- key."""
    free = api_key.startswith("freellmapi-")
    return (os.environ.get("JEV_URL") or (FREELLMAPI_URL if free else JEV_URL),
            os.environ.get("JEV_MODEL") or ("clef" if free else "jev-latest"))


def provider(api_key):
    return "FreeLLMAPI" if api_key and api_key.startswith("freellmapi-") else "Jev"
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
    url, model = endpoint(api_key)
    body = {
        "model": model,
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
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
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
