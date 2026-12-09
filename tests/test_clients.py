import plistlib
from pathlib import Path

import pytest

from notion_budget import schedule
from notion_budget.config import load_settings
from notion_budget.http import request_with_retry
from notion_budget.notion_api import NotionClient, normalize_id
from notion_budget.plaid_api import PlaidClient, PlaidError

from .fakes import FakeResponse, FakeSession


def plaid_with(responses):
    session = FakeSession(responses)
    return PlaidClient("cid", "sec", "sandbox", session=session), session


def test_link_token_requests_two_years_of_transactions():
    client, session = plaid_with([FakeResponse(200, {"link_token": "link-sandbox-1"})])
    assert client.create_link_token("u1", country_codes=["US", "CA"]) == "link-sandbox-1"
    body = session.requests[0]["json"]
    assert session.requests[0]["url"] == "https://sandbox.plaid.com/link/token/create"
    assert body["products"] == ["transactions"]
    assert body["transactions"] == {"days_requested": 730}
    assert body["country_codes"] == ["US", "CA"]
    assert body["client_id"] == "cid" and body["secret"] == "sec"


def test_link_token_update_mode_has_no_products():
    client, session = plaid_with([FakeResponse(200, {"link_token": "x"})])
    client.create_link_token("u1", country_codes=["US"], access_token="access-1")
    body = session.requests[0]["json"]
    assert body["access_token"] == "access-1" and "products" not in body


def test_sync_all_paginates_and_accumulates():
    client, session = plaid_with([
        FakeResponse(200, {"added": [{"transaction_id": "a"}], "modified": [], "removed": [],
                           "next_cursor": "c1", "has_more": True, "accounts": [{"account_id": "x"}],
                           "transactions_update_status": "HISTORICAL_UPDATE_COMPLETE"}),
        FakeResponse(200, {"added": [{"transaction_id": "b"}], "modified": [{"transaction_id": "m"}],
                           "removed": [{"transaction_id": "r"}], "next_cursor": "c2",
                           "has_more": False, "accounts": [{"account_id": "x"}],
                           "transactions_update_status": "HISTORICAL_UPDATE_COMPLETE"}),
    ])
    result = client.sync_all("access-1", "c0")
    assert [t["transaction_id"] for t in result.added] == ["a", "b"]
    assert len(result.modified) == 1 and len(result.removed) == 1
    assert result.next_cursor == "c2"
    assert session.requests[0]["json"]["cursor"] == "c0"
    assert session.requests[1]["json"]["cursor"] == "c1"
    assert session.requests[0]["json"]["options"]["include_personal_finance_category"] is True


def test_sync_all_restarts_on_mutation_during_pagination():
    client, session = plaid_with([
        FakeResponse(200, {"added": [{"transaction_id": "a"}], "next_cursor": "c1",
                           "has_more": True}),
        FakeResponse(400, {"error_code": "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION",
                           "error_type": "TRANSACTIONS_ERROR"}),
        FakeResponse(200, {"added": [{"transaction_id": "a"}, {"transaction_id": "b"}],
                           "next_cursor": "c9", "has_more": False}),
    ])
    result = client.sync_all("access-1", None)
    assert [t["transaction_id"] for t in result.added] == ["a", "b"]  # first attempt discarded
    assert "cursor" not in session.requests[2]["json"]                 # restarted from scratch
    assert result.next_cursor == "c9"


def test_first_sync_omits_cursor_and_plaid_errors_raise():
    client, session = plaid_with([FakeResponse(400, {"error_code": "ITEM_LOGIN_REQUIRED",
                                                      "error_message": "login required"})])
    with pytest.raises(PlaidError, match="ITEM_LOGIN_REQUIRED"):
        client.sync_all("access-1", "")
    assert "cursor" not in session.requests[0]["json"]


def test_retry_honours_retry_after():
    session = FakeSession([FakeResponse(429, {}, {"Retry-After": "2"}), FakeResponse(200, {})])
    slept = []
    resp = request_with_retry(session, "GET", "https://x", sleep=slept.append)
    assert resp.status_code == 200 and slept == [2.0]


def test_notion_client_uses_current_api_version():
    session = FakeSession([FakeResponse(200, {"data_sources": [{"id": "ds-9", "name": "T"}]})])
    client = NotionClient("secret_x", session=session)
    assert client.resolve_data_source_id("https://www.notion.so/me/Budget-0123456789abcdef0123456789abcdef?v=1") == "ds-9"
    assert session.headers["Notion-Version"] == "2026-03-11"
    assert session.requests[0]["url"].endswith("/databases/0123456789abcdef0123456789abcdef")


def test_notion_trash_uses_in_trash():
    session = FakeSession([FakeResponse(200, {"id": "p"})])
    NotionClient("t", session=session).trash_page("p")
    assert session.requests[0]["json"] == {"in_trash": True}


def test_normalize_id():
    raw = "0123456789abcdef0123456789abcdef"
    assert normalize_id(raw) == raw
    assert normalize_id(f"https://www.notion.so/{raw}?v=abc") == raw
    view = "fedcba9876543210fedcba9876543210"
    assert normalize_id(f"{raw}?v={view}") == raw                     # copied ID + view
    assert normalize_id(f"https://notion.so/ws/My-Budget-{raw}?v={view}&pvs=4") == raw
    assert normalize_id("01234567-89ab-cdef-0123-456789abcdef") == "0123456789abcdef0123456789abcdef"


def test_settings_load_tokens_from_env_file(tmp_path, monkeypatch):
    for k in list(__import__("os").environ):
        if k.startswith(("PLAID_", "NOTION_")):
            monkeypatch.delenv(k)
    (tmp_path / "config.yaml").write_text("properties: {transaction_id: ID}\n")
    (tmp_path / ".env").write_text("PLAID_CLIENT_ID=c\nPLAID_SECRET=s\nNOTION_TOKEN=n\n"
                                   "PLAID_ACCESS_TOKEN_abc=access-sandbox-1\n")
    s = load_settings(tmp_path)
    assert s.access_tokens == {"abc": "access-sandbox-1"}
    s.save_access_token("def", "access-sandbox-2")
    assert load_settings(tmp_path).access_tokens == {"abc": "access-sandbox-1",
                                                     "def": "access-sandbox-2"}
    assert oct((tmp_path / ".env").stat().st_mode & 0o777) == "0o600"
    s.remove_access_token("abc")
    assert load_settings(tmp_path).access_tokens == {"def": "access-sandbox-2"}


def test_per_environment_secret(tmp_path, monkeypatch):
    for k in list(__import__("os").environ):
        if k.startswith(("PLAID_", "NOTION_")):
            monkeypatch.delenv(k)
    (tmp_path / "config.yaml").write_text("properties: {}\n")
    (tmp_path / ".env").write_text("PLAID_ENV=production\nPLAID_SECRET=prod\n"
                                   "PLAID_SECRET_SANDBOX=sand\n")
    assert load_settings(tmp_path).plaid_secret == "prod"
    monkeypatch.setenv("PLAID_ENV", "sandbox")   # shell override for one run
    s = load_settings(tmp_path)
    assert (s.plaid_env, s.plaid_secret) == ("sandbox", "sand")


def test_schedule_interval_and_plist(tmp_path):
    assert schedule.parse_interval("6h") == 21600
    assert schedule.parse_interval("30m") == 1800
    with pytest.raises(ValueError):
        schedule.parse_interval("5m")
    plist = plistlib.loads(schedule.build_plist(tmp_path, 21600))
    assert "StartInterval" not in plist          # countdown timers pause while a laptop sleeps
    assert plist["StartCalendarInterval"] == [{"Hour": h, "Minute": 0} for h in (0, 6, 12, 18)]
    odd = plistlib.loads(schedule.build_plist(tmp_path, 5 * 3600))   # 5h doesn't divide 24
    assert odd["StartInterval"] == 18000 and "StartCalendarInterval" not in odd
    assert schedule.calendar_hours(3600) == list(range(24))
    assert plist["Umask"] == 0o077
    assert plist["ProgramArguments"][1:] == ["-m", "notion_budget", "sync"]
    assert plist["EnvironmentVariables"]["BUDGET_SYNC_HOME"] == str(tmp_path)
    assert "*/30 * * * *" in schedule.cron_line(Path("/x"), 1800)
    assert schedule.cron_line(Path("/x"), 21600).startswith("0 */6 * * *")


def test_config_local_yaml_overrides_example(tmp_path):
    from notion_budget.config import load_settings
    (tmp_path / ".env").write_text("")
    (tmp_path / "config.yaml").write_text("amount_sign: expense_positive\n")
    assert load_settings(root=tmp_path).config.get("amount_sign") == "expense_positive"
    (tmp_path / "config.local.yaml").write_text("amount_sign: income_positive\n")
    assert load_settings(root=tmp_path).config.get("amount_sign") == "income_positive"
