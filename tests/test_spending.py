from datetime import date, datetime, timezone

from notion_budget.spending import SUMMARY_PREFIX, month_totals, summary_text, tab_name


def page(value, month):
    return {"properties": {"Value": {"type": "formula", "formula": {"type": "number", "number": value}},
                           "Month": {"type": "formula", "formula": {"type": "string", "string": month}}}}


def test_month_totals_sums_value_per_month_and_skips_blanks():
    pages = [page(10, "2026-11"), page(5.5, "2026-11"), page(0, "2026-11"),
             page(20, "2026-10"), page(None, "2026-10"), page(3, None)]
    assert month_totals(pages) == {"2026-11": 15.5, "2026-10": 20}


def test_summary_text_this_month_last_month_and_average():
    totals = {"2026-12": 120, "2026-11": 3000, "2026-10": 2000, "2026-01": 1000}
    text = summary_text(totals, date(2026, 12, 1), datetime(2026, 12, 1, 20, tzinfo=timezone.utc))
    first, earlier, avg, updated = text.split("\n")
    assert first.startswith(SUMMARY_PREFIX)
    assert "(Dec 2026): $120 so far" in first and "Last month (Nov 2026): $3,000" in first
    assert earlier == "Earlier: Oct $2,000 · Jan 2026 $1,000"
    # The month in progress is left out of the average.
    assert avg == "Past 3 full month(s): $6,000 total · $2,000 average per month"
    assert updated.startswith("Updated ")


def test_summary_text_with_no_spending():
    text = summary_text({}, date(2026, 12, 1), datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert "$0 so far" in text and "Earlier" not in text


def test_tab_name():
    assert tab_name("2026-11", {"2026-11": 5691.6}) == "Nov 2026 · $5,692"
    assert tab_name("2026-02", {}) == "Feb 2026 · $0"
