-- Nabd database schema (SQLite). Customer data here is SYNTHETIC until real feeds are connected.
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('collector', 'lead', 'risk')),
    password_hash TEXT NOT NULL
);

-- Field names IN CAPITALS are the bank's Retail DATA sheet fields, with the sheet's values and formats
-- (dates m/d/yyyy, balances signed like the sheet: financing is negative). Lower-case fields are Nabd's own.
CREATE TABLE IF NOT EXISTS customers (
    CUSTOMER_NO TEXT PRIMARY KEY,        -- 9 digits, as in the sheet
    RM_SEGMENT TEXT NOT NULL,            -- 'Retail'
    ECONOMIC_SECTOR TEXT,
    ECONOMIC_SECTOR_DESC TEXT,
    employer_sector TEXT,                -- Public / Private / Military / NULL (self-employed)
    salary_transfer INTEGER,             -- NULL: not in the Retail DATA sheet
    tenure_months INTEGER,
    assigned_to INTEGER REFERENCES users(id),
    -- Customer position (display only: none of these feed the risk models)
    cif_created TEXT,                    -- date the customer information file was opened (m/d/yyyy)
    CUSTOMER_NAME1 TEXT,
    GENDER TEXT,                         -- M / F; never a model input
    NATIONALITY TEXT,                    -- 2-letter code (JO, IQ, ...); never a model input
    RESIDENT TEXT,                       -- R / N
    RM_DESC TEXT,                        -- relationship manager
    BRANCH_CODE TEXT,
    BRANCH_NAME TEXT,
    CIF_STATUS TEXT,                     -- NORM / WACH / SUBS / DOUB / LOSS / WROF
    CUSTOMER_DORMANT TEXT,               -- Y / N
    mobile TEXT,
    mobile_demo INTEGER NOT NULL DEFAULT 0  -- 1: a generated 070 demo number (070 is not issued in Jordan), never dialled live
);

-- Deposit accounts and debit cards (loans, overdrafts and credit cards live in `products`).
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    CUSTOMER_NO TEXT NOT NULL REFERENCES customers(CUSTOMER_NO),
    type TEXT NOT NULL CHECK (type IN ('current', 'savings', 'td', 'cd', 'debit_card')),
    ACCOUNT TEXT NOT NULL,
    CCY TEXT NOT NULL DEFAULT 'JOD',
    JOD REAL,                            -- balance in JOD; NULL for cards
    START_DATE TEXT,
    MATURITY_DATE TEXT,                  -- term and certificate of deposit
    CREDIT_INTEREST_RATE REAL,           -- % a year, deposits
    status TEXT NOT NULL DEFAULT 'Active'
);

-- Financing facilities: one row per ACCOUNT, like the sheet.
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    CUSTOMER_NO TEXT NOT NULL REFERENCES customers(CUSTOMER_NO),
    ACCOUNT TEXT NOT NULL,
    SUB_TYPE TEXT NOT NULL,              -- the sheet's values: Personal Loans, Car Loans, Housing Loans, Other Loans, Cards, Overdrawn
    GL_DESC TEXT,
    CCY TEXT NOT NULL DEFAULT 'JOD',
    JOD REAL NOT NULL,                   -- balance, signed like the sheet: owed to the bank is negative
    AMOUNT_DISBURSED_LCY REAL,           -- loans only: the original amount lent
    DEBIT_INTEREST_RATE REAL,
    START_DATE TEXT,
    MATURITY_DATE TEXT,
    ACC_STATUS TEXT NOT NULL DEFAULT 'A',
    OVERDUE_PRINCIPAL_LCY REAL,
    OVERDUE_INT_COMM_LCY REAL,
    instalment REAL,
    credit_limit REAL,
    due_day INTEGER,
    NUMBER_OF_DUEDAY INTEGER NOT NULL DEFAULT 0
);

-- One row per customer per month: the inputs the signals are built from.
CREATE TABLE IF NOT EXISTS customer_month (
    CUSTOMER_NO TEXT NOT NULL REFERENCES customers(CUSTOMER_NO),
    month TEXT NOT NULL,                 -- YYYY-MM
    salary REAL NOT NULL,
    salary_day INTEGER,                  -- day of month the salary was credited, NULL if none
    inflows REAL NOT NULL,
    debits REAL NOT NULL,
    min_balance REAL NOT NULL,
    card_util REAL,                      -- 0..1, NULL if no card
    card_paid_ratio REAL,                -- paid / statement balance, NULL if no card
    card_paid_late INTEGER NOT NULL DEFAULT 0,
    card_paid_from_od INTEGER NOT NULL DEFAULT 0,
    card_cash_advance INTEGER NOT NULL DEFAULT 0,
    od_days INTEGER NOT NULL DEFAULT 0,
    cash_withdrawals REAL NOT NULL DEFAULT 0,
    nsf_cheques INTEGER NOT NULL DEFAULT 0,
    failed_debits INTEGER NOT NULL DEFAULT 0,
    partial_payments INTEGER NOT NULL DEFAULT 0,
    max_dpd INTEGER NOT NULL DEFAULT 0,
    pay_lead_days INTEGER,               -- days before the due date the instalment was paid, NULL if no loan
    other_lender_payments REAL NOT NULL DEFAULT 0,
    fixed_costs REAL NOT NULL DEFAULT 0,
    missed_payment INTEGER NOT NULL DEFAULT 0,  -- 1 if a scheduled payment was missed this month (ML label)
    PRIMARY KEY (CUSTOMER_NO, month)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value REAL NOT NULL,
    label TEXT NOT NULL,
    grp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scores (
    CUSTOMER_NO TEXT PRIMARY KEY REFERENCES customers(CUSTOMER_NO),
    scored_at TEXT NOT NULL,
    in_scope INTEGER NOT NULL,
    probability REAL,                    -- deployed model (ML when trained, else rule scorecard)
    p_rule REAL,                         -- rule scorecard, kept as the Eval Agent's second opinion
    model TEXT,                          -- which model produced `probability`
    tier TEXT,
    prev_tier TEXT,
    codes TEXT NOT NULL,                 -- JSON list, strongest first
    scenario TEXT,                       -- behaviour scenario key (scoring.SCENARIOS)
    scenario_probs TEXT,                 -- JSON {scenario: probability it shows within 60 days}, from the scenario models
    ai_reasons TEXT,                     -- JSON [{input, value, pts}]: why the AI model rates this client so (retail.explain)
    report_date TEXT,                    -- the Retail DATA REPORT_DATE this score belongs to; prev_tier = the previous sheet's
    next_due TEXT,
    next_amount REAL,
    override_tier TEXT,
    override_reason TEXT,
    override_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS score_history (
    CUSTOMER_NO TEXT NOT NULL,
    scored_at TEXT NOT NULL,
    probability REAL,
    tier TEXT
);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY,
    CUSTOMER_NO TEXT NOT NULL REFERENCES customers(CUSTOMER_NO),
    user_id INTEGER NOT NULL REFERENCES users(id),
    at TEXT NOT NULL,
    outcome TEXT NOT NULL,
    action TEXT NOT NULL,
    plan_agreed INTEGER NOT NULL DEFAULT 0,
    disputed_reason TEXT,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS jev_reviews (
    id INTEGER PRIMARY KEY,
    CUSTOMER_NO TEXT NOT NULL REFERENCES customers(CUSTOMER_NO),
    at TEXT NOT NULL,
    user_id INTEGER REFERENCES users(id),
    sent TEXT NOT NULL,                  -- the anonymised state sent (JSON), kept for audit
    verdict TEXT,                        -- right / too_high / too_low
    confidence REAL,
    risk_score REAL,                     -- Jev's expected risk level, 0..4
    error TEXT
);

-- Action Log: every action Nabd takes through Awn (AI calls, SMS reminders, hand-offs to people).
CREATE TABLE IF NOT EXISTS action_log (
    id INTEGER PRIMARY KEY,
    CUSTOMER_NO TEXT NOT NULL REFERENCES customers(CUSTOMER_NO),
    at TEXT NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('call', 'sms')),
    status TEXT NOT NULL,                -- Completed / No answer / Delivered / Awaiting human / Handled / Failed
    trigger TEXT NOT NULL,               -- why Nabd acted
    due_date TEXT,
    amount REAL,                         -- instalment due
    balance REAL,                        -- current-account balance when Nabd acted
    feedback TEXT,                       -- what the customer said
    solution TEXT,                       -- what Awn offered or did, or the SMS text
    outcome TEXT,                        -- promise_to_pay / plan_agreed / transferred / declined / no_answer / sent
    next_step TEXT,
    transcript TEXT,                     -- JSON [[speaker, text], ...]
    ref TEXT,                            -- Awn call or message id
    mode TEXT NOT NULL,                  -- simulation / live
    handled_by INTEGER REFERENCES users(id),
    handled_at TEXT,
    handled_note TEXT
);

-- Follow-up tasks: every commitment or next step from a contact outcome, until it is kept, broken or done.
CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY,
    CUSTOMER_NO TEXT NOT NULL REFERENCES customers(CUSTOMER_NO),
    kind TEXT NOT NULL CHECK (kind IN ('promise', 'retry', 'plan_check', 'escalation', 'awn_handoff')),
    due_date TEXT NOT NULL,              -- YYYY-MM-DD
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id),
    source_type TEXT,                    -- contact / action (Awn's action_log)
    source_id INTEGER,                   -- contacts.id or action_log.id
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    result TEXT,                         -- kept / broken / on_track / confirmed / resolved / done / contacted / superseded
    closed_at TEXT,
    closed_by INTEGER REFERENCES users(id),  -- NULL: closed by the monthly sheet
    note TEXT
);

-- Early-warning workflow (workflow.py): one row per client installment, from Awn's call to a terminal Nabd result.
-- The installment itself comes from scores.next_due / next_amount (core banking once connected).
CREATE TABLE IF NOT EXISTS workflows (
    id INTEGER PRIMARY KEY,
    CUSTOMER_NO TEXT NOT NULL,
    branch_code TEXT,
    due_date TEXT NOT NULL,              -- YYYY-MM-DD
    amount REAL,
    state TEXT NOT NULL CHECK (state IN ('CALL_INITIATED', 'WAITING_DUE_DATE', 'BRANCH_TASK', 'PAID', 'ACTION_TAKEN', 'NOT_PAID')),
    channel TEXT CHECK (channel IN ('awn_direct', 'promise', 'sms', 'branch')),
    call_ref TEXT,                       -- Awn call
    sms_ref TEXT,                        -- Awn WhatsApp reminder (no answer, or Low risk short of funds)
    wa_reply TEXT CHECK (wa_reply IN ('pay', 'human')),  -- the client's WhatsApp reply button
    task_ref TEXT,                       -- Appian task (branch)
    sla_deadline TEXT,                   -- created + 2 working days
    sla_breached INTEGER NOT NULL DEFAULT 0,
    action_type TEXT CHECK (action_type IN ('RESCHEDULE', 'CHANGE_DUE_DATE', 'POSTPONE', 'GRACE_PERIOD', 'PAID')),
    grace_days INTEGER CHECK (grace_days IS NULL OR grace_days BETWEEN 1 AND 15),
    resolved_by TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT,
    UNIQUE (CUSTOMER_NO, due_date)
);
CREATE INDEX IF NOT EXISTS workflows_state ON workflows (state, due_date);

CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    user_id INTEGER,
    action TEXT NOT NULL,
    detail TEXT
);

-- Lookups by CUSTOMER_NO: the sheet's portfolio is about 100k clients.
CREATE INDEX IF NOT EXISTS products_customer ON products (CUSTOMER_NO);
CREATE INDEX IF NOT EXISTS accounts_customer ON accounts (CUSTOMER_NO);
CREATE INDEX IF NOT EXISTS contacts_customer ON contacts (CUSTOMER_NO);
CREATE INDEX IF NOT EXISTS score_history_customer ON score_history (CUSTOMER_NO);
CREATE INDEX IF NOT EXISTS action_log_customer ON action_log (CUSTOMER_NO);
CREATE INDEX IF NOT EXISTS customers_collector ON customers (assigned_to);
CREATE INDEX IF NOT EXISTS followups_customer ON followups (CUSTOMER_NO, status);
