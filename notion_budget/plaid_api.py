"""Minimal Plaid API client (Link, Transactions Sync, Sandbox helpers)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import requests

from .http import request_with_retry

log = logging.getLogger(__name__)

HOSTS = {
    "sandbox": "https://sandbox.plaid.com",
    "production": "https://production.plaid.com",
}

# Plaid's maximum history window for Transactions.
MAX_DAYS_REQUESTED = 730


class PlaidError(Exception):
    def __init__(self, status: int, payload: dict[str, Any]):
        self.status = status
        self.payload = payload
        self.error_type = payload.get("error_type")
        self.error_code = payload.get("error_code")
        msg = payload.get("display_message") or payload.get("error_message") or str(payload)
        super().__init__(f"Plaid {self.error_code or status}: {msg}")


@dataclass
class SyncResult:
    added: list[dict[str, Any]] = field(default_factory=list)
    modified: list[dict[str, Any]] = field(default_factory=list)
    removed: list[dict[str, Any]] = field(default_factory=list)
    accounts: list[dict[str, Any]] = field(default_factory=list)
    next_cursor: str = ""
    update_status: str | None = None


class PlaidClient:
    def __init__(self, client_id: str, secret: str, env: str = "sandbox",
                 session: requests.Session | None = None):
        if env not in HOSTS:
            raise ValueError(f"Unknown Plaid environment {env!r}")
        self.client_id = client_id
        self.secret = secret
        self.env = env
        self.base_url = HOSTS[env]
        self.session = session or requests.Session()

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        payload = {"client_id": self.client_id, "secret": self.secret, **body}
        resp = request_with_retry(self.session, "POST", self.base_url + path, json=payload)
        try:
            data = resp.json()
        except ValueError:
            data = {"error_message": resp.text}
        if resp.status_code >= 400:
            raise PlaidError(resp.status_code, data)
        return data

    # --- Link -------------------------------------------------------------
    def create_link_token(
        self,
        client_user_id: str,
        *,
        country_codes: list[str],
        days_requested: int = MAX_DAYS_REQUESTED,
        redirect_uri: str | None = None,
        access_token: str | None = None,
        client_name: str = "Notion Budget Sync",
    ) -> str:
        body: dict[str, Any] = {
            "client_name": client_name,
            "user": {"client_user_id": client_user_id},
            "country_codes": country_codes,
            "language": "en",
        }
        if access_token:
            # Update mode (re-authenticate an existing connection).
            body["access_token"] = access_token
        else:
            body["products"] = ["transactions"]
            body["transactions"] = {"days_requested": days_requested}
        if redirect_uri:
            body["redirect_uri"] = redirect_uri
        return self._post("/link/token/create", body)["link_token"]

    def exchange_public_token(self, public_token: str) -> tuple[str, str]:
        data = self._post("/item/public_token/exchange", {"public_token": public_token})
        return data["access_token"], data["item_id"]

    # --- Items / institutions --------------------------------------------
    def get_item(self, access_token: str) -> dict[str, Any]:
        return self._post("/item/get", {"access_token": access_token})["item"]

    def institution_name(self, institution_id: str | None, country_codes: list[str]) -> str | None:
        if not institution_id:
            return None
        try:
            data = self._post("/institutions/get_by_id",
                              {"institution_id": institution_id, "country_codes": country_codes})
            return data["institution"]["name"]
        except PlaidError as exc:
            log.debug("Could not look up institution %s: %s", institution_id, exc)
            return None

    def remove_item(self, access_token: str) -> None:
        self._post("/item/remove", {"access_token": access_token})

    # --- Transactions -----------------------------------------------------
    def transactions_sync_page(self, access_token: str, cursor: str | None,
                               count: int = 500) -> dict[str, Any]:
        body: dict[str, Any] = {
            "access_token": access_token,
            "count": count,
            "options": {
                "include_personal_finance_category": True,
                # Only applies when the Item was not already initialised with Transactions.
                "days_requested": MAX_DAYS_REQUESTED,
            },
        }
        if cursor:
            body["cursor"] = cursor
        return self._post("/transactions/sync", body)

    def sync_all(self, access_token: str, cursor: str | None, max_restarts: int = 5) -> SyncResult:
        """Page through /transactions/sync until has_more is false.

        Updates are accumulated and only returned once the whole set is in, as
        Plaid recommends. If Plaid reports that data changed while paginating,
        restart from the original cursor.
        """
        for _ in range(max_restarts):
            result = SyncResult(next_cursor=cursor or "")
            page_cursor = cursor
            try:
                while True:
                    page = self.transactions_sync_page(access_token, page_cursor)
                    result.added += page.get("added", [])
                    result.modified += page.get("modified", [])
                    result.removed += page.get("removed", [])
                    if page.get("accounts"):
                        result.accounts = page["accounts"]
                    result.update_status = page.get("transactions_update_status")
                    page_cursor = page.get("next_cursor") or page_cursor
                    result.next_cursor = page_cursor or ""
                    if not page.get("has_more"):
                        return result
            except PlaidError as exc:
                if exc.error_code == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
                    log.info("Transactions changed during pagination; restarting sync")
                    continue
                raise
        raise RuntimeError("Gave up after repeated TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION")

    def get_accounts(self, access_token: str) -> list[dict[str, Any]]:
        return self._post("/accounts/get", {"access_token": access_token})["accounts"]

    def refresh_transactions(self, access_token: str) -> None:
        self._post("/transactions/refresh", {"access_token": access_token})

    # --- Sandbox-only helpers --------------------------------------------
    def sandbox_public_token(self, institution_id: str = "ins_109508",
                             username: str = "user_transactions_dynamic",
                             password: str = "pass_good",
                             days_requested: int = MAX_DAYS_REQUESTED) -> str:
        if self.env != "sandbox":
            raise RuntimeError("Sandbox helpers only work with PLAID_ENV=sandbox")
        data = self._post("/sandbox/public_token/create", {
            "institution_id": institution_id,
            "initial_products": ["transactions"],
            "options": {
                "override_username": username,
                "override_password": password,
                "transactions": {"days_requested": days_requested},
            },
        })
        return data["public_token"]

    def sandbox_create_transactions(self, access_token: str,
                                    transactions: list[dict[str, Any]]) -> None:
        if self.env != "sandbox":
            raise RuntimeError("Sandbox helpers only work with PLAID_ENV=sandbox")
        self._post("/sandbox/transactions/create",
                   {"access_token": access_token, "transactions": transactions})
