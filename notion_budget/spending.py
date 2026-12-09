"""Monthly spending totals, written into a callout on the dashboard.

Totals are read back from Notion (not from Plaid) so they include your manual
edits: recategorised rows, manual entries, and fronted purchases (the `Value`
formula already counts only your share). Only rows whose `Flow` formula says
"Spending" are counted, so transfers, card payments and income are left out.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any, Iterable

from .balances import money

SUMMARY_PREFIX = "Spent this month"


def _month_label(key: str, with_year: bool = False) -> str:
    y, m = (int(x) for x in key.split("-"))
    return date(y, m, 1).strftime("%b %Y" if with_year else "%b")


def _prev_month(key: str) -> str:
    y, m = (int(x) for x in key.split("-"))
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"


def month_totals(pages: Iterable[dict[str, Any]], value_prop: str = "Value",
                 month_prop: str = "Month") -> dict[str, float]:
    """Sum the Value formula per Month formula ("YYYY-MM") across Notion pages."""
    totals: dict[str, float] = defaultdict(float)
    for page in pages:
        props = page.get("properties", {})
        value = (props.get(value_prop, {}).get("formula") or {}).get("number")
        month = (props.get(month_prop, {}).get("formula") or {}).get("string")
        if value is None or not month:
            continue
        totals[month] += float(value)
    return dict(totals)


def summary_text(totals: dict[str, float], today: date, updated: datetime) -> str:
    this = f"{today.year}-{today.month:02d}"
    months = [this]
    for _ in range(11):
        months.append(_prev_month(months[-1]))
    last = months[1]

    line1 = (f"{SUMMARY_PREFIX} ({_month_label(this, True)}): {money(totals.get(this, 0))} so far"
             f" · Last month ({_month_label(last, True)}): {money(totals.get(last, 0))}")
    history = [f"{_month_label(m, m[5:] == '01' or m == months[-1])} {money(totals.get(m, 0))}"
               for m in months[2:] if m in totals]
    lines = [line1]
    if history:
        lines.append("Earlier: " + " · ".join(history))
    complete = [totals[m] for m in months[1:] if m in totals]  # skip the month in progress
    if complete:
        lines.append(f"Past {len(complete)} full month(s): {money(sum(complete))} total"
                     f" · {money(sum(complete) / len(complete))} average per month")
    stamp = updated.astimezone().strftime("%b %-d, %-I:%M%p").replace("AM", "am").replace("PM", "pm")
    lines.append(f"Updated {stamp}. Fronted purchases count only your share.")
    return "\n".join(lines)


def tab_name(month: str, totals: dict[str, float]) -> str:
    """Tab label for a month view, e.g. "Nov 2026 · $5,692"."""
    return f"{_month_label(month, True)} · {money(totals.get(month, 0))}"
