"""Convert Plaid transactions into Notion page properties using the user's mapping."""

from __future__ import annotations

from typing import Any

# Fields a transaction can provide; keys usable in config.yaml `properties`.
FIELDS = {
    "transaction_id", "merchant", "name", "date", "authorized_date", "amount", "currency",
    "account", "account_type", "institution", "category", "plaid_category",
    "plaid_category_detailed", "pending", "flow", "payment_channel",
}

WRITABLE_TYPES = {
    "title", "rich_text", "number", "date", "select", "multi_select",
    "status", "checkbox", "url", "email", "phone_number",
}

ID_PROPERTY_TYPES = {"rich_text", "title"}

MAX_TEXT = 2000  # Notion's per-rich-text-object limit
MAX_OPTION = 100  # Notion's select option name limit


class MappingError(ValueError):
    pass


def account_label(account: dict[str, Any] | None) -> str | None:
    if not account:
        return None
    name = account.get("name") or account.get("official_name") or "Account"
    mask = account.get("mask")
    return f"{name} ••{mask}" if mask else name


def transaction_fields(
    txn: dict[str, Any],
    *,
    accounts: dict[str, dict[str, Any]],
    institution: str | None,
    amount_sign: str = "expense_positive",
    date_source: str = "posted",
) -> dict[str, Any]:
    """Flatten a Plaid transaction into the field names users map in config.yaml.

    `category` is filled in later by the Categorizer.
    """
    if amount_sign not in ("expense_positive", "income_positive"):
        raise MappingError("amount_sign must be 'expense_positive' or 'income_positive'")
    plaid_amount = float(txn.get("amount") or 0)  # Plaid: positive = money out
    amount = plaid_amount if amount_sign == "expense_positive" else -plaid_amount
    pfc = txn.get("personal_finance_category") or {}
    account = accounts.get(txn.get("account_id") or "")

    date = txn.get("date")
    if date_source == "authorized":
        date = txn.get("authorized_date") or date

    return {
        "transaction_id": txn["transaction_id"],
        "merchant": txn.get("merchant_name") or txn.get("name") or "Unknown",
        "name": txn.get("name") or txn.get("original_description"),
        "date": date,
        "authorized_date": txn.get("authorized_date"),
        "amount": round(amount, 2),
        "plaid_amount": plaid_amount,
        "currency": txn.get("iso_currency_code") or txn.get("unofficial_currency_code"),
        "account": account_label(account),
        "account_type": (account or {}).get("type"),
        "institution": institution,
        "plaid_category": pfc.get("primary"),
        "plaid_category_detailed": pfc.get("detailed"),
        "pending": bool(txn.get("pending")),
        "flow": "Income" if plaid_amount < 0 else "Expense",
        "payment_channel": txn.get("payment_channel"),
        "category": None,
    }


def _option_name(value: Any) -> str:
    # Notion select/multi-select option names cannot contain commas.
    return str(value).replace(",", " ").strip()[:MAX_OPTION]


def encode_value(prop_type: str, value: Any, *, field: str = "") -> dict[str, Any] | None:
    """Encode a Python value as a Notion property value for the given property type.

    Returns None when the value should not be written (missing / incompatible).
    """
    if field == "pending" and prop_type in ("select", "status", "rich_text", "title",
                                            "multi_select"):
        value = "Pending" if value else "Posted"
    if value is None or value == "":
        if prop_type == "checkbox":
            return {"checkbox": False}
        if prop_type in ("rich_text", "title"):
            return {prop_type: []}
        if prop_type in ("number", "date", "select", "status", "url", "email", "phone_number"):
            return {prop_type: None}
        if prop_type == "multi_select":
            return {"multi_select": []}
        return None

    if prop_type in ("title", "rich_text"):
        return {prop_type: [{"type": "text", "text": {"content": str(value)[:MAX_TEXT]}}]}
    if prop_type == "number":
        try:
            return {"number": float(value)}
        except (TypeError, ValueError):
            return None
    if prop_type == "date":
        return {"date": {"start": str(value)}}
    if prop_type in ("select", "status"):
        return {prop_type: {"name": _option_name(value)}}
    if prop_type == "multi_select":
        values = value if isinstance(value, (list, tuple)) else [value]
        return {"multi_select": [{"name": _option_name(v)} for v in values if v]}
    if prop_type == "checkbox":
        if isinstance(value, str):
            return {"checkbox": value.strip().lower() in ("true", "yes", "1", "pending")}
        return {"checkbox": bool(value)}
    if prop_type in ("url", "email", "phone_number"):
        return {prop_type: str(value)}
    return None


def validate_mapping(mapping: dict[str, str | None], schema: dict[str, Any]) -> list[str]:
    """Check config.yaml `properties` against the Notion data source schema."""
    errors: list[str] = []
    for field, prop in mapping.items():
        if prop is None:
            continue
        if field not in FIELDS:
            errors.append(f"Unknown field `{field}` in properties (valid: {', '.join(sorted(FIELDS))})")
            continue
        if prop not in schema:
            errors.append(f"Notion property `{prop}` (for `{field}`) does not exist in the database")
            continue
        ptype = schema[prop].get("type")
        if ptype not in WRITABLE_TYPES:
            errors.append(f"Notion property `{prop}` is a `{ptype}` property, which can't be written")

    tid = mapping.get("transaction_id")
    if not tid:
        errors.append("`transaction_id` must be mapped to a Text property (needed to avoid duplicates)")
    elif tid in schema and schema[tid].get("type") not in ID_PROPERTY_TYPES:
        errors.append(f"`transaction_id` property `{tid}` must be a Text property, "
                      f"not `{schema[tid].get('type')}`")

    used = [p for p in mapping.values() if p]
    dupes = {p for p in used if used.count(p) > 1}
    if dupes:
        errors.append(f"Notion properties mapped more than once: {', '.join(sorted(dupes))}")
    return errors


def build_properties(
    fields: dict[str, Any],
    mapping: dict[str, str | None],
    schema: dict[str, Any],
    *,
    skip: set[str] | frozenset[str] = frozenset(),
) -> dict[str, Any]:
    props: dict[str, Any] = {}
    for field, prop in mapping.items():
        if not prop or prop in skip or prop not in schema:
            continue
        encoded = encode_value(schema[prop]["type"], fields.get(field), field=field)
        if encoded is not None:
            props[prop] = encoded
    return props


def plain_text(page: dict[str, Any], prop: str) -> str | None:
    """Read the plain text of a title/rich_text property from a page object."""
    value = (page.get("properties") or {}).get(prop)
    if not value:
        return None
    parts = value.get(value.get("type", ""), []) or []
    text = "".join(p.get("plain_text") or (p.get("text") or {}).get("content", "")
                   for p in parts)
    return text or None
