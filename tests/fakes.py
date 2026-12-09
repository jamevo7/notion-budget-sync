"""In-memory stand-ins for the Plaid and Notion APIs."""

from __future__ import annotations

import copy
import itertools
from typing import Any, Iterator

from notion_budget.plaid_api import PlaidError, SyncResult

SCHEMA = {
    "Name": {"id": "title", "type": "title"},
    "Date": {"id": "d", "type": "date"},
    "Amount": {"id": "a", "type": "number"},
    "Account": {"id": "ac", "type": "select"},
    "Category": {"id": "c", "type": "select"},
    "Pending": {"id": "p", "type": "checkbox"},
    "Type": {"id": "t", "type": "select"},
    "Plaid Category": {"id": "pc", "type": "select"},
    "Transaction ID": {"id": "tid", "type": "rich_text"},
}

MAPPING = {
    "merchant": "Name",
    "date": "Date",
    "amount": "Amount",
    "account": "Account",
    "category": "Category",
    "pending": "Pending",
    "flow": "Type",
    "plaid_category": "Plaid Category",
    "transaction_id": "Transaction ID",
}

ACCOUNTS = [{"account_id": "acc1", "name": "Plaid Checking", "mask": "0000",
             "type": "depository", "subtype": "checking"}]


def txn(tid: str, *, name: str = "Uber 063015 SF**POOL**", merchant: str | None = "Uber",
        amount: float = 5.4, date: str = "2026-11-20", pending: bool = False,
        pending_transaction_id: str | None = None, primary: str = "TRANSPORTATION",
        detailed: str = "TRANSPORTATION_TAXIS_AND_RIDE_SHARES") -> dict[str, Any]:
    return {
        "transaction_id": tid, "account_id": "acc1", "name": name, "merchant_name": merchant,
        "amount": amount, "iso_currency_code": "USD", "date": date, "authorized_date": date,
        "pending": pending, "pending_transaction_id": pending_transaction_id,
        "payment_channel": "online",
        "personal_finance_category": {"primary": primary, "detailed": detailed},
    }


def rich_text_value(content: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": {"content": content}, "plain_text": content}]


class FakeNotion:
    def __init__(self, schema: dict[str, Any] | None = None):
        self.schema = copy.deepcopy(schema or SCHEMA)
        self.pages: dict[str, dict[str, Any]] = {}
        self._ids = itertools.count(1)
        self.calls: list[tuple[str, Any]] = []
        self.fail_on_create_after: int | None = None

    def resolve_data_source_id(self, database_id: str) -> str:
        return "ds-1"

    def get_data_source(self, ds_id: str) -> dict[str, Any]:
        return {"id": ds_id, "properties": self.schema}

    def query_all(self, ds_id: str, *, filter=None, filter_properties=None
                  ) -> Iterator[dict[str, Any]]:
        self.calls.append(("query", filter_properties))
        for page in list(self.pages.values()):
            if not page["in_trash"]:
                yield copy.deepcopy(page)

    def _store(self, props: dict[str, Any]) -> dict[str, Any]:
        # Mimic Notion's response shape: rich text gains plain_text.
        out = copy.deepcopy(props)
        for value in out.values():
            for key in ("title", "rich_text"):
                for part in value.get(key, []) or []:
                    part["plain_text"] = part["text"]["content"]
        for name, value in out.items():
            value["type"] = self.schema[name]["type"]
        return out

    def create_page(self, ds_id: str, properties: dict[str, Any], icon: str | None = None) -> dict[str, Any]:
        if self.fail_on_create_after is not None:
            if self.fail_on_create_after == 0:
                raise RuntimeError("Notion is down")
            self.fail_on_create_after -= 1
        self.calls.append(("create", properties))
        pid = f"page-{next(self._ids)}"
        self.pages[pid] = {"id": pid, "in_trash": False, "properties": self._store(properties)}
        return {"id": pid}

    def update_page(self, page_id: str, properties: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("update", page_id, properties))
        self.pages[page_id]["properties"].update(self._store(properties))
        return {"id": page_id}

    def trash_page(self, page_id: str) -> dict[str, Any]:
        self.calls.append(("trash", page_id))
        self.pages[page_id]["in_trash"] = True
        return {"id": page_id}

    # helpers for assertions
    def live_pages(self) -> list[dict[str, Any]]:
        return [p for p in self.pages.values() if not p["in_trash"]]

    def value(self, page: dict[str, Any], prop: str) -> Any:
        v = page["properties"].get(prop)
        if v is None:
            return None
        t = v["type"]
        if t in ("title", "rich_text"):
            return "".join(x["plain_text"] for x in v[t])
        if t in ("select", "status"):
            return v[t]["name"] if v[t] else None
        if t == "date":
            return v["date"]["start"] if v["date"] else None
        return v[t]

    def by_tid(self, tid: str) -> list[dict[str, Any]]:
        return [p for p in self.live_pages() if self.value(p, "Transaction ID") == tid]


class FakePlaid:
    """Serves scripted /transactions/sync responses keyed by cursor."""

    def __init__(self):
        # cursor -> SyncResult returned when syncing from that cursor
        self.responses: dict[str, SyncResult] = {}
        self.sync_calls: list[str] = []

    def script(self, from_cursor: str, *, added=(), modified=(), removed=(), next_cursor: str,
               status: str = "HISTORICAL_UPDATE_COMPLETE") -> None:
        self.responses[from_cursor] = SyncResult(
            added=list(added), modified=list(modified),
            removed=[{"transaction_id": t, "account_id": "acc1"} for t in removed],
            accounts=ACCOUNTS, next_cursor=next_cursor, update_status=status)

    def sync_all(self, access_token: str, cursor: str | None) -> SyncResult:
        cursor = cursor or ""
        self.sync_calls.append(cursor)
        if cursor in self.responses:
            return copy.deepcopy(self.responses[cursor])
        return SyncResult(accounts=ACCOUNTS, next_cursor=cursor,
                          update_status="HISTORICAL_UPDATE_COMPLETE")

    def get_accounts(self, access_token: str):
        return ACCOUNTS


class FakeResponse:
    def __init__(self, status: int, body: dict[str, Any], headers: dict[str, str] | None = None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = str(body)

    def json(self) -> dict[str, Any]:
        return self._body


class FakeSession:
    """requests.Session stand-in that returns queued responses and records requests."""

    def __init__(self, responses: list[FakeResponse]):
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.headers: dict[str, str] = {}

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.requests.append({"method": method, "url": url, **kwargs})
        return self.responses.pop(0)


def plaid_error(code: str) -> PlaidError:
    return PlaidError(400, {"error_type": "TRANSACTIONS_ERROR", "error_code": code,
                            "error_message": code})
