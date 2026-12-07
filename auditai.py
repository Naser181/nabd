"""AI explanation for the audit log (Settings -> Audit). Runs on this server only: nothing leaves the bank.

For every row:
  explanation  what happened, in plain words, read from the action and its detail (JSON counts, settings changes...).
  why          why that kind of event matters (security, data, model, client, configuration).
  review       Normal / Unusual, from an anomaly-detection model (scikit-learn Isolation Forest) fitted on the
               audit log itself, plus hard rules for clear risks (repeated failed sign-ins). The reason names what made
               the row stand out: a burst by one user, an unusual hour, a weekend, a rare or sensitive action.
The model learns "normal" from this bank's own log, so it gets sharper as the log grows. It is a pointer for a
person to look at, never proof of wrongdoing.
"""
import json
import math
from collections import Counter
from datetime import datetime, timedelta

import numpy as np
from sklearn.ensemble import IsolationForest

SENSITIVE = {"login failed", "change settings", "export call list", "export follow-ups", "seed synthetic data",
             "Jev key saved", "Jev key removed", "Awn connection saved", "Awn connection removed",
             "digest settings saved", "digest settings removed", "import retail data", "upload retail data", "train model"}
WHY = {
    "security": "Security: who signs in, and whether access looks normal.",
    "data": "Data: the client data every score and alert is built from.",
    "model": "Model: changes what every client's risk level is.",
    "client": "Client privacy: a person's data was opened, contacted or exported.",
    "config": "Configuration: changes how Nabd scores, contacts or reports.",
    "contact": "Collections work: the trail that proves clients were helped, not chased.",
}
CATEGORY = {
    "login": "security", "login failed": "security", "appearance": "config",
    "import retail data": "data", "upload retail data": "data", "seed synthetic data": "data",
    "train model": "model", "re-score": "model", "scheduled score": "model",
    "view customer": "client", "view retail record": "client", "export call list": "client", "export follow-ups": "client",
    "log contact": "contact", "override tier": "contact", "close follow-up": "contact", "follow-up moved": "contact",
    "follow-ups closed by the monthly sheet": "contact", "Awn run": "contact", "Awn hand-off handled": "contact",
    "change settings": "config", "Jev key saved": "config", "Jev key removed": "config", "Jev connection test": "config",
    "Jev review": "config", "Awn connection saved": "config", "Awn connection removed": "config",
    "digest settings saved": "config", "digest settings removed": "config", "digest test sent": "config",
    "digest test failed": "config", "digest sent": "config", "digest failed": "config",
}


def _json(detail):
    try:
        return json.loads(detail) if detail and detail.strip()[:1] in "{[" else None
    except ValueError:
        return None


def explain(action, user, detail):
    """One plain sentence for one audit row (never invents: only the action, user and detail are used)."""
    who, d, j = user or "The system", (detail or "").strip(), _json(detail)
    if action == "login":
        return f"{who} signed in to Nabd."
    if action == "login failed":
        return f"A sign-in failed (wrong username or password) for the username “{d[:40]}”." if d else "A sign-in failed."
    if action in ("re-score", "scheduled score") and isinstance(j, dict):
        order = ["High", "Medium", "Watch", "Low", "Already late"]
        parts = [f"{j[k]:,} {k}" for k in order if k in j] + [f"{v:,} {k}" for k, v in j.items() if k not in order]
        lead = f"{who} re-scored" if action == "re-score" else "The scheduled run re-scored"
        return f"{lead} every client: " + ", ".join(parts) + "."
    if action == "change settings" and isinstance(j, dict):
        moves = [f"{k} {v[0]:g} → {v[1]:g}" if isinstance(v, list) and len(v) == 2 else k for k, v in j.items()]
        return (f"{who} changed {len(moves)} setting{'s' if len(moves) != 1 else ''}: " + "; ".join(moves[:6])
                + ("…" if len(moves) > 6 else "") + ".") if moves else f"{who} saved the settings without changes."
    if action == "view customer":
        return f"{who} opened the page of client {d}."
    if action == "view retail record":
        return f"{who} opened all 54 Retail DATA fields of client {d}."
    if action == "log contact":
        cid, _, outcome = d.partition(":")
        return f"{who} logged a contact with client {cid.strip()}: {outcome.strip() or 'outcome recorded'}."
    if action == "override tier":
        return f"{who} changed a client's risk level by hand ({d})." if d else f"{who} changed a client's risk level by hand."
    if action in ("export call list", "export follow-ups"):
        what = "the call list" if action == "export call list" else "the follow-up list"
        return f"{who} downloaded {what} as a CSV file ({d})." if d else f"{who} downloaded {what} as a CSV file."
    if action == "import retail data":
        return f"A Retail DATA sheet was imported, models retrained and every client re-scored ({d})."
    if action == "upload retail data":
        return f"{who} uploaded a Retail DATA sheet ({d}); it is imported in the background."
    if action == "train model":
        return f"{who} retrained the risk model ({d})." if d else f"{who} retrained the risk model."
    if action == "seed synthetic data":
        return f"The database was reset with synthetic sample customers ({d})."
    if action == "appearance":
        return f"{who} switched their screen to the {d or 'chosen'} theme."
    if action == "close follow-up":
        return f"{who} closed a follow-up task ({d})." if d else f"{who} closed a follow-up task."
    if action == "follow-up moved":
        return f"{who} moved a follow-up to a later date ({d})." if d else f"{who} moved a follow-up to a later date."
    if action == "follow-ups closed by the monthly sheet":
        return f"The new monthly sheet closed follow-ups automatically ({d})."
    if action == "Awn run":
        return f"{who} ran Awn, the AI calling agent (simulated until a call-centre API is connected): {d}."
    if action == "Awn hand-off handled":
        return f"{who} handled a client Awn passed to a colleague ({d})."
    if action.startswith(("Jev", "Awn connection", "digest")):
        return f"{who}: {action}" + (f" ({d})." if d else ".")
    return f"{who}: {action}" + (f" ({d[:120]})." if d else ".")


def _when(at):
    try:
        return datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return None


def review(rows):
    """rows: audit rows (dicts with at, username, action, detail), any order. Returns {id: (verdict, reason)}."""
    rows = sorted((r for r in rows if _when(r["at"])), key=lambda r: r["at"])
    if not rows:
        return {}
    t = [_when(r["at"]) for r in rows]
    users = [r["username"] or "system" for r in rows]
    acts = [r["action"] for r in rows]
    n = len(rows)
    freq_a, freq_u = Counter(acts), Counter(users)
    burst, same, feats = [], [], []
    lo = 0
    for i in range(n):  # events by the same user within 5 minutes, and the same action by them within 10 minutes
        while t[lo] < t[i] - timedelta(minutes=10):
            lo += 1
        window = range(lo, i + 1)
        burst.append(sum(1 for j in window if users[j] == users[i] and t[j] >= t[i] - timedelta(minutes=5)))
        same.append(sum(1 for j in window if users[j] == users[i] and acts[j] == acts[i]))
    for i in range(n):
        h = t[i].hour + t[i].minute / 60
        feats.append([math.sin(2 * math.pi * h / 24), math.cos(2 * math.pi * h / 24),
                      float(t[i].weekday() in (4, 5)),                       # Friday, Saturday: the Jordanian weekend
                      float(burst[i]), float(same[i]),
                      -math.log(freq_a[acts[i]] / n), -math.log(freq_u[users[i]] / n),
                      float(acts[i] in SENSITIVE), float(acts[i] == "login failed")])
    X = np.array(feats)
    if n >= 30:
        model = IsolationForest(n_estimators=150, contamination="auto", random_state=0).fit(X)
        score = model.decision_function(X)  # < 0: the model sees the row as an outlier
        cut = min(0.0, float(np.quantile(score, 0.05)))
    else:
        score, cut = np.zeros(n), -1.0  # too little history to learn "normal": the hard rules still apply
    med = np.median(X, axis=0)
    out = {}
    for i, r in enumerate(rows):
        reasons = []
        fails = sum(1 for j in range(max(0, i - 50), i + 1) if acts[j] == "login failed" and t[j] >= t[i] - timedelta(minutes=10))
        if acts[i] == "login failed" and fails >= 3:
            reasons.append(f"{fails} failed sign-ins within 10 minutes")
        if acts[i] == "login" and same[i] >= 4:  # a person signs in once; many sign-ins = shared account or a looping browser
            reasons.append(f"{same[i]} sign-ins by {users[i]} within 10 minutes")
        if acts[i].startswith("export") and same[i] >= 3:
            reasons.append(f"{same[i]} exports by {users[i]} within 10 minutes")
        unusual = bool(reasons) or score[i] < cut
        if unusual:
            if burst[i] >= max(4, med[3] + 3) and acts[i] != "login":
                reasons.append(f"{burst[i]} actions by {users[i]} within 5 minutes")
            if t[i].hour < 7 or t[i].hour >= 20:
                reasons.append(f"outside working hours ({t[i]:%H:%M})")
            if t[i].weekday() in (4, 5):
                reasons.append("on the weekend")
            if freq_a[acts[i]] / n < 0.02:
                reasons.append("a rare action in this log")
            if acts[i] in SENSITIVE and acts[i] != "login failed":
                reasons.append("a sensitive action")
            if not reasons:
                reasons.append("an unusual combination of time, user and action")
        out[r["id"]] = ("Unusual" if unusual else "Normal",
                        "; ".join(dict.fromkeys(reasons)).capitalize() + "." if unusual else "")
    return out


def annotate(con, rows, window=3000):
    """Add explanation, why, verdict and reason to the shown rows; the model learns from the latest `window` events."""
    history = [dict(r) for r in con.execute(
        "SELECT a.id, a.at, a.action, a.detail, u.username FROM audit a LEFT JOIN users u ON u.id = a.user_id "
        "ORDER BY a.id DESC LIMIT ?", (window,))]
    verdicts = review(history)
    out = []
    for r in rows:
        r = dict(r)
        verdict, reason = verdicts.get(r["id"], ("Normal", ""))
        r.update(explanation=explain(r["action"], r["username"], r["detail"]),
                 why=WHY.get(CATEGORY.get(r["action"], "config")), verdict=verdict, reason=reason)
        out.append(r)
    return out
