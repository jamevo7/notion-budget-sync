"""Net worth: one row per account per month in a Notion "Balances" database.

Each sync upserts the current month's row for every connected account with its
latest balance, so a month's row ends up holding that month's closing balance.
Debts (credit cards, loans) are stored negative so a plain sum is net worth.

Backfill rebuilds past month-end balances for cash and credit accounts from
transaction history: balance_then = balance_now + (money out - money in) since
then. Only months fully covered by the history Plaid returned are filled, and
investment accounts are never backfilled (their value moves with the market).
"""

from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Iterable

from .mapping import account_label, plain_text
from .notion_api import NotionClient

log = logging.getLogger(__name__)

TYPE_LABELS = {
    "depository": "Cash",
    "investment": "Investments",
    "brokerage": "Investments",
    "credit": "Credit card",
    "loan": "Loan",
}
DEBT_TYPES = {"credit", "loan"}
BACKFILL_TYPES = {"depository", "credit"}

# Source of a live-synced row: cash and investments are "Synced"; what you owe
# (credit cards, loans) is "Synced-li" (liabilities) so the two are easy to filter apart.
SYNCED = "Synced"
SYNCED_LIABILITY = "Synced-li"
SYNCED_SOURCES = {SYNCED, SYNCED_LIABILITY}


def synced_source(account: dict[str, Any]) -> str:
    return SYNCED_LIABILITY if account.get("type") in DEBT_TYPES else SYNCED

# Notion schema for the Balances database (created by `budget-sync networth setup`).
BALANCES_SCHEMA: dict[str, Any] = {
    "Name": {"title": {}},
    "Month": {"select": {}},   # select, not text: charts grouped by it sort and hide blanks better
    "Account": {"select": {}},
    "Institution": {"select": {}},
    "Type": {"select": {"options": [
        {"name": "Cash", "color": "blue"}, {"name": "Investments", "color": "green"},
        {"name": "Credit card", "color": "orange"}, {"name": "Loan", "color": "brown"},
        {"name": "Other", "color": "gray"}]}},
    "Balance": {"number": {"format": "dollar"}},
    "Source": {"select": {"options": [{"name": SYNCED, "color": "blue"},
                                      {"name": SYNCED_LIABILITY, "color": "red"},
                                      {"name": "Backfilled", "color": "gray"},
                                      {"name": "Manual", "color": "purple"}]}},
    "Updated": {"date": {}},
    # Ticked on each account's newest row by the sync (local date), so "current
    # net worth" views never depend on Notion's UTC clock.
    "Latest": {"checkbox": {}},
    "Account ID": {"rich_text": {}},
    "Key": {"rich_text": {}},
}


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def month_end(key: str) -> date:
    y, m = int(key[:4]), int(key[5:7])
    return date(y, m, calendar.monthrange(y, m)[1])


def type_label(account: dict[str, Any]) -> str:
    return TYPE_LABELS.get(account.get("type") or "", "Other")


def raw_balance(account: dict[str, Any]) -> float | None:
    b = account.get("balances") or {}
    value = b.get("current")
    if value is None:
        value = b.get("available")
    return None if value is None else float(value)


def signed_balance(account: dict[str, Any]) -> float | None:
    """Positive for what you own, negative for what you owe."""
    value = raw_balance(account)
    if value is None:
        return None
    return -value if account.get("type") in DEBT_TYPES else value


def backfill_month_ends(account: dict[str, Any], transactions: Iterable[dict[str, Any]],
                        year: int, today: date) -> dict[str, float]:
    """Rebuild signed month-end balances for `year`, before the current month.

    `transactions` are this account's Plaid transactions (amount > 0 = money out).
    A month is only filled when the history covers it (no earlier than the month
    of the oldest transaction we have), so nothing is guessed.
    """
    if account.get("type") not in BACKFILL_TYPES:
        return {}
    current = raw_balance(account)
    if current is None:
        return {}
    posted = [t for t in transactions if not t.get("pending") and t.get("date")]
    if not posted:
        return {}
    dated = [(date.fromisoformat(t["date"]), float(t["amount"])) for t in posted]
    oldest = min(d for d, _ in dated)
    out: dict[str, float] = {}
    for m in range(1, 13):
        key = f"{year:04d}-{m:02d}"
        end = month_end(key)
        if end >= date(today.year, today.month, 1):
            break                       # current month comes from the live sync
        if date(year, m, 1) < date(oldest.year, oldest.month, 1):
            continue                    # history doesn't reach back this far
        after = sum(a for d, a in dated if d > end)
        if account.get("type") in DEBT_TYPES:
            owed = current - after      # purchases (+) raised what you owe since then
            out[key] = round(-owed, 2)
        else:
            out[key] = round(current + after, 2)   # money out since then was still there
    return out


@dataclass
class BalanceStats:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    months: set[str] = field(default_factory=set)


class BalancesWriter:
    """Upserts balance rows into the Balances database, keyed by account + month."""

    def __init__(self, notion: NotionClient, database_id: str):
        self.notion = notion
        self.database_id = database_id
        self.data_source_id: str | None = None
        self.index: dict[str, dict[str, Any]] = {}   # key -> {"id", "source", "balance", ...}

    def load(self) -> None:
        self.data_source_id = self.notion.resolve_data_source_id(self.database_id)
        self.index = {}
        for page in self.notion.query_all(self.data_source_id):
            key = plain_text(page, "Key")
            if not key:
                continue
            props = page["properties"]
            self.index[key] = {
                "id": page["id"],
                "source": ((props.get("Source") or {}).get("select") or {}).get("name"),
                "balance": (props.get("Balance") or {}).get("number"),
                "type": ((props.get("Type") or {}).get("select") or {}).get("name"),
                "account_id": plain_text(page, "Account ID"),
                "month": (((props.get("Month") or {}).get("select") or {}).get("name")
                          or plain_text(page, "Month")),
                "latest": bool((props.get("Latest") or {}).get("checkbox")),
            }

    @staticmethod
    def _props(account: dict[str, Any], institution: str | None, month: str,
               balance: float, source: str, latest: bool = False) -> dict[str, Any]:
        label = account_label(account) or "Account"
        text = lambda s: {"rich_text": [{"type": "text", "text": {"content": s}}]}
        return {
            "Name": {"title": [{"type": "text", "text": {"content": f"{month} · {label}"}}]},
            "Month": {"select": {"name": month}},
            "Account": {"select": {"name": label.replace(",", " ")[:100]}},
            "Institution": {"select": {"name": (institution or "Unknown").replace(",", " ")[:100]}},
            "Type": {"select": {"name": type_label(account)}},
            "Balance": {"number": balance},
            "Source": {"select": {"name": source}},
            "Updated": {"date": {"start": datetime.now(timezone.utc).date().isoformat()}},
            "Latest": {"checkbox": latest},
            "Account ID": text(account["account_id"]),
            "Key": text(f"{account['account_id']}|{month}"),
        }

    def upsert(self, account: dict[str, Any], institution: str | None, month: str,
               balance: float, source: str, stats: BalanceStats,
               overwrite_synced: bool = True, latest: bool | None = None) -> None:
        assert self.data_source_id
        key = f"{account['account_id']}|{month}"
        existing = self.index.get(key)
        if latest is None:              # keep whatever the row already had
            latest = bool(existing and existing.get("latest"))
        props = self._props(account, institution, month, balance, source, latest)
        if existing:
            if not overwrite_synced and existing.get("source") in SYNCED_SOURCES:
                stats.skipped += 1      # never replace a real synced balance with a rebuilt one
                return
            if (existing.get("balance") == balance and existing.get("source") == source
                    and bool(existing.get("latest")) == latest):
                stats.skipped += 1      # unchanged: don't touch the page (keeps Notion history clean)
                return
            self.notion.update_page(existing["id"], props)
            stats.updated += 1
        else:
            page = self.notion.create_page(self.data_source_id, props)
            existing = {"id": page["id"]}
            stats.created += 1
        existing.update({"source": source, "balance": balance, "type": type_label(account),
                         "account_id": account["account_id"], "month": month, "latest": latest})
        self.index[key] = existing
        stats.months.add(month)

    def sync_current(self, accounts: list[dict[str, Any]], institution: str | None,
                     today: date, stats: BalanceStats) -> None:
        month = month_key(today)
        for acct in accounts:
            bal = signed_balance(acct)
            if bal is None:
                stats.skipped += 1
                continue
            self.upsert(acct, institution, month, bal, synced_source(acct), stats, latest=True)
            # Untick this account's older rows so exactly one row per account is Latest.
            for key, row in self.index.items():
                if (row.get("account_id") == acct["account_id"] and row.get("month") != month
                        and row.get("latest")):
                    self.notion.update_page(row["id"], {"Latest": {"checkbox": False}})
                    row["latest"] = False

    def summary(self, today: date) -> dict[str, Any]:
        """Totals for this month, and a like-for-like change vs last month
        (only accounts that have a row in both months)."""
        this_m = month_key(today)
        prev = date(today.year - (today.month == 1), (today.month - 2) % 12 + 1, 1)
        prev_m = month_key(prev)
        rows = list(self.index.values())
        cur = {r["account_id"]: r for r in rows if r.get("month") == this_m and r.get("balance") is not None}
        old = {r["account_id"]: r for r in rows if r.get("month") == prev_m and r.get("balance") is not None}
        by_type: dict[str, float] = {}
        for r in cur.values():
            by_type[r["type"] or "Other"] = by_type.get(r["type"] or "Other", 0.0) + r["balance"]
        common = set(cur) & set(old)
        change = sum(cur[a]["balance"] - old[a]["balance"] for a in common) if common else None
        base = sum(old[a]["balance"] for a in common) if common else None
        return {
            "net": sum(r["balance"] for r in cur.values()),
            "by_type": by_type,
            "change": change,
            "change_pct": (change / abs(base) * 100) if change is not None and base else None,
            "compared_accounts": len(common),
            "accounts": len(cur),
        }


def money(n: float) -> str:
    return ("−$" if n < 0 else "$") + f"{abs(n):,.0f}"


def summary_text(s: dict[str, Any], synced_at: datetime) -> str:
    parts = [f"Net worth {money(s['net'])}"]
    for label in ("Cash", "Investments", "Credit card", "Loan"):
        if label in s["by_type"]:
            parts.append(f"{label} {money(s['by_type'][label])}")
    line = " · ".join(parts)
    if s["change"] is not None:
        sign = "+" if s["change"] >= 0 else "−"
        pct = f" ({s['change_pct']:+.1f}%)" if s["change_pct"] is not None else ""
        line += (f"\nChange since last month: {sign}${abs(s['change']):,.0f}{pct}"
                 f" — compares the {s['compared_accounts']} of {s['accounts']} accounts"
                 " that have a balance for both months.")
    line += f"\nUpdated {synced_at.astimezone().strftime('%b %-d, %-I:%M%p').replace('AM', 'am').replace('PM', 'pm')}."
    return line
