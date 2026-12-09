# Notion Budget Sync

Pulls your bank transactions from **Plaid** and keeps them in sync with a **Notion** budget
database, so you never have to type an expense in by hand.

- Works with any bank Plaid supports. You connect it once through Plaid Link.
- Backfills **up to 2 years** of history on first connect, then syncs only what changed.
- Maps transaction fields onto **your own Notion property names and types**, so it works with
  any template.
- **Categorises automatically**: starts from Plaid's category, then applies your own rules.
- **Never duplicates.** A pending charge that posts updates the same page, and a transaction
  the bank removes is moved to Notion's trash.
- Runs on a schedule with launchd (macOS) or cron (Linux).

**New here? Follow [the step-by-step guide](docs/GUIDE.md)**: it builds the whole dashboard
(spending donut, month tabs, budget cards, fronted purchases, net worth) from scratch. This README
is the command reference.

```
Plaid /transactions/sync ──► categorise ──► map to your properties ──► Notion database
         (cursor)                (rules)          (config.yaml)         (one page per transaction)
```

---

## 1. Install

Requires Python 3.10+.

```bash
cd Notion_Budget
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env          # secrets go here; .env is gitignored
cp config.yaml config.local.yaml   # optional: your own settings, gitignored, used instead
```

All commands below are run as `.venv/bin/budget-sync <command>`. You can also activate the
venv (`source .venv/bin/activate`) and just type `budget-sync`.

## 2. Plaid keys

1. Sign up at <https://dashboard.plaid.com/signup> (free).
2. Go to **Developers → Keys** and copy your `client_id` and your **Sandbox** secret.
3. Put them in `.env`:

   ```ini
   PLAID_CLIENT_ID=...
   PLAID_SECRET=...        # the Sandbox secret while PLAID_ENV=sandbox
   PLAID_ENV=sandbox
   PLAID_COUNTRY_CODES=US  # e.g. US,CA,GB — where your banks are
   ```

Tip: you can keep both secrets in `.env` as `PLAID_SECRET_SANDBOX` and
`PLAID_SECRET_PRODUCTION`. The one matching `PLAID_ENV` is used, so switching is a one-word
change. A shell variable overrides `.env` for a single run, for example
`PLAID_ENV=sandbox budget-sync link --sandbox`.

Sandbox is a fake bank with realistic data. Use it to set everything up, then switch to
Production (section 9).

## 3. Notion integration and database access

Notion now calls integrations **connections**. You need to be a workspace owner to create one.

1. Open the Developer portal at <https://app.notion.com/developers/connections>
   (<https://www.notion.so/profile/integrations> redirects there). On the
   **Developer connections** tab, click **New connection**.
2. Give it a name (e.g. `Budget Sync`), choose **API token** as the authentication method, and
   click **Create connection**.
3. On the **Configuration** tab, copy the **API token** (it starts with `ntn_`) into `.env` as
   `NOTION_TOKEN=ntn_...`, with no quotes. Keep the *Read*, *Update* and *Insert content*
   capabilities switched on.
4. **Give the connection access to your budget database.** It can only see pages you share
   with it. On the **Content access** tab, click **Edit access** and pick the database (or the
   page containing it). Alternatively, open the database in Notion, click
   **••• → Connections**, and add `Budget Sync`.

### Option A: use your existing budget database

Copy the database ID from its URL into `.env`:

```
https://www.notion.so/yourspace/2a1b3c4d5e6f...?v=...
                                └──── NOTION_DATABASE_ID ────┘
```

(You can paste the whole URL into `NOTION_DATABASE_ID`. It's parsed automatically.)

Add a **Text** property to the database called `Transaction ID` (or any name you like). Sync
uses it to recognise transactions it has already written. You can hide it from your views.

Then edit `config.yaml` (next section) so it uses your property names. If your database is
missing some of the columns you mapped, this command creates them. It never changes existing
columns or rows:

```bash
budget-sync notion add-columns
```

Then check the mapping:

```bash
budget-sync notion check
```

### Option B: create a fresh database

Give your connection access to any page (Content access tab, or ••• → Connections), then:

```bash
budget-sync notion create-db --parent "<page URL or ID>" --title "Transactions"
```

This creates a database with the default properties (Name, Date, Amount, Account, Category,
Pending, Type, Plaid Category, Transaction ID). It also saves `NOTION_DATABASE_ID` to `.env`.
The default `config.yaml` already matches these properties.

## 4. Mapping transactions onto your template (`config.yaml`)

The `properties:` section maps a **transaction field** to a **Notion property name**:

```yaml
properties:
  merchant: Name            # Name is the database's title property
  date: Date
  amount: Amount
  account: Account
  category: Category
  pending: Pending
  flow: Type                # "Expense" / "Income"
  plaid_category: Plaid Category
  transaction_id: Transaction ID   # required
```

- Use whatever property names your template has. Remove a line to skip a field.
- Values are converted to the **type of your Notion property**:

  | Notion type   | What gets written |
  |---------------|-------------------|
  | Title / Text  | text (`pending` → "Pending" / "Posted") |
  | Number        | the amount |
  | Date          | `YYYY-MM-DD` |
  | Select / Multi-select / Status | an option, created automatically if new (`pending` → "Pending" / "Posted") |
  | Checkbox      | true / false (good for `pending`) |

  Status properties only accept options that already exist, so add "Pending" and "Posted" to
  the property first if you map `pending` to a Status.
- Available fields: `transaction_id, merchant, name, date, authorized_date, amount, currency,
  account, account_type, institution, category, plaid_category, plaid_category_detailed,
  pending, flow, payment_channel`. Each one is described in `config.yaml`.
- `amount_sign: expense_positive` (the default) makes spending positive. Use
  `income_positive` to flip the sign.
- `date_source: posted | authorized` picks which date goes into `date`.
- `preserve_on_update: [Category]` stops sync from overwriting properties you edit by hand,
  for example when you re-categorise something in Notion.

Run `budget-sync notion check` whenever you change the mapping.

## 5. Categorisation rules

Every transaction gets a `category`, decided in this order:

1. **Your rules** (`categories.rules`), checked top to bottom. The first match wins.
2. `plaid_detailed_map`, which maps Plaid's detailed category (e.g. `FOOD_AND_DRINK_COFFEE`).
3. `plaid_primary_map`, which maps Plaid's primary category (e.g. `FOOD_AND_DRINK`). Built-in
   friendly names are used for any primary category you don't list, so `FOOD_AND_DRINK`
   becomes "Food & Drink", `RENT_AND_UTILITIES` becomes "Bills & Utilities", and so on.
4. `default` (e.g. "Uncategorized").

```yaml
categories:
  default: Uncategorized
  rules:
    - match: { merchant_contains: [uber, lyft] }
      category: Transport
    - match: { merchant_contains: amazon, amount_min: 100 }
      category: Big Purchases
    - match: { merchant_regex: "^SQ \\*", account_contains: visa }
      category: Cafes
    - match: { plaid_primary: INCOME }
      category: Income
  plaid_detailed_map:
    FOOD_AND_DRINK_GROCERIES: Groceries
  plaid_primary_map:
    FOOD_AND_DRINK: Eating Out
```

Conditions you can combine in a rule (all must match):

- `merchant_contains`: text in the merchant name or the bank description.
- `merchant_regex`: a regular expression, matched against the same text.
- `account_contains`: text in the account name.
- `plaid_primary`, `plaid_detailed`: Plaid's category.
- `flow`: `expense` or `income`.
- `amount_min`, `amount_max`: compared with the absolute amount.

Text matching ignores case, and a list means "any of these". Plaid's full category list is at
<https://plaid.com/documents/pfc-taxonomy-all.csv>.

Rule changes apply to new and updated transactions. To re-categorise old ones, edit them in
Notion.

## 6. Connect a bank

**Sandbox, no browser needed:**

```bash
budget-sync link --sandbox
budget-sync sync --wait 120
```

This connects Plaid's test bank "First Platypus Bank" as the `user_transactions_dynamic` test
user. `--wait` keeps retrying for up to 120 seconds while Plaid prepares the first batch of
transactions.

**Real bank, or Sandbox through the real Link UI:**

```bash
budget-sync link
```

This opens <http://localhost:8765>. Click **Connect** and log in to your bank through Plaid.
(In Sandbox, log in with `user_good` / `pass_good`.) Your bank password goes to Plaid, never
to this tool. The resulting access token is saved to `.env` as
`PLAID_ACCESS_TOKEN_<item_id>`. Run `link` once for each bank.

Other commands:

```bash
budget-sync items                    # list connected banks and their last sync time
budget-sync link --update <item_id>  # fix a connection that needs you to log in again
budget-sync unlink <item_id>         # disconnect a bank (Notion pages are kept)
```

## 7. Sync

```bash
budget-sync sync
```

- **First run:** Plaid returns up to 2 years of history, depending on how much your bank
  provides. Links request `days_requested=730`. Plaid sometimes delivers the older history a
  few minutes after the recent transactions. Later syncs pick it up automatically.
- **Later runs:** each bank's `/transactions/sync` cursor is stored in `data/state.json`, so
  only new, modified and removed transactions are fetched.
- **No duplicates:** each run first reads the `Transaction ID` column from Notion and uses it
  as the source of truth. Re-running a sync, or even deleting `data/state.json`, updates
  existing pages instead of creating new ones.
- **Pending → posted:** when a pending charge posts, Plaid issues a new transaction that
  points back to the pending one. Sync updates the **same page**: the amount and date change,
  `Pending` is unticked, and the Transaction ID changes to the posted ID.
- **Removed:** when Plaid removes a transaction (e.g. a pending authorisation that was
  cancelled), its page is moved to Notion's trash, where you can restore it.
- **Safe on failure:** the cursor only advances after every change for that bank has been
  written to Notion. If a run fails partway through, the next run replays the same changes
  safely.

## Net worth tracking (optional)

The sync can also record every connected account's **balance**, including
investment accounts, into a separate **Balances** database. That gives you a
net worth page.

```bash
budget-sync networth setup --page "<Net Worth page URL>"   # creates Balances + a summary callout
budget-sync networth backfill --year 2026                  # rebuild past month-ends (cash & cards)
budget-sync networth summary                               # refresh the summary callout now
```

- **One row per account per month.** Each sync updates the current month's row, so a
  month's row ends up holding that month's closing balance. Card and loan balances are
  stored **negative**, so adding up a month's rows gives net worth.
- **Latest** is ticked on each account's newest row by the sync, using your Mac's
  local date. Use it to filter "current" views. It doesn't rely on Notion's `now()`,
  which runs in UTC and flips months early in US time zones.
- **The summary callout** at the top of the page is written by the sync: net worth,
  totals by type, and the change since last month. The change only compares accounts
  that have a balance in both months, so connecting a new bank doesn't count as a jump.
  If you move the callout and Notion replaces it with a copy, the sync finds the
  copy and keeps updating it.
- **Backfill limits:** past balances are rebuilt from transactions, working back from
  today's balance, so only **cash and credit card** accounts can be backfilled, and only
  for months the bank's transaction history covers. Investment accounts start the month
  you connect them, because their past value depends on market prices.
- Leave `NOTION_BALANCES_DATABASE_ID` empty to turn this off. Transaction syncing
  works the same either way, and a balance error never blocks transactions.

## Fronted purchases (paid for someone else)

The Budget database has four columns the sync never writes to: **Fronted**
(checkbox), **My share** (dollars), **Fronted for** (text) and **Paid back**
(checkbox). Tick Fronted and enter how much was yours in My share: the `Value`
formula (what every chart sums) then counts only your share, and the `Owed`
formula shows the rest until Paid back is ticked. Until My share is filled in,
the full amount still counts as your spending. The 🤝 Fronted table on the
dashboard has "Owed to me" and "All fronted" tabs; the 🤝 Tag fronted tab under
All transactions lists expenses with Category and Date quick filters, with the
Fronted and My share columns first. Pages stay in the Budget database, so later
syncs (pending→posted, `--full`) update them in place and keep these values.

## Month tabs and the "Spend Total" group

The Edit spending month tabs (December 2026, November 2026, …) group rows by the
`Group` multi-select column. Every sync sets `Group` to the row's Category plus
"Spend Total" (except Rent), so each tab shows the category groups followed by
a Spend Total group holding all of that month's transactions other than rent. Turn on Calculate → Sum under
`Value` in a tab to see each group's total (it updates live). After
recategorising in Notion, `budget-sync spending summary` regroups rows straight
away instead of waiting for the next sync.

Optional: listing tabs in `data/state.json` under `month_views` (month → view ID)
makes the sync put each month's total in the tab name.

## Budgets (monthly, with early warning)

`budget-sync budgets setup --page <page>` creates a **Budgets** database (and saves
`NOTION_BUDGETS_DATABASE_ID` to `.env`); it also adds a two-way **Budget month**
relation on the transactions database. One row per category per month, e.g.
"Eating Out · Dec 2026":

| Column | What it is |
|---|---|
| Base budget | Yours to edit any time. A new month copies last month's. The sync never overwrites it. |
| Available | Base budget (each month starts fresh) |
| Spent | Live rollup: sum of `Value` of the linked transactions (fronted → your share only) |
| Left | Available − Spent |
| Card head / spent / left / bar | The card's lines; the bar's colour is the warning (green / yellow / red) |
| Days in month, Days elapsed | Written by the sync (local date) for the pace check |

The dashboard card shows the row title plus four formula lines (`Card head`,
`Card spent`, `Card left`, `Card bar`); the header label/colours and the bar come from `budgets.card`.
Configure in `config.yaml` under `budgets:`: the categories to budget
with their starting amount (only used for the first month), and the warning
thresholds (the sync rewrites the Card bar formula when you change them). Every sync,
and `budget-sync budgets refresh` / `budget-sync spending summary` on demand:
creates missing month rows, links each Spending transaction to its Category+Month
row (re-linking after you recategorise), and updates the day counts.
To budget another category, add it under `budgets.categories`, or add a row in the
dashboard's **Set budgets** table with just a name (matching the transaction Category)
and a Base budget; the next sync gives it this month and a card. New categories start
in the current month. Edit **Base budget** in Set budgets to change any budget.
Tick **Hide** in Set budgets to take a card off the dashboard without stopping it: the
row is still created each month (hidden too) and its spending is still linked.

## 8. Schedule it

```bash
budget-sync schedule install --every 6h   # launchd on macOS, cron on Linux
budget-sync schedule status
budget-sync schedule uninstall
```

Output goes to `logs/sync.log`. On macOS the job runs while you're logged in, and runs again
when the Mac wakes if it missed a slot. Banks usually update a few times a day, so
`--every 6h` is plenty. The minimum is 15 minutes.

> **macOS note:** this project lives in `~/Documents`, which macOS protects. If the log shows
> `Operation not permitted`, give the venv's Python Full Disk Access (System Settings →
> Privacy & Security → Full Disk Access, add `.venv/bin/python3`'s real path from
> `readlink -f .venv/bin/python3`), or move the project outside `~/Documents`.

## 9. Switching from Sandbox to Production

1. Make sure your Plaid team has Production access. Newer teams start on a **Trial plan**,
   which already allows real banks. Otherwise, request Production access for Transactions in
   the dashboard.
2. Copy your **Production** secret into `.env` (as `PLAID_SECRET_PRODUCTION` or
   `PLAID_SECRET`) and set `PLAID_ENV=production`.
3. Remove the Sandbox connections, because Sandbox tokens don't work in Production:

   ```bash
   budget-sync items
   budget-sync unlink <sandbox item_id>   # for each one
   ```

   Then delete the Sandbox test pages from Notion, or point `NOTION_DATABASE_ID` at your real
   budget database.
4. **OAuth banks** (Chase, Capital One, Bank of America, Wells Fargo, most UK and EU banks)
   send you to the bank's own website to log in. On a desktop browser, Plaid opens that page in
   a **pop-up window** and no redirect URI is needed, so leave `PLAID_REDIRECT_URI` empty.
   (Production redirect URIs must be HTTPS, so `localhost` won't work there anyway.) Allow
   pop-ups for `localhost` if your browser blocks them.
   Some large US banks also require your Plaid **compliance centre** profile (app display info
   and company info) to be filled in before they allow connections. If a bank fails or
   doesn't appear, check Dashboard → Settings → Compliance → OAuth institutions.
5. Run `budget-sync link` for each real bank, then `budget-sync sync`.

How much history you get depends on the bank. Plaid requests 2 years, but some institutions
only provide about 90 days to 1 year.

## Testing with Sandbox

```bash
budget-sync link --sandbox
budget-sync sync --wait 120             # backfill
budget-sync sync                        # run again: 0 created, nothing duplicated
budget-sync sandbox refresh             # simulate new activity: pending charges post, new ones appear
budget-sync sync                        # shows "N pending→posted"
budget-sync sandbox add --description "Uber 123" --amount 14.20   # add your own transaction
budget-sync sync
```

Unit tests:

```bash
.venv/bin/pytest
```

The tests cover field mapping for every Notion property type, categorisation rules and their
order, and dedupe: re-runs, lost state, pending→posted, removals, and partial failures.

## Security

- Secrets (Plaid keys, Plaid access tokens, the Notion token) live only in `.env`. The file is
  gitignored and written with `600` permissions. `.env.example` lists the variables without
  values.
- `data/state.json` holds only cursors and account display names. It's gitignored too.
- The Link server only listens on `127.0.0.1`. The public token is exchanged on the server
  side, so the access token never reaches the browser.
- The Notion integration can only see the pages you connect it to.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Database … not found` | Share the database with your connection: Developer portal → Content access, or ••• → Connections in Notion. |
| `config.yaml properties doesn't match` | Run `budget-sync notion check`, then fix the property names or types it lists. |
| `ITEM_LOGIN_REQUIRED` | Your bank needs you to log in again: `budget-sync link --update <item_id>`. |
| `[Plaid status: NOT_READY]` | Plaid is still pulling history. Wait a few minutes, or use `sync --wait 300`. |
| Status property errors | Create the option names (e.g. Pending/Posted) on the Status property first. |
