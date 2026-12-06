"""SYNTHETIC data generator for demos, testing and ML training. Replace with the bank's data feeds (ETL) later.

Records use the Retail DATA sheet's field names and formats (9-digit CUSTOMER_NO, SUB_TYPE and GL_DESC values,
NORM/WACH status codes, m/d/yyyy dates, financing balances negative). Demo CUSTOMER_NOs skip every number in the
imported sheet, demo ACCOUNTs end in D + 2 digits and demo mobiles use the unissued +962 70 prefix, so a demo record
can never be mistaken for a real client.
Each customer gets 24 months of behaviour. Some go through a stress episode at a random time (salary late
or cut, card pressure, bounced cheques, overspending...). During an episode the chance of missing a payment
rises each month; a miss is recorded in `missed_payment`, cured the next month, and usually ends the episode.
That labelled history is what the ML model learns from. A customer who missed in the latest month is
"already late" (in collections) and outside Nabd's scope.
"""
import random
from datetime import date, timedelta

from retail import sheet_date

PRODUCT_MIX = [("Personal Loans", 0.6), ("Cards", 0.5), ("Overdrawn", 0.3), ("Car Loans", 0.2), ("Housing Loans", 0.15)]
GL_DESC = {"Personal Loans": "Personal Loans", "Car Loans": "Car Loans", "Housing Loans": "Real Estate Finance",
           "Cards": "Credit Cards", "Overdrawn": "Customer Salaries 1 & 2"}
RATES = {"Personal Loans": (7.5, 11), "Car Loans": (6.5, 10), "Housing Loans": (6.5, 9), "Cards": (10, 10), "Overdrawn": (12, 17)}
SEGMENTS = ["Public", "Private", "Military", None]  # employer sector; None = self-employed
STRESSORS = ["salary_missing", "salary_late", "salary_cut", "card", "od", "cheque", "spend",
             "other_lender", "cash", "late", "fixed"]


FIRST = ["Ahmad", "Mohammad", "Omar", "Khaled", "Yousef", "Sami", "Laith", "Rami", "Hasan", "Ali", "Zaid", "Faris",
         "Lina", "Rania", "Dana", "Sara", "Noor", "Hala", "Reem", "Maha", "Ruba", "Tala", "Aya", "Leen"]
FATHER = ["Ahmad", "Mahmoud", "Ibrahim", "Saleh", "Nabil", "Adel", "Fawzi", "Hussein", "Jamal", "Tareq", "Walid", "Ziad"]
FAMILY = ["Haddad", "Khoury", "Nasser", "Qasem", "Hamdan", "Odeh", "Masri", "Shami", "Zoubi", "Tamimi", "Khatib",
          "Smadi", "Abbadi", "Hijazi", "Nimri", "Rawashdeh", "Daoud", "Salameh"]
NATIONALITIES = [("JO", 0.95), ("IQ", 0.025), ("PS", 0.01), ("SY", 0.005), ("EG", 0.005), ("LB", 0.005)]
RMS = ["HODEH", "BHADDAD", "NQASEM", "SKHOURY", "RTAMIMI", "MSMADI"]
BRANCHES = [("2", "Shmeisani"), ("5", "Abdoun"), ("9", "Sweifieh"), ("12", "Jabal Amman"), ("17", "Khalda"),
            ("21", "Zarqa"), ("24", "Irbid"), ("31", "Aqaba")]


def account_no(cid, seq):
    """Demo ACCOUNT in the sheet's 13-character shape, with a D the bank's numbers never have in that place."""
    return f"{cid[3:]}{seq:04d}D{random.Random(f'acc-{cid}-{seq}').randint(10, 99)}"


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, min(d.day, 28))


def loan_history(cid, loan_type, balance, installment):
    """SYNTHETIC (amount disbursed, months already paid): what is still owed plus the principal repaid so far.

    Seeded by customer and loan, so a fresh seed and a backfill agree. Always at least the outstanding balance.
    """
    balance = abs(balance)
    rng = random.Random(f"financed-{cid}-{loan_type}-{installment}")
    paid_months = rng.randint(3, 48)
    principal_share = rng.uniform(0.75, 0.9)  # the rest of each installment was interest
    return max(round(balance, -2), round(balance + installment * paid_months * principal_share, -2)), paid_months


def amount_financed(cid, loan_type, balance, installment):
    return loan_history(cid, loan_type, balance, installment)[0]


def position(cid, tenure_months, salary_transfer, products, last_month, today=None):
    """SYNTHETIC customer position: details plus deposit accounts and debit cards.

    Seeded by customer ID, so a fresh seed and a backfill give the same answer. Mobile numbers use the
    +962 70 prefix, which is not issued to Jordanian mobile networks, so no generated number is a real person's.
    Returns (customer fields dict, list of account dicts).
    """
    rng = random.Random(f"position-{cid}")
    today = today or date.today()
    y, m = today.year, today.month - tenure_months
    while m < 1:
        y, m = y - 1, m + 12
    created = date(y, m, rng.randint(1, 28))
    first = rng.choice(FIRST)
    code, branch = rng.choice(BRANCHES)
    dormant = rng.random() < 0.03
    fields = {
        "cif_created": sheet_date(created),
        "CUSTOMER_NAME1": f"{first} {rng.choice(FATHER)} {rng.choice(FAMILY)}",
        "GENDER": "M" if FIRST.index(first) < 12 else "F",
        "NATIONALITY": rng.choices([n for n, _ in NATIONALITIES], [w for _, w in NATIONALITIES])[0],
        "RESIDENT": "R" if rng.random() < 0.99 else "N",
        "RM_DESC": rng.choice(RMS),
        "BRANCH_CODE": code, "BRANCH_NAME": branch,
        "CIF_STATUS": "WACH" if rng.random() < 0.01 else "NORM",
        "CUSTOMER_DORMANT": "Y" if dormant else "N",
        "mobile": f"+962 70 {rng.randint(100, 999)} {rng.randint(1000, 9999)}",
    }
    income = (last_month or {}).get("inflows") or 800
    low = (last_month or {}).get("min_balance") or income * 0.2
    seq = iter(range(1, 100))

    def acc(kind, balance=None, months_ago=None, maturity=None, rate=None, status="Active"):
        opened = today - timedelta(days=30 * (months_ago if months_ago is not None else rng.randint(1, max(1, tenure_months))))
        return {"CUSTOMER_NO": cid, "type": kind, "ACCOUNT": account_no(cid, 50 + next(seq)), "CCY": "JOD",
                "JOD": None if balance is None else round(balance, 3), "START_DATE": sheet_date(opened),
                "MATURITY_DATE": sheet_date(maturity) if maturity else None, "CREDIT_INTEREST_RATE": rate, "status": status}

    accounts = [acc("current", low * rng.uniform(1.0, 1.6), months_ago=tenure_months)]  # salary / main account
    if rng.random() < 0.4:
        accounts.append(acc("savings", income * rng.uniform(0.3, 5)))
    for _ in range(rng.choices([0, 1, 2], [0.85, 0.12, 0.03])[0]):
        amount = rng.choice([1000, 2000, 5000, 10000, 20000])
        accounts.append(acc("td", amount, maturity=today + timedelta(days=rng.choice([30, 90, 180, 365])),
                            rate=round(rng.uniform(4.25, 6.0), 2)))
    if rng.random() < 0.05:
        accounts.append(acc("cd", rng.choice([5000, 10000, 25000]), maturity=today + timedelta(days=rng.choice([365, 730])),
                            rate=round(rng.uniform(5.0, 6.5), 2)))
    if rng.random() < 0.85:
        accounts.append(acc("debit_card", status=rng.choices(["Active", "Blocked"], [0.97, 0.03])[0]))
    return fields, accounts


def month_labels(n, today):
    y, m, out = today.year, today.month, []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def _products(rng, cid, salary, today):
    """Financing facilities in the sheet's shape. JOD is signed like the sheet: money owed to the bank is negative."""
    prods = [t for t, p in PRODUCT_MIX if rng.random() < p] or ["Personal Loans"]
    rows = []
    for i, t in enumerate(prods, 1):
        due = rng.randint(1, 28)
        row = dict(CUSTOMER_NO=cid, ACCOUNT=account_no(cid, i), SUB_TYPE=t, GL_DESC=GL_DESC[t], CCY="JOD",
                   DEBIT_INTEREST_RATE=round(rng.uniform(*RATES[t]), 2), ACC_STATUS="A" if t != "Cards" else "O",
                   NUMBER_OF_DUEDAY=0, AMOUNT_DISBURSED_LCY=None, MATURITY_DATE=None)
        if t in ("Cards", "Overdrawn"):
            limit = round(salary * (rng.uniform(1, 3) if t == "Cards" else rng.uniform(0.5, 1.5)), -1)
            used = limit * (rng.uniform(0.2, 0.6) if t == "Cards" else rng.uniform(0, 0.4))
            row.update(JOD=-round(used, 3), instalment=None, credit_limit=limit, due_day=due if t == "Cards" else None,
                       START_DATE=sheet_date(add_months(today, -rng.randint(6, 96))))
        else:
            share = {"Personal Loans": (0.10, 0.25), "Car Loans": (0.10, 0.20), "Housing Loans": (0.20, 0.35)}[t]
            inst = round(salary * rng.uniform(*share))
            left = rng.randint(12, 120)
            amount, paid = loan_history(cid, t, inst * left, inst)
            start = add_months(today, -paid)
            row.update(JOD=-float(inst * left), instalment=inst, credit_limit=None, due_day=due, AMOUNT_DISBURSED_LCY=amount,
                       START_DATE=sheet_date(start), MATURITY_DATE=sheet_date(add_months(start, paid + left)))
        rows.append(row)
    return rows


def generate(n=600, months=24, today=None, seed=42, taken=frozenset()):
    """Return (customers, products, monthly rows, deposit accounts and debit cards) as lists of dicts.

    taken: CUSTOMER_NOs already used by real clients (the imported sheet); demo numbers skip them.
    """
    rng = random.Random(seed)
    today = today or date.today()
    labels = month_labels(months, today)
    customers, products, monthly, accounts = [], [], [], []
    free = (f"999{k:06d}" for k in range(1, 10 ** 6) if f"999{k:06d}" not in taken)
    for _ in range(n):
        cid = next(free)  # 9 digits like the sheet's CUSTOMER_NO, never one a real client has
        sector = rng.choice(SEGMENTS)
        salary_transfer = sector is not None and rng.random() < 0.9
        salary = round(rng.uniform(450, 3000))
        prods = _products(rng, cid, salary, today)
        has_card = any(p["SUB_TYPE"] == "Cards" for p in prods)
        has_loan = any(p["instalment"] for p in prods)
        inst_total = sum(p["instalment"] or 0 for p in prods)
        salary_day = rng.randint(20, 26)   # usual day the employer pays
        lead_days = rng.randint(5, 15)     # usual days paid ahead of the due date
        revolver = rng.random() < 0.3
        existing_other = rng.random() < 0.1
        # 0, 1 or 2 stress episodes at random times; later ones are more likely to still be running.
        starts = sorted(rng.sample(range(4, months), k=rng.choices([0, 1, 2], [0.62, 0.3, 0.08])[0]))
        customers.append(dict(CUSTOMER_NO=cid, RM_SEGMENT="Retail", ECONOMIC_SECTOR="14000000",
                              ECONOMIC_SECTOR_DESC="قطاع خاص", employer_sector=sector,
                              salary_transfer=int(salary_transfer), tenure_months=rng.randint(6, 240)))
        step, stress, start_i = 0, set(), 0
        for k, label in enumerate(labels):
            if start_i < len(starts) and k == starts[start_i]:
                start_i += 1
                step = 1
                stress = set(rng.sample(STRESSORS, rng.randint(2, 5)))
                if not salary_transfer:
                    stress -= {"salary_missing", "salary_late"}
            elif step:
                step += 1
            s = step
            sal = salary if sector else 0  # self-employed: no salary, income arrives as other inflows
            if s and "salary_cut" in stress:
                sal = round(sal * 0.6)
            if s >= 2 and "salary_missing" in stress:
                sal = 0
            sal_day = (salary_day + (rng.random() < 0.15)) if sal else None
            if sal and s and "salary_late" in stress:
                sal_day = salary_day + 3 + 2 * s
            other_in = round(salary * rng.uniform(0, 0.3)) if sector else round(salary * rng.uniform(0.8, 1.2))
            inflows = sal + other_in
            fixed = inflows * rng.uniform(0.35, 0.5) * (1.4 if s and "fixed" in stress else 1)
            debits = inflows * (rng.uniform(1.05, 1.2) if s and "spend" in stress else rng.uniform(0.85, 0.97))
            cash = inflows * rng.uniform(0.1, 0.18) * (2.2 if s and "cash" in stress else 1)
            lead = (max(0, lead_days - 3 * s) if s and "late" in stress else lead_days) if has_loan else None
            row = dict(CUSTOMER_NO=cid, month=label, salary=sal, salary_day=sal_day, pay_lead_days=lead,
                       inflows=round(inflows), debits=round(debits),
                       min_balance=round(inflows * 0.02 if s else
                                         inst_total * rng.uniform(1.1, 2.5) + inflows * rng.uniform(0.05, 0.15)),
                       card_util=None, card_paid_ratio=None, card_paid_late=0, card_paid_from_od=0,
                       card_cash_advance=0, od_days=rng.randint(0, 2), cash_withdrawals=round(cash),
                       nsf_cheques=0, failed_debits=0, partial_payments=0, max_dpd=0,
                       other_lender_payments=round(salary * 0.1) if existing_other else 0,
                       fixed_costs=round(fixed), missed_payment=0)
            if has_card:
                row["card_util"] = round(rng.uniform(0.2, 0.6), 2)
                row["card_paid_ratio"] = 0.05 if revolver else round(rng.choice([1.0, 1.0, rng.uniform(0.3, 0.6)]), 2)
                if s and "card" in stress:
                    row["card_util"] = min(0.99, 0.85 + 0.05 * s)
                    row["card_paid_ratio"] = max(0.05, round(0.8 - 0.25 * s, 2))
                    row["card_paid_late"] = int(s >= 2)
                    row["card_paid_from_od"] = int(s >= 2 and "od" in stress)
                    row["card_cash_advance"] = int(s == 1)
            if s and "od" in stress:
                row["od_days"] = 3 + 6 * s
            if s and "cheque" in stress and rng.random() < 0.6:
                row["nsf_cheques"] = 1
            if s and "other_lender" in stress and not existing_other:
                row["other_lender_payments"] = round(salary * 0.15)
            if s and "late" in stress:
                row["failed_debits"] = int(s >= 2)
                row["partial_payments"] = int(s >= 3)
            # Outcome: chance of a missed payment this month rises with the stress already visible.
            if s >= 2:
                p_miss = min(0.65, 0.08 * (s - 1) * len(stress & {"salary_missing", "salary_cut", "spend",
                                                                   "cheque", "late", "card", "fixed"}) + 0.04)
            else:
                p_miss = 0.004  # timing slips happen to anyone
            if (has_loan or has_card) and rng.random() < p_miss:
                row["missed_payment"], row["max_dpd"] = 1, rng.randint(3, 25)
            if row["missed_payment"] and rng.random() < 0.6:
                step, stress = 0, set()  # most customers recover after the miss
            elif s >= 6 and rng.random() < 0.5:
                step, stress = 0, set()  # some episodes fade without a miss
            monthly.append(row)
        if monthly[-1]["missed_payment"]:  # missed in the latest month: already in collections
            prods[0]["NUMBER_OF_DUEDAY"] = monthly[-1]["max_dpd"]
        products.extend(prods)
        fields, accs = position(cid, customers[-1]["tenure_months"], salary_transfer, prods, monthly[-1], today)
        customers[-1].update(fields)
        accounts.extend(accs)
    return customers, products, monthly, accounts
