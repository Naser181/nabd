"""The bank's Retail DATA sheet: import it as-is, learn from past clients, predict risk for new clients.

Records keep the sheet's own field names and values (CUSTOMER_NO is the customer ID, ACCOUNT the facility, ...).
A sheet is one REPORT_DATE snapshot; importing another date adds it, so monthly extracts build a history.

Model (cross-sectional, application-time):
    Who learns:  financed clients (not overdrawn current accounts) who started 12-48 months before the
                 report date: old enough to show how they turned out, recent enough to reflect today's lending.
    Label:       30+ days past due on the report date (NUMBER_OF_DUEDAY >= 30), the first collections bucket.
    Inputs:      only what is known when the financing starts: product (SUB_TYPE, GL, ACCOUNT_CLASS), branch,
                 sectors, currency, residency, amount disbursed, rate, tenor. Never GENDER, NATIONALITY or
                 CORPORATE_GENDER (used only to check fairness), names, RM, balances, arrears or statuses.
    Test:        trained on the older starts, tested on the newest seasoned year it never saw.
    New clients: started in the 12 months before the report date; the deployed model gives each the chance of
                 being 30+ days late once their financing has run 1-4 years, as past clients like them were.
"""
import csv
import math
import os
from datetime import date, datetime, timedelta

import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

import ml

COLUMNS = [  # the sheet's header, in its order
    "REPORT_DATE", "ACCOUNT", "CUSTOMER_NO", "CUSTOMER_NAME1", "RM_DESC", "GL", "GL_DESC", "BRANCH_CODE", "CCY", "JOD",
    "FCY", "TYPE", "ACCOUNT_CLASS", "CREDIT_INTEREST_RATE", "DEBIT_INTEREST_RATE", "GENDER", "NATIONALITY",
    "ECONOMIC_SECTOR", "ECONOMIC_SECTOR_DESC", "CIF_STATUS", "COMMERCIAL_SECTOR", "COMMERCIAL_SECTOR_DESC", "RESIDENT",
    "START_DATE", "MATURITY_DATE", "OVERDUE_PRINCIPAL_LCY", "OVERDUE_INT_COMM_LCY", "ISIC_ECONOMIC_SECTOR",
    "ISIC_ECONOMIC_SECTOR_DESC", "NUMBER_OF_DUEDAY", "ACY", "AVG_ACY_YTD", "AVG_ACY_MTD", "AVG_ACY_STD", "AVG_LCY_YTD",
    "AVG_LCY_MTD", "AVG_LCY_STD", "TOTAL", "RM_SEGMENT", "SUB_TYPE", "BRANCH_NAME", "CUSTOMER_DORMANT", "ACC_STATUS",
    "CORPORATE_GENDER", "AMOUNT_DISBURSED", "AMOUNT_DISBURSED_LCY", "BULLETIN_RATE_RETAIL", "IBNY_ACC", "IBNY_ACC_RATE",
    "SYNC_SID", "AVG_ACY_YTD_PREV_MONTH", "AVG_ACY_MTD_PREV_MONTH", "AVG_LCY_YTD_PREV_MONTH", "AVG_LCY_MTD_PREV_MONTH",
    "MOBILE_NO"]  # added for Awn: the client's mobile from core banking (optional; empty or invalid keeps the 070 test number)
REQUIRED = ["REPORT_DATE", "ACCOUNT", "CUSTOMER_NO", "SUB_TYPE", "START_DATE", "NUMBER_OF_DUEDAY"]
CATS = ["SUB_TYPE", "GL", "ACCOUNT_CLASS", "BRANCH_CODE", "ECONOMIC_SECTOR", "COMMERCIAL_SECTOR", "CCY", "RESIDENT"]
NUMS = ["AMOUNT_DISBURSED_LCY", "DEBIT_INTEREST_RATE", "TENOR_MONTHS"]
FEATURES = CATS + NUMS
PROTECTED = ["GENDER", "NATIONALITY", "CORPORATE_GENDER"]  # never inputs; fairness checks only
NOT_FINANCING = {"Overdrawn"}  # current accounts in debit: no installment schedule, not a new lender
LABEL_DAYS, SEASONED, LOOKBACK, NEW_MONTHS = 30, 12, 48, 12
LABELS = {"SUB_TYPE": "Product type", "GL": "GL product line", "ACCOUNT_CLASS": "Account class",
          "BRANCH_CODE": "Branch", "ECONOMIC_SECTOR": "Economic sector", "COMMERCIAL_SECTOR": "Commercial sector",
          "CCY": "Currency", "RESIDENT": "Resident", "AMOUNT_DISBURSED_LCY": "Amount disbursed",
          "DEBIT_INTEREST_RATE": "Interest rate", "TENOR_MONTHS": "Tenor (months)"}


# ---------- storage ----------

def ensure_tables(con):
    cols = ", ".join(f'"{c}" TEXT' for c in COLUMNS)
    con.executescript(f"""
        CREATE TABLE IF NOT EXISTS retail_accounts ({cols}, PRIMARY KEY ("REPORT_DATE", "ACCOUNT"));
        CREATE INDEX IF NOT EXISTS retail_accounts_customer ON retail_accounts ("CUSTOMER_NO");
        CREATE TABLE IF NOT EXISTS retail_scores (
            "CUSTOMER_NO" TEXT, "ACCOUNT" TEXT, "REPORT_DATE" TEXT, start TEXT, months_on_book INTEGER,
            is_new INTEGER, late INTEGER, probability REAL, band TEXT, scored_at TEXT,
            PRIMARY KEY ("REPORT_DATE", "ACCOUNT"));
        CREATE INDEX IF NOT EXISTS retail_scores_customer ON retail_scores ("CUSTOMER_NO");""")
    have = {r[1] for r in con.execute("PRAGMA table_info(retail_accounts)")}
    for c in COLUMNS:  # columns added to the sheet later (MOBILE_NO): existing data keeps them empty
        if c not in have:
            con.execute(f'ALTER TABLE retail_accounts ADD COLUMN "{c}" TEXT')


def jordan_mobile(v):
    """A Jordanian mobile in any usual form (0791234567, 791234567, +962 79 123 4567, 00962-79-...) -> '+9627XXXXXXXX';
    anything else (landlines, other countries, too short or long) -> None."""
    d = "".join(ch for ch in (v or "") if ch.isdigit())
    for prefix in ("00962", "962", "0"):
        if d.startswith(prefix) and len(d) - len(prefix) == 9:
            d = d[len(prefix):]
            break
    return "+962" + d if len(d) == 9 and d[:2] in ("77", "78", "79") else None


def import_csv(con, path):
    """Load the sheet verbatim (text as in the sheet). Same REPORT_DATE + ACCOUNT replaces the old row."""
    ensure_tables(con)
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = csv.DictReader(f)
        missing = [c for c in REQUIRED if c not in (rows.fieldnames or [])]
        if missing:
            raise ValueError(f"Not the Retail DATA sheet: missing columns {', '.join(missing)}")
        n, batch, dates = 0, [], set()
        sql = (f'INSERT OR REPLACE INTO retail_accounts ({", ".join(chr(34) + c + chr(34) for c in COLUMNS)}) '
               f'VALUES ({", ".join("?" * len(COLUMNS))})')
        for r in rows:
            if not (r.get("CUSTOMER_NO") or "").strip() or not (r.get("ACCOUNT") or "").strip():
                continue
            if parse_date(r["REPORT_DATE"]) is None:
                raise ValueError(f"Row {n + 2}: REPORT_DATE {r['REPORT_DATE']!r} is not a date")
            batch.append([(r.get(c) or "").strip() for c in COLUMNS])
            dates.add(r["REPORT_DATE"].strip())
            n += 1
            if len(batch) == 5000:
                con.executemany(sql, batch)
                batch = []
        con.executemany(sql, batch)
    con.commit()
    return n, sorted(dates)


def latest_report(con):
    ds = [r[0] for r in con.execute('SELECT DISTINCT "REPORT_DATE" FROM retail_accounts')]
    return max(ds, key=parse_date) if ds else None


def prune_reports(con, keep_days=31):
    """Daily sheets: keep every REPORT_DATE of the last `keep_days` days, and each month's last REPORT_DATE for good
    (trends and training). Returns the REPORT_DATEs removed."""
    ds = {d: parse_date(d) for (d,) in con.execute('SELECT DISTINCT "REPORT_DATE" FROM retail_accounts')}
    ds = {k: v for k, v in ds.items() if v}
    if not ds:
        return []
    month_end = {}
    for k, v in ds.items():
        if v > ds.get(month_end.get((v.year, v.month)), date.min):
            month_end[(v.year, v.month)] = k
    cut = max(ds.values()) - timedelta(days=keep_days)
    gone = sorted((k for k, v in ds.items() if v <= cut and k not in month_end.values()), key=ds.get)
    for t in ("retail_accounts", "retail_scores"):
        con.executemany(f'DELETE FROM {t} WHERE "REPORT_DATE" = ?', [(k,) for k in gone])
    con.commit()
    return gone


# ---------- parsing ----------

def parse_date(v):
    """Sheet dates are m/d/yyyy. Where Excel could read them as d/m it stored a serial number with day and month
    swapped (every serial in the sheet has day <= 12, every text date has day > 12), so swap them back."""
    v = (v or "").strip()
    if not v:
        return None
    try:
        if v.replace(".", "", 1).isdigit():
            d = date(1899, 12, 30) + timedelta(days=int(float(v)))
            return date(d.year, d.day, d.month) if d.day <= 12 else d
        m, d, y = (int(x) for x in v.split("/"))
        return date(y, m, d)
    except ValueError:
        return None


def show_date(v):
    """Every date on screen in one format: DD/MM/YYYY, plus HH:MM when it has a time.
    Takes a date, a datetime, an ISO string (stored timestamps) or a sheet date (m/d/yyyy or an Excel serial)."""
    if not v:
        return v
    if isinstance(v, str):
        s = v.strip()
        try:
            v = datetime.fromisoformat(s) if len(s) > 10 else date.fromisoformat(s)
        except ValueError:
            v = parse_date(s)
            if not v:
                return s
    return v.strftime("%d/%m/%Y %H:%M" if isinstance(v, datetime) else "%d/%m/%Y")


def sheet_date(d):
    """A date written the way the sheet writes it: m/d/yyyy."""
    return f"{d.month}/{d.day}/{d.year}" if d else ""


def num(v):
    try:
        x = float((v or "").replace(",", ""))
        return x if math.isfinite(x) else None
    except ValueError:
        return None


def months_between(a, b):
    return (b.year - a.year) * 12 + b.month - a.month - (b.day < a.day)


def raw_features(r):
    start, end = parse_date(r["START_DATE"]), parse_date(r["MATURITY_DATE"])
    amount = num(r["AMOUNT_DISBURSED_LCY"])
    out = {c: (r[c] or "").strip() or None for c in CATS}
    out.update(AMOUNT_DISBURSED_LCY=math.log1p(abs(amount)) if amount is not None else None,
               DEBIT_INTEREST_RATE=num(r["DEBIT_INTEREST_RATE"]),
               TENOR_MONTHS=months_between(start, end) if start and end and end > start else None)
    return out


def encode(rows, vocab, feats=FEATURES):
    """Categories -> codes learned in training (rare or unseen -> one 'other' code, blank -> missing)."""
    X = np.full((len(rows), len(feats)), np.nan)
    for i, r in enumerate(rows):
        for j, c in enumerate(feats):
            v = r[c]
            if v is None:
                continue
            X[i, j] = vocab[c].get(v, len(vocab[c])) if c in vocab else v
    return X


def fit_matrix(X):
    """A column the sheet left completely empty breaks the trees' binning: make it a constant (no splits)."""
    X[:, np.isnan(X).all(axis=0)] = 0.0
    return X


def make_vocab(rows, min_count=30):
    vocab = {}
    for c in CATS:
        counts = {}
        for r in rows:
            if r[c] is not None:
                counts[r[c]] = counts.get(r[c], 0) + 1
        keep = sorted((k for k, n in counts.items() if n >= min_count), key=lambda k: -counts[k])[:250]
        vocab[c] = {k: i for i, k in enumerate(keep)}
    return vocab


def _model(feats=FEATURES):
    return HistGradientBoostingClassifier(
        categorical_features=[c in CATS for c in feats], max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
        min_samples_leaf=50, l2_regularization=1.0, random_state=0)


LOGISTIC = "Logistic regression (scorecard)"


def candidates(feats=FEATURES):
    """The algorithms that matter for credit risk on tabular data, all in scikit-learn (no new dependency).

    Logistic regression: the industry-standard scorecard, easiest to validate and explain to the regulator.
    Random forest: many decision trees averaged; robust, captures interactions.
    Gradient boosting: trees built one after another on the previous errors; usually the most accurate on tables.
    """
    cat = [i for i, c in enumerate(feats) if c in CATS]
    num = [i for i, c in enumerate(feats) if c not in CATS]

    def logistic():
        prep = ColumnTransformer([
            ("cat", make_pipeline(SimpleImputer(strategy="constant", fill_value=-1),
                                  OneHotEncoder(handle_unknown="ignore")), cat),
            ("num", make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler()), num)])
        return make_pipeline(prep, LogisticRegression(max_iter=3000, C=0.5))

    def forest():
        return make_pipeline(SimpleImputer(strategy="median"),
                             RandomForestClassifier(n_estimators=300, min_samples_leaf=20, n_jobs=-1, random_state=0))

    return {LOGISTIC: logistic, "Random forest": forest, "Gradient boosting": lambda: _model(feats)}


def pick(X_tr, y_tr, X_te, y_te, feats):
    """Train every candidate on the same data, test each on the same unseen clients, return (winner, results).
    Highest test AUC wins; the logistic scorecard wins any tie within 0.005 because it is easier to validate."""
    results = {name: ml.metrics(y_te, make().fit(X_tr, y_tr).predict_proba(X_te)[:, 1])
               for name, make in candidates(feats).items()}
    winner = max(results, key=lambda k: results[k]["auc"])
    if results[LOGISTIC]["auc"] >= results[winner]["auc"] - 0.005:
        winner = LOGISTIC
    return winner, results


# ---------- training ----------

def load_snapshot(con, report=None):
    report = report or latest_report(con)
    if not report:
        raise ValueError("No Retail DATA imported yet: flask --app app import-retail <file.csv>")
    rep = parse_date(report)
    out = []
    for r in con.execute('SELECT * FROM retail_accounts WHERE "REPORT_DATE" = ?', (report,)):
        start = parse_date(r["START_DATE"])
        if r["SUB_TYPE"] in NOT_FINANCING or not start or start > rep:
            continue
        out.append({"row": r, "start": start, "mob": months_between(start, rep), "f": raw_features(r),
                    "late": int((num(r["NUMBER_OF_DUEDAY"]) or 0) >= LABEL_DAYS)})
    return report, rep, out


def train(con, path):
    report, rep, recs = load_snapshot(con)
    hist = [x for x in recs if SEASONED <= x["mob"] < LOOKBACK]
    if not hist:
        raise ValueError("No clients started 12-48 months before the report date")
    # Test on the newest 12 months of seasoned starts (12-23 months on book), train on the older ones: works for a
    # sheet from any month, not just December.
    test = np.array([x["mob"] < SEASONED + 12 for x in hist])
    label = lambda xs: f"{min(xs):%b %Y}–{max(xs):%b %Y}"  # noqa: E731
    test_label = label([x["start"] for x, t in zip(hist, test) if t])
    train_label = label([x["start"] for x, t in zip(hist, test) if not t])
    y = np.array([x["late"] for x in hist])
    if y[~test].sum() < 30 or y[test].sum() < 10:
        raise ValueError(f"Too few clients 30+ days late to learn from ({int(y.sum())})")

    vocab_old = make_vocab([x["f"] for x, t in zip(hist, test) if not t])
    X_old, X_test = fit_matrix(encode([x["f"] for x, t in zip(hist, test) if not t], vocab_old)), \
        encode([x["f"] for x, t in zip(hist, test) if t], vocab_old)
    winner, compared = pick(X_old, y[~test], X_test, y[test], FEATURES)
    check = CalibratedClassifierCV(candidates()[winner](), method="isotonic", cv=3).fit(X_old, y[~test])
    p_test = check.predict_proba(X_test)[:, 1]
    m = ml.metrics(y[test], p_test)

    # Benchmark: the old way of judging a new client, the past 30+ rate of their GL product line
    rate, base = {}, y[~test].mean()
    for x, t in zip(hist, test):
        if not t:
            rate.setdefault(x["f"]["GL"], []).append(x["late"])
    bench = np.array([np.mean(rate.get(x["f"]["GL"], [base])) for x, t in zip(hist, test) if t])
    m["benchmark_auc"] = float(roc_auc_score(y[test], bench))

    imp = permutation_importance(check, X_test, y[test], scoring="roc_auc", n_repeats=3, random_state=0)
    importance = sorted(({"feature": LABELS[f], "drop_in_auc": float(v)} for f, v in zip(FEATURES, imp.importances_mean)),
                        key=lambda d: -d["drop_in_auc"])
    calibration = []
    bins = np.quantile(p_test, [0, 0.5, 0.8, 0.9, 0.97, 1.0])
    for lo, hi in zip(bins[:-1], bins[1:]):
        sel = (p_test >= lo) & (p_test <= hi)
        if sel.any():
            calibration.append({"from": float(lo), "to": float(hi), "clients": int(sel.sum()),
                                "predicted": float(p_test[sel].mean()), "actual": float(y[test][sel].mean())})
    fairness = _fairness([x for x, t in zip(hist, test) if t], y[test], p_test)

    vocab = make_vocab([x["f"] for x in hist])
    X_all = fit_matrix(encode([x["f"] for x in hist], vocab))
    final = CalibratedClassifierCV(candidates()[winner](), method="isotonic", cv=3).fit(X_all, y)
    p_hist = final.predict_proba(X_all)[:, 1]
    cut = {"High": float(np.quantile(p_hist, 0.90)), "Medium": float(np.quantile(p_hist, 0.70))}
    meta = {"winner": winner, "candidates": compared,
            "trained_at": datetime.now().isoformat(timespec="seconds"), "report_date": report,
            "rows": len(hist), "events": int(y.sum()), "base_rate": float(y.mean()),
            "train_years": train_label.split("–"), "test_year": test_label,
            "test": m, "importance": importance, "calibration": calibration, "fairness": fairness, "cutoffs": cut,
            "features": [LABELS[f] for f in FEATURES], "label_days": LABEL_DAYS}
    joblib.dump({"model": final, "vocab": vocab, "meta": meta}, path)
    return meta


def _fairness(recs, y, p):
    """Same accuracy for every group? Groups come from the protected fields, which the model never sees."""
    top_nat = max(set(x["row"]["NATIONALITY"] for x in recs), key=lambda v: sum(x["row"]["NATIONALITY"] == v for x in recs))
    groups = {}
    for i, x in enumerate(recs):
        for key in (f"GENDER {x['row']['GENDER'] or 'blank'}",
                    f"NATIONALITY {'= ' if x['row']['NATIONALITY'] == top_nat else '≠ '}{top_nat}"):
            groups.setdefault(key, []).append(i)
    out = []
    for g, idx in sorted(groups.items()):
        idx = np.array(idx)
        if len(idx) < 200:
            continue
        yy, pp = y[idx], p[idx]
        out.append({"group": g, "clients": int(len(idx)), "actual": float(yy.mean()), "predicted": float(pp.mean()),
                    "auc": float(roc_auc_score(yy, pp)) if 0 < yy.sum() < len(yy) else None})
    return out


# ---------- scoring ----------

def band(p, cut):
    return "High" if p >= cut["High"] else "Medium" if p >= cut["Medium"] else "Low"


def score(con, path):
    """Score every financed client in the latest report: new clients get the forecast, the rest a reference score."""
    bundle = joblib.load(path)  # only the file train() wrote
    report, rep, recs = load_snapshot(con)
    p = bundle["model"].predict_proba(encode([x["f"] for x in recs], bundle["vocab"]))[:, 1] if recs else []
    cut, at = bundle["meta"]["cutoffs"], datetime.now().isoformat(timespec="seconds")
    con.execute('DELETE FROM retail_scores WHERE "REPORT_DATE" = ?', (report,))
    con.executemany(
        'INSERT INTO retail_scores ("CUSTOMER_NO", "ACCOUNT", "REPORT_DATE", start, months_on_book, is_new, late,'
        ' probability, band, scored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [(x["row"]["CUSTOMER_NO"], x["row"]["ACCOUNT"], report, x["start"].isoformat(), x["mob"],
          int(x["mob"] < NEW_MONTHS), x["late"], float(pi), band(pi, cut), at) for x, pi in zip(recs, p)])
    con.commit()
    return sum(x["mob"] < NEW_MONTHS for x in recs), len(recs)


def load(path):
    return joblib.load(path) if os.path.exists(path) else None


# ---------- early warning on the whole portfolio: what every tab shows ----------
#
# The sheet is one snapshot, so there is no "next 60 days" label. The early-warning model learns what clients
# who have just slipped into early arrears (1-29 days past due) look like, from fields in the sheet, and scores
# every client who is still up to date by how much they look like them. Rule signals come from the sheet too.

EW_NUMS = ["MOB", "MONTHS_LEFT", "OWED_SHARE", "SCHEDULE_GAP", "MTD_VS_PREV", "MTD_VS_YTD"]
EW_FEATURES = FEATURES + EW_NUMS
EW_LABELS = {**LABELS, "MOB": "Months since START_DATE", "MONTHS_LEFT": "Months to MATURITY_DATE",
             "OWED_SHARE": "Owed ÷ AMOUNT_DISBURSED_LCY", "SCHEDULE_GAP": "Owed above the repayment schedule",
             "MTD_VS_PREV": "AVG_LCY_MTD ÷ AVG_LCY_MTD_PREV_MONTH", "MTD_VS_YTD": "AVG_LCY_MTD ÷ AVG_LCY_YTD"}


def snapshot(r, rep):
    """Facts derived from one sheet row on its report date."""
    start, end = parse_date(r["START_DATE"]), parse_date(r["MATURITY_DATE"])
    jod, dis = num(r["JOD"]) or 0.0, num(r["AMOUNT_DISBURSED_LCY"])
    owed = -jod if jod < 0 else 0.0  # the sheet signs money owed to the bank negative
    mob = months_between(start, rep) if start and start <= rep else None
    tenor = months_between(start, end) if start and end and end > start else None
    share = owed / abs(dis) if dis else None
    expected = max(0.0, 1 - mob / tenor) if mob is not None and tenor else None  # ponytail: straight-line schedule
    mtd, prev, ytd = num(r["AVG_LCY_MTD"]), num(r["AVG_LCY_MTD_PREV_MONTH"]), num(r["AVG_LCY_YTD"])
    f = raw_features(r)
    f.update(MOB=mob, MONTHS_LEFT=months_between(rep, end) if end else None, OWED_SHARE=share,
             SCHEDULE_GAP=share - expected if share is not None and expected is not None else None,
             MTD_VS_PREV=mtd / prev if mtd is not None and prev else None,
             MTD_VS_YTD=mtd / ytd if mtd is not None and ytd else None)
    return {"f": f, "owed": owed, "dpd": int(num(r["NUMBER_OF_DUEDAY"]) or 0), "end": end,
            "overdue": (num(r["OVERDUE_PRINCIPAL_LCY"]) or 0) + (num(r["OVERDUE_INT_COMM_LCY"]) or 0)}


def snapshot_signals(r, x, rep):
    """Early-warning signs read straight from the sheet (codes defined in scoring.SIGNALS)."""
    out = []
    if x["dpd"] == 0 and x["overdue"] > 0:
        out.append("OVD1")  # an installment fell due and is unpaid, but no day has passed yet
    if x["end"] and x["end"] < rep and x["owed"] > 0:
        out.append("MAT1")
    if r["CIF_STATUS"] == "WACH":
        out.append("WCH1")
    # Not a rule: "owes more than the schedule" was checked and points the other way on the 31/12/2025 sheet
    # (2.2% early arrears vs 5.4%), likely deferrals; the model weighs it from the data instead.
    return out


def watched(con, report=None):
    """(report, rep date, [(row, snapshot)]) for financed clients who owe the bank, latest report."""
    report = report or latest_report(con)
    rep = parse_date(report)
    out = []
    for r in con.execute('SELECT * FROM retail_accounts WHERE "REPORT_DATE" = ?', (report,)):
        if r["SUB_TYPE"] in NOT_FINANCING:
            continue
        x = snapshot(r, rep)
        if x["owed"] > 0:
            out.append((r, x))
    return report, rep, out


# Scenarios the single sheet can show (the others need monthly account behaviour: salary, card, cheques...).
# A model per scenario learns which clients look like those showing it today; inputs that would give the answer
# away are hidden from it (start, tenor and maturity dates tell MAT1 "past maturity" directly).
SCENARIO_SIGNS = {"unpaid": {"OVD1"}, "schedule": {"MAT1", "WCH1"}}
SCENARIO_HIDE = {"schedule": ["MONTHS_LEFT", "MOB", "TENOR_MONTHS", "SCHEDULE_GAP"]}  # dates give "past maturity" away


def _scenario_matrix(X, k):
    X = X.copy()
    for f in SCENARIO_HIDE.get(k, []):
        X[:, EW_FEATURES.index(f)] = 0.0
    return X


def train_snapshot_scenarios(pop, rep, vocab):
    """{scenario: model}, {scenario: hold-out metrics} for clients up to date today (dpd 0), like the alerts."""
    up = [(r, x) for r, x in pop if x["dpd"] == 0]
    X = fit_matrix(encode([x["f"] for _, x in up], vocab, EW_FEATURES))
    test = np.random.default_rng(2).random(len(up)) < 0.3
    models, report = {}, {}
    for k, signs in SCENARIO_SIGNS.items():
        y = np.array([int(bool(signs & set(snapshot_signals(r, x, rep)))) for r, x in up])
        m, rp = ml.train_scenarios(_scenario_matrix(X, k), {k: y}, test)
        models.update(m); report.update(rp)
    return models, report


def train_early_warning(con, path):
    """Train the portfolio early-warning model on the latest sheet and save it where Nabd's model lives."""
    report, rep, pop = watched(con)
    pop = [(r, x) for r, x in pop if x["dpd"] < LABEL_DAYS]  # 30+ is collections: not who Nabd learns to spot
    y = np.array([int(x["dpd"] >= 1) for _, x in pop])
    if y.sum() < 50:
        raise ValueError(f"Too few clients in early arrears to learn from ({int(y.sum())})")
    test = np.random.default_rng(0).random(len(pop)) < 0.3  # one snapshot: a random hold-out, not out-of-time
    feats = [x["f"] for _, x in pop]
    tr = [f for f, t in zip(feats, test) if not t]
    vocab_tr = make_vocab(tr)
    X_tr, X_te = fit_matrix(encode(tr, vocab_tr, EW_FEATURES)), encode([f for f, t in zip(feats, test) if t], vocab_tr, EW_FEATURES)
    winner, compared = pick(X_tr, y[~test], X_te, y[test], EW_FEATURES)
    check = CalibratedClassifierCV(candidates(EW_FEATURES)[winner](), method="isotonic", cv=3).fit(X_tr, y[~test])
    p = check.predict_proba(X_te)[:, 1]
    rate, base = {}, y[~test].mean()
    for (r, x), t in zip(pop, test):
        if not t:
            rate.setdefault(r["GL"], []).append(int(x["dpd"] >= 1))
    bench = np.array([np.mean(rate.get(r["GL"], [base])) for (r, _), t in zip(pop, test) if t])
    m_model, m_bench = ml.metrics(y[test], p), ml.metrics(y[test], bench)
    sub = np.random.default_rng(1).permutation(int(test.sum()))[:6000]
    imp = permutation_importance(check, X_te[sub], y[test][sub], scoring="roc_auc", n_repeats=3, random_state=0)
    importance = sorted(({"feature": EW_LABELS[f], "drop_in_auc": float(v)} for f, v in zip(EW_FEATURES, imp.importances_mean)),
                        key=lambda d: -d["drop_in_auc"])[:12]
    calibration = []
    bins = np.quantile(p, [0, 0.5, 0.8, 0.9, 0.97, 1.0])
    for lo, hi in zip(bins[:-1], bins[1:]):
        sel = (p >= lo) & (p <= hi)
        if sel.any():
            calibration.append({"from": float(lo), "to": float(hi), "customers": int(sel.sum()),
                                "predicted": float(p[sel].mean()), "actual": float(y[test][sel].mean())})
    lifts = {}
    for code in ("MAT1", "WCH1"):  # OVD1 is 0 days past due by definition, so it has no rate here
        on = [int(x["dpd"] >= 1) for r, x in pop if code in snapshot_signals(r, x, rep)]
        lifts[code] = {"clients": len(on), "rate": float(np.mean(on)) if on else None}
    vocab = make_vocab(feats)
    final = CalibratedClassifierCV(candidates(EW_FEATURES)[winner](), method="isotonic", cv=3).fit(
        fit_matrix(encode(feats, vocab, EW_FEATURES)), y)
    scen_models, scen_report = train_snapshot_scenarios(pop, rep, vocab)
    meta = {"kind": "snapshot", "trained_at": datetime.now().isoformat(timespec="seconds"),
            "winner": f"{winner} (Retail DATA)", "algorithm": winner,
            "candidates": {**{f"{k} (Retail DATA)": v for k, v in compared.items()},
                           "Benchmark: GL product line's rate": m_bench},
            "scenarios": scen_report, "deployed_oot": m_model, "calibration": calibration, "importance": importance,
            "features": [EW_LABELS[f] for f in EW_FEATURES], "rows": len(pop), "events": int(y.sum()),
            "months": [report, report], "oot_months": ["random 30% of clients held out"], "horizon_months": None,
            "data_source": "Retail DATA sheet", "report_date": report, "base_rate": float(y.mean()), "signals": lifts,
            "fairness": _fairness([{"row": r} for (r, _), t in zip(pop, test) if t], y[test], p)}
    joblib.dump({"kind": "snapshot", "model": final, "vocab": vocab, "scenarios": scen_models, "meta": meta}, path)
    return meta


def _value_text(feat, v, inverse):
    """A model input written the way staff read it."""
    if feat in CATS:
        return inverse[feat].get(int(v), "other") if v == v else "blank"
    if v != v:
        return "not in the sheet"
    return {"AMOUNT_DISBURSED_LCY": lambda: f"{math.expm1(v):,.0f} JOD", "DEBIT_INTEREST_RATE": lambda: f"{v:.2f}%",
            "TENOR_MONTHS": lambda: f"{v:.0f} months", "MOB": lambda: f"{v:.0f} months", "MONTHS_LEFT": lambda: f"{v:.0f} months",
            "OWED_SHARE": lambda: f"{v:.0%} of the amount still owed", "SCHEDULE_GAP": lambda: f"{v:+.0%} vs the schedule",
            "MTD_VS_PREV": lambda: f"{v:.2f}×", "MTD_VS_YTD": lambda: f"{v:.2f}×"}.get(feat, lambda: f"{v:.2f}")()


def explain(bundle, X, idx, top=3, min_pts=0.005):
    """Why the AI rates each client in `idx` as it does (occlusion, a model-agnostic local explanation).

    For one input at a time, replace the client's value with the portfolio's typical value (median; most common
    category) and re-predict: the drop in the predicted chance is that input's push. The largest positive pushes are
    the client's AI reasons. ponytail: k extra predictions per client (k = inputs); SHAP is the upgrade if it is slow.
    """
    model, idx = bundle["model"], np.asarray(idx, dtype=int)
    if not len(idx):
        return {}
    Xs = X[idx]
    base = model.predict_proba(Xs)[:, 1]
    typical = []
    for j, f in enumerate(EW_FEATURES):
        col = X[:, j][~np.isnan(X[:, j])]
        if not len(col):
            typical.append(np.nan)
        elif f in CATS:
            vals, counts = np.unique(col, return_counts=True)
            typical.append(vals[counts.argmax()])
        else:
            typical.append(float(np.median(col)))
    pushes = np.zeros((len(idx), len(EW_FEATURES)))
    for j in range(len(EW_FEATURES)):
        Xj = Xs.copy()
        Xj[:, j] = typical[j]
        pushes[:, j] = base - model.predict_proba(Xj)[:, 1]
    inverse = {c: {code: val for val, code in bundle["vocab"][c].items()} for c in CATS}
    out = {}
    for row, i in enumerate(idx):
        order = [j for j in np.argsort(-pushes[row]) if pushes[row, j] >= min_pts][:top]
        out[int(i)] = [{"input": EW_LABELS[EW_FEATURES[j]], "value": _value_text(EW_FEATURES[j], Xs[row, j], inverse),
                        "pts": round(float(pushes[row, j]) * 100, 1)} for j in order]
    return out


def score_portfolio(con, bundle, explain_from=None):
    """[(CUSTOMER_NO, in_scope, probability, codes, overdue amount, AI reasons)] for every client who owes the bank.
    AI reasons are worked out for clients whose predicted chance is at least `explain_from` (the alert tiers)."""
    report, rep, pop = watched(con)
    up = [(r, x) for r, x in pop if x["dpd"] == 0]
    X = encode([x["f"] for _, x in up], bundle["vocab"], EW_FEATURES)
    p = bundle["model"].predict_proba(X)[:, 1] if up else np.array([])
    why = explain(bundle, X, np.flatnonzero(p >= explain_from)) if explain_from is not None and up else {}
    probs = {r["ACCOUNT"]: (float(v), why.get(i, [])) for i, ((r, _), v) in enumerate(zip(up, p))}
    scen = {k: m.predict_proba(_scenario_matrix(X, k))[:, 1] for k, m in bundle.get("scenarios", {}).items()} if up else {}
    sp = {r["ACCOUNT"]: {k: round(float(v[i]), 4) for k, v in scen.items()} for i, (r, _) in enumerate(up)}
    return [(r["CUSTOMER_NO"], x["dpd"] == 0, probs.get(r["ACCOUNT"], (None, []))[0], snapshot_signals(r, x, rep),
             x["overdue"], probs.get(r["ACCOUNT"], (None, []))[1], sp.get(r["ACCOUNT"], {})) for r, x in pop]


def load_into_nabd(con, collectors):
    """Make the latest sheet Nabd's customers and facilities, with the sheet's own fields and values (safe to rerun
    every month: existing clients are updated in place).

    Fields the sheet does not hold (installment, due day, salary, monthly behaviour) stay empty: nothing is invented
    for a real client. MOBILE_NO, when valid, becomes the client's real mobile (mobile_demo = 0); empty or invalid
    keeps the mobile Nabd already has. Customers go to collectors by BRANCH_CODE so a branch has one owner.
    """
    report = latest_report(con)
    cust, prods, mobiles = {}, [], {}
    for r in con.execute('SELECT * FROM retail_accounts WHERE "REPORT_DATE" = ?', (report,)):
        m = jordan_mobile(r["MOBILE_NO"])
        if m:
            mobiles.setdefault(r["CUSTOMER_NO"], m)
        code = r["BRANCH_CODE"] or "0"
        cust.setdefault(r["CUSTOMER_NO"], (
            r["CUSTOMER_NO"], r["RM_SEGMENT"] or "Retail", r["ECONOMIC_SECTOR"], r["ECONOMIC_SECTOR_DESC"],
            collectors[int(code) % len(collectors)] if code.isdigit() and collectors else None,
            r["CUSTOMER_NAME1"], r["GENDER"], r["NATIONALITY"], r["RESIDENT"], r["RM_DESC"], r["BRANCH_CODE"],
            r["BRANCH_NAME"], r["CIF_STATUS"], r["CUSTOMER_DORMANT"]))
        prods.append((r["CUSTOMER_NO"], r["ACCOUNT"], r["SUB_TYPE"], r["GL_DESC"], r["CCY"] or "JOD", num(r["JOD"]) or 0.0,
                      num(r["AMOUNT_DISBURSED_LCY"]), num(r["DEBIT_INTEREST_RATE"]),
                      sheet_date(parse_date(r["START_DATE"])) or None, sheet_date(parse_date(r["MATURITY_DATE"])) or None,
                      r["ACC_STATUS"] or "", int(num(r["NUMBER_OF_DUEDAY"]) or 0),
                      num(r["OVERDUE_PRINCIPAL_LCY"]), num(r["OVERDUE_INT_COMM_LCY"])))
    # A client already in Nabd keeps their collector (and contacts, overrides); their sheet fields are refreshed.
    con.executemany("INSERT INTO customers (CUSTOMER_NO, RM_SEGMENT, ECONOMIC_SECTOR, ECONOMIC_SECTOR_DESC, assigned_to, "
                    "CUSTOMER_NAME1, GENDER, NATIONALITY, RESIDENT, RM_DESC, BRANCH_CODE, BRANCH_NAME, CIF_STATUS, "
                    "CUSTOMER_DORMANT) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(CUSTOMER_NO) DO UPDATE SET RM_SEGMENT=excluded.RM_SEGMENT, "
                    "ECONOMIC_SECTOR=excluded.ECONOMIC_SECTOR, ECONOMIC_SECTOR_DESC=excluded.ECONOMIC_SECTOR_DESC, "
                    "CUSTOMER_NAME1=excluded.CUSTOMER_NAME1, GENDER=excluded.GENDER, NATIONALITY=excluded.NATIONALITY, "
                    "RESIDENT=excluded.RESIDENT, RM_DESC=excluded.RM_DESC, BRANCH_CODE=excluded.BRANCH_CODE, "
                    "BRANCH_NAME=excluded.BRANCH_NAME, CIF_STATUS=excluded.CIF_STATUS, "
                    "CUSTOMER_DORMANT=excluded.CUSTOMER_DORMANT", cust.values())
    con.executemany("UPDATE customers SET mobile = ?, mobile_demo = 0 WHERE CUSTOMER_NO = ?", [(m, c) for c, m in mobiles.items()])
    con.execute("DELETE FROM products")  # facilities are as of the latest REPORT_DATE only
    con.executemany("INSERT INTO products (CUSTOMER_NO, ACCOUNT, SUB_TYPE, GL_DESC, CCY, JOD, AMOUNT_DISBURSED_LCY, "
                    "DEBIT_INTEREST_RATE, START_DATE, MATURITY_DATE, ACC_STATUS, NUMBER_OF_DUEDAY, OVERDUE_PRINCIPAL_LCY, "
                    "OVERDUE_INT_COMM_LCY) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", prods)
    con.commit()
    return len(cust), len(prods)


def trend(con, report):
    """30+ rate today by start year (actual) for financed clients; older years have had longer to fall behind."""
    rep, years = parse_date(report), {}
    for r in con.execute('SELECT "START_DATE", "NUMBER_OF_DUEDAY", "SUB_TYPE" FROM retail_accounts WHERE "REPORT_DATE" = ?',
                         (report,)):
        s = parse_date(r["START_DATE"])
        if r["SUB_TYPE"] in NOT_FINANCING or not s or months_between(s, rep) < NEW_MONTHS or s.year < rep.year - 8:
            continue
        a = years.setdefault(s.year, [0, 0])
        a[0] += 1
        a[1] += (num(r["NUMBER_OF_DUEDAY"]) or 0) >= LABEL_DAYS
    return [(y, n, late / n) for y, (n, late) in sorted(years.items())]
