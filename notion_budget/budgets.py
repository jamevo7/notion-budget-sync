"""Monthly category budgets with an early-warning status.

A Notion "Budgets" database holds one row per budgeted category per month
("Eating Out · Dec 2026"). Each Spending transaction is linked (two-way relation)
to its category's row for that month, so the row's `Spent` rollup (sum of the
transaction `Value` formula, which already counts only your share of fronted
purchases) updates live in Notion. Everything else is formulas, except a few
numbers the sync writes because Notion formulas can't compute them reliably:

- `Days in month` / `Days elapsed`: computed from the *local* date (Notion's
  now() is UTC), used for the pace check and the daily allowance.
- `Current`: ticked on this month's rows, so dashboard views can filter on it.

`Base budget` is yours: the sync only fills it when it creates a new month's row
(copying last month's), and never overwrites it afterwards.
"""

from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Iterable

from .notion_api import NotionClient

log = logging.getLogger(__name__)

LINK_PROP = "Budget month"   # relation on the transactions database (synced name)
REL_PROP = "Transactions"    # relation on the Budgets database
HIDE_PROP = "Hide"           # checkbox: keep budgeting, but leave the card off the dashboard

DEFAULT_WARNING = {"used_percent": 80, "pace_points": 10}

# Card header: one of Notion's built-in gradient covers.
CARD_COVER = "https://www.notion.so/images/page-cover/gradients_8.png"

# Card icon per category (override with budgets.icons in config.yaml).
DEFAULT_ICONS = {
    "Eating Out": "🍽️", "Groceries": "🛒", "Shopping": "🛍️", "Rent": "🏠",
    "Transport": "🚇", "Bills & Subscriptions": "🧾", "Health": "🩺",
    "Entertainment": "🎟️", "Travel": "✈️", "Gifts": "🎁",
}


# --- month helpers ---------------------------------------------------------
def month_key(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def add_months(key: str, n: int) -> str:
    y, m = (int(x) for x in key.split("-"))
    idx = y * 12 + (m - 1) + n
    return f"{idx // 12}-{idx % 12 + 1:02d}"


def months_between(start: str, end: str) -> list[str]:
    out, cur = [], start
    while cur <= end:
        out.append(cur)
        cur = add_months(cur, 1)
    return out


def days_in_month(key: str) -> int:
    y, m = (int(x) for x in key.split("-"))
    return calendar.monthrange(y, m)[1]


def days_elapsed(key: str, today: date) -> int:
    """Whole days of the month already over (today counts as still available)."""
    cur = month_key(today)
    if key < cur:
        return days_in_month(key)
    if key > cur:
        return 0
    return today.day - 1


def row_title(category: str, key: str, style: str = "category_month") -> str:
    if style == "category":
        return category
    y, m = (int(x) for x in key.split("-"))
    return f"{category} · {date(y, m, 1).strftime('%b %Y')}"


# --- Notion formulas ---------------------------------------------------------
def _num(name: str) -> str:
    return f'if(format(prop("{name}")) == "", 0, prop("{name}"))'


AVAILABLE = _num("Base budget")
USED = (f'if(prop("Available") > 0, prop("Spent") / prop("Available"), '
        f'if(prop("Spent") > 0, 1, 0))')


def _money(x: str, cents: bool = False) -> str:
    """Formula text for a dollar amount: "$1234", "−$81" (or with cents)."""
    amount = (f'format(round(abs({x}) * 100) / 100)' if cents else f'format(round(abs({x})))')
    return f'(if(({x}) < 0, "−$", "$") + {amount})'


# Card design (from the card playground). Override bits under budgets.card in config.yaml.
DEFAULT_CARD = {"bar": ["━", "─"], "bar_length": 10, "title": "category",
                "head_label": "Budget", "head_color": "gray", "head_highlight": "gray"}


def _q(text: str) -> str:
    """A Notion formula string literal."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def card_formulas(warning: dict[str, Any] | None = None,
                  card: dict[str, Any] | None = None) -> dict[str, str]:
    """The gallery card, one formula per line (under the card title "Eating Out"):

        Budget : $400                 (gray text on a gray highlight)
        •`$171` spent                 (amounts as code chips)
        •`$229` left
        ━━━━─────  43% used           (whole line green / yellow / red by status)
    """
    w = {**DEFAULT_WARNING, **(warning or {})}
    c = {**DEFAULT_CARD, **(card or {})}
    full, empty = c["bar"]
    n = int(c["bar_length"])
    used_limit = float(w["used_percent"]) / 100
    pace = float(w["pace_points"]) / 100
    elapsed = ('if(prop("Days in month") > 0, '
               'prop("Days elapsed") / prop("Days in month"), 0)')
    over = 'prop("Spent") > prop("Available")'
    warn = f'(({USED}) >= {used_limit} or ({USED}) - ({elapsed}) > {pace})'
    color = f'if({over}, "red", if({warn}, "yellow", "green"))'
    segs = f'min({n}, max(0, round(({USED}) * {n})))'
    pct = f'format(round(({USED}) * 100)) + "%"'
    head_styles = [_q(c["head_color"])] if c.get("head_color") not in (None, "", "default") else []
    if c.get("head_highlight") not in (None, "", "none"):
        head_styles.append(_q(f'{c["head_highlight"]}_background'))
    label = _q(c["head_label"]) if c.get("head_label") else 'prop("Category")'
    head = f'{label} + " : " + {_money("prop(\"Base budget\")")}'
    return {
        "Card head": f'style({head}, {", ".join(head_styles)})' if head_styles else head,
        "Card spent": f'"•" + style({_money("prop(\"Spent\")")}, "c") + " spent"',
        "Card left": f'"•" + style({_money("max(prop(\"Left\"), 0)")}, "c") + " left"',
        "Card bar": (f'style(repeat({_q(full)}, {segs}) + repeat({_q(empty)}, {n} - {segs}) + '
                     f'"  " + {pct} + " used", {color})'),
    }


def formulas(warning: dict[str, Any] | None = None,
             card: dict[str, Any] | None = None) -> dict[str, str]:
    """The formula columns the sync keeps on the Budgets database. Only what the cards
    use: fewer formulas means faster loading (the warning rules live in the Card bar)."""
    return {
        "Available": AVAILABLE,
        "Left": 'round((prop("Available") - prop("Spent")) * 100) / 100',
        **card_formulas(warning, card),
    }


def status(spent: float, available: float, elapsed_fraction: float,
           warning: dict[str, Any] | None = None) -> str:
    """Python mirror of the Status formula (used in tests and the CLI summary)."""
    w = {**DEFAULT_WARNING, **(warning or {})}
    used = spent / available if available > 0 else (1 if spent > 0 else 0)
    if spent > available:
        return "🔴 Over"
    if used >= w["used_percent"] / 100 or used - elapsed_fraction > w["pace_points"] / 100:
        return "🟡 Warning"
    return "🟢 On track"


# --- the sync side -------------------------------------------------------------
@dataclass
class BudgetRow:
    id: str
    category: str
    month: str
    base: float | None
    spent: float
    days_in_month: float | None
    days_elapsed: float | None
    current: bool
    title: str = ""
    hidden: bool = False


def _number(props: dict[str, Any], name: str) -> float | None:
    p = props.get(name) or {}
    t = p.get("type")
    if t == "number":
        return p.get("number")
    if t == "formula":
        return (p.get("formula") or {}).get("number")
    if t == "rollup":
        return (p.get("rollup") or {}).get("number")
    return None


def _text(props: dict[str, Any], name: str) -> str:
    p = props.get(name) or {}
    if p.get("type") == "select":
        return (p.get("select") or {}).get("name") or ""
    parts = p.get(p.get("type") or "", []) or []
    return "".join(x.get("plain_text", "") for x in parts) if isinstance(parts, list) else ""


class BudgetManager:
    def __init__(self, notion: NotionClient, budgets_database_id: str,
                 transactions_data_source_id: str, config: dict[str, Any] | None,
                 today: Callable[[], date] = date.today):
        self.notion = notion
        self.database_id = budgets_database_id
        self.txn_ds = transactions_data_source_id
        cfg = config or {}
        self.defaults: dict[str, float] = {k: float(v) for k, v in
                                           (cfg.get("categories") or {}).items()}
        self.warning = {**DEFAULT_WARNING, **(cfg.get("warning") or {})}
        self.start_month: str | None = cfg.get("start_month")
        icons = cfg.get("icons", False)
        self.use_icons = bool(icons)
        self.icons = {**DEFAULT_ICONS, **(icons if isinstance(icons, dict) else {})}
        self.card = cfg.get("card") or {}
        self.title_style = {**DEFAULT_CARD, **self.card}["title"]
        cover = self.card.get("cover", False)   # false = no picture on top of the card
        self.cover = CARD_COVER if cover is True else (cover or None)   # "doodles" or a URL also work
        self.today = today
        self.ds_id: str | None = None
        self.rows: dict[tuple[str, str], BudgetRow] = {}

    # rows ------------------------------------------------------------------
    def load(self) -> None:
        if not self.ds_id:
            self.ds_id = self.notion.resolve_data_source_id(self.database_id)
        self.rows = {}
        self.unassigned: list[BudgetRow] = []   # rows you added in Notion without a Month
        for page in self.notion.query_all(self.ds_id):
            props = page.get("properties", {})
            row = BudgetRow(
                id=page["id"], category=_text(props, "Category"), month=_text(props, "Month"),
                base=_number(props, "Base budget"),
                spent=_number(props, "Spent") or 0.0,
                days_in_month=_number(props, "Days in month"),
                days_elapsed=_number(props, "Days elapsed"),
                current=bool((props.get("Current") or {}).get("checkbox")),
                title=_text(props, "Name"),
                hidden=bool((props.get(HIDE_PROP) or {}).get("checkbox")))
            if row.category and row.month:
                self.rows.setdefault((row.category, row.month), row)
            elif row.category or row.title.strip():
                # Added by hand in Notion: the name is enough ("Coffee" + a Base budget).
                row.category = row.category or row.title.strip()
                self.unassigned.append(row)

    def categories(self) -> list[str]:
        """Config categories first (in config order), then any added in Notion."""
        extra = sorted({c for c, _ in self.rows} - set(self.defaults))
        return list(self.defaults) + extra

    def _adopt_unassigned(self, current: str) -> int:
        """A row added by hand (Category + Base budget, no Month) becomes this month's."""
        adopted = 0
        for row in getattr(self, "unassigned", []):
            if (row.category, current) in self.rows:
                log.warning("Budget row for %s %s already exists; ignoring the extra one",
                            row.category, current)
                continue
            self.notion.update_page(row.id, {
                "Category": {"select": {"name": row.category}},
                "Month": {"rich_text": [{"type": "text", "text": {"content": current}}]},
                "Name": {"title": [{"type": "text", "text": {
                    "content": row_title(row.category, current, self.title_style)}}]},
            })
            row.month = current
            self.rows[(row.category, current)] = row
            adopted += 1
        self.unassigned = []
        return adopted

    def ensure_rows(self) -> int:
        """Create any missing month rows from the first month up to this month."""
        assert self.ds_id
        current = month_key(self.today())
        created = self._adopt_unassigned(current)
        for cat in self.categories():
            have = sorted(m for c, m in self.rows if c == cat)
            # A category starts in the month it was first budgeted (this month for new ones).
            first = have[0] if have else current
            last_base = self.defaults.get(cat, 0.0)
            last_hidden = False
            for key in months_between(first, current):
                row = self.rows.get((cat, key))
                if row:
                    if row.base is not None:
                        last_base = row.base
                    last_hidden = row.hidden
                    continue
                page = self.notion.create_page(self.ds_id, icon=self.icons.get(cat) if self.use_icons else None, properties={
                    "Name": {"title": [{"type": "text", "text": {"content": row_title(cat, key, self.title_style)}}]},
                    "Category": {"select": {"name": cat}},
                    "Month": {"rich_text": [{"type": "text", "text": {"content": key}}]},
                    "Base budget": {"number": last_base},
                    HIDE_PROP: {"checkbox": last_hidden},
                })
                self._set_cover(page["id"], cat)
                self.rows[(cat, key)] = BudgetRow(page["id"], cat, key, last_base, 0.0,
                                                  None, None, False, hidden=last_hidden)
                created += 1
        if created:
            log.info("Created %d budget row(s)", created)
        return created

    def _set_cover(self, page_id: str, category: str) -> None:
        """Card picture for a new month's row. Off by default (you add your own covers).
        budgets.card.cover: false (none), true (gradient), an image URL, or "doodles"
        (assets/covers/<category>-doodle.png). Cosmetic, so never fatal."""
        if not self.cover:
            return
        try:
            if self.cover == "doodles":
                from pathlib import Path
                from .covers import slug
                doodle = (Path(__file__).resolve().parent.parent / "assets" / "covers"
                          / f"{slug(category)}-doodle.png")
                if doodle.exists():
                    self.notion.set_cover_upload(page_id, self.notion.upload_file(str(doodle), "image/png"))
            else:
                self.notion.set_icon(page_id, None, self.cover)
        except Exception as exc:
            log.debug("Could not set the card cover for %s: %s", category, exc)

    def link_transactions(self) -> int:
        """Point each Spending transaction at its Category+Month budget row."""
        targets = {k: r.id for k, r in self.rows.items()}
        changed = 0
        for page in self.notion.query_all(
                self.txn_ds, filter_properties=["Category", "Month", "Flow", LINK_PROP]):
            props = page.get("properties", {})
            cat = _text(props, "Category")
            month = ((props.get("Month") or {}).get("formula") or {}).get("string") or ""
            flow = ((props.get("Flow") or {}).get("formula") or {}).get("string") or ""
            want = targets.get((cat, month)) if flow == "Spending" else None
            have = [r["id"].replace("-", "") for r in (props.get(LINK_PROP) or {}).get("relation", [])]
            if have == ([want.replace("-", "")] if want else []):
                continue
            self.notion.update_page(page["id"], {LINK_PROP: {"relation": [{"id": want}] if want else []}})
            changed += 1
        if changed:
            log.info("Linked %d transaction(s) to budget rows", changed)
        return changed

    def update_numbers(self) -> int:
        """Write day counts, the Current flag and the title where they changed."""
        today = self.today()
        current = month_key(today)
        changed = 0
        for cat in self.categories():
            series = sorted((r for (c, _), r in self.rows.items() if c == cat), key=lambda r: r.month)
            for r in series:
                want = {"Days in month": float(days_in_month(r.month)),
                        "Days elapsed": float(days_elapsed(r.month, today))}
                have = {"Days in month": r.days_in_month,
                        "Days elapsed": r.days_elapsed}
                props: dict[str, Any] = {k: {"number": v} for k, v in want.items()
                                         if have[k] is None or abs(have[k] - v) > 0.004}
                if r.current != (r.month == current):
                    props["Current"] = {"checkbox": r.month == current}
                title = row_title(r.category, r.month, self.title_style)
                if r.title != title:
                    props["Name"] = {"title": [{"type": "text", "text": {"content": title}}]}
                if props:
                    self.notion.update_page(r.id, props)
                    changed += 1
        return changed

    def ensure_formulas(self) -> None:
        """Keep the formula columns in line with config.yaml (warning thresholds)."""
        assert self.ds_id
        schema = self.notion.get_data_source(self.ds_id).get("properties", {})
        if schema and HIDE_PROP not in schema:
            self.notion.add_properties(self.ds_id, {HIDE_PROP: {"checkbox": {}}})
        update = {name: {"formula": {"expression": expr}} for name, expr in formulas(self.warning, self.card).items()
                  if (schema.get(name, {}).get("formula") or {}).get("expression") != expr}
        if update:
            self.notion.add_properties(self.ds_id, update)

    def run(self) -> str:
        self.load()
        self.ensure_formulas()
        self.ensure_rows()
        self.link_transactions()
        self.load()  # pick up the fresh Spent rollups
        self.update_numbers()
        self.load()
        return self.summary()

    def summary(self) -> str:
        current = month_key(self.today())
        lines = []
        for cat in self.categories():
            r = self.rows.get((cat, current))
            if not r:
                continue
            avail = r.base or 0
            frac = days_elapsed(current, self.today()) / days_in_month(current)
            lines.append(f"{cat}: ${r.spent:,.0f} of ${avail:,.0f} "
                         f"({status(r.spent, avail, frac, self.warning)})")
        return " · ".join(lines) or "No budgets for this month"


# Schema used by `budget-sync budgets setup` (relation/rollup/formulas added after).
BUDGETS_SCHEMA: dict[str, Any] = {
    "Name": {"title": {}},
    "Category": {"select": {}},
    "Month": {"rich_text": {}},
    "Base budget": {"number": {"format": "dollar"}},
    "Days in month": {"number": {}},
    "Days elapsed": {"number": {}},
    "Current": {"checkbox": {}},
    "Hide": {"checkbox": {}},
}


def setup_properties(transactions_data_source_id: str, warning: dict[str, Any] | None = None
                     ) -> list[dict[str, Any]]:
    """Property batches to add after creating the database, in dependency order."""
    f = formulas(warning)
    return [
        {REL_PROP: {"relation": {"data_source_id": transactions_data_source_id,
                                 "type": "dual_property",
                                 "dual_property": {"synced_property_name": LINK_PROP}}}},
        {"Spent": {"rollup": {"relation_property_name": REL_PROP,
                              "rollup_property_name": "Value", "function": "sum"}}},
        {"Available": {"formula": {"expression": f["Available"]}}},
        {"Left": {"formula": {"expression": f["Left"]}}},
        {k: {"formula": {"expression": v}} for k, v in f.items() if k.startswith("Card ")},
    ]


def iter_categories(cfg: dict[str, Any] | None) -> Iterable[str]:
    return ((cfg or {}).get("categories") or {}).keys()
