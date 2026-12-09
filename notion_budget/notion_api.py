"""Minimal Notion API client (data sources + pages)."""

from __future__ import annotations

import logging
import re
from typing import Any, Iterator

import requests

from .http import request_with_retry

log = logging.getLogger(__name__)

BASE_URL = "https://api.notion.com/v1"
NOTION_VERSION = "2026-03-11"


class NotionError(Exception):
    def __init__(self, status: int, payload: dict[str, Any]):
        self.status = status
        self.payload = payload
        self.code = payload.get("code")
        super().__init__(f"Notion {status} {self.code}: {payload.get('message', payload)}")


_ID_RE = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.I)


def normalize_id(value: str) -> str:
    """Accept a raw ID, a dashed UUID, `<id>?v=<view>`, or a full notion.so URL."""
    path = value.strip().strip("\"'").split("?")[0].split("#")[0].rstrip("/")
    found = _ID_RE.findall(path)
    if found:
        return found[-1].replace("-", "").lower()
    return path.replace("-", "")


class NotionClient:
    def __init__(self, token: str, session: requests.Session | None = None):
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        })

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        resp = request_with_retry(self.session, method, BASE_URL + path, **kwargs)
        try:
            data = resp.json()
        except ValueError:
            data = {"message": resp.text}
        if resp.status_code >= 400:
            raise NotionError(resp.status_code, data)
        return data

    # --- databases / data sources ---------------------------------------
    def resolve_data_source_id(self, database_or_data_source_id: str) -> str:
        """Return the data source ID for a database ID (or pass a data source ID through)."""
        ident = normalize_id(database_or_data_source_id)
        try:
            db = self._request("GET", f"/databases/{ident}")
        except NotionError as exc:
            if exc.status != 404:
                raise
            try:
                return self._request("GET", f"/data_sources/{ident}")["id"]
            except NotionError:
                raise NotionError(exc.status, {
                    "code": exc.code,
                    "message": (f"Database {ident} not found. Check NOTION_DATABASE_ID and that "
                                "the database is shared with your Notion connection "
                                "(Developer portal → Content access, or ••• → Connections)."),
                }) from exc
        sources = db.get("data_sources") or []
        if not sources:
            raise NotionError(400, {"code": "no_data_source",
                                    "message": f"Database {ident} has no data sources"})
        if len(sources) > 1:
            log.warning("Database has %d data sources; using the first (%s)",
                        len(sources), sources[0].get("name"))
        return sources[0]["id"]

    def get_data_source(self, data_source_id: str) -> dict[str, Any]:
        return self._request("GET", f"/data_sources/{data_source_id}")

    def query_all(self, data_source_id: str, *, filter: dict[str, Any] | None = None,
                  filter_properties: list[str] | None = None) -> Iterator[dict[str, Any]]:
        params = [("filter_properties", p) for p in (filter_properties or [])]
        body: dict[str, Any] = {"page_size": 100, "result_type": "page"}
        if filter:
            body["filter"] = filter
        while True:
            data = self._request("POST", f"/data_sources/{data_source_id}/query",
                                 params=params, json=body)
            yield from data.get("results", [])
            if not data.get("has_more"):
                return
            body["start_cursor"] = data["next_cursor"]

    def add_properties(self, data_source_id: str, properties: dict[str, Any]) -> dict[str, Any]:
        """Add new columns to a data source (existing columns are left as they are)."""
        return self._request("PATCH", f"/data_sources/{data_source_id}",
                             json={"properties": properties})

    def create_database(self, parent_page_id: str, title: str,
                        properties: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/databases", json={
            "parent": {"type": "page_id", "page_id": normalize_id(parent_page_id)},
            "title": [{"type": "text", "text": {"content": title}}],
            "initial_data_source": {"properties": properties},
        })

    # --- pages -----------------------------------------------------------
    def create_page(self, data_source_id: str, properties: dict[str, Any],
                    icon: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "parent": {"type": "data_source_id", "data_source_id": data_source_id},
            "properties": properties,
        }
        if icon:
            body["icon"] = {"type": "emoji", "emoji": icon}
        return self._request("POST", "/pages", json=body)

    def upload_file(self, path: str, content_type: str) -> str:
        """Upload a small file (< 20MB) with Notion's File Upload API; returns its id."""
        import os
        created = self._request("POST", "/file_uploads", json={
            "filename": os.path.basename(path), "content_type": content_type})
        with open(path, "rb") as f:
            # Plain requests (not the session) so the session's JSON Content-Type
            # doesn't override the multipart boundary.
            resp = requests.post(
                f"{BASE_URL}/file_uploads/{created['id']}/send",
                headers={"Authorization": self.session.headers["Authorization"],
                         "Notion-Version": NOTION_VERSION},
                files={"file": (os.path.basename(path), f, content_type)}, timeout=60)
        if resp.status_code >= 400:
            raise NotionError(resp.status_code, resp.json())
        return created["id"]

    def set_cover_upload(self, page_id: str, upload_id: str) -> None:
        self._request("PATCH", f"/pages/{page_id}",
                      json={"cover": {"type": "file_upload", "file_upload": {"id": upload_id}}})

    def set_icon(self, page_id: str, emoji: str | None = None, cover_url: str | None = None) -> None:
        body: dict[str, Any] = {}
        if emoji:
            body["icon"] = {"type": "emoji", "emoji": emoji}
        if cover_url:
            body["cover"] = {"type": "external", "external": {"url": cover_url}}
        if body:
            self._request("PATCH", f"/pages/{page_id}", json=body)

    def update_page(self, page_id: str, properties: dict[str, Any]) -> dict[str, Any]:
        return self._request("PATCH", f"/pages/{page_id}", json={"properties": properties})

    def trash_page(self, page_id: str) -> dict[str, Any]:
        return self._request("PATCH", f"/pages/{page_id}", json={"in_trash": True})

    # --- blocks ----------------------------------------------------------
    @staticmethod
    def _rich_text(text: str) -> list[dict[str, Any]]:
        return [{"type": "text", "text": {"content": text[:2000]}}]

    def append_callout(self, parent_id: str, text: str, icon: str = "📈") -> str:
        """Append a callout block to a page and return its block id."""
        data = self._request("PATCH", f"/blocks/{normalize_id(parent_id)}/children", json={
            "children": [{"object": "block", "type": "callout", "callout": {
                "rich_text": self._rich_text(text), "icon": {"type": "emoji", "emoji": icon},
                "color": "gray_background"}}],
        })
        return data["results"][0]["id"]

    def list_children(self, block_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        params: dict[str, Any] = {"page_size": 100}
        while True:
            data = self._request("GET", f"/blocks/{normalize_id(block_id)}/children", params=params)
            out += data.get("results", [])
            if not data.get("has_more"):
                return out
            params["start_cursor"] = data["next_cursor"]

    def get_view(self, view_id: str) -> dict[str, Any]:
        return self._request("GET", f"/views/{view_id}")

    def update_view_config(self, view_id: str, configuration: dict[str, Any]) -> dict[str, Any]:
        return self._request("PATCH", f"/views/{view_id}", json={"configuration": configuration})

    def rename_view(self, view_id: str, name: str) -> None:
        self._request("PATCH", f"/views/{view_id}", json={"name": name})

    def update_callout(self, block_id: str, text: str) -> None:
        self._request("PATCH", f"/blocks/{block_id}",
                      json={"callout": {"rich_text": self._rich_text(text)}})
