from datetime import date

import pytest

from notion_budget.balances import (BalancesWriter, BalanceStats, backfill_month_ends,
                                    signed_balance, summary_text, type_label)
from notion_budget.state import State
from notion_budget.sync import Syncer

from .fakes import MAPPING, FakeNotion, FakePlaid, txn

TODAY = date(2026, 11, 30)


def acct(aid, typ, current, name="Acct", mask="0001", available=None):
    return {"account_id": aid, "type": typ, "name": name, "mask": mask,
            "balances": {"current": current, "available": available}}


def t(day, amount, account="chk", pending=False):
    return {"date": day, "amount": amount, "account_id": account, "pending": pending}


class TestSignedBalance:
    def test_assets_positive_debts_negative(self):
        assert signed_balance(acct("a", "depository", 1500.5)) == 1500.5
        assert signed_balance(acct("a", "investment", 41200)) == 41200
        assert signed_balance(acct("a", "credit", 1240)) == -1240
        assert signed_balance(acct("a", "loan", 9000)) == -9000

    def test_falls_back_to_available_then_none(self):
        assert signed_balance(acct("a", "depository", None, available=75)) == 75
        assert signed_balance(acct("a", "depository", None)) is None

    def test_type_labels(self):
        assert [type_label(acct("a", k, 0)) for k in ("depository", "investment", "credit", "loan", "other")] \
            == ["Cash", "Investments", "Credit card", "Loan", "Other"]


class TestBackfill:
    def test_cash_account_works_back_from_todays_balance(self):
        # Today 1000. In Nov: -500 spent (+500 amount), +2000 paycheck (-2000 amount).
        txns = [t("2026-09-05", 100), t("2026-10-15", 300), t("2026-11-02", 500), t("2026-11-15", -2000)]
        out = backfill_month_ends(acct("chk", "depository", 1000), txns, 2026, TODAY)
        # End of Oct: 1000 + (500 - 2000) = -500 ; end of Sep: -500 + 300 = -200
        assert out == {"2026-09": -200.0, "2026-10": -500.0}

    def test_credit_card_owed_goes_down_going_back(self):
        # Owe 1240 today; Nov purchases 400, Nov payment 1000 (amount -1000)
        txns = [t("2026-10-03", 50, "cc"), t("2026-11-05", 400, "cc"), t("2026-11-20", -1000, "cc")]
        out = backfill_month_ends(acct("cc", "credit", 1240), txns, 2026, TODAY)
        # owed end Oct = 1240 - (400 - 1000) = 1840 -> stored as -1840
        assert out == {"2026-10": -1840.0}

    def test_only_months_covered_by_history_and_never_current_month(self):
        txns = [t("2026-09-04", 10), t("2026-11-01", 5)]
        out = backfill_month_ends(acct("chk", "depository", 100), txns, 2026, TODAY)
        assert sorted(out) == ["2026-09", "2026-10"]     # no Jan-Aug, no Nov

    def test_pending_transactions_ignored(self):
        txns = [t("2026-10-10", 10), t("2026-11-10", 999, pending=True)]
        assert backfill_month_ends(acct("chk", "depository", 100), txns, 2026, TODAY) == {"2026-10": 100.0}

    def test_investments_and_empty_history_not_backfilled(self):
        assert backfill_month_ends(acct("ira", "investment", 5000), [t("2026-10-01", 1)], 2026, TODAY) == {}
        assert backfill_month_ends(acct("chk", "depository", 5000), [], 2026, TODAY) == {}

    def test_other_year(self):
        out = backfill_month_ends(acct("chk", "depository", 100), [t("2025-12-15", 20)], 2025, TODAY)
        assert out == {"2025-12": 100.0}


class BalancesNotion(FakeNotion):
    """FakeNotion whose pages store Balances rows (any schema)."""

    def _store(self, props):
        out = {}
        for name, value in props.items():
            v = dict(value)
            v["type"] = next(k for k in value if k != "type")
            for part in v.get("title", []) + v.get("rich_text", []):
                part["plain_text"] = part["text"]["content"]
            out[name] = v
        return out


@pytest.fixture
def writer():
    notion = BalancesNotion()
    w = BalancesWriter(notion, "bal-db")
    w.load()
    return notion, w


def test_sync_current_upserts_one_row_per_account_per_month(writer):
    notion, w = writer
    accounts = [acct("chk", "depository", 4820, "Checking"), acct("cc", "credit", 1240, "Card")]
    w.sync_current(accounts, "Bank", TODAY, BalanceStats())
    accounts[0]["balances"]["current"] = 5000
    stats = BalanceStats()
    w.sync_current(accounts, "Bank", TODAY, stats)          # same month again -> update changed only
    assert (stats.created, stats.updated, stats.skipped) == (0, 1, 1)
    assert len(notion.live_pages()) == 2
    w2 = BalancesWriter(notion, "bal-db"); w2.load()          # survives a fresh index
    assert w2.index["chk|2026-11"]["balance"] == 5000
    assert w2.index["cc|2026-11"]["balance"] == -1240
    assert w2.index["cc|2026-11"]["type"] == "Credit card"
    w2.sync_current(accounts, "Bank", date(2026, 12, 1), BalanceStats())   # new month -> new rows
    assert len(notion.live_pages()) == 4


def test_backfill_never_overwrites_a_synced_balance(writer):
    notion, w = writer
    a = acct("chk", "depository", 100)
    w.upsert(a, "Bank", "2026-10", 777.0, "Synced", BalanceStats())
    stats = BalanceStats()
    w.upsert(a, "Bank", "2026-10", 1.0, "Backfilled", stats, overwrite_synced=False)
    assert stats.skipped == 1 and w.index["chk|2026-10"]["balance"] == 777.0


def test_liabilities_are_synced_li_and_still_protected_from_backfill(writer):
    notion, w = writer
    accounts = [acct("chk", "depository", 100), acct("ira", "investment", 900),
                acct("cc", "credit", 50), acct("car", "loan", 7000)]
    w.sync_current(accounts, "Bank", TODAY, BalanceStats())
    src = {k.split("|")[0]: v["source"] for k, v in w.index.items()}
    assert src == {"chk": "Synced", "ira": "Synced", "cc": "Synced-li", "car": "Synced-li"}
    stats = BalanceStats()
    w.upsert(accounts[2], "Bank", "2026-11", 1.0, "Backfilled", stats, overwrite_synced=False)
    assert stats.skipped == 1 and w.index["cc|2026-11"]["balance"] == -50


def test_summary_change_is_like_for_like(writer):
    notion, w = writer
    s = BalanceStats()
    w.upsert(acct("chk", "depository", 0), "B", "2026-10", 1000.0, "Backfilled", s)
    w.upsert(acct("chk", "depository", 0), "B", "2026-11", 1500.0, "Synced", s)
    w.upsert(acct("ira", "investment", 0), "S", "2026-11", 40000.0, "Synced", s)   # new this month
    w.upsert(acct("cc", "credit", 0), "B", "2026-11", -200.0, "Synced", s)
    out = w.summary(TODAY)
    assert out["net"] == 41300.0
    assert out["by_type"] == {"Cash": 1500.0, "Investments": 40000.0, "Credit card": -200.0}
    assert out["change"] == 500.0 and out["change_pct"] == pytest.approx(50.0)
    assert (out["compared_accounts"], out["accounts"]) == (1, 3)
    text = summary_text(out, __import__("datetime").datetime(2026, 11, 30, 14, 0))
    assert text.startswith("Net worth $41,300 · Cash $1,500 · Investments $40,000 · Credit card −$200")
    assert "+$500 (+50.0%)" in text and "1 of 3 accounts" in text


def test_summary_january_compares_to_december(writer):
    notion, w = writer
    s = BalanceStats()
    w.upsert(acct("chk", "depository", 0), "B", "2025-12", 100.0, "Synced", s)
    w.upsert(acct("chk", "depository", 0), "B", "2026-01", 150.0, "Synced", s)
    assert w.summary(date(2026, 1, 15))["change"] == 50.0


def test_syncer_writes_balances_after_transactions(tmp_path):
    notion, plaid = FakeNotion(), FakePlaid()
    bal_notion = BalancesNotion()
    plaid.script("", next_cursor="c1", added=[txn("t1")])
    plaid.get_accounts = lambda token: [acct("acc1", "depository", 250, "Plaid Checking", "0000")]
    state = State(tmp_path / "s.json"); state.add_item("item1", "Bank")
    syncer = Syncer(plaid=plaid, notion=notion, state=state, config={"properties": MAPPING},
                    database_id="db", access_tokens={"item1": "tok"},
                    balances=BalancesWriter(bal_notion, "bal"), today=lambda: TODAY)
    report = syncer.run()
    assert report.ok and report.items[0].balances == 1
    assert report.networth.startswith("Net worth $250")
    assert len(bal_notion.live_pages()) == 1 and len(notion.live_pages()) == 1


def test_balance_failure_does_not_break_transaction_sync(tmp_path):
    notion, plaid = FakeNotion(), FakePlaid()
    plaid.script("", next_cursor="c1", added=[txn("t1")])
    def boom(token): raise RuntimeError("balances down")
    plaid.get_accounts = boom
    state = State(tmp_path / "s.json"); state.add_item("item1", "Bank")
    syncer = Syncer(plaid=plaid, notion=notion, state=state, config={"properties": MAPPING},
                    database_id="db", access_tokens={"item1": "tok"},
                    balances=BalancesWriter(BalancesNotion(), "bal"), today=lambda: TODAY)
    report = syncer.run()
    assert report.ok and report.items[0].created == 1
    assert "balances down" in report.items[0].balance_error
    assert state.cursor("item1") == "c1"


def test_exactly_one_latest_row_per_account(writer):
    notion, w = writer
    a = acct("chk", "depository", 100)
    w.upsert(a, "B", "2026-10", 90.0, "Backfilled", BalanceStats())
    w.sync_current([a], "B", date(2026, 11, 5), BalanceStats())
    w.sync_current([a], "B", date(2026, 12, 2), BalanceStats())
    w2 = BalancesWriter(notion, "bal-db"); w2.load()
    latest = {k: r["latest"] for k, r in w2.index.items()}
    assert latest == {"chk|2026-10": False, "chk|2026-11": False, "chk|2026-12": True}
    # a backfill rewrite of an old month doesn't steal the Latest flag
    w2.upsert(a, "B", "2026-10", 91.0, "Backfilled", BalanceStats(), overwrite_synced=False)
    assert w2.index["chk|2026-12"]["latest"] and not w2.index["chk|2026-10"]["latest"]


def test_summary_callout_is_readopted_after_being_moved(tmp_path):
    class PageNotion(BalancesNotion):
        def __init__(self):
            super().__init__()
            self.callouts = {"old": {"trashed": True}, "new": {"trashed": False}}
            self.written = {}
        def update_callout(self, block_id, text):
            if self.callouts[block_id]["trashed"]:
                raise RuntimeError("Can't edit block that is archived")
            self.written[block_id] = text
        def list_children(self, page):
            return [{"id": "x", "type": "paragraph"},
                    {"id": "new", "type": "callout", "callout": {"rich_text": [{"plain_text": "Net worth $1"}]}}]
    notion = PageNotion()
    state = State(tmp_path / "s.json")
    state.data.update(networth_summary_block="old", networth_page="page")
    w = BalancesWriter(notion, "bal"); w.load()
    syncer = Syncer(plaid=FakePlaid(), notion=notion, state=state, config={"properties": MAPPING},
                    database_id="db", access_tokens={}, today=lambda: TODAY)
    syncer.update_networth_summary(w)
    assert "new" in notion.written
    assert State(tmp_path / "s.json").data["networth_summary_block"] == "new"


def test_unchanged_balances_are_not_rewritten(writer):
    notion, w = writer
    a = acct("chk", "depository", 100)
    w.sync_current([a], "B", TODAY, BalanceStats())
    before = len([c for c in notion.calls if c[0] == "update"])
    stats = BalanceStats()
    w.sync_current([a], "B", TODAY, stats)                 # same balance again
    assert stats.skipped == 1 and stats.updated == 0
    assert len([c for c in notion.calls if c[0] == "update"]) == before
    a["balances"]["current"] = 120
    stats = BalanceStats()
    w.sync_current([a], "B", TODAY, stats)                 # changed -> written
    assert stats.updated == 1
