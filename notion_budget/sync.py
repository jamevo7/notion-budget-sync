"""Core sync: Plaid /transactions/sync → Notion pages.

Idempotency: the Notion database itself is the source of truth for what has
been written. Every page stores its Plaid transaction_id, and each run starts
by indexing those IDs, so re-running a sync (or losing local state) never
creates duplicates. Cursors are only saved after a batch is fully applied, so
a crash mid-run just means the same updates are replayed next time.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable

from .balances import BalancesWriter, BalanceStats, summary_text
from .categorize import Categorizer
from .mapping import (MappingError, build_properties, plain_text, transaction_fields,
                      validate_mapping)
from .notion_api import NotionClient
from .plaid_api import PlaidClient, SyncResult
from . import spending
from .budgets import BudgetManager
from .state import State

log = logging.getLogger(__name__)

# A multi-select column the sync keeps equal to {Category, "Spend Total"}. Month
# tabs group by it, so every month shows a "Spend Total" group holding all of its
# transactions except rent (Notion puts a row in each group of a multi-select).
GROUP_PROP = "Group"
TOTAL_TAG = "Spend Total"
TOTAL_EXCLUDES = {"Rent"}  # categories left out of the Spend Total group
# Notion sorts multi-select groups alphabetically when "ascending"; a freshly applied
# "manual" grouping starts in the column's option order (Spend Total, Eating Out, ...).
ORDER_SORT = "manual"


@dataclass
class ItemStats:
    item_id: str
    institution: str | None = None
    created: int = 0
    updated: int = 0
    posted: int = 0  # pending pages updated in place when the transaction posted
    trashed: int = 0
    skipped: int = 0
    update_status: str | None = None
    error: str | None = None
    balances: int = 0               # balance rows written this run
    balance_error: str | None = None


@dataclass
class SyncReport:
    items: list[ItemStats] = field(default_factory=list)
    duplicates_found: int = 0
    networth: str | None = None     # summary line, when net worth tracking is on
    spending: str | None = None     # monthly spending summary, when set up
    budgets: str | None = None      # this month's budget status, when set up

    @property
    def ok(self) -> bool:
        return all(i.error is None for i in self.items)

    def summary(self) -> str:
        if not self.items:
            return "No linked bank connections. Run `budget-sync link` first."
        lines = []
        for i in self.items:
            label = i.institution or i.item_id
            if i.error:
                lines.append(f"{label}: ERROR {i.error}")
                continue
            line = (f"{label}: {i.created} created, {i.updated} updated "
                    f"({i.posted} pending→posted), {i.trashed} removed")
            if i.update_status and i.update_status != "HISTORICAL_UPDATE_COMPLETE":
                line += f" [Plaid status: {i.update_status}]"
            if i.balance_error:
                line += f" [balances failed: {i.balance_error}]"
            elif i.balances:
                line += f", {i.balances} balance(s)"
            lines.append(line)
        if self.networth:
            lines.append(self.networth.split("\n")[0])
        if self.spending:
            lines.append(self.spending.split("\n")[0])
        if self.budgets:
            lines.append("Budgets: " + self.budgets)
        if self.duplicates_found:
            lines.append(f"Warning: {self.duplicates_found} duplicate page(s) already existed in "
                         "Notion with the same Transaction ID (left untouched).")
        return "\n".join(lines)


class Syncer:
    def __init__(self, *, plaid: PlaidClient, notion: NotionClient, state: State,
                 config: dict[str, Any], database_id: str,
                 access_tokens: dict[str, str], country_codes: list[str] | None = None,
                 balances: BalancesWriter | None = None,
                 today: Callable[[], date] = date.today,
                 budgets_database_id: str = ""):
        self.plaid = plaid
        self.notion = notion
        self.state = state
        self.config = config
        self.database_id = database_id
        self.access_tokens = access_tokens
        self.country_codes = country_codes or ["US"]
        self.balances = balances
        self.today = today
        self.budgets_database_id = budgets_database_id

        self.mapping: dict[str, str | None] = dict(config.get("properties") or {})
        self.id_prop: str = self.mapping.get("transaction_id") or ""
        self.amount_sign = config.get("amount_sign", "expense_positive")
        self.date_source = config.get("date_source", "posted")
        self.preserve = set(config.get("preserve_on_update") or [])
        self.categorizer = Categorizer(config.get("categories") or {})

        self.data_source_id: str | None = None
        self.schema: dict[str, Any] = {}
        self.index: dict[str, str] = {}  # transaction_id -> page_id

    # --- setup ------------------------------------------------------------
    def prepare(self) -> None:
        self.data_source_id = self.notion.resolve_data_source_id(self.database_id)
        self.schema = self.notion.get_data_source(self.data_source_id).get("properties", {})
        errors = validate_mapping(self.mapping, self.schema)
        if errors:
            raise MappingError("config.yaml `properties` doesn't match your Notion database:\n  - "
                               + "\n  - ".join(errors))

    def load_index(self) -> int:
        """Index existing pages by transaction ID. Returns number of duplicates seen."""
        assert self.data_source_id
        self.index = {}
        dupes = 0
        # Only fetch the ID column (names are accepted; IDs come pre-URL-encoded).
        for page in self.notion.query_all(self.data_source_id, filter_properties=[self.id_prop],
                                          filter={"property": self.id_prop,
                                                  self.schema[self.id_prop]["type"]:
                                                      {"is_not_empty": True}}):
            tid = plain_text(page, self.id_prop)
            if not tid:
                continue
            if tid in self.index:
                dupes += 1
                continue
            self.index[tid] = page["id"]
        log.info("Indexed %d existing transaction page(s) in Notion", len(self.index))
        return dupes

    # --- run --------------------------------------------------------------
    def run(self, item_ids: list[str] | None = None, full: bool = False) -> SyncReport:
        """Sync each item. `full=True` ignores stored cursors and replays all history from
        Plaid, rewriting existing pages (useful after changing the mapping); no duplicates."""
        report = SyncReport()
        self.prepare()
        report.duplicates_found = self.load_index()
        balances = self.balances
        if balances:
            try:
                balances.load()
            except Exception as exc:  # net worth is optional; never block transactions
                log.error("Balances database unavailable, skipping net worth: %s", exc)
                balances = None

        targets = item_ids or sorted(self.access_tokens)
        for item_id in targets:
            stats = ItemStats(item_id=item_id,
                              institution=self.state.item(item_id).get("institution"))
            report.items.append(stats)
            token = self.access_tokens.get(item_id)
            if not token:
                stats.error = "no access token in .env (re-run `budget-sync link`)"
                continue
            try:
                result = self.plaid.sync_all(token, "" if full else self.state.cursor(item_id))
                stats.update_status = result.update_status
                try:
                    full_list = self.plaid.get_accounts(token)
                except Exception as exc:
                    log.warning("Could not fetch the account list for %s: %s", item_id, exc)
                    full_list = None
                accounts = self._accounts(item_id, token, result, full_list)
                self.apply(result, item_id, accounts, stats)
                # Only advance the cursor once everything was written.
                self.state.set_cursor(item_id, result.next_cursor)
                self.state.save()
            except Exception as exc:  # keep going with other banks
                log.exception("Sync failed for item %s", item_id)
                stats.error = str(exc)
                continue
            if balances:
                try:
                    bstats = BalanceStats()
                    if full_list is None:
                        full_list = self.plaid.get_accounts(token)
                    balances.sync_current(full_list, stats.institution, self.today(), bstats)
                    stats.balances = bstats.created + bstats.updated
                except Exception as exc:
                    log.exception("Balance update failed for item %s", item_id)
                    stats.balance_error = str(exc)
        if balances:
            report.networth = self.update_networth_summary(balances)
        try:
            self.sync_group_column()
        except Exception as exc:
            log.warning("Could not update the Group column: %s", exc)
        try:
            report.budgets = self.update_budgets()
        except Exception as exc:  # never fail the sync over budgets
            log.warning("Could not update budgets: %s", exc)
        try:
            report.spending = self.update_spending_summary()
        except Exception as exc:  # a dashboard nicety; never fail the sync over it
            log.warning("Could not update the spending summary: %s", exc)
        return report

    def update_budgets(self) -> str | None:
        """Create/link/refresh monthly budget rows, if a Budgets database is set up."""
        if not self.budgets_database_id:
            return None
        if not self.data_source_id:
            self.prepare()
        assert self.data_source_id
        manager = BudgetManager(self.notion, self.budgets_database_id, self.data_source_id,
                                self.config.get("budgets"), today=self.today)
        return manager.run()

    def sync_group_column(self) -> int:
        """Set Group = {Category, "Spend Total"} wherever it differs (Rent gets only its
        category). Returns pages changed."""
        if not self.data_source_id:
            self.prepare()
        assert self.data_source_id
        if self.schema.get(GROUP_PROP, {}).get("type") != "multi_select" or "Category" not in self.schema:
            return 0
        changed = 0
        for page in self.notion.query_all(self.data_source_id,
                                          filter_properties=["Category", GROUP_PROP]):
            props = page.get("properties", {})
            category = (props.get("Category", {}).get("select") or {}).get("name")
            want = ({category} if category else set()) | (
                set() if category in TOTAL_EXCLUDES else {TOTAL_TAG})
            have = {o.get("name") for o in props.get(GROUP_PROP, {}).get("multi_select") or []}
            # Notion matches option names case-insensitively, so compare that way too
            # (otherwise renaming "Month total" → "Month Total" would rewrite every row forever).
            if {h.casefold() for h in have} != {w.casefold() for w in want}:
                self.notion.update_page(page["id"], {GROUP_PROP: {"multi_select": [
                    {"name": n} for n in sorted(want, key=lambda n: n == TOTAL_TAG)]}})
                changed += 1
        if changed:
            log.info("Updated the Group column on %d page(s)", changed)
        self.enforce_group_order()
        return changed

    def enforce_group_order(self) -> int:
        """Keep the month tabs grouped by the Group column in its option order (Spend
        Total, Eating Out, Groceries, ...), re-applying the grouping if a tab was changed
        to another property, sort or empty-group setting. Tabs are listed in
        data/state.json under group_views."""
        views = self.state.data.get("group_views") or []
        if not views:
            return 0
        from urllib.parse import unquote
        prop_id = unquote(self.schema.get(GROUP_PROP, {}).get("id") or "")   # schema ids come URL-encoded
        fixed = 0
        for view_id in views:
            try:
                cfg = self.notion.get_view(view_id).get("configuration") or {}
                gb = cfg.get("group_by") or {}
                if (unquote(gb.get("property_id") or "") == prop_id and (gb.get("sort") or {}).get("type") == ORDER_SORT
                        and gb.get("hide_empty_groups") is True):
                    continue
                want = {"type": "multi_select", "property_id": prop_id,
                        "sort": {"type": ORDER_SORT}, "hide_empty_groups": True}
                # Clearing first also clears any groups hidden by hand.
                self.notion.update_view_config(view_id, {"type": cfg.get("type", "table"), "group_by": None})
                self.notion.update_view_config(view_id, {"type": cfg.get("type", "table"), "group_by": want})
                fixed += 1
            except Exception as exc:
                log.warning("Could not check group order on view %s: %s", view_id, exc)
        if fixed:
            log.info("Restored group order on %d tab(s)", fixed)
        return fixed

    def update_spending_summary(self) -> str | None:
        """Put each month's spending total in its Edit spending tab name (and the
        optional dashboard callout), if set up."""
        block_id = self.state.data.get("spending_summary_block")
        month_views: dict[str, str] = self.state.data.get("month_views") or {}
        if not block_id and not month_views:
            return None
        if not self.data_source_id:
            self.prepare()
        assert self.data_source_id
        if not {"Flow", "Value", "Month"} <= set(self.schema):
            log.warning("Spending summary needs Flow, Value and Month columns; skipping")
            return None
        pages = self.notion.query_all(
            self.data_source_id, filter_properties=["Value", "Month"],
            filter={"property": "Flow", "formula": {"string": {"equals": "Spending"}}})
        totals = spending.month_totals(pages)
        text = spending.summary_text(totals, self.today(), datetime.now(timezone.utc))
        for month, view_id in month_views.items():
            try:
                self.notion.rename_view(view_id, spending.tab_name(month, totals))
            except Exception as exc:
                log.warning("Could not rename the %s tab: %s", month, exc)
        if not block_id:
            return text
        try:
            self.notion.update_callout(block_id, text)
        except Exception as exc:
            new_id = self._find_summary_callout(spending.SUMMARY_PREFIX, "dashboard_page")
            if not new_id:
                log.warning("Could not update the spending summary on the page: %s", exc)
                return text
            self.notion.update_callout(new_id, text)
            self.state.data["spending_summary_block"] = new_id
            self.state.save()
        return text

    def update_networth_summary(self, balances: BalancesWriter) -> str | None:
        """Write the net worth headline into the Net Worth page's callout, if set up."""
        text = summary_text(balances.summary(self.today()), datetime.now(timezone.utc))
        block_id = self.state.data.get("networth_summary_block")
        if not block_id:
            return text
        try:
            self.notion.update_callout(block_id, text)
        except Exception as exc:
            # Moving blocks in Notion can replace them with copies. Re-find the
            # summary callout on the Net Worth page and adopt it.
            new_id = self._find_summary_callout("Net worth", "networth_page")
            if not new_id:
                log.warning("Could not update the net worth summary on the page: %s", exc)
                return text
            self.notion.update_callout(new_id, text)
            self.state.data["networth_summary_block"] = new_id
            self.state.save()
            log.info("Net worth summary block moved; now tracking %s", new_id)
        return text

    def _find_summary_callout(self, prefix: str = "Net worth",
                              page_key: str = "networth_page") -> str | None:
        page = self.state.data.get(page_key) or self.state.data.get("networth_page")
        if not page:
            return None
        try:
            for block in self.notion.list_children(page):
                if block.get("type") != "callout" or block.get("in_trash"):
                    continue
                words = "".join(t.get("plain_text", "") for t in block["callout"].get("rich_text", []))
                if words.startswith(prefix):
                    return block["id"]
        except Exception as exc:
            log.warning("Could not look for the net worth summary: %s", exc)
        return None

    def _accounts(self, item_id: str, token: str, result: SyncResult,
                  full_list: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
        """Account names for labelling transactions.

        /transactions/sync only returns *some* of an Item's accounts, so a card
        could be missing and its transactions left without an account name. Use
        the full /accounts/get list (fetched once per item per run), falling back
        to whatever the sync response carried.
        """
        item = self.state.item(item_id)
        cached: dict[str, dict[str, Any]] = item.setdefault("accounts", {})
        fresh = list(full_list or []) + list(result.accounts or [])
        for acct in fresh:
            cached[acct["account_id"]] = {k: acct.get(k) for k in
                                          ("name", "official_name", "mask", "type", "subtype")}
        return cached

    def _fields(self, txn: dict[str, Any], institution: str | None,
                accounts: dict[str, dict[str, Any]]) -> dict[str, Any]:
        fields = transaction_fields(txn, accounts=accounts, institution=institution,
                                    amount_sign=self.amount_sign, date_source=self.date_source)
        fields["category"] = self.categorizer.categorize(fields)
        return fields

    def apply(self, result: SyncResult, item_id: str,
              accounts: dict[str, dict[str, Any]], stats: ItemStats) -> None:
        assert self.data_source_id
        institution = self.state.item(item_id).get("institution")

        for txn in result.added + result.modified:
            tid = txn["transaction_id"]
            fields = self._fields(txn, institution, accounts)
            page_id = self.index.get(tid)
            pending_id = txn.get("pending_transaction_id")

            if page_id is None and pending_id and pending_id in self.index:
                # Pending charge has posted: Plaid gives it a new ID. Update the
                # existing page in place and re-key it to the posted ID.
                page_id = self.index.pop(pending_id)
                self.notion.update_page(page_id, build_properties(
                    fields, self.mapping, self.schema, skip=self.preserve))
                self.index[tid] = page_id
                stats.updated += 1
                stats.posted += 1
            elif page_id is not None:
                self.notion.update_page(page_id, build_properties(
                    fields, self.mapping, self.schema, skip=self.preserve))
                stats.updated += 1
            else:
                page = self.notion.create_page(self.data_source_id,
                                               build_properties(fields, self.mapping, self.schema))
                self.index[tid] = page["id"]
                stats.created += 1

        for removed in result.removed:
            tid = removed.get("transaction_id")
            page_id = self.index.pop(tid, None) if tid else None
            if page_id is None:
                stats.skipped += 1  # already gone, or was re-keyed after posting
                continue
            self.notion.trash_page(page_id)
            stats.trashed += 1
