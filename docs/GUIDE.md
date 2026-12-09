# Build your own Notion budget tracker (step by step)

This guide walks you from nothing to a working personal finance dashboard in Notion:

- Your bank transactions arrive automatically, 4 times a day, from any bank Plaid supports.
- A spending donut, month-by-month tabs with a live **Spend Total**, and monthly **budget cards**
  that turn yellow when you're spending faster than the month is passing.
- "Fronted" purchases (you paid for friends) count only **your share**, and the rest is tracked
  as **Owed** until they pay you back.
- Optional **net worth** tracking across cash, cards and investment accounts.

It's written so you can follow it without having seen the code. The [README](../README.md) is the
command reference; this guide is the walkthrough. Expect about **1–2 hours** the first time.

```
 Your banks ──► Plaid ──► budget-sync (Python, runs on your computer) ──► Notion API ──► your dashboard
                         categorise · dedupe · link to budgets
```

> **Nothing here needs a server.** The sync runs on your own Mac or Linux machine on a schedule.
> Your bank passwords go to Plaid only, never to this tool, and every secret stays in a local
> `.env` file that's never committed.

---

## What you need

| Thing | Cost | Notes |
|---|---|---|
| A computer with **Python 3.10+** | – | macOS or Linux (scheduling uses launchd / cron). |
| A **Notion** account | Free plan works | The Free plan allows **one chart** per workspace (see [Notion limits](#notion-limits-worth-knowing)). |
| A **Plaid** developer account | Free to start | Sandbox (fake bank) is free. Real banks need Plaid's Trial or Production access. |

---

## Part 1: Get the code running

```bash
git clone <this repo> notion-budget
cd notion-budget
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env
cp config.yaml config.local.yaml   # your own rules & budgets; gitignored, used instead of config.yaml
.venv/bin/pytest          # should all pass
```

`config.yaml` ships with example rules and budget amounts. Make your changes in
`config.local.yaml`: when it exists, it's read instead, and it's never committed.

Every command below is `.venv/bin/budget-sync <command>`. To shorten it, run
`source .venv/bin/activate` and then just type `budget-sync`.

> 🔒 `.env` is where **every secret** goes. It's in `.gitignore` and the tool writes it with
> `600` permissions. Never paste its contents into an issue, a screenshot or a chat.

---

## Part 2: Plaid keys

1. Sign up at <https://dashboard.plaid.com/signup>.
2. **Developers → Keys**: copy the `client_id` and the **Sandbox** secret.
3. Fill in `.env`:

   ```ini
   PLAID_CLIENT_ID=your-client-id
   PLAID_SECRET_SANDBOX=your-sandbox-secret
   PLAID_ENV=sandbox
   PLAID_COUNTRY_CODES=US
   ```

Start in **Sandbox**, a fake bank with realistic data, and switch to real banks in
[Part 9](#part-9-switch-to-your-real-banks) once everything works.

---

## Part 3: Notion connection and the Transactions database

### 3.1 Create a connection (API token)

1. Go to <https://www.notion.so/profile/integrations>, then **New connection**.
2. Name it (e.g. `Budget Sync`), pick your workspace and **API token** auth, then create it.
3. Copy the token (`ntn_…`) into `.env` as `NOTION_TOKEN=ntn_...`.

### 3.2 Make a page for the dashboard

In Notion, create an empty page, e.g. **"Personal Finance"**. Then open
**••• → Connections → Budget Sync** on that page. The connection can only see pages you share
with it, and sharing the page shares everything inside it.

### 3.3 Create the Transactions database

```bash
budget-sync notion create-db --parent "<URL of your Personal Finance page>" --title "Transactions"
```

This creates the database and saves `NOTION_DATABASE_ID` to `.env`. It creates Name, Date,
Amount, Account, Category, Pending, Type (Expense/Income) and Transaction ID, plus a Plaid
Category column you can delete. Then run:

```bash
budget-sync notion add-columns   # adds anything config.yaml maps that's missing (e.g. Institution)
budget-sync notion check         # confirms config.yaml matches the database
```

> Already have a budget database you like? Share it with the connection, put its ID in
> `NOTION_DATABASE_ID`, and edit the `properties:` section of `config.yaml` to use your column
> names. See README §4.

### 3.4 Add the columns you'll edit by hand, and the formulas

The sync writes the bank data. These extra columns are what make the dashboard work. Add them
in Notion with **+ → property type**, and give them **exactly these names**: the sync and the
formulas look them up by name.

| Name | Type | What it's for |
|---|---|---|
| `Fronted` | Checkbox | Tick when you paid for someone else |
| `My share` | Number ($) | How much of it was yours |
| `Fronted for` | Text | Who it was for (optional) |
| `Paid back` | Checkbox | Tick when they've paid you |
| `Group` | Multi-select | Leave empty. The sync fills it (see [Part 6](#part-6-the-dashboard)) |
| `Month` | Formula | Below |
| `Flow` | Formula | Below |
| `Value` | Formula | Below |
| `Owed` | Formula | Below |

Paste these into each formula's editor:

**Month** (the month a transaction belongs to, e.g. `2026-12`):
```
if(empty(prop("Date")), "", formatDate(prop("Date"), "YYYY-MM"))
```

**Flow** (whether a transaction is Spending, Income, a Refund, or Internal money moving between
your own accounts):
```
if(["Transfer", "Card Payment", "Investing", "Payment Apps"].includes(prop("Category")), "Internal",
  if(prop("Type") == "Income",
    if(["Salary", "Interest", "Dividends", "Tax Refund", "Pension", "Unemployment", "Other Income"].includes(prop("Category")), "Income", "Refund"),
    "Spending"))
```

**Value** (what you actually spent; for fronted purchases only your share counts):
```
if(prop("Fronted") and format(prop("My share")) != "", abs(prop("My share")), abs(prop("Amount")))
```

**Owed** (what someone still owes you):
```
if(prop("Fronted") and format(prop("My share")) != "" and !prop("Paid back"),
  round((abs(prop("Amount")) - abs(prop("My share"))) * 100) / 100, 0)
```

> **Why `format(x) != ""` and not `!empty(x)`?** In Notion formulas `empty(0)` is **true**, so a
> fronted purchase where your share was **$0** would wrongly count in full. `format()` tells
> "blank" and "0" apart.

> The category names in **Flow** must match the ones in `config.yaml`. If you rename
> "Card Payment" there, rename it here too.

---

## Part 4: Categories (make them yours)

Open `config.local.yaml` → `categories:`. Each transaction's category is decided in this order:

1. **Your `rules`**, top to bottom, where the first match wins. For example:
   ```yaml
   - match: { merchant_contains: [uber eats, doordash], flow: expense }
     category: Eating Out
   - match: { merchant_contains: [uber, lyft], flow: expense }   # after Uber Eats!
     category: Transport
   - match: { merchant_contains: costco, plaid_primary: TRANSPORTATION, flow: expense }
     category: Transport                                         # Costco gas vs groceries
   ```
2. `plaid_detailed_map`, which maps Plaid's detailed category (e.g. `FOOD_AND_DRINK_GROCERIES`).
3. `plaid_primary_map`, which maps Plaid's broad category. Use it to **merge** categories, e.g.
   `PERSONAL_CARE` and `MEDICAL` both become `Health`.
4. `default` (`Uncategorized`).

Tips:
- Put specific rules above general ones ("uber eats" before "uber").
- Add `flow: expense` to merchant rules so a refund or paycheck from that merchant isn't miscategorised.
- Keep the **internal** categories (`Transfer`, `Card Payment`, `Investing`, `Payment Apps`)
  so card payments and transfers aren't counted twice.
- Plaid's full category list: <https://plaid.com/documents/pfc-taxonomy-all.csv>.

---

## Part 5: Connect a bank and do the first sync

```bash
budget-sync link --sandbox     # Sandbox test bank, no browser needed
budget-sync sync --wait 120    # first sync: backfills history
budget-sync sync               # run again: "0 created" means no duplicates
```

Check Notion: you should see transactions with categories, and Month, Flow and Value filled in.

How it stays correct:
- **No duplicates.** Every row stores the bank's Transaction ID, and each sync reads those
  first. Deleting local state and re-syncing updates rows instead of duplicating them.
- **Pending → posted** updates the same row. A transaction the bank cancels goes to Notion's trash.
- **Your edits survive.** Recategorise in Notion as you like (add `Category` to
  `preserve_on_update` in `config.yaml` to make that permanent), and the sync never touches
  Fronted, My share, Paid back or your budget amounts.

---

## Part 6: The dashboard

The sync fills the data; **views are built by hand in Notion**, because the Notion API can't
create every view setting. On your Personal Finance page, add each section below with
**/linked view of database** (pick the database named in brackets), then set it up as described.

### 6.1 Spending donut [Transactions]  *(your one Free-plan chart)*

- Layout **Chart → Donut**. **Group by** Category. **Value:** Sum of `Value`.
- Filter (Advanced): `Category` is not any of Transfer / Card Payment / Investing / Payment Apps,
  **and** `Type` is not Income, **and** `Date` is within this month.
- Change the Date filter to look at another month. (Quick filters don't show on charts, so use
  the filter itself.)

> Filter on **stored columns** (Category, Type, Date) rather than formulas like Flow/Month.
> Notion has to compute formulas for every row before it can filter on them, so stored-column
> filters load much faster once you have thousands of transactions.

### 6.2 Detailed spending: month tabs with a Spend Total [Transactions]

1. Layout **Table**. Name the tab after the month, e.g. **"December 2026"**.
2. Filter: the same as the donut, but `Date` is on or after `2026-12-01` **and** before `2026-12-31`.
3. **Sort** Date, newest first.
4. **Group by `Group`** (the multi-select). **Hide empty groups.**
5. Under the `Value` column, set **Calculate → Sum**. Each group now shows its total.
6. Duplicate the tab for each month and change the dates.

How the **Spend Total** group works: every sync sets `Group` to the row's Category **plus
"Spend Total"**. Notion shows a multi-select row in *every* group it has, so each tab gets one
group per category and a Spend Total group with the month's total. (Rent is left out of Spend
Total by default; change `TOTAL_EXCLUDES` in `notion_budget/sync.py`.)

**Group order:** open the `Group` property and drag the options into the order you want (e.g.
Spend Total, Eating Out, Groceries, Shopping, …). To have the sync re-apply that order to your
tabs, copy each tab's view ID (the `v=` part of its URL) into `data/state.json`:

```json
{ "group_views": ["<view id>", "<view id>"] }
```

After recategorising something, `budget-sync spending summary` regroups straight away instead
of waiting for the next sync.

### 6.3 Budgets [created for you]

```bash
budget-sync budgets setup --page "<URL of your Personal Finance page>"
```

This creates a **Budgets** database (one row per category per month, e.g. "Eating Out · Dec 2026")
and a two-way **Budget month ↔ Transactions** relation, and saves `NOTION_BUDGETS_DATABASE_ID` to
`.env`. Set your categories and starting amounts in `config.yaml`:

```yaml
budgets:
  categories:          # the starting amount; after the first month you edit it in Notion
    Eating Out: 400
    Groceries: 500
    Shopping: 300
  warning:
    used_percent: 80   # yellow once 80% is used
    pace_points: 10    # yellow when % used is 10+ points ahead of % of the month gone
```

Then run `budget-sync budgets refresh`. Every sync after that:
- creates next month's rows, copying each category's last Base budget;
- links every spending transaction to its Category and Month budget row, so `Spent` is a **live
  rollup** of `Value`, and editing a transaction updates the card instantly;
- writes `Days in month`, `Days elapsed` and `Current` using **your local date**. A Notion
  `now()` formula runs in UTC and would flip to the next month early in US evenings.

Add two views of the **Budgets** database:

**Budget cards**: layout **Gallery**.
- Filter: `Current` is checked, **and** `Hide` is unchecked.
- Card preview: Page cover (add your own images to each card), or None.
- Card size: Medium (about 4 per row on a full-width page).
- Properties shown: **Card head, Card spent, Card left, Card bar**. Turn on "wrap" and hide the
  property names.

You get a card like this, with the bar coloured 🟢 / 🟡 / 🔴:
```
Eating Out
Budget : $400
•$212 spent
•$188 left
━━━━━───── 53% used
```

**Set budgets**: layout **Table**, filter `Current` is checked, columns
Category · **Base budget** · **Hide**.
- Edit **Base budget** to change a budget. The next month copies it.
- Tick **Hide** to take a card off the dashboard without deleting it (useful for yearly
  categories like Travel).
- To add a category, add a row with just a Name (matching the Category) and a Base budget.

The card's look (bar characters, header label and colours) is under `budgets.card` in
`config.yaml`; run `budget-sync budgets refresh` after changing it.

### 6.4 Everyday views [Transactions]

| Section | Layout | Filter / setup |
|---|---|---|
| 🧾 Recent | Table | `Date` is within the past 30 days. Sort newest first. |
| 🔍 Needs a look | Table | `Category` is Uncategorized, **or** `Flow` is Refund. |
| 🤝 Fronted | Table, 2 tabs | **Owed to me:** `Fronted` checked and `Owed` > 0. **All fronted:** `Fronted` checked. Show Fronted for, Amount, My share, Owed, Paid back. |

**How to use fronting:** find the transaction, tick **Fronted**, and type **My share**. Your
spending totals, donut and budget cards all switch to your share immediately, and the
difference appears under **Owed to me** until you tick **Paid back**.

### 6.5 Net worth (optional)

```bash
budget-sync networth setup --page "<URL of your Personal Finance page>"
budget-sync networth backfill --year 2026   # rebuild past month-ends for cash & cards
```

This creates a **Balances** database (one row per account per month, with card and loan balances
stored as negatives) and a summary callout. Add views of it:
- **Net worth by month:** Table, Group by Month, Calculate → Sum of `Balance`.
- **Accounts:** Gallery or Table, filter `Latest` is checked.

---

## Part 7: Run it automatically

```bash
budget-sync schedule install --every 6h   # launchd on macOS, cron on Linux
budget-sync schedule status
```

Output goes to `logs/sync.log`. Each run: syncs transactions, records balances, updates Group,
creates and links budget rows, and refreshes the day counts.

> **macOS:** if the project is inside `~/Documents` and the log says `Operation not permitted`,
> give the venv's Python **Full Disk Access** (System Settings → Privacy & Security), or move the
> project elsewhere.

---

## Part 8: Keep it fast

A finance page grows by thousands of rows a year. What keeps it snappy:

- **Filter views on stored columns** (Category, Type, Date, checkboxes) rather than formulas.
- **Avoid `now()` formulas** in the Transactions database. They recompute on every load; the
  sync writes date-based values instead.
- **Set each view's load limit** (••• → Layout → Load limit): about 10 rows for Recent / Needs a
  look / Fronted and 25 for month tabs. The API can't set this, so do it by hand.
- **Delete columns you don't use.** Every column, especially formulas and rollups, costs load time.
- Keep the number of linked views on one page reasonable; split rarely used ones onto sub-pages.

---

## Part 9: Switch to your real banks

1. In the Plaid dashboard, make sure you have Trial or Production access, then copy the
   **Production** secret into `.env` as `PLAID_SECRET_PRODUCTION` and set `PLAID_ENV=production`.
2. Remove Sandbox banks: `budget-sync items`, then `budget-sync unlink <item_id>`. Delete the
   Sandbox rows in Notion (or start a fresh Transactions database).
3. `budget-sync link` opens a local page (`http://localhost:8765`). Click **Connect** and log in
   to your bank through Plaid. Repeat for each bank.
   - OAuth banks (Chase, Capital One, BofA, …) open the bank's site in a **pop-up**, so allow
     pop-ups for localhost. Some require your Plaid **compliance profile** to be completed first
     (Dashboard → Settings → Compliance).
4. `budget-sync sync`. History depends on the bank (Plaid asks for 2 years; some give 90 days).

If a bank later asks you to log in again (`ITEM_LOGIN_REQUIRED`), run `budget-sync link --update <item_id>`.

---

## Notion limits worth knowing

Things that took trial and error to find out:

- **Free plan = 1 chart per workspace**, counted across *every* page, including templates you
  duplicated and forgot about. If Notion says you've used your free chart, look for other pages
  with chart views.
- **The API can't set** column footer calculations (Sum), view load limits, or a gallery's
  "Card preview: None". Set those by hand.
- **Select options can't be renamed through the API**, and option names match **case-insensitively**
  ("Gift" and "gift" are the same option). To rename, create the new option and move rows to it.
- **Grouping a multi-select "Ascending" sorts alphabetically**, not in option order. Use a
  manual group order (Part 6.2).
- **`now()` runs in UTC**, so "this month" formulas flip early in the Americas. Let the sync write
  date-based values instead.
- **`empty(0)` is true** in formulas. Use `format(x) != ""` to test for blank.
- **Quick filters don't appear on charts.** Edit the chart's filter instead.

---

## Before you publish your own fork

Run through this before `git push`:

- [ ] `.env` is **not** staged (`git status` must not list it). It's in `.gitignore`.
- [ ] `data/` and `logs/` are not staged. They hold your sync cursors, view IDs and account names.
- [ ] No screenshots showing account numbers, balances or merchant history.
- [ ] Only commit cover images you made or have the rights to share. Downloaded stock images
      (and anything with a watermark) shouldn't go into a public repo.
- [ ] Your real rules and budget amounts live in `config.local.yaml` (gitignored), not in
      `config.yaml`.
- [ ] Search once more: `git grep -nE "ntn_|access-(sandbox|production)-|secret"` should only
      match documentation.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `Database … not found` | Share the page or database with your connection: ••• → Connections. |
| `config.yaml properties doesn't match` | `budget-sync notion check`, then fix the names or types it lists. |
| `[Plaid status: NOT_READY]` | Plaid is still pulling history. Use `sync --wait 300`. |
| Budget cards show $0 spent | The Transactions database needs `Month`, `Flow` and `Value` exactly as in Part 3.4. Then run `budget-sync budgets refresh`. |
| A month tab is missing a category group | Run `budget-sync spending summary`. Check "Hide empty groups" and that the group isn't hidden in that tab. |
| A fronted $0 share still counts in full | Your Value formula uses `empty()`. Use the version in Part 3.4. |
| "Used your free chart" warning | Another page in the workspace (often a template) has a chart. Delete it or its chart views. |
