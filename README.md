# Nabd (نبض): early alerts before the collection phase

Nabd watches retail customers who are **up to date**, spots changes in their payment patterns (salary late or missing, returned cheques, failed debits, paying closer to the due date, card stress, spending above income, new debts elsewhere) and alerts staff **before the next payment is due**. The goal: fewer customers entering collections, less cost for the bank, more customer trust.

> **Prototype status.** `import-retail` makes the bank's Retail DATA sheet the data on **every tab**; `seed` swaps back to synthetic demo customers (used by the self-check). The banner says which is loaded. Thresholds are **placeholders**. A score estimates risk; it is never proof and never triggers an action on its own.

## The Retail DATA sheet on every tab

**Monthly upload (Settings → Monthly Retail DATA upload, credit risk).** Upload each month's sheet as CSV. Nabd imports it in the background (about a minute; the page shows progress and the app stays usable), retrains both models and re-scores every client.

- **What stays:** a monthly sheet updates clients in place. Contact history, overrides and collector assignments stay.
- **Risk movement:** each alert shows its move since the previous sheet ("↑ from Medium", "↓ from High", "↓ back up to date").
- **Clients who leave the sheet** (no longer owing) drop out of the scores.
- **Re-uploading the same REPORT_DATE** replaces that month.
- **Limits:** CSV only, up to 200 MB. The uploaded file is deleted after import. If the sheet is refused, last month's data stays in place. The command line `flask --app app import-retail <file.csv>` does the same.

**One-click outcomes (Alerts, collectors and team leads).** Every alert has **Paid · Promised · Plan · No answer** buttons. One click logs the call, with the same contact limits and audit as the full form, and keeps you on the list.

- **Paid** marks the alert Resolved and pauses it.
- **Plan** pauses it as before.
- These outcomes are the real results the models will learn from as months are added.

`flask --app app import-retail "Retail DATA.csv"` takes about 45 seconds for 96,740 rows. It runs these steps in order:

1. **Keeps the sheet verbatim** in `retail_accounts`.
2. **Trains the New clients model.**
3. **Replaces Nabd's customers and facilities with the sheet's clients**, using the sheet's fields and values. Demo customers and their history are dropped. Clients go to collectors by BRANCH_CODE.
4. **Trains the portfolio early-warning model.** It learns what clients 1–29 days past due look like, from fields in the sheet. It is tested on a random 30% of clients held out, against a GL product-line benchmark, with a fairness check by GENDER and NATIONALITY. Neither field is ever an input.
5. **Scores every client who owes the bank.**
   - Clients at 0 days past due are watched. Clients 1+ days past due are already late, so standard collections handles them.
   - Each watched client gets the model's probability plus rule signals read from the sheet:
     - **OVD1:** an overdue amount at 0 days past due. The installment fell due and is unpaid, which forces High.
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
- **Estimates:** due dates are estimated until the core system's schedule is connected. The installment day is the START_DATE's day of the month, and the amount is what is owed ÷ months left to MATURITY_DATE.
- **How outcomes are read:** from the sheet's arrears. An installment due on date D counts as unpaid when NUMBER_OF_DUEDAY reaches back to D. Each new monthly sheet updates them.
- **Excluded:** cards and overdrawn accounts have no fixed installment, so they don't appear.

**AI prediction on the Alerts (`retail.explain`).** Every alert shows the deployed model's chance of slipping behind, with a small bar. For every client at Watch level or above, it also lists the AI's top 3 reasons, for example "Commercial sector: …, +4.2 pts".

- **How the reasons are found:** for each input in turn, Nabd re-predicts with that input set to the portfolio's typical value (median, or the most common category). The biggest drops in the chance are that client's reasons, so they are specific to the client, not bank-wide averages.
- **Where they show:** in the Alerts table ("Why the AI flags them", next to the rule reasons) and on the customer page ("Why the AI rates them so").
- **New lenders filter:** the Alerts **New lenders** filter lists new clients the new-lender model rates High or Medium, ranked by their chance of reaching 30+ days late once seasoned.
- **Cost:** about 12 seconds to rescore the full sheet. SHAP values are the upgrade path if per-client explanations need to be exact.

Nothing is invented for real clients. Mobile numbers, installment dates, salary and monthly behaviour are not in the sheet and stay empty, which has three effects:

- The customer page says so, and Awn cannot call anyone (no phone numbers).
- Jev is blocked for sheet clients.
- The one-line summary makes no claim about a time window.

Importing each month's sheet builds the history that the behaviour signals (salary, cheques, cards) need.

## Same fields and formats as the Retail DATA sheet

Every customer and facility record uses the sheet's field names (in capitals) and value formats. Nabd's own fields stay lower-case: salary transfer, collector, installment, credit limit, due day, mobile, and the monthly behaviour.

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

Other jobs: `flask --app app train` (retrain and redeploy the model), `flask --app app score` (daily scoring after the overnight data load), `flask --app app digest` (daily digest: sends when on and configured, else prints), `flask --app app add-user USERNAME "Full Name" collector|lead|risk`.

## Pages

| Page | Who | What |
| --- | --- | --- |
| Dashboard | All | Customers watched, active alerts, urgent due dates, scenarios, alert progress |
| Alerts | All (collectors: own customers) | Ranked list: risk level, scenario, what changed, next payment, status, next step |
| Customer | All (collectors: own) | Risk gauge, model vs rule scorecard, Eval Agent verdict, playbook, history, contact log, override |
| Settings → Eval Agent (`/settings?tab=eval`) | All (collectors: own; their Settings shows only this tab) | Second opinion on every decision and ML model: Agree / Review / Disagree, optional Jev check. `/eval` redirects here |
| Insights (`/insights`) | Lead, risk | Conclusions, charts, the **Portfolio health** card (tier mix, top signals, contacts in 30 days, overrides, disputes; the old `/monitoring` redirects to `/insights#health`), the ROI estimate (collapsed) and New lenders |
| Settings | Lead, risk / risk edits | Thresholds, signal limits, weights, ROI assumptions; Re-score |
| Settings → Audit (`/settings?tab=audit`) | Risk only | Every action logged (latest 300). The old `/audit` link redirects here |
| Settings → Model (`/settings?tab=model`) | Lead, risk / risk retrains | Models compared on unseen months, calibration, what the model relies on, retrain. The old `/model` link redirects here |

## Return on investment (`roi.py`, Insights for team leads and credit risk)

**ROI = (benefits − costs) ÷ costs, per month, as an estimate.**

- **Who Nabd acts on:** today's High and Medium alerts, one action cycle a month, with the outcome mix seen in the Action Log (default rates until it has 5+ calls).
- **Missed payments prevented** = each customer's model probability × the cure rate of their outcome (promise to pay, plan agreed, staff call-back, SMS only).
- **Benefits** = prevented misses × (cost of a collections case + roll rate to default × loss given default × the customer's exposure).
- **Costs** = AI calls, SMS and staff call-backs at unit cost + platform running cost + the build cost spread over its life.
- **Shown:** ROI, net benefit a month, payback months, cost per prevented miss, a waterfall from benefits through each cost to the net, and a sensitivity view (cure rates halved / base / +25%, and operational savings only).
- **Assumptions** live in Settings → ROI assumptions (credit risk). They are placeholders for Finance; the pilot's control group replaces the cure rates and turns the estimate into a measured ROI.
- **Where:** Insights, in a collapsed section labelled as an estimate. The Dashboard shows it only once Finance has confirmed the assumptions: set `roi_confirmed` to 1 in Settings → ROI assumptions.

## Branch / RM filter and the call-list export (Alerts, Calendar, Insights)

- **Filter bar:** Branch (`BRANCH_NAME`) and RM (`RM_DESC`) dropdowns, each with "All", as `?branch=` and `?rm=`. The values must be among the real distinct values in `customers` that the user can see; anything else is ignored. Collectors only ever see their own clients; the filter narrows further. Tier links, calendar views and paging keep the filter.
- **Applied to:** the Alerts list and tiles, every Calendar view, and on Insights the tiles, conclusions, charts, Portfolio health and the Measured effect card. The ROI estimate and the New lenders section stay portfolio-wide (a note says so when a filter is on).
- **Export call list (CSV)** on Alerts (`/alerts/export.csv?tiers=…&branch=…&rm=…`): every row of the current filter, not just the 300 shown. Columns: CUSTOMER_NO, CUSTOMER_NAME1, BRANCH_NAME, RM_DESC, risk tier, AI chance %, the one-line summary, "what changed" rule reasons, next payment or unpaid amount, status, last contact, collector (plus "Control group" when the control group is on). Collectors get only their own clients. UTF-8 with BOM (Excel shows Arabic), cells starting with `= + - @`, a tab or a CR are prefixed with `'` (no formula injection), file name `nabd-call-list-YYYY-MM-DD.csv`. Every export is in the audit log (who, filter, row count).

## Arabic / English (`i18n.py`)

**AR | EN** in the header, next to Sign out (`/lang/ar`, `/lang/en`; stored in the session, back to the same page). In Arabic the page is `<html lang="ar" dir="rtl">` with right-to-left fixes for the header, tooltips, tables, tiles, cards, notes and the search box; CUSTOMER_NO and numbers stay left-to-right.

Translated: the top navigation and its tooltips; page titles and main headings; the buttons; the Dashboard, Alerts and Calendar tile labels; risk tiers (High / Medium / Watch / Low); statuses (New, Follow up, Escalated, Plan agreed, Monitoring, Resolved); the one-click outcomes (Paid / Promised / Plan / No answer) and their tooltips; the Settings sub-tabs and setting groups; the filter bar; the export link; the control-group badge; the Daily digest card's labels. Retail DATA field names (CUSTOMER_NO, BRANCH_NAME…) are never translated. Long explanatory paragraphs, table column headers, scenario titles and the hover tips added by `app.js` stay English for now. Add a string by wrapping it in `{{ t('…') }}` and adding the Arabic to `i18n.AR`; anything missing falls back to English.

## Daily digest (`digest.py`, off by default)

A short summary: new High alerts since the previous sheet (`prev_tier` not High, now High) and the High / Medium totals; clients and JOD unpaid on the report date; the top 3 branches by High alerts; clients resolved (Paid) and plans agreed in the last 24 hours; an "Open Nabd" link.

- **Settings → Daily digest:** leads and credit risk can **Preview** it; credit risk configures delivery by **email (SMTP:** server, port, STARTTLS, username, password, From, To list**)** or a **Microsoft Teams incoming-webhook URL** (https only), the on/off flag and the address for the "Open Nabd" link, and can **Send test** once configured. Addresses are validated. Saved in `digest.json` next to the database (like `awn.json`); the password and webhook are never shown again (a blank field keeps the saved one) and never written to the database or audit log.
- **Daily data load (Windows Task Scheduler, task "Nabd daily data import", daily 07:00):** IT exports the Retail DATA sheet (same columns, CSV) every night into `instance\daily\` (or `NABD_DAILY_DIR`). `flask --app app daily-import` loads the newest file, retrains, re-scores, closes the promises it answers and moves the file to `done\`; older unread files are skipped. Nabd keeps every REPORT_DATE of the last 31 days plus each month's last one. Risk moves on alerts compare with the last month-end, not yesterday. No file: yesterday's data stays and the audit log says so. Appends to `instance\daily-import.log`.
- **Daily workflow (Windows Task Scheduler, task "Nabd daily workflow", daily 09:00):** runs `.\.venv\Scripts\python.exe -m flask --app app workflow-run` in the Nabd folder: flags branch tasks past their 2-working-day deadline, settles installments whose due date has come (core banking), then has Awn call High and Medium clients due in 7 working days. No calls on Fridays, Saturdays or the holidays in `instance\holidays.txt`; nothing is missed, since each working day picks up where the last one ended. Appends to `instance\workflow.log`. Core banking and Appian are simulated until their URL and key are set in `instance\integrations.json`.
- **Nightly retrain (Windows Task Scheduler, task "Nabd nightly retrain", daily 12:00 AM):** runs `.\.venv\Scripts\python.exe -m flask --app app train` in the Nabd folder (retrain the main and scenario models, deploy the winner, re-score everyone; under a minute) and appends to `instance
etrain.log`. Re-create it with `Register-ScheduledTask` if the folder moves; it runs while you are signed in, and catches up after a missed midnight.
- **Daily run (Windows Task Scheduler):** `.\.venv\Scripts\python.exe -m flask --app app digest` sends it when it is on and configured, and otherwise only prints it. Schedule it after `score`, for example each weekday at 07:30, with "Start in" set to the Nabd folder.

## Control group (measure the real effect)

Settings → Control group: `control_on` (0 = off, the default) and `control_share` (0.05, at most 0.5). When on, a stable random share of clients (a SHA-256 hash of CUSTOMER_NO with a fixed salt, so a client stays in the same group every month) is the control group: they show a **"Control group: do not contact"** badge on Alerts and the customer page, get no one-click buttons and no contact form, `POST /customer/<cid>/contact` refuses them with a message, Awn skips them, and they stay visible. The call-list export flags them.

**Insights → Measured effect (control group):** for clients High or Medium on the previous monthly sheet (`prev_tier`), the share now past due (in collections) on the latest sheet, contacted (any contact in Nabd, outside the control group) vs control (never contacted), with both rates, the difference in points and the client counts; "small sample" under 100 clients a group. It shows what is missing until the control group is on and two monthly sheets are imported. Once each group has enough clients, these measured rates replace the ROI's assumed cure rates (not wired into `roi.py` yet).

## Follow-up tab (`followups.py`, `/followups`)

Closes the loop: alert, call, commitment, check, kept or broken. Every logged outcome (customer page, one-click outcomes on Alerts, hand-off call-backs, Awn's calls and SMS) goes through `followups.on_contact`:

- **Promised** → a *promise* task, due on the promised date (customer-page field) or today + `promise_days` (default 7). **No answer** → *retry*, today + `retry_days` (default 2); at the contact limit (`max_contacts_30d`) an *escalation* for the team lead instead. **Plan agreed** → *plan_check* the next day. **Referred to team lead** → *escalation*; Awn's "transferred" → *awn_handoff*, due today. **Paid** closes every open task as resolved. Any new contact closes a pending retry or hand-off; a newer task replaces an open one of the same kind. Control-group clients never get a task.
- **Monthly sheet** (end of scoring a Retail DATA sheet), only tasks created before its REPORT_DATE: a promise past its due date is *kept* if the client is up to date with nothing unpaid, else *broken*; a plan check is *on_track* or *broken*; a client no longer in `scores` is *resolved*. A broken promise or plan shows **Promise broken** on Alerts and sorts to the top.
- **Staff** close tasks from the tab (promise: Kept / Broken; retry: Reached, which opens the contact form, or Try again later; plan check: Confirmed; escalation and hand-off: Done with a note). Collectors: own clients; escalations: team leads; credit risk: view only. Every close is in the audit log.
- Sub-tabs **Today** (due or overdue), **Upcoming**, **Closed** (30 days) and **Awn calls (simulated)** (the former Action Log; `/actions` redirects there). Tiles: due today, overdue, promise-kept rate (kept ÷ (kept + broken), 90 days), plans on track, average days to close. Branch / RM filter and a CSV export like the Alerts one.

**Demo phone numbers:** the Retail DATA sheet has no mobile, so every client without one gets a stable demo number, `070` + 7 digits from a hash of CUSTOMER_NO (`customers.mobile_demo = 1`). 070 is not issued to Jordanian mobile networks. A real mobile is never overwritten, and **Awn never dials or texts a demo number in live mode**. Replace them with the core system's mobiles before going live.

## Awn (`awn.py`)

Awn is the bank's AI agents, linked to the call centre. Each day after scoring (`flask --app app awn-run`, or **Run Awn now** on Follow-up → Awn calls for leads and credit risk), Nabd:

1. Selects watched customers whose installment is due in `awn_days_before` days (default 1), or unpaid on the report date (OVD1, with the report date as the installment date), skipping anyone at the contact limit, with a plan agreed, with an inactive customer file, in the control group, or already contacted for that installment.
2. Checks the current-account balance against the installment.
3. **High risk** (or High + Medium, setting `awn_call_tiers`): Awn places an AI call (`POST /v1/calls`). It opens by saying it is Bank al Etihad's virtual assistant, listens, offers an approved option (due-date move, card installment plan, reminder on salary day), or **transfers to a person** on request, distress, job loss or a dispute.
4. **Funds short** and the call unanswered or declined, or a Medium-risk customer: a kind Arabic + English SMS reminder (`POST /v1/messages`).
5. Logs everything in `action_log` and the contact history (as "Awn (AI agent)", an account that cannot sign in), so alert statuses, contact limits and escalations stay in sync. Hand-offs show as **Awaiting a colleague** until a collector or team lead marks them handled.

Connect Awn in **Settings → Awn connection** (credit risk only): API address + key, stored in `instance/awn.json`. Until then Awn runs in **simulation mode**: no real call or SMS, outcomes generated for the demo, and every logged action is labelled "simulated". Before going live, confirm permitted calling hours, consent and CBJ rules for automated calls.

## Retail DATA sheet and New clients (`retail.py`, leads and credit risk)

`flask --app app import-retail "Retail DATA.csv"` loads the bank's sheet **as it is**: the table `retail_accounts` has the sheet's 54 columns with the same names and values (CUSTOMER_NO is the customer ID). Re-importing the same REPORT_DATE replaces rows, and a new REPORT_DATE is added, so monthly extracts build a history. An optional 55th column, `MOBILE_NO`, carries the client's mobile from core banking: a valid Jordanian mobile (077/078/079, in any usual form such as `0791234567` or `+962 79 123 4567`) becomes the number Awn calls and messages, stored as `+9627XXXXXXXX`; an empty or invalid one keeps the 070 test number, which Awn never dials live. The command then retrains and scores.

- **Dates:** the sheet writes m/d/yyyy. Where Excel turned a date into a serial number it read it as d/m, so Nabd swaps day and month back. Every serial in the sheet has day ≤ 12, and every text date has day > 12.
- **Who the model learns from:** financed clients (not overdrawn current accounts) who started 12–48 months before the report date.
- **What it predicts:** NUMBER_OF_DUEDAY ≥ 30. It uses only facts known when financing starts: product, GL, account class, branch, sectors, currency, residency, amount disbursed, rate and tenor. GENDER, NATIONALITY and CORPORATE_GENDER are never inputs; they are used only for the fairness check.
- **How it is tested:** trained on older starts and tested on the newest 12 months of seasoned starts (12–23 months on book), whatever month the sheet is from, against a product-line benchmark.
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

## One-line risk summary (`scoring.summary`)

Every alert gets one plain sentence, shown at the top of the customer page's Risk card and as the tooltip on the Alerts list's AI prediction. It is built only from what Nabd already stores in `scores`: the risk level (the override if set), the deployed model's chance, the top 2 AI reasons, the top 1-2 rule signals and, when an installment is unpaid on the report date, its amount. Nothing is generated or invented, there is no language model, and the wording never says "default", that a payment was missed, or anything legal. Retail DATA clients get no time window; behaviour-model clients get "in the next 60 days".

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
| `digest.py` | Daily digest: content, SMTP / Teams delivery, its settings file |
| `i18n.py` | Arabic interface strings and the `t()` helper |
| `seed.py` | Synthetic data generator; replace with the bank's data feeds |
| `schema.sql` | SQLite schema |
| `templates/`, `static/` | Pages, brand styles, small count-up script |
| `test_nabd.py` | Runnable self-check |

## Before any real customer data

- Real feeds in place of `seed.py`; the bank's database server instead of SQLite; sign-in through the bank's directory (AD/SSO).
- HTTPS on a bank server with a production WSGI server (for example waitress), not `flask run`.
- IT security review, model validation sign-off, and the compliance and legal checks in the design document.
