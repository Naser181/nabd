"""Nabd ML: build the training set, compare models, test out-of-time, calibrate, deploy.

Target: a customer who is up to date at month t misses a scheduled payment in months t+1..t+2 (~60 days).
Candidates: a logistic scorecard and two gradient-boosted tree models. Each is trained on older months and
tested on the latest two labelled months it never saw (out-of-time). The best out-of-time AUC wins; the
logistic scorecard wins ties within 0.005 because it is easier to validate and explain. The winner is
calibrated (isotonic) so its probabilities can drive the tiers, then refit on all labelled months.

On synthetic data the metrics only prove the pipeline works. Real precision comes from retraining on the
bank's history: `flask --app app train --data-source bank`.
"""
import os
from datetime import datetime

import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import scoring

HORIZON = 2       # months ahead the label looks (~60 days)
MIN_HISTORY = 4   # months of history a snapshot needs for its features
OOT_MONTHS = 2    # latest labelled snapshot months held out for the out-of-time test

CANDIDATES = {
    "Logistic scorecard": lambda: make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000)),
    "Gradient boosting": lambda: HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.05, max_leaf_nodes=15, l2_regularization=1.0, random_state=0),
    "Gradient boosting (deeper)": lambda: HistGradientBoostingClassifier(
        max_iter=500, learning_rate=0.03, max_leaf_nodes=31, min_samples_leaf=40, l2_regularization=1.0,
        random_state=0),
}


def build_dataset(con, s=None):
    """One row per customer per month where the customer was up to date and the outcome is known.

    With settings `s`, also returns one label per playbook scenario: did any of that scenario's signals fire
    in the next HORIZON months? Those labels come from the data itself, so they work on bank data too.
    """
    months, prods, transfer = {}, {}, {}
    for r in con.execute("SELECT * FROM customer_month ORDER BY month"):
        months.setdefault(r["CUSTOMER_NO"], []).append(dict(r))
    for r in con.execute("SELECT * FROM products"):
        prods.setdefault(r["CUSTOMER_NO"], []).append(dict(r))
    for r in con.execute("SELECT CUSTOMER_NO, salary_transfer FROM customers"):
        transfer[r["CUSTOMER_NO"]] = bool(r["salary_transfer"])
    X, y, when = [], [], []
    ys = {k: [] for k in scoring.SCENARIOS} if s else None
    for cid, hist in months.items():
        p, t = prods.get(cid, []), transfer.get(cid, False)
        codes = {j: set(scoring.signals(hist[:j + 1], p, s, t)) for j in range(MIN_HISTORY - 1, len(hist))} if s else {}
        for i in range(MIN_HISTORY - 1, len(hist) - HORIZON):
            if hist[i]["missed_payment"]:
                continue  # late at the snapshot: in collections, not a Nabd customer that month
            X.append(scoring.features(hist[:i + 1], p, t))
            y.append(int(any(m["missed_payment"] for m in hist[i + 1:i + 1 + HORIZON])))
            when.append(hist[i]["month"])
            if s:
                ahead = set().union(*(codes[j] for j in range(i + 1, i + 1 + HORIZON)))
                for k, sc in scoring.SCENARIOS.items():
                    ys[k].append(int(bool(ahead & set(sc["signals"]))))
    if s:
        return np.array(X), np.array(y), np.array(when), {k: np.array(v) for k, v in ys.items()}
    return np.array(X), np.array(y), np.array(when)


def train_scenarios(X, ys, oot):
    """One gradient-boosting model per playbook scenario, tested out-of-time like the main model."""
    models, report = {}, {}
    for k, y in ys.items():
        if y[~oot].sum() < 20 or y[oot].sum() < 5:
            report[k] = {"skipped": f"only {int(y.sum())} cases"}
            continue
        make = lambda: HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,  # noqa: E731
                                                      l2_regularization=1.0, random_state=0)
        test = make().fit(X[~oot], y[~oot])
        m = metrics(y[oot], test.predict_proba(X[oot])[:, 1])
        m.pop("gains", None)
        report[k] = m
        models[k] = make().fit(X, y)
    return models, report


def metrics(y, p):
    order = np.argsort(-p)
    top = max(1, len(p) // 10)
    auc = roc_auc_score(y, p)
    caught = np.cumsum(y[order]) / max(1, y.sum())
    gains = [{"contacted": pct, "caught": float(caught[max(0, int(round(len(p) * pct / 100)) - 1)])}
             for pct in (0, 5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90, 100)]
    gains[0]["caught"] = 0.0
    return {"auc": auc, "gini": 2 * auc - 1, "pr_auc": average_precision_score(y, p),
            "brier": brier_score_loss(y, p), "base_rate": float(y.mean()),
            "capture_top10": float(y[order[:top]].sum() / max(1, y.sum())),
            "precision_top10": float(y[order[:top]].mean()), "rows": int(len(y)), "events": int(y.sum()),
            "gains": gains}


def train(con, path, data_source="synthetic", s=None):
    s = s or scoring.default_settings()
    X, y, when, ys = build_dataset(con, s)
    months = sorted(set(when))
    oot = np.isin(when, months[-OOT_MONTHS:])
    if y[~oot].sum() < 30 or y[oot].sum() < 10:
        raise ValueError(f"Not enough missed payments to train ({int(y.sum())} found); load more history.")

    results = {}
    for name, make in CANDIDATES.items():
        model = make().fit(X[~oot], y[~oot])
        results[name] = metrics(y[oot], model.predict_proba(X[oot])[:, 1])
    winner = max(results, key=lambda k: results[k]["auc"])
    if results["Logistic scorecard"]["auc"] >= results[winner]["auc"] - 0.005:
        winner = "Logistic scorecard"

    # Calibrated version trained on the older months only: honest out-of-time check of the deployed recipe.
    check = CalibratedClassifierCV(CANDIDATES[winner](), method="isotonic", cv=3).fit(X[~oot], y[~oot])
    p_oot = check.predict_proba(X[oot])[:, 1]
    bins = np.quantile(p_oot, [0, 0.5, 0.8, 0.9, 0.97, 1.0])
    calibration = []
    for lo, hi in zip(bins[:-1], bins[1:]):
        sel = (p_oot >= lo) & (p_oot <= hi)
        if sel.any():
            calibration.append({"from": float(lo), "to": float(hi), "customers": int(sel.sum()),
                                "predicted": float(p_oot[sel].mean()), "actual": float(y[oot][sel].mean())})
    imp = permutation_importance(check, X[oot], y[oot], scoring="roc_auc", n_repeats=5, random_state=0)
    importance = sorted(({"feature": f, "drop_in_auc": float(v)} for f, v in zip(scoring.FEATURES, imp.importances_mean)),
                        key=lambda d: -d["drop_in_auc"])[:10]

    final = CalibratedClassifierCV(CANDIDATES[winner](), method="isotonic", cv=3).fit(X, y)
    scen_models, scen_report = train_scenarios(X, ys, oot)
    meta = {"trained_at": datetime.now().isoformat(timespec="seconds"), "winner": winner, "candidates": results,
            "scenarios": scen_report,
            "deployed_oot": metrics(y[oot], p_oot), "calibration": calibration, "importance": importance,
            "features": scoring.FEATURES, "rows": int(len(y)), "events": int(y.sum()),
            "months": [months[0], months[-1]], "oot_months": months[-OOT_MONTHS:], "horizon_months": HORIZON,
            "data_source": data_source}
    joblib.dump({"model": final, "scenarios": scen_models, "meta": meta}, path)
    return meta


def load(path):
    # Only ever load the file this app wrote itself: joblib files can run code when loaded.
    return joblib.load(path) if os.path.exists(path) else None


def predict(bundle, rows):
    return bundle["model"].predict_proba(np.array(rows))[:, 1] if rows else np.array([])


def predict_scenarios(bundle, rows):
    """{scenario: probabilities} for each scenario model in the bundle."""
    if not rows:
        return {}
    X = np.array(rows)
    return {k: m.predict_proba(X)[:, 1] for k, m in bundle.get("scenarios", {}).items()}
