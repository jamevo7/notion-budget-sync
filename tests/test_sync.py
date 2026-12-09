import pytest

from notion_budget.mapping import MappingError
from notion_budget.state import State
from notion_budget.sync import Syncer

from .fakes import MAPPING, FakeNotion, FakePlaid, txn

CONFIG = {
    "properties": MAPPING,
    "amount_sign": "expense_positive",
    "categories": {"rules": [{"match": {"merchant_contains": "uber"}, "category": "Transport"}],
                   "plaid_detailed_map": {"FOOD_AND_DRINK_GROCERIES": "Groceries"}},
}


@pytest.fixture
def env(tmp_path):
    notion, plaid = FakeNotion(), FakePlaid()
    state = State(tmp_path / "state.json")
    state.add_item("item1", "First Platypus Bank")

    def make(config=CONFIG, state_obj=None):
        return Syncer(plaid=plaid, notion=notion, state=state_obj or state, config=config,
                      database_id="db", access_tokens={"item1": "access-sandbox-1"})
    return notion, plaid, state, make


def test_initial_backfill_creates_pages_with_mapped_properties(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[
        txn("t1"),
        txn("t2", merchant="Whole Foods", name="WHOLEFDS", amount=82.13,
            primary="FOOD_AND_DRINK", detailed="FOOD_AND_DRINK_GROCERIES"),
        txn("t3", merchant=None, name="PAYROLL", amount=-2500, primary="INCOME",
            detailed="INCOME_WAGES"),
    ])
    report = make().run()
    assert report.ok and report.items[0].created == 3

    [p1] = notion.by_tid("t1")
    assert notion.value(p1, "Name") == "Uber"
    assert notion.value(p1, "Category") == "Transport"          # user rule
    assert notion.value(p1, "Amount") == 5.4
    assert notion.value(p1, "Date") == "2026-11-20"
    assert notion.value(p1, "Account") == "Plaid Checking ••0000"
    assert notion.value(p1, "Pending") is False
    assert notion.value(p1, "Type") == "Expense"
    assert notion.value(p1, "Plaid Category") == "TRANSPORTATION"
    assert notion.value(notion.by_tid("t2")[0], "Category") == "Groceries"   # detailed map
    p3 = notion.by_tid("t3")[0]
    assert notion.value(p3, "Category") == "Income"              # built-in primary map
    assert notion.value(p3, "Type") == "Income"
    assert notion.value(p3, "Name") == "PAYROLL"

    # Cursor stored for the next incremental run.
    assert State(state.path).cursor("item1") == "c1"


def test_second_sync_uses_cursor_and_creates_no_duplicates(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("t1"), txn("t2")])
    make().run()
    report = make().run()  # nothing new since c1
    assert plaid.sync_calls == ["", "c1"]
    assert report.items[0].created == 0
    assert len(notion.live_pages()) == 2


def test_replayed_updates_do_not_duplicate_even_if_state_is_lost(env, tmp_path):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("t1"), txn("t2")])
    make().run()

    fresh_state = State(tmp_path / "other.json")  # cursor lost → Plaid replays everything
    fresh_state.add_item("item1", "First Platypus Bank")
    report = make(state_obj=fresh_state).run()
    assert report.items[0].created == 0 and report.items[0].updated == 2
    assert len(notion.live_pages()) == 2
    assert len(notion.by_tid("t1")) == 1


def test_same_transaction_twice_in_one_batch_creates_one_page(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("t1")], modified=[txn("t1", amount=6.0)])
    make().run()
    [page] = notion.by_tid("t1")
    assert notion.value(page, "Amount") == 6.0


def test_pending_to_posted_updates_existing_page_in_place(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("pend1", amount=12.0, pending=True)])
    make().run()
    [pending_page] = notion.by_tid("pend1")
    assert notion.value(pending_page, "Pending") is True

    # Plaid: posted copy gets a new ID that points back to the pending one,
    # and the pending ID is removed — in the same sync.
    plaid.script("c1", next_cursor="c2",
                 added=[txn("post1", amount=12.5, pending=False, pending_transaction_id="pend1")],
                 removed=["pend1"])
    report = make().run()
    stats = report.items[0]
    assert (stats.created, stats.updated, stats.posted, stats.trashed) == (0, 1, 1, 0)

    assert notion.by_tid("pend1") == []
    [posted] = notion.by_tid("post1")
    assert posted["id"] == pending_page["id"]           # same Notion page
    assert notion.value(posted, "Pending") is False
    assert notion.value(posted, "Amount") == 12.5
    assert len(notion.live_pages()) == 1


def test_posted_without_known_pending_is_created(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("post1", pending_transaction_id="unknown")])
    report = make().run()
    assert report.items[0].created == 1


def test_modified_transaction_updates_page(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("t1", amount=5.0)])
    make().run()
    plaid.script("c1", next_cursor="c2", modified=[txn("t1", amount=7.25, merchant="Uber Trip")])
    report = make().run()
    assert report.items[0].updated == 1
    [page] = notion.by_tid("t1")
    assert notion.value(page, "Amount") == 7.25
    assert notion.value(page, "Name") == "Uber Trip"


def test_removed_transaction_is_trashed(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("t1"), txn("t2")])
    make().run()
    plaid.script("c1", next_cursor="c2", removed=["t1", "never-seen"])
    report = make().run()
    assert report.items[0].trashed == 1 and report.items[0].skipped == 1
    assert notion.by_tid("t1") == [] and len(notion.live_pages()) == 1


def test_preserve_on_update_keeps_manual_edits(env):
    notion, plaid, state, make = env
    config = {**CONFIG, "preserve_on_update": ["Category"]}
    plaid.script("", next_cursor="c1", added=[txn("t1")])
    make(config).run()
    [page] = notion.by_tid("t1")
    page_id = page["id"]
    notion.pages[page_id]["properties"]["Category"] = {"type": "select",
                                                       "select": {"name": "Work Expense"}}
    plaid.script("c1", next_cursor="c2", modified=[txn("t1", amount=9.99)])
    make(config).run()
    page = notion.pages[page_id]
    assert notion.value(page, "Category") == "Work Expense"
    assert notion.value(page, "Amount") == 9.99


def test_cursor_not_advanced_when_notion_write_fails(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("t1"), txn("t2"), txn("t3")])
    notion.fail_on_create_after = 1
    report = make().run()
    assert not report.ok and "Notion is down" in report.items[0].error
    assert state.cursor("item1") == ""
    assert len(notion.live_pages()) == 1

    notion.fail_on_create_after = None   # recovered: replay from the same cursor
    report = make().run()
    assert report.ok and report.items[0].created == 2 and report.items[0].updated == 1
    assert sorted(notion.value(p, "Transaction ID") for p in notion.live_pages()) == \
        ["t1", "t2", "t3"]
    assert state.cursor("item1") == "c1"


def test_pre_existing_duplicates_are_reported(env):
    notion, plaid, state, make = env
    for _ in range(2):
        notion.create_page("ds-1", {"Name": {"title": [{"type": "text", "text": {"content": "x"}}]},
                                    "Transaction ID": {"rich_text": [
                                        {"type": "text", "text": {"content": "dup"}}]}})
    report = make().run()
    assert report.duplicates_found == 1
    assert "duplicate" in report.summary()


def test_index_query_only_requests_the_id_property(env):
    notion, plaid, state, make = env
    make().run()
    assert ("query", ["Transaction ID"]) in notion.calls


def test_mapping_errors_stop_before_writing(env):
    notion, plaid, state, make = env
    bad = {**CONFIG, "properties": {**MAPPING, "currency": "Currency"}}
    with pytest.raises(MappingError, match="Currency"):
        make(bad).run()
    assert plaid.sync_calls == []


def test_missing_access_token_reported(env):
    notion, plaid, state, make = env
    syncer = make()
    syncer.access_tokens = {}
    report = syncer.run(["item1"])
    assert not report.ok and "no access token" in report.items[0].error


def test_summary_mentions_not_ready(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="", status="NOT_READY")
    report = make().run()
    assert "NOT_READY" in report.summary()


def test_full_resync_rewrites_pages_without_duplicates(env):
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("t1"), txn("t2")])
    make().run()
    report = make().run(full=True)          # ignores cursor c1, replays from ""
    assert plaid.sync_calls == ["", ""]
    assert (report.items[0].created, report.items[0].updated) == (0, 2)
    assert len(notion.live_pages()) == 2


def test_state_save_keeps_items_added_by_another_process(tmp_path):
    a = State(tmp_path / "s.json"); a.add_item("one", "Bank 1"); a.save()
    sync_view = State(tmp_path / "s.json")            # a running sync loaded the file
    linker = State(tmp_path / "s.json"); linker.add_item("two", "Bank 2"); linker.save()
    sync_view.set_cursor("one", "c9"); sync_view.save()   # must not drop "two"
    final = State(tmp_path / "s.json")
    assert set(final.items) == {"one", "two"} and final.cursor("one") == "c9"
    final.remove_item("two"); final.save()
    assert set(State(tmp_path / "s.json").items) == {"one"}


def test_account_names_come_from_full_account_list(env):
    """The sync response may list only some accounts; every transaction still gets its name."""
    notion, plaid, state, make = env
    plaid.script("", next_cursor="c1", added=[txn("t1"), dict(txn("t2"), account_id="card2")])
    plaid.responses[""].accounts = [{"account_id": "acc1", "name": "Plaid Checking", "mask": "0000",
                                     "type": "depository"}]          # card2 left out
    plaid.get_accounts = lambda token: [
        {"account_id": "acc1", "name": "Plaid Checking", "mask": "0000", "type": "depository"},
        {"account_id": "card2", "name": "CREDIT CARD", "mask": "0901", "type": "credit"}]
    make().run()
    assert notion.value(notion.by_tid("t2")[0], "Account") == "CREDIT CARD ••0901"
    assert notion.value(notion.by_tid("t1")[0], "Account") == "Plaid Checking ••0000"


def test_group_column_mirrors_category_plus_month_total(tmp_path):
    from .fakes import SCHEMA
    schema = {**SCHEMA, "Group": {"id": "g", "type": "multi_select"}}
    notion = FakeNotion(schema)
    syncer = Syncer(plaid=FakePlaid(), notion=notion, state=State(tmp_path / "s.json"),
                    config={"properties": MAPPING}, database_id="db", access_tokens={})
    a = notion.create_page("ds-1", {"Category": {"select": {"name": "Eating Out"}}})["id"]
    b = notion.create_page("ds-1", {"Category": {"select": {"name": "Shopping"}},
                                    "Group": {"multi_select": [{"name": "Shopping"},
                                                               {"name": "Spend Total"}]}})["id"]
    c = notion.create_page("ds-1", {"Category": {"select": None}})["id"]
    assert syncer.sync_group_column() == 2          # b was already right
    names = lambda pid: [o["name"] for o in notion.pages[pid]["properties"]["Group"]["multi_select"]]
    assert names(a) == ["Eating Out", "Spend Total"]
    assert names(c) == ["Spend Total"]
    # Recategorising in Notion moves the row to its new group on the next run.
    notion.update_page(a, {"Category": {"select": {"name": "Groceries"}}})
    assert syncer.sync_group_column() == 1 and names(a) == ["Groceries", "Spend Total"]
    assert syncer.sync_group_column() == 0



def test_group_column_ignores_case_only_differences(tmp_path):
    from .fakes import SCHEMA
    notion = FakeNotion({**SCHEMA, "Group": {"id": "g", "type": "multi_select"}})
    syncer = Syncer(plaid=FakePlaid(), notion=notion, state=State(tmp_path / "s.json"),
                    config={"properties": MAPPING}, database_id="db", access_tokens={})
    notion.create_page("ds-1", {"Category": {"select": {"name": "Shopping"}},
                                "Group": {"multi_select": [{"name": "Shopping"}, {"name": "spend total"}]}})
    assert syncer.sync_group_column() == 0


def test_group_order_is_restored_on_tabs_with_the_wrong_sort(tmp_path):
    from .fakes import SCHEMA
    notion = FakeNotion({**SCHEMA, "Group": {"id": "g%5B", "type": "multi_select"}})   # encoded like Notion
    views = {"v1": {"type": "table", "group_by": {"property_id": "g[", "sort": {"type": "ascending"},
                                                  "hide_empty_groups": True}},
             "v2": {"type": "table", "group_by": {"property_id": "g[", "sort": {"type": "manual"},
                                                  "hide_empty_groups": True}}}
    calls = []
    notion.get_view = lambda vid: {"configuration": views[vid]}
    def update(vid, cfg):
        calls.append((vid, cfg.get("group_by")))
        if cfg.get("group_by"):
            views[vid] = cfg
    notion.update_view_config = update
    state = State(tmp_path / "s.json")
    state.data["group_views"] = ["v1", "v2"]
    syncer = Syncer(plaid=FakePlaid(), notion=notion, state=state,
                    config={"properties": MAPPING}, database_id="db", access_tokens={})
    syncer.sync_group_column()
    assert [c[0] for c in calls] == ["v1", "v1"]          # cleared, then re-applied
    assert views["v1"]["group_by"]["sort"]["type"] == "manual"
