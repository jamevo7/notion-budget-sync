"""Command-line interface: `budget-sync <command>` (or `python -m notion_budget`)."""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
import time
from datetime import date
from typing import Any

from .balances import (BACKFILL_TYPES, BALANCES_SCHEMA, BalancesWriter, BalanceStats,
                       backfill_month_ends)
from .config import ConfigError, Settings, load_settings
from .mapping import MappingError, validate_mapping
from .notion_api import NotionClient, NotionError, normalize_id
from .plaid_api import PlaidClient, PlaidError
from .state import State
from .sync import Syncer

log = logging.getLogger("notion_budget")

# Schema used by `notion create-db`; matches the default config.yaml mapping.
DEFAULT_SCHEMA: dict[str, Any] = {
    "Name": {"title": {}},
    "Date": {"date": {}},
    "Amount": {"number": {"format": "dollar"}},
    "Account": {"select": {}},
    "Category": {"select": {}},
    "Pending": {"checkbox": {}},
    "Type": {"select": {"options": [{"name": "Expense", "color": "red"},
                                    {"name": "Income", "color": "green"}]}},
    "Plaid Category": {"select": {}},
    "Transaction ID": {"rich_text": {}},
}


def _plaid(s: Settings) -> PlaidClient:
    s.require_plaid()
    return PlaidClient(s.plaid_client_id, s.plaid_secret, s.plaid_env)


def _notion(s: Settings, need_database: bool = True) -> NotionClient:
    s.require_notion(need_database)
    return NotionClient(s.notion_token)


def _save_item(s: Settings, plaid: PlaidClient, public_token: str,
               institution: dict | None = None) -> str:
    access_token, item_id = plaid.exchange_public_token(public_token)
    name = (institution or {}).get("name")
    if not name:
        inst_id = plaid.get_item(access_token).get("institution_id")
        name = plaid.institution_name(inst_id, s.plaid_country_codes)
    s.save_access_token(item_id, access_token)
    state = State(s.state_path)
    state.add_item(item_id, name)
    state.save()
    print(f"Linked {name or 'bank'} (item {item_id}). Access token saved to .env.")
    return name or item_id


# --- commands -------------------------------------------------------------
def cmd_link(s: Settings, args: argparse.Namespace) -> int:
    plaid = _plaid(s)
    if args.sandbox:
        if s.plaid_env != "sandbox":
            raise ConfigError("--sandbox needs PLAID_ENV=sandbox")
        public_token = plaid.sandbox_public_token(institution_id=args.institution,
                                                  username=args.username)
        _save_item(s, plaid, public_token)
        print("Run `budget-sync sync --wait 120` to pull the transactions into Notion.")
        return 0

    from .link_server import run_link_server

    update_token = None
    if args.update:
        update_token = s.access_tokens.get(args.update)
        if not update_token:
            raise ConfigError(f"No access token for item {args.update}")

    def create_token() -> str:
        return plaid.create_link_token(
            client_user_id="budget-sync-" + getpass.getuser(),
            country_codes=s.plaid_country_codes,
            redirect_uri=s.plaid_redirect_uri,
            access_token=update_token,
        )

    def exchange(public_token: str, institution: dict | None) -> str | None:
        if update_token:
            print("Connection re-authenticated.")
            return (institution or {}).get("name")
        return _save_item(s, plaid, public_token, institution)

    run_link_server(create_link_token=create_token, exchange=exchange, env=s.plaid_env,
                    port=args.port, open_browser=not args.no_browser)
    return 0


def _balances(s: Settings, notion: NotionClient) -> BalancesWriter | None:
    return BalancesWriter(notion, s.notion_balances_database_id) \
        if s.notion_balances_database_id else None


def cmd_sync(s: Settings, args: argparse.Namespace) -> int:
    notion = _notion(s)
    syncer = Syncer(plaid=_plaid(s), notion=notion, state=State(s.state_path),
                    config=s.config, database_id=s.notion_database_id,
                    access_tokens=s.access_tokens, country_codes=s.plaid_country_codes,
                    balances=_balances(s, notion),
                    budgets_database_id=s.notion_budgets_database_id)
    deadline = time.monotonic() + max(args.wait, 0)
    while True:
        report = syncer.run(args.item or None, full=args.full)
        not_ready = [i for i in report.items if i.update_status == "NOT_READY" and not i.error]
        if not not_ready or time.monotonic() >= deadline:
            break
        log.info("Plaid is still preparing transactions for %d connection(s); waiting…",
                 len(not_ready))
        time.sleep(10)
    print(report.summary())
    return 0 if report.ok else 1


def cmd_items(s: Settings, args: argparse.Namespace) -> int:
    state = State(s.state_path)
    ids = sorted(set(s.access_tokens) | set(state.items))
    if not ids:
        print("No linked bank connections. Run `budget-sync link`.")
        return 0
    for item_id in ids:
        it = state.items.get(item_id, {})
        token = "token ok" if item_id in s.access_tokens else "MISSING TOKEN"
        print(f"{item_id}  {it.get('institution') or '?':<28} {token}  "
              f"last sync: {it.get('last_synced_at') or 'never'}  "
              f"accounts: {len(it.get('accounts') or {})}")
    return 0


def cmd_unlink(s: Settings, args: argparse.Namespace) -> int:
    token = s.access_tokens.get(args.item)
    if token:
        try:
            _plaid(s).remove_item(token)
        except PlaidError as exc:
            print(f"Plaid /item/remove failed ({exc}); removing locally anyway.")
    s.remove_access_token(args.item)
    state = State(s.state_path)
    state.remove_item(args.item)
    state.save()
    print(f"Unlinked {args.item}. Pages already in Notion are left as they are.")
    return 0


def cmd_notion_check(s: Settings, args: argparse.Namespace) -> int:
    notion = _notion(s)
    ds = notion.resolve_data_source_id(s.notion_database_id)
    schema = notion.get_data_source(ds).get("properties", {})
    print("Notion properties: " + ", ".join(f"{n} ({p['type']})" for n, p in schema.items()))
    errors = validate_mapping(dict(s.config.get("properties") or {}), schema)
    if errors:
        print("Mapping problems:\n  - " + "\n  - ".join(errors))
        return 1
    print("config.yaml mapping matches the database. ✓")
    return 0


def cmd_notion_create_db(s: Settings, args: argparse.Namespace) -> int:
    notion = _notion(s, need_database=False)
    db = notion.create_database(args.parent, args.title, DEFAULT_SCHEMA)
    db_id = db["id"]
    print(f"Created database “{args.title}”: {db.get('url', db_id)}")
    if not args.no_save:
        s.save_env("NOTION_DATABASE_ID", normalize_id(db_id))
        print("Saved NOTION_DATABASE_ID to .env.")
    return 0


# Column type to create for each field when it's missing from the database.
FIELD_COLUMN_TYPES: dict[str, dict[str, Any]] = {
    "transaction_id": {"rich_text": {}}, "merchant": {"rich_text": {}}, "name": {"rich_text": {}},
    "date": {"date": {}}, "authorized_date": {"date": {}},
    "amount": {"number": {"format": "dollar"}}, "currency": {"select": {}},
    "account": {"select": {}}, "account_type": {"select": {}}, "institution": {"select": {}},
    "category": {"select": {}}, "plaid_category": {"select": {}},
    "plaid_category_detailed": {"select": {}}, "pending": {"checkbox": {}},
    "flow": DEFAULT_SCHEMA["Type"], "payment_channel": {"select": {}},
}


def missing_columns(mapping: dict[str, str | None], schema: dict[str, Any]) -> dict[str, Any]:
    """Columns to create so every mapped field has a property (the title column is never added)."""
    out: dict[str, Any] = {}
    for field, prop in mapping.items():
        if prop and prop not in schema and field in FIELD_COLUMN_TYPES:
            out[prop] = FIELD_COLUMN_TYPES[field]
    return out


def cmd_notion_add_columns(s: Settings, args: argparse.Namespace) -> int:
    notion = _notion(s)
    ds = notion.resolve_data_source_id(s.notion_database_id)
    schema = notion.get_data_source(ds).get("properties", {})
    mapping = dict(s.config.get("properties") or {})
    title_prop = next((n for n, p in schema.items() if p["type"] == "title"), None)
    if mapping.get("merchant") and mapping["merchant"] not in schema and title_prop:
        print(f"Note: `merchant` is mapped to `{mapping['merchant']}`, but your title column is "
              f"`{title_prop}`. Set `merchant: {title_prop}` in config.yaml to use it.")
    new = missing_columns(mapping, schema)
    if not new:
        print("Nothing to add: every mapped column already exists.")
        return 0
    notion.add_properties(ds, new)
    print("Added columns: " + ", ".join(new))
    return 0


def cmd_networth_setup(s: Settings, args: argparse.Namespace) -> int:
    notion = _notion(s, need_database=False)
    if s.notion_balances_database_id and not args.force:
        raise ConfigError("NOTION_BALANCES_DATABASE_ID is already set (use --force to create another)")
    state = State(s.state_path)
    block = notion.append_callout(args.page, "Net worth appears here after the next sync.")
    db = notion.create_database(args.page, "Balances", BALANCES_SCHEMA)
    s.save_env("NOTION_BALANCES_DATABASE_ID", normalize_id(db["id"]))
    state.data["networth_summary_block"] = block
    state.data["networth_page"] = normalize_id(args.page)
    state.save()
    print(f"Created the Balances database and the net worth summary on the page. {db.get('url', '')}")
    return 0


def cmd_networth_backfill(s: Settings, args: argparse.Namespace) -> int:
    if not s.notion_balances_database_id:
        raise ConfigError("Run `budget-sync networth setup --page <page>` first")
    plaid, notion = _plaid(s), _notion(s)
    state = State(s.state_path)
    writer = BalancesWriter(notion, s.notion_balances_database_id)
    writer.load()
    today = date.today()
    for item_id, token in sorted(s.access_tokens.items()):
        institution = state.item(item_id).get("institution")
        accounts = plaid.get_accounts(token)
        if not any(a.get("type") in BACKFILL_TYPES for a in accounts):
            print(f"{institution}: investment/other accounts only — nothing to rebuild")
            continue
        history = plaid.sync_all(token, "")       # read-only replay; stored cursor untouched
        txns = history.added + history.modified
        for acct in accounts:
            stats = BalanceStats()
            label = f"{institution} · {acct.get('name')} ••{acct.get('mask')}"
            months = backfill_month_ends(
                acct, [t for t in txns if t.get("account_id") == acct["account_id"]],
                args.year, today)
            for month, bal in sorted(months.items()):
                writer.upsert(acct, institution, month, bal, "Backfilled", stats,
                              overwrite_synced=False)
            if acct.get("type") not in BACKFILL_TYPES:
                print(f"{label}: skipped ({acct.get('type')} balances can't be rebuilt)")
            elif not months:
                print(f"{label}: no {args.year} months covered by the transaction history")
            else:
                print(f"{label}: {', '.join(sorted(months))} "
                      f"({stats.created} new, {stats.updated} updated, {stats.skipped} kept)")
    syncer = Syncer(plaid=plaid, notion=notion, state=state, config=s.config,
                    database_id=s.notion_database_id, access_tokens=s.access_tokens)
    print(syncer.update_networth_summary(writer))
    return 0


def cmd_networth_summary(s: Settings, args: argparse.Namespace) -> int:
    if not s.notion_balances_database_id:
        raise ConfigError("Run `budget-sync networth setup --page <page>` first")
    notion = _notion(s)
    writer = BalancesWriter(notion, s.notion_balances_database_id)
    writer.load()
    syncer = Syncer(plaid=_plaid(s), notion=notion, state=State(s.state_path), config=s.config,
                    database_id=s.notion_database_id, access_tokens=s.access_tokens)
    print(syncer.update_networth_summary(writer))
    return 0


def cmd_spending_summary(s: Settings, args: argparse.Namespace) -> int:
    syncer = Syncer(plaid=_plaid(s), notion=_notion(s), state=State(s.state_path), config=s.config,
                    database_id=s.notion_database_id, access_tokens=s.access_tokens,
                    budgets_database_id=s.notion_budgets_database_id)
    print(f"Group column: {syncer.sync_group_column()} page(s) updated")
    budgets = syncer.update_budgets()
    if budgets:
        print(f"Budgets: {budgets}")
    text = syncer.update_spending_summary()
    print(text or "No spending summary block set up (spending_summary_block in data/state.json).")
    return 0


def cmd_budgets_setup(s: Settings, args: argparse.Namespace) -> int:
    from .budgets import BUDGETS_SCHEMA, setup_properties
    if s.notion_budgets_database_id and not args.force:
        raise ConfigError("NOTION_BUDGETS_DATABASE_ID is already set (use --force to create another)")
    notion = _notion(s)
    txn_ds = notion.resolve_data_source_id(s.notion_database_id)
    db = notion.create_database(args.page, "Budgets", BUDGETS_SCHEMA)
    ds = (db.get("data_sources") or [{}])[0].get("id") or notion.resolve_data_source_id(db["id"])
    for batch in setup_properties(txn_ds, (s.config.get("budgets") or {}).get("warning")):
        notion.add_properties(ds, batch)
    s.save_env("NOTION_BUDGETS_DATABASE_ID", db["id"].replace("-", ""))
    print(f"Created the Budgets database ({db['id']}). Run `budget-sync budgets refresh`.")
    return 0


def cmd_budgets_refresh(s: Settings, args: argparse.Namespace) -> int:
    if not s.notion_budgets_database_id:
        raise ConfigError("Run `budget-sync budgets setup --page <page>` first")
    syncer = Syncer(plaid=_plaid(s), notion=_notion(s), state=State(s.state_path), config=s.config,
                    database_id=s.notion_database_id, access_tokens=s.access_tokens,
                    budgets_database_id=s.notion_budgets_database_id)
    print(syncer.update_budgets())
    return 0


def _sandbox_token(s: Settings, item: str | None) -> tuple[str, str]:
    if s.plaid_env != "sandbox":
        raise ConfigError("Sandbox commands need PLAID_ENV=sandbox")
    if item:
        if item not in s.access_tokens:
            raise ConfigError(f"No access token for item {item}")
        return item, s.access_tokens[item]
    sandbox = {k: v for k, v in s.access_tokens.items() if v.startswith("access-sandbox")}
    if not sandbox:
        raise ConfigError("No sandbox item linked. Run `budget-sync link --sandbox`.")
    item_id = sorted(sandbox)[0]
    return item_id, sandbox[item_id]


def cmd_sandbox_refresh(s: Settings, args: argparse.Namespace) -> int:
    item_id, token = _sandbox_token(s, args.item)
    _plaid(s).refresh_transactions(token)
    print(f"Requested a transactions refresh for {item_id}. For user_transactions_dynamic this "
          "posts existing pending transactions and adds new pending ones. Run `budget-sync sync`.")
    return 0


def cmd_sandbox_add(s: Settings, args: argparse.Namespace) -> int:
    item_id, token = _sandbox_token(s, args.item)
    day = args.date or date.today().isoformat()
    _plaid(s).sandbox_create_transactions(token, [{
        "amount": args.amount, "date_posted": day, "date_transacted": day,
        "description": args.description, "iso_currency_code": "USD",
    }])
    print(f"Added sandbox transaction “{args.description}” ({args.amount}) to {item_id}.")
    return 0


def cmd_schedule(s: Settings, args: argparse.Namespace) -> int:
    from . import schedule
    if args.action == "install":
        print(schedule.install(s.root, schedule.parse_interval(args.every)))
    elif args.action == "uninstall":
        print(schedule.uninstall())
    else:
        print(schedule.status())
    return 0


# --- parser ---------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="budget-sync",
                                description="Sync bank transactions from Plaid into Notion.")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = p.add_subparsers(dest="command", required=True)

    link = sub.add_parser("link", help="connect a bank account through Plaid Link")
    link.add_argument("--sandbox", action="store_true",
                      help="create a Sandbox test connection without the browser")
    link.add_argument("--institution", default="ins_109508",
                      help="Sandbox institution (default: First Platypus Bank)")
    link.add_argument("--username", default="user_transactions_dynamic",
                      help="Sandbox test user (default: user_transactions_dynamic)")
    link.add_argument("--update", metavar="ITEM_ID",
                      help="re-authenticate an existing connection (update mode)")
    link.add_argument("--port", type=int, default=8765)
    link.add_argument("--no-browser", action="store_true")
    link.set_defaults(func=cmd_link)

    sync = sub.add_parser("sync", help="pull new/changed/removed transactions into Notion")
    sync.add_argument("--item", action="append", help="only sync this item ID (repeatable)")
    sync.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                      help="after a fresh link, keep retrying while Plaid prepares data")
    sync.add_argument("--full", action="store_true",
                      help="replay all history and rewrite existing pages (after mapping changes)")
    sync.set_defaults(func=cmd_sync)

    items = sub.add_parser("items", help="list connected banks")
    items.set_defaults(func=cmd_items)

    unlink = sub.add_parser("unlink", help="disconnect a bank")
    unlink.add_argument("item")
    unlink.set_defaults(func=cmd_unlink)

    notion = sub.add_parser("notion", help="Notion helpers")
    nsub = notion.add_subparsers(dest="notion_command", required=True)
    check = nsub.add_parser("check", help="validate config.yaml against your database")
    check.set_defaults(func=cmd_notion_check)
    addcols = nsub.add_parser("add-columns",
                              help="add any columns config.yaml maps to but your database lacks")
    addcols.set_defaults(func=cmd_notion_add_columns)
    create = nsub.add_parser("create-db", help="create a budget database with the default schema")
    create.add_argument("--parent", required=True, help="parent page ID or URL")
    create.add_argument("--title", default="Transactions")
    create.add_argument("--no-save", action="store_true", help="don't write NOTION_DATABASE_ID")
    create.set_defaults(func=cmd_notion_create_db)

    nw = sub.add_parser("networth", help="net worth tracking (Balances database)")
    nwsub = nw.add_subparsers(dest="networth_command", required=True)
    nws = nwsub.add_parser("setup", help="create the Balances database and summary on a page")
    nws.add_argument("--page", required=True, help="Notion page ID or URL to put it on")
    nws.add_argument("--force", action="store_true")
    nws.set_defaults(func=cmd_networth_setup)
    nwb = nwsub.add_parser("backfill", help="rebuild past month-end cash/credit balances")
    nwb.add_argument("--year", type=int, default=date.today().year)
    nwb.set_defaults(func=cmd_networth_backfill)
    nwsum = nwsub.add_parser("summary", help="refresh the net worth summary on the page")
    nwsum.set_defaults(func=cmd_networth_summary)

    sp = sub.add_parser("spending", help="monthly spending summary on the dashboard")
    spsub = sp.add_subparsers(dest="spending_command", required=True)
    sps = spsub.add_parser("summary", help="refresh the monthly spending totals now")
    sps.set_defaults(func=cmd_spending_summary)

    bud = sub.add_parser("budgets", help="monthly category budgets")
    budsub = bud.add_subparsers(dest="budgets_command", required=True)
    bs = budsub.add_parser("setup", help="create the Budgets database on a page")
    bs.add_argument("--page", required=True, help="Notion page URL or ID to put it on")
    bs.add_argument("--force", action="store_true")
    bs.set_defaults(func=cmd_budgets_setup)
    br = budsub.add_parser("refresh", help="create month rows and link transactions")
    br.set_defaults(func=cmd_budgets_refresh)

    sandbox = sub.add_parser("sandbox", help="Plaid Sandbox test helpers")
    ssub = sandbox.add_subparsers(dest="sandbox_command", required=True)
    refresh = ssub.add_parser("refresh", help="simulate new activity (pending → posted)")
    refresh.add_argument("--item")
    refresh.set_defaults(func=cmd_sandbox_refresh)
    add = ssub.add_parser("add", help="add a custom posted transaction")
    add.add_argument("--description", required=True)
    add.add_argument("--amount", type=float, required=True, help="positive = money out")
    add.add_argument("--date", help="YYYY-MM-DD (default today)")
    add.add_argument("--item")
    add.set_defaults(func=cmd_sandbox_add)

    sched = sub.add_parser("schedule", help="run sync automatically")
    sched.add_argument("action", choices=["install", "uninstall", "status"])
    sched.add_argument("--every", default="6h", help="interval, e.g. 1h, 6h, 1d (default 6h)")
    sched.set_defaults(func=cmd_schedule)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")
    # Never log request bodies (they carry secrets).
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    try:
        settings = load_settings()
        return args.func(settings, args)
    except (ConfigError, MappingError, PlaidError, NotionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
