"""Turn a Plaid transaction into a budget category.

Order: user rules (first match wins) → plaid_detailed_map → plaid_primary_map
(user values over built-in defaults) → title-cased Plaid category → default.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Friendly names for Plaid's personal_finance_category.primary values.
DEFAULT_PRIMARY_MAP: dict[str, str] = {
    "INCOME": "Income",
    "TRANSFER_IN": "Transfer",
    "TRANSFER_OUT": "Transfer",
    "LOAN_PAYMENTS": "Loan Payments",
    "LOAN_DISBURSEMENTS": "Loan",
    "BANK_FEES": "Fees",
    "ENTERTAINMENT": "Entertainment",
    "FOOD_AND_DRINK": "Food & Drink",
    "GENERAL_MERCHANDISE": "Shopping",
    "HOME_IMPROVEMENT": "Home",
    "MEDICAL": "Health",
    "PERSONAL_CARE": "Personal Care",
    "GENERAL_SERVICES": "Services",
    "GOVERNMENT_AND_NON_PROFIT": "Government & Charity",
    "TRANSPORTATION": "Transport",
    "TRAVEL": "Travel",
    "RENT_AND_UTILITIES": "Bills & Utilities",
    "OTHER": "Other",
}

_KNOWN_CONDITIONS = {
    "merchant_contains", "merchant_regex", "account_contains",
    "plaid_primary", "plaid_detailed", "flow", "amount_min", "amount_max",
}


class RuleError(ValueError):
    pass


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return [str(value)]


@dataclass
class Rule:
    category: str
    conditions: dict[str, Any]
    regexes: list[re.Pattern[str]]

    @classmethod
    def from_config(cls, raw: dict[str, Any], index: int) -> "Rule":
        if not isinstance(raw, dict) or "category" not in raw:
            raise RuleError(f"categories.rules[{index}] needs a `category`")
        match = raw.get("match") or {}
        if not isinstance(match, dict) or not match:
            raise RuleError(f"categories.rules[{index}] needs a non-empty `match`")
        unknown = set(match) - _KNOWN_CONDITIONS
        if unknown:
            raise RuleError(f"categories.rules[{index}] has unknown condition(s): "
                            f"{', '.join(sorted(unknown))}")
        try:
            regexes = [re.compile(p, re.IGNORECASE) for p in _as_list(match.get("merchant_regex"))]
        except re.error as exc:
            raise RuleError(f"categories.rules[{index}] bad merchant_regex: {exc}") from exc
        return cls(category=str(raw["category"]), conditions=match, regexes=regexes)

    def matches(self, f: dict[str, Any]) -> bool:
        c = self.conditions
        haystacks = [s.lower() for s in (f.get("merchant"), f.get("name")) if s]

        if "merchant_contains" in c:
            needles = [n.lower() for n in _as_list(c["merchant_contains"])]
            if not any(n in h for n in needles for h in haystacks):
                return False
        if self.regexes:
            if not any(r.search(h) for r in self.regexes
                       for h in (f.get("merchant") or "", f.get("name") or "")):
                return False
        if "account_contains" in c:
            account = (f.get("account") or "").lower()
            if not any(n.lower() in account for n in _as_list(c["account_contains"])):
                return False
        if "plaid_primary" in c:
            if (f.get("plaid_category") or "").upper() not in \
                    {v.upper() for v in _as_list(c["plaid_primary"])}:
                return False
        if "plaid_detailed" in c:
            if (f.get("plaid_category_detailed") or "").upper() not in \
                    {v.upper() for v in _as_list(c["plaid_detailed"])}:
                return False
        if "flow" in c:
            if (f.get("flow") or "").lower() not in {v.lower() for v in _as_list(c["flow"])}:
                return False
        amount = abs(float(f.get("plaid_amount") or 0))
        if "amount_min" in c and amount < float(c["amount_min"]):
            return False
        if "amount_max" in c and amount > float(c["amount_max"]):
            return False
        return True


class Categorizer:
    def __init__(self, config: dict[str, Any] | None = None):
        config = config or {}
        self.default = str(config.get("default") or "Uncategorized")
        self.rules = [Rule.from_config(r, i) for i, r in enumerate(config.get("rules") or [])]
        self.detailed_map = {k.upper(): str(v)
                             for k, v in (config.get("plaid_detailed_map") or {}).items()}
        self.primary_map = {**DEFAULT_PRIMARY_MAP,
                            **{k.upper(): str(v)
                               for k, v in (config.get("plaid_primary_map") or {}).items()}}

    def categorize(self, fields: dict[str, Any]) -> str:
        for rule in self.rules:
            if rule.matches(fields):
                return rule.category
        detailed = (fields.get("plaid_category_detailed") or "").upper()
        if detailed in self.detailed_map:
            return self.detailed_map[detailed]
        primary = (fields.get("plaid_category") or "").upper()
        if primary in self.primary_map:
            return self.primary_map[primary]
        if primary:
            return primary.replace("_", " ").title()
        return self.default
