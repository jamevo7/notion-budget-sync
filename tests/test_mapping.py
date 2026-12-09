import pytest

from notion_budget.mapping import (MappingError, account_label, build_properties, encode_value,
                                   plain_text, transaction_fields, validate_mapping)

from .fakes import ACCOUNTS, MAPPING, SCHEMA, txn

ACCTS = {a["account_id"]: a for a in ACCOUNTS}


def fields(t, **kw):
    return transaction_fields(t, accounts=ACCTS, institution="First Platypus Bank", **kw)


class TestTransactionFields:
    def test_basic_fields(self):
        f = fields(txn("t1"))
        assert f["transaction_id"] == "t1"
        assert f["merchant"] == "Uber"
        assert f["name"] == "Uber 063015 SF**POOL**"
        assert f["date"] == "2026-11-20"
        assert f["amount"] == 5.4
        assert f["currency"] == "USD"
        assert f["account"] == "Plaid Checking ••0000"
        assert f["account_type"] == "depository"
        assert f["institution"] == "First Platypus Bank"
        assert f["plaid_category"] == "TRANSPORTATION"
        assert f["plaid_category_detailed"] == "TRANSPORTATION_TAXIS_AND_RIDE_SHARES"
        assert f["pending"] is False
        assert f["flow"] == "Expense"

    def test_merchant_falls_back_to_name(self):
        assert fields(txn("t1", merchant=None, name="ACH DEPOSIT"))["merchant"] == "ACH DEPOSIT"

    def test_income_flow_and_sign(self):
        t = txn("t1", amount=-1500.0)
        assert fields(t)["flow"] == "Income"
        assert fields(t)["amount"] == -1500.0
        assert fields(t, amount_sign="income_positive")["amount"] == 1500.0
        assert fields(txn("t2", amount=20), amount_sign="income_positive")["amount"] == -20.0

    def test_bad_amount_sign(self):
        with pytest.raises(MappingError):
            fields(txn("t1"), amount_sign="whatever")

    def test_authorized_date_source(self):
        t = txn("t1")
        t["authorized_date"] = "2026-11-18"
        assert fields(t, date_source="authorized")["date"] == "2026-11-18"
        assert fields(t)["date"] == "2026-11-20"

    def test_unknown_account(self):
        t = txn("t1")
        t["account_id"] = "nope"
        assert fields(t)["account"] is None

    def test_account_label_without_mask(self):
        assert account_label({"name": "Savings"}) == "Savings"


class TestEncodeValue:
    @pytest.mark.parametrize("ptype,value,expected", [
        ("title", "Uber", {"title": [{"type": "text", "text": {"content": "Uber"}}]}),
        ("rich_text", "x", {"rich_text": [{"type": "text", "text": {"content": "x"}}]}),
        ("number", 5.4, {"number": 5.4}),
        ("number", "12", {"number": 12.0}),
        ("date", "2026-11-20", {"date": {"start": "2026-11-20"}}),
        ("select", "Food & Drink", {"select": {"name": "Food & Drink"}}),
        ("status", "Done", {"status": {"name": "Done"}}),
        ("multi_select", "A", {"multi_select": [{"name": "A"}]}),
        ("checkbox", True, {"checkbox": True}),
        ("url", "https://x", {"url": "https://x"}),
    ])
    def test_types(self, ptype, value, expected):
        assert encode_value(ptype, value) == expected

    def test_select_strips_commas(self):
        assert encode_value("select", "Plaid Checking, Joint") == \
            {"select": {"name": "Plaid Checking  Joint"}}

    def test_long_text_truncated(self):
        out = encode_value("rich_text", "x" * 5000)
        assert len(out["rich_text"][0]["text"]["content"]) == 2000

    @pytest.mark.parametrize("ptype,expected", [
        ("checkbox", {"checkbox": True}),
        ("select", {"select": {"name": "Pending"}}),
        ("status", {"status": {"name": "Pending"}}),
        ("rich_text", {"rich_text": [{"type": "text", "text": {"content": "Pending"}}]}),
    ])
    def test_pending_true(self, ptype, expected):
        assert encode_value(ptype, True, field="pending") == expected

    def test_pending_false_as_select_is_posted(self):
        assert encode_value("select", False, field="pending") == {"select": {"name": "Posted"}}
        assert encode_value("checkbox", False, field="pending") == {"checkbox": False}

    def test_empty_values_clear(self):
        assert encode_value("select", None) == {"select": None}
        assert encode_value("rich_text", None) == {"rich_text": []}
        assert encode_value("number", None) == {"number": None}
        assert encode_value("multi_select", None) == {"multi_select": []}

    def test_unsupported_and_bad_values(self):
        assert encode_value("formula", "x") is None
        assert encode_value("number", "abc") is None


class TestValidateMapping:
    def test_default_mapping_ok(self):
        assert validate_mapping(MAPPING, SCHEMA) == []

    def test_missing_property(self):
        errors = validate_mapping({**MAPPING, "currency": "Currency"}, SCHEMA)
        assert any("`Currency`" in e for e in errors)

    def test_unknown_field(self):
        assert any("Unknown field `colour`" in e
                   for e in validate_mapping({**MAPPING, "colour": "Name"}, SCHEMA))

    def test_transaction_id_required(self):
        m = {k: v for k, v in MAPPING.items() if k != "transaction_id"}
        assert any("transaction_id" in e for e in validate_mapping(m, SCHEMA))

    def test_transaction_id_must_be_text(self):
        errors = validate_mapping({**MAPPING, "transaction_id": "Amount"}, {
            **SCHEMA})
        assert any("must be a Text property" in e for e in errors)

    def test_read_only_property(self):
        schema = {**SCHEMA, "Total": {"type": "formula"}}
        errors = validate_mapping({**MAPPING, "currency": "Total"}, schema)
        assert any("can't be written" in e for e in errors)

    def test_property_mapped_twice(self):
        errors = validate_mapping({**MAPPING, "name": "Name"}, SCHEMA)
        assert any("more than once" in e for e in errors)

    def test_null_entries_ignored(self):
        assert validate_mapping({**MAPPING, "currency": None}, SCHEMA) == []


class TestBuildProperties:
    def test_custom_template_names(self):
        """Any property names / types work — e.g. a template using Status and Text."""
        schema = {
            "Expense": {"type": "title"},
            "When": {"type": "date"},
            "Cost": {"type": "number"},
            "Bucket": {"type": "multi_select"},
            "State": {"type": "status"},
            "Plaid ID": {"type": "rich_text"},
        }
        mapping = {"merchant": "Expense", "date": "When", "amount": "Cost",
                   "category": "Bucket", "pending": "State", "transaction_id": "Plaid ID"}
        f = fields(txn("t9", pending=True))
        f["category"] = "Transport"
        props = build_properties(f, mapping, schema)
        assert props == {
            "Expense": {"title": [{"type": "text", "text": {"content": "Uber"}}]},
            "When": {"date": {"start": "2026-11-20"}},
            "Cost": {"number": 5.4},
            "Bucket": {"multi_select": [{"name": "Transport"}]},
            "State": {"status": {"name": "Pending"}},
            "Plaid ID": {"rich_text": [{"type": "text", "text": {"content": "t9"}}]},
        }

    def test_full_default_mapping(self):
        f = fields(txn("t1"))
        f["category"] = "Transport"
        props = build_properties(f, MAPPING, SCHEMA)
        assert set(props) == set(MAPPING.values())
        assert props["Account"] == {"select": {"name": "Plaid Checking ••0000"}}
        assert props["Pending"] == {"checkbox": False}
        assert props["Type"] == {"select": {"name": "Expense"}}

    def test_skip(self):
        f = fields(txn("t1"))
        props = build_properties(f, MAPPING, SCHEMA, skip={"Category"})
        assert "Category" not in props and "Name" in props


def test_plain_text():
    page = {"properties": {"Transaction ID": {"type": "rich_text", "rich_text": [
        {"plain_text": "ab"}, {"plain_text": "c"}]}}}
    assert plain_text(page, "Transaction ID") == "abc"
    assert plain_text(page, "Missing") is None
    assert plain_text({"properties": {"X": {"type": "rich_text", "rich_text": []}}}, "X") is None


def test_missing_columns_only_adds_absent_non_title_columns():
    from notion_budget.cli import missing_columns
    schema = {"Name": {"type": "title"}, "Amount": {"type": "number"}}
    new = missing_columns(MAPPING, schema)
    assert "Name" not in new and "Amount" not in new
    assert new["Transaction ID"] == {"rich_text": {}}
    assert new["Pending"] == {"checkbox": {}}
    assert new["Date"] == {"date": {}}
    assert set(new) == set(MAPPING.values()) - {"Name", "Amount"}
