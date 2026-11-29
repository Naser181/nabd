# Nabd (نبض): early alerts before the collection phase

Nabd watches retail customers who are **up to date**, spots changes in their payment patterns (salary late or missing, returned cheques, failed debits, paying closer to the due date, card stress, spending above income, new debts elsewhere) and alerts staff **before the next payment is due**. The goal: fewer customers entering collections, less cost for the bank, more customer trust.

> **Prototype status.** `import-retail` makes the bank's Retail DATA sheet the data on **every tab**; `seed` swaps back to synthetic demo customers (used by the self-check). The banner says which is loaded. Thresholds are **placeholders**. A score estimates risk; it is never proof and never triggers an action on its own.

## The Retail DATA sheet on every tab

`flask --app app import-retail "Retail DATA.csv"` takes about 45 seconds for 96,740 rows. It runs these steps in order:

1. **Keeps the sheet verbatim** in `retail_accounts`.
2. **Trains the New clients model.**
3. **Replaces Nabd's customers and facilities with the sheet's clients**, using the sheet's fields and values. Demo customers and their history are dropped. Clients go to collectors by BRANCH_CODE.
4. **Trains the portfolio early-warning model.** It learns what clients 1–29 days past due look like, from fields in the sheet. It is tested on a random 30% of clients held out, against a GL product-line benchmark, with a fairness check by GENDER and NATIONALITY. Neither field is ever an input.
5. **Scores every client who owes the bank.**
   - Clients at 0 days past due are watched. Clients 1+ days past due are already late, so standard collections handles them.
   - Each watched client gets the model's probability plus rule signals read from the sheet:
     - **OVD1:** an overdue amount at 0 days past due. The instalment fell due and is unpaid, which forces High.
     - **MAT1:** a balance is still owed after MATURITY_DATE.
     - **WCH1:** CIF_STATUS is WACH.
   - A tested idea, "owes more than the schedule", pointed the wrong way, so it is a model input only, not a rule.

**Algorithms (`retail.candidates`).** Both sheet models try three scikit-learn algorithms on the same training data and test each on the same unseen clients:

- logistic regression (the regulators' scorecard)
- random forest
- gradient boosting

The best test AUC is deployed after isotonic calibration; the scorecard wins any tie within 0.005. On the 31/12/2025 sheet:

| Model | Logistic regression | Random forest | Gradient boosting | Deployed |
| --- | --- | --- | --- | --- |
| Portfolio early warning | 0.778 | 0.883 | 0.871 | Random forest |
| New clients | 0.687 | 0.696 | 0.708 | Gradient boosting |

**Dashboard overview (team leads and credit risk).** A flow diagram follows every client: all clients → owe the bank or not → up to date (watched) or already late → risk tier → the action for each tier.

**Due-date calendar (`duecal.py`, Calendar tab, every role; collectors see their own).** Daily, monthly and yearly views.

- **What it shows** for each date: lenders due, estimated JOD due, the split by loan type (SUB_TYPE), and outcomes.
  - **Resolved:** paid; nothing overdue from that date.
  - **Unpaid today:** fell due, still at 0 days past due.
  - **Moved to collections:** unpaid and past due; 30+ days is shown separately.
  - **Upcoming:** after REPORT_DATE, with how many are High/Medium alerts today.
- **Estimates:** due dates are estimated until the core system's schedule is connected. The instalment day is the START_DATE's day of the month, and the amount is what is owed ÷ months left to MATURITY_DATE.
- **How outcomes are read:** from the sheet's arrears. An instalment due on date D counts as unpaid when NUMBER_OF_DUEDAY reaches back to D. Each new monthly sheet updates them.
- **Excluded:** cards and overdrawn accounts have no fixed instalment, so they don't appear.

**AI prediction on the Alerts (`retail.explain`).** Every alert shows the deployed model's chance of slipping behind, with a small bar. For every client at Watch level or above, it also lists the AI's top 3 reasons, for example "Commercial sector: …, +4.2 pts".

- **How the reasons are found:** for each input in turn, Nabd re-predicts with that input set to the portfolio's typical value (median, or the most common category). The biggest drops in the chance are that client's reasons, so they are specific to the client, not bank-wide averages.
- **Where they show:** in the Alerts table ("Why the AI flags them", next to the rule reasons) and on the customer page ("Why the AI rates them so").
- **New lenders filter:** the Alerts **New lenders** filter lists new clients the new-lender model rates High or Medium, ranked by their chance of reaching 30+ days late once seasoned.
- **Cost:** about 12 seconds to rescore the full sheet. SHAP values are the upgrade path if per-client explanations need to be exact.

Nothing is invented for real clients. Mobile numbers, instalment dates, salary and monthly behaviour are not in the sheet and stay empty, which has three effects:

- The customer page says so, and Awn cannot call anyone (no phone numbers).
- Jev is blocked for sheet clients.
- Case briefs make no claim about a time window.

Importing each month's sheet builds the history that the behaviour signals (salary, cheques, cards) need.

## Same fields and formats as the Retail DATA sheet

Every customer and facility record uses the sheet's field names (in capitals) and value formats. Nabd's own fields stay lower-case: salary transfer, collector, instalment, credit limit, due day, mobile, and the monthly behaviour.

| Nabd record | Sheet fields and formats |
| --- | --- |
| `customers` | CUSTOMER_NO (9 digits, the ID everywhere), CUSTOMER_NAME1, GENDER (M/F), NATIONALITY (JO, IQ…), RESIDENT (R/N), RM_SEGMENT (Retail), ECONOMIC_SECTOR + _DESC, RM_DESC, BRANCH_CODE + BRANCH_NAME, CIF_STATUS (NORM/WACH/SUBS/DOUB/LOSS/WROF), CUSTOMER_DORMANT (Y/N) |
| `products` (financing, one row per ACCOUNT) | ACCOUNT, SUB_TYPE (Personal Loans, Car Loans, Housing Loans, Cards, Overdrawn), GL_DESC, CCY, JOD (signed like the sheet: owed is negative), AMOUNT_DISBURSED_LCY, DEBIT_INTEREST_RATE, START_DATE / MATURITY_DATE (m/d/yyyy), ACC_STATUS, NUMBER_OF_DUEDAY |
| `accounts` (deposits, debit cards) | ACCOUNT, CCY, JOD, START_DATE, MATURITY_DATE, CREDIT_INTEREST_RATE |
| Every other table | CUSTOMER_NO as the link |

The demo data can never be mistaken for a real client:

- Demo CUSTOMER_NOs skip every number in the imported sheet. Every 3- and 4-digit prefix is already used by real clients, so a prefix alone could not mark them.
- Demo ACCOUNTs end in `D` plus 2 digits.
- Demo mobiles use the unissued +962 70 prefix.

An older database is detected at start-up and its synthetic tables are dropped; run `seed` again.

## Run it (Windows)

```powershell
cd C:\Users\HP\Documents\Nabd
.\.venv\Scripts\python.exe -m flask --app app seed     # 600 synthetic customers x 24 months, demo users, trains the ML model, scores
.\.venv\Scripts\python.exe -m flask --app app run      # open http://127.0.0.1:5000
.\.venv\Scripts\python.exe test_nabd.py                # self-check (temporary database)
```

Demo logins are written once to `instance/demo_users.txt`. Fresh machine: Python 3.12, `python -m venv .venv`, then `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.

Other jobs: `flask --app app train` (retrain and redeploy the model), `flask --app app score` (daily scoring after the overnight data load), `flask --app app add-user USERNAME "Full Name" collector|lead|risk`.

## Pages

| Page | Who | What |
| --- | --- | --- |
| Dashboard | All | Customers watched, active alerts, urgent due dates, scenarios, alert progress |
| Alerts | All (collectors: own customers) | Ranked list: risk level, scenario, what changed, next payment, status, next step |
| Customer | All (collectors: own) | Risk gauge, model vs rule scorecard, Eval Agent verdict, playbook, history, contact log, override |
| Settings → Eval Agent (`/settings?tab=eval`) | All (collectors: own; their Settings shows only this tab) | Second opinion on every decision, case brief and ML model: Agree / Review / Disagree, optional Jev check. `/eval` redirects here |
| Monitoring / Settings | Lead, risk / risk edits | Tiers and signals, thresholds and weights |
| Settings → Audit (`/settings?tab=audit`) | Risk only | Every action logged (latest 300). The old `/audit` link redirects here |
| Settings → Model (`/settings?tab=model`) | Lead, risk / risk retrains | Models compared on unseen months, calibration, what the model relies on, retrain. The old `/model` link redirects here |

## Return on investment (`roi.py`, Dashboard for team leads and credit risk)

**ROI = (benefits − costs) ÷ costs, per month, as an estimate.**

- **Who Nabd acts on:** today's High and Medium alerts, one action cycle a month, with the outcome mix seen in the Action Log (default rates until it has 5+ calls).
- **Missed payments prevented** = each customer's model probability × the cure rate of their outcome (promise to pay, plan agreed, staff call-back, SMS only).
- **Benefits** = prevented misses × (cost of a collections case + roll rate to default × loss given default × the customer's exposure).
- **Costs** = AI calls, SMS and staff call-backs at unit cost + platform running cost + the build cost spread over its life.
- **Shown:** ROI, net benefit a month, payback months, cost per prevented miss, a waterfall from benefits through each cost to the net, and a sensitivity view (cure rates halved / base / +25%, and operational savings only).
- **Assumptions** live in Settings → ROI assumptions (credit risk). They are placeholders for Finance; the pilot's control group replaces the cure rates and turns the estimate into a measured ROI.

## Action Log and Awn (`awn.py`)

Awn is the bank's AI agents, linked to the call centre. Each day after scoring (`flask --app app awn-run`, or **Run Awn now** on the Action Log tab for leads and credit risk), Nabd:

1. Selects watched customers whose instalment is due in `awn_days_before` days (default 1), skipping anyone at the contact limit, with a plan agreed, with an inactive customer file, or already contacted for that instalment.
2. Checks the current-account balance against the instalment.
3. **High risk** (or High + Medium, setting `awn_call_tiers`): Awn places an AI call (`POST /v1/calls`). It opens by saying it is Bank al Etihad's virtual assistant, listens, offers an approved option (due-date move, card instalment plan, reminder on salary day), or **transfers to a person** on request, distress, job loss or a dispute.
4. **Funds short** and the call unanswered or declined, or a Medium-risk customer: a kind Arabic + English SMS reminder (`POST /v1/messages`).
5. Logs everything in `action_log` and the contact history (as "Awn (AI agent)", an account that cannot sign in), so alert statuses, contact limits and escalations stay in sync. Hand-offs show as **Awaiting a colleague** until a collector or team lead marks them handled.

Connect Awn in **Settings → Awn connection** (credit risk only): API address + key, stored in `instance/awn.json`. Until then Awn runs in **simulation mode**: no real call or SMS, outcomes generated for the demo, and every logged action is labelled "simulated". Before going live, confirm permitted calling hours, consent and CBJ rules for automated calls.

## Retail DATA sheet and New clients (`retail.py`, leads and credit risk)

`flask --app app import-retail "Retail DATA.csv"` loads the bank's sheet **as it is**: the table `retail_accounts` has the sheet's 54 columns with the same names and values (CUSTOMER_NO is the customer ID). Re-importing the same REPORT_DATE replaces rows, and a new REPORT_DATE is added, so monthly extracts build a history. The command then retrains and scores.

- **Dates:** the sheet writes m/d/yyyy. Where Excel turned a date into a serial number it read it as d/m, so Nabd swaps day and month back. Every serial in the sheet has day ≤ 12, and every text date has day > 12.
- **Who the model learns from:** financed clients (not overdrawn current accounts) who started 12–48 months before the report date.
- **What it predicts:** NUMBER_OF_DUEDAY ≥ 30. It uses only facts known when financing starts: product, GL, account class, branch, sectors, currency, residency, amount disbursed, rate and tenor. GENDER, NATIONALITY and CORPORATE_GENDER are never inputs; they are used only for the fairness check.
- **How it is tested:** trained on older start years and tested on the newest seasoned year, against a product-line benchmark.
- **New clients** are those who started in the last 12 months. Each gets the chance of being 30+ days late once seasoned, plus a band: High is the top 10% of past clients' scores, Medium the next 20%.
- **Pages:** the **New lenders** section at the end of the **Insights** tab (`/insights#new-lenders`; the old `/new-clients` redirects there). It covers where the risk sits, new against past rates by product, a "Ready to act on?" checklist, trends, the algorithm comparison and the client list. `/retail/<CUSTOMER_NO>` shows one record in the sheet's own field order. The search box at the top right opens a client by CUSTOMER_NO.
- **Privacy:** the data stays in the local database. It is never sent to Jev or Awn.

## Customer Position

Every customer page has a **Facilities** table and a **Customer Position** box.

- **Facilities** shows the sheet's columns: ACCOUNT, SUB_TYPE, GL_DESC, JOD, AMOUNT_DISBURSED_LCY, rate, dates, ACC_STATUS and NUMBER_OF_DUEDAY.
- **Customer Position** shows CUSTOMER_NO, CUSTOMER_NAME1, CIF creation date, RM_SEGMENT, ECONOMIC_SECTOR_DESC, GENDER, NATIONALITY, RESIDENT, RM_DESC, BRANCH_CODE and BRANCH_NAME, CIF_STATUS, CUSTOMER_DORMANT and mobile. Below that is one line per holding, with total deposits and total borrowing.

None of these details feed the risk models. Awn skips customers whose CIF_STATUS is not NORM, and customers who are dormant. The demo values are **synthetic** (`seed.position`, seeded by CUSTOMER_NO).

## The ML model (`ml.py`)

- **Target:** a customer up to date at month *t* misses a scheduled payment in the next 2 months (~60 days).
- **Inputs:** 27 behaviour ratios from `scoring.features()`, each comparing the customer with their own recent pattern or their obligations. No gender, age, nationality or other protected attributes, no IDs.
- **Candidates:** logistic scorecard, gradient boosting, deeper gradient boosting. Each is trained on older months and tested on the **latest 2 months it never saw**. The best out-of-time AUC wins; the logistic scorecard wins ties within 0.005.
- **Deployment:** the winner is calibrated (isotonic) and refit on all labelled months, then saved to `instance/model.joblib`. Daily scoring uses it; the rule scorecard stays as the second opinion.
- **On synthetic data** the metrics only prove the pipeline. With bank data: load the history into `customer_month` (including `missed_payment`) and run `flask --app app train --data-source bank`. Then independent model validation, fairness checks by group and CBJ/model-risk sign-off before use.
- Reason codes shown to collectors come from the transparent rule signals. Per-customer ML explanations (for example SHAP) are a later step.

## Scenario models (one per playbook scenario)

Six extra gradient-boosting models, trained with the main model, each predict whether one playbook scenario (salary late or missing, income reduced, card under pressure, tight monthly budget, payments bouncing, borrowing elsewhere) will show up for a customer within 60 days. The label is whether that scenario's signals actually fired in the following 2 months, so it needs no manual tagging and works on bank data. Each is tested out-of-time; the forecasts appear on every customer page and the Eval Agent grades each model (Model accuracy view).

## Case briefs with a local small language model (`briefs.py`)

- **Model:** Qwen2.5-0.5B-Instruct (Apache-2.0), 4-bit GGUF at `instance/models/qwen2.5-0.5b-instruct-q4_k_m.gguf`, run on the CPU with `llama-cpp-python`. Nothing leaves the server. Download (checksum-verified against Hugging Face):
  `curl -L -o instance/models/qwen2.5-0.5b-instruct-q4_k_m.gguf https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf`, then `pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu`.
- **Grounding:** the model never sees raw data. Nabd gives it a short list of checked facts (risk level, chance, what changed, scenario, forecasts, next payment, the playbook's first step), a worked example, and strict rules (the customer is up to date; no "default"; no legal talk).
- **Writing:** one brief from any customer page ("Write brief"), all alerts from Settings → Eval Agent → Case briefs, or `flask --app app briefs` after the daily score. Without the model file a plain template brief is written, labelled as such.
- **Eval Agent check** (`evalagent.check_brief`): every number must be in the facts, the risk level must match, every topic (salary, cheque, card…) must be in the facts, no forbidden wording ("default", "has missed a payment", legal threats), and the chance, level, next payment and first step must be present. Score 0–100: Accurate / Needs review / Inaccurate. It cannot catch every subtle mix-up between true facts, so staff still read the brief; briefs are for staff, never sent to customers.

## Eval Agent and Jev (`evalagent.py`)

- **Local check (always on):** compares the deployed model's level with the rule scorecard (Disagree when 2+ levels apart), flags high risk with no visible change, and flags strong warning signs sitting at a low level. Nothing leaves the bank.
- **Jev (typesafe.ai, optional):** set `TYPESAFE_API_KEY` on the server and leads/credit risk get an "Ask Jev" button. It POSTs to `https://api.typesafe.ai/v1/systemone` with an **anonymised** summary (ratios and signal names; no ID, name or amounts) and asks whether the level is right / too high / too low. Every call is stored in `jev_reviews` and the audit log.
- Jev is a hosted US service in early access. **Do not enable it on real customer data** without bank, privacy (Personal Data Protection Law) and CBJ approval.

## Brand

`static/style.css` follows the Bank al Etihad Reduced Brand Book v1.0: Bright Orange `#FA6428` as accent (used sparingly), Ink `#19191E` base, Stone and White neutrals, Teal `#46B9B9` secondary, Gold for medium risk, official tints and gradients, the square-grid motif and geometric shapes, and GT Walsheim / Avenir Arabic first in the font stack (falls back to system fonts where not installed). All colours are tokens at the top of the file. Motion stops for users who prefer reduced motion.

**Logo:** not included. The brand book forbids redrawing or altering it. Put the official white logo at `static/brand/logo.svg` and restart; the header shows it instead of the diamond mark.

## Files

| File | Purpose |
| --- | --- |
| `app.py` | Web app: sign-in, roles, pages, CSRF, audit, command-line jobs |
| `scoring.py` | Signals, ML features, rule scorecard, tiers, scenarios, playbook, priority |
| `ml.py` | Training set, model comparison, out-of-time test, calibration, deployment |
| `evalagent.py` | Local second-opinion check and the Jev connector |
| `seed.py` | Synthetic data generator; replace with the bank's data feeds |
| `schema.sql` | SQLite schema |
| `templates/`, `static/` | Pages, brand styles, small count-up script |
| `test_nabd.py` | Runnable self-check |

## Before any real customer data

- Real feeds in place of `seed.py`; the bank's database server instead of SQLite; sign-in through the bank's directory (AD/SSO).
- HTTPS on a bank server with a production WSGI server (for example waitress), not `flask run`.
- IT security review, model validation sign-off, and the compliance and legal checks in the design document.
