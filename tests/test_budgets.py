from datetime import date

from notion_budget.budgets import (BudgetManager, LINK_PROP, add_months,
                                   days_elapsed, days_in_month, formulas, months_between,
                                   row_title, status)

from .fakes import FakeNotion


def test_month_helpers():
    assert add_months("2026-12", 1) == "2027-01"
    assert add_months("2026-01", -1) == "2025-12"
    assert months_between("2026-11", "2027-01") == ["2026-11", "2026-12", "2027-01"]
    assert days_in_month("2028-02") == 29
    assert row_title("Eating Out", "2026-12") == "Eating Out · Dec 2026"
    assert row_title("Eating Out", "2026-12", "category") == "Eating Out"


def test_days_elapsed_past_current_future():
    today = date(2026, 12, 15)
    assert days_elapsed("2026-11", today) == 30
    assert days_elapsed("2026-12", today) == 14  # today still counts as available
    assert days_elapsed("2027-01", today) == 0


def test_status_thresholds():
    # Over beats everything.
    assert status(700, 650, 0.5) == "🔴 Over"
    # ≥ 80% used.
    assert status(530, 650, 0.95) == "🟡 Warning"
    # Pace: 50% used with 30% of the month gone (> 10 points ahead).
    assert status(325, 650, 0.30) == "🟡 Warning"
    assert status(325, 650, 0.45) == "🟢 On track"
    # Thresholds come from config.
    assert status(325, 650, 0.30, {"pace_points": 25}) == "🟢 On track"
    # Zero or negative availability is Over once anything is spent.
    assert status(10, -50, 0.1) == "🔴 Over"


def test_formulas_embed_config_thresholds():
    f = formulas({"used_percent": 90, "pace_points": 5})
    assert ">= 0.9" in f["Card bar"] and "> 0.05" in f["Card bar"]
    assert set(f) == {"Available", "Left", "Card head", "Card spent", "Card left", "Card bar"}


BUDGET_SCHEMA = {
    "Name": {"id": "title", "type": "title"}, "Category": {"id": "c", "type": "select"},
    "Month": {"id": "m", "type": "rich_text"}, "Base budget": {"id": "b", "type": "number"},
    "Days in month": {"id": "dm", "type": "number"}, "Hide": {"id": "hd", "type": "checkbox"},
    "Days elapsed": {"id": "de", "type": "number"}, "Current": {"id": "cu", "type": "checkbox"},
}


class TwoDBNotion:
    """Budgets + transactions fakes behind one client, with a live Spent rollup."""

    def __init__(self):
        self.budgets = FakeNotion(BUDGET_SCHEMA)
        self.txns: dict[str, dict] = {}
        self.updates = 0
        self.formula_updates = []

    def resolve_data_source_id(self, db):
        return "budgets"

    def get_data_source(self, ds):
        return {"properties": {}}

    def set_icon(self, page_id, emoji=None, cover_url=None):
        pass

    def add_properties(self, ds, props):
        self.formula_updates.append(props)

    def query_all(self, ds, *, filter=None, filter_properties=None):
        if ds == "budgets":
            for page in self.budgets.query_all(ds):
                spent = sum(t["value"] for t in self.txns.values() if t["link"] == page["id"])
                page["properties"]["Spent"] = {"type": "rollup", "rollup": {"number": spent}}
                yield page
        else:
            for tid, t in self.txns.items():
                yield {"id": tid, "properties": {
                    "Category": {"type": "select", "select": {"name": t["cat"]}},
                    "Month": {"type": "formula", "formula": {"string": t["month"]}},
                    "Flow": {"type": "formula", "formula": {"string": t["flow"]}},
                    LINK_PROP: {"type": "relation",
                                "relation": [{"id": t["link"]}] if t["link"] else []}}}

    def create_page(self, ds, properties, icon=None):
        return self.budgets.create_page(ds, properties)

    def update_page(self, pid, props):
        self.updates += 1
        if pid in self.txns:
            rel = props[LINK_PROP]["relation"]
            self.txns[pid]["link"] = rel[0]["id"] if rel else None
            return {"id": pid}
        return self.budgets.update_page(pid, props)


def txn(cat, month, value, flow="Spending"):
    return {"cat": cat, "month": month, "value": value, "flow": flow, "link": None}


def manager(notion, today):
    return BudgetManager(notion, "db", "txns", {"categories": {"Eating Out": 650}},
                         today=lambda: today)


def rows(notion):
    out = {}
    for p in notion.budgets.live_pages():
        v = notion.budgets.value
        out[v(p, "Month")] = {k: v(p, k) for k in ("Base budget", "Days elapsed", "Current")}
    return out


def test_run_creates_rows_and_links():
    n = TwoDBNotion()
    n.txns = {"a": txn("Eating Out", "2026-11", 700), "b": txn("Eating Out", "2026-12", 40),
              "c": txn("Groceries", "2026-12", 99), "d": txn("Eating Out", "2026-12", 500, "Internal")}
    m = manager(n, date(2026, 12, 10))
    m.run()
    r = rows(n)
    assert set(r) == {"2026-12"}                 # a new category starts this month
    assert r["2026-12"]["Base budget"] == 650
    assert r["2026-12"]["Days elapsed"] == 9 and r["2026-12"]["Current"] is True
    # Only this month's Eating Out spending is linked; November has no row, and
    # groceries (not budgeted here) and internal moves are never linked.
    assert n.txns["b"]["link"] and n.txns["a"]["link"] is None
    assert n.txns["c"]["link"] is None and n.txns["d"]["link"] is None
    assert "Eating Out: $40 of $650" in m.summary()


def test_second_run_is_idempotent_and_keeps_manual_base():
    n = TwoDBNotion()
    n.txns = {"a": txn("Eating Out", "2026-12", 60)}
    manager(n, date(2026, 12, 10)).run()
    # I raise December's budget by hand in Notion.
    dec = next(p for p in n.budgets.live_pages() if n.budgets.value(p, "Month") == "2026-12")
    n.budgets.update_page(dec["id"], {"Base budget": {"number": 800}})
    n.updates = 0
    manager(n, date(2026, 12, 10)).run()
    assert len(n.budgets.live_pages()) == 1      # no duplicate rows
    assert n.updates == 0                        # nothing to change, nothing written
    assert rows(n)["2026-12"]["Base budget"] == 800


def test_recategorising_moves_transaction_between_rows():
    n = TwoDBNotion()
    n.txns = {"a": txn("Eating Out", "2026-12", 30)}
    manager(n, date(2026, 12, 10)).run()
    assert n.txns["a"]["link"]
    n.txns["a"]["cat"] = "Groceries"
    manager(n, date(2026, 12, 10)).run()
    assert n.txns["a"]["link"] is None


def test_card_formulas_follow_status_thresholds():
    from notion_budget.budgets import card_formulas
    f = card_formulas({"used_percent": 75, "pace_points": 15}, {"bar": ["▰", "▱"], "bar_length": 8})
    assert set(f) == {"Card head", "Card spent", "Card left", "Card bar"}
    assert ">= 0.75" in f["Card bar"] and "> 0.15" in f["Card bar"]
    assert '"▰"' in f["Card bar"] and "* 8" in f["Card bar"] and '" used"' in f["Card bar"]
    assert '"Budget" + " : "' in f["Card head"] and '"gray_background"' in f["Card head"]
    assert '"c"' in f["Card spent"] and '" left"' in f["Card left"]
    plain = card_formulas(None, {"head_label": "", "head_color": "default", "head_highlight": "none"})
    assert plain["Card head"].startswith('prop("Category")')


def test_new_month_copies_last_base_without_rollover():
    n = TwoDBNotion()
    n.txns = {"a": txn("Eating Out", "2026-12", 100)}
    manager(n, date(2026, 12, 31)).run()
    dec = next(p for p in n.budgets.live_pages() if n.budgets.value(p, "Month") == "2026-12")
    n.budgets.update_page(dec["id"], {"Base budget": {"number": 800}})
    manager(n, date(2027, 1, 1)).run()
    r = rows(n)
    assert r["2027-01"]["Base budget"] == 800 and r["2027-01"]["Current"] is True
    assert "Eating Out: $0 of $800" in manager(n, date(2027, 1, 1)).run()


def test_new_category_starts_this_month_and_manual_rows_are_adopted():
    n = TwoDBNotion()
    n.txns = {"a": txn("Eating Out", "2026-11", 100), "g": txn("Groceries", "2026-12", 80)}
    # Eating Out already has a November row; Groceries is new in config.
    nov = n.budgets.create_page("budgets", {"Category": {"select": {"name": "Eating Out"}},
                                            "Month": {"rich_text": [{"type": "text", "text": {"content": "2026-11"}}]},
                                            "Base budget": {"number": 650}})
    # I add "Travel" by hand in Notion: category + amount, no month.
    n.budgets.create_page("budgets", {"Name": {"title": [{"type": "text", "text": {"content": "Travel"}}]},
                                      "Base budget": {"number": 120}})
    m = BudgetManager(n, "db", "txns", {"categories": {"Eating Out": 650, "Groceries": 525}},
                      today=lambda: date(2026, 12, 5))
    m.run()
    r = {(n.budgets.value(p, "Category"), n.budgets.value(p, "Month")): n.budgets.value(p, "Base budget")
         for p in n.budgets.live_pages()}
    assert r == {("Eating Out", "2026-11"): 650, ("Eating Out", "2026-12"): 650,
                 ("Groceries", "2026-12"): 525, ("Travel", "2026-12"): 120}
    assert n.txns["g"]["link"] and m.categories()[:2] == ["Eating Out", "Groceries"]


def test_hidden_budget_keeps_running_and_stays_hidden_next_month():
    n = TwoDBNotion()
    n.txns = {"t": txn("Eating Out", "2027-01", 25)}
    manager(n, date(2026, 12, 31)).run()
    dec = next(p for p in n.budgets.live_pages() if n.budgets.value(p, "Month") == "2026-12")
    n.budgets.update_page(dec["id"], {"Hide": {"checkbox": True}})
    manager(n, date(2027, 1, 2)).run()
    jan = next(p for p in n.budgets.live_pages() if n.budgets.value(p, "Month") == "2027-01")
    assert n.budgets.value(jan, "Hide") is True       # copied from December
    assert n.txns["t"]["link"] == jan["id"]            # still tracking spending
