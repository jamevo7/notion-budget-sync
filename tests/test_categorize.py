from pathlib import Path

import pytest

from notion_budget.categorize import Categorizer, RuleError
from notion_budget.config import load_yaml_config


def f(**kw):
    base = {"merchant": "Some Shop", "name": "SOME SHOP #123", "account": "Plaid Checking ••0000",
            "plaid_category": "GENERAL_MERCHANDISE", "plaid_category_detailed":
                "GENERAL_MERCHANDISE_OTHER_GENERAL_MERCHANDISE",
            "flow": "Expense", "plaid_amount": 25.0}
    return {**base, **kw}


def test_rule_beats_plaid_category():
    c = Categorizer({"rules": [{"match": {"merchant_contains": "uber"}, "category": "Transport"}],
                     "plaid_primary_map": {"FOOD_AND_DRINK": "Eating Out"}})
    assert c.categorize(f(merchant="Uber Eats", plaid_category="FOOD_AND_DRINK")) == "Transport"


def test_merchant_contains_is_case_insensitive_and_checks_description():
    c = Categorizer({"rules": [{"match": {"merchant_contains": "NETFLIX"}, "category": "Subs"}]})
    assert c.categorize(f(merchant=None, name="netflix.com 866-579")) == "Subs"


def test_merchant_contains_list_any():
    c = Categorizer({"rules": [{"match": {"merchant_contains": ["lyft", "uber"]},
                                "category": "Transport"}]})
    assert c.categorize(f(merchant="Lyft")) == "Transport"
    assert c.categorize(f(merchant="Bolt")) == "Shopping"


def test_first_matching_rule_wins():
    c = Categorizer({"rules": [
        {"match": {"merchant_contains": "amazon", "amount_min": 100}, "category": "Big Purchase"},
        {"match": {"merchant_contains": "amazon"}, "category": "Shopping Online"},
    ]})
    assert c.categorize(f(merchant="Amazon", plaid_amount=250)) == "Big Purchase"
    assert c.categorize(f(merchant="Amazon", plaid_amount=20)) == "Shopping Online"


def test_all_conditions_must_match():
    c = Categorizer({"rules": [{"match": {"merchant_contains": "transfer", "flow": "income"},
                                "category": "Savings In"}]})
    assert c.categorize(f(merchant="Transfer", flow="Income")) == "Savings In"
    assert c.categorize(f(merchant="Transfer", flow="Expense")) == "Shopping"


def test_regex_account_amount_and_plaid_conditions():
    c = Categorizer({"rules": [
        {"match": {"merchant_regex": r"^sq \*"}, "category": "Square"},
        {"match": {"account_contains": "visa"}, "category": "Credit Card"},
        {"match": {"plaid_detailed": "food_and_drink_coffee"}, "category": "Coffee"},
        {"match": {"plaid_primary": ["RENT_AND_UTILITIES"], "amount_max": 50}, "category": "Small Bill"},
    ]})
    assert c.categorize(f(merchant="SQ *BLUE BOTTLE")) == "Square"
    assert c.categorize(f(account="Chase Visa ••1234")) == "Credit Card"
    assert c.categorize(f(plaid_category_detailed="FOOD_AND_DRINK_COFFEE")) == "Coffee"
    assert c.categorize(f(plaid_category="RENT_AND_UTILITIES", plaid_amount=-30)) == "Small Bill"
    assert c.categorize(f(plaid_category="RENT_AND_UTILITIES", plaid_amount=900)) == \
        "Bills & Utilities"


def test_detailed_map_beats_primary_map():
    c = Categorizer({"plaid_detailed_map": {"FOOD_AND_DRINK_GROCERIES": "Groceries"},
                     "plaid_primary_map": {"FOOD_AND_DRINK": "Eating Out"}})
    assert c.categorize(f(plaid_category="FOOD_AND_DRINK",
                          plaid_category_detailed="FOOD_AND_DRINK_GROCERIES")) == "Groceries"
    assert c.categorize(f(plaid_category="FOOD_AND_DRINK",
                          plaid_category_detailed="FOOD_AND_DRINK_RESTAURANT")) == "Eating Out"


def test_builtin_defaults_and_fallbacks():
    c = Categorizer({"default": "Misc"})
    assert c.categorize(f(plaid_category="FOOD_AND_DRINK")) == "Food & Drink"
    assert c.categorize(f(plaid_category="BRAND_NEW_THING")) == "Brand New Thing"
    assert c.categorize(f(plaid_category=None, plaid_category_detailed=None)) == "Misc"
    assert Categorizer().categorize(f(plaid_category=None, plaid_category_detailed=None)) == \
        "Uncategorized"


@pytest.mark.parametrize("rule,msg", [
    ({"match": {"merchant_contains": "x"}}, "needs a `category`"),
    ({"category": "X"}, "non-empty `match`"),
    ({"match": {"colour": "red"}, "category": "X"}, "unknown condition"),
    ({"match": {"merchant_regex": "("}, "category": "X"}, "bad merchant_regex"),
])
def test_invalid_rules(rule, msg):
    with pytest.raises(RuleError, match=msg):
        Categorizer({"rules": [rule]})


def test_shipped_config_yaml():
    cfg = load_yaml_config(Path(__file__).resolve().parent.parent / "config.yaml")
    c = Categorizer(cfg["categories"])
    assert c.categorize(f(merchant="Uber", plaid_category="TRANSPORTATION")) == "Transport"
    assert c.categorize(f(merchant="Uber Eats", plaid_category="FOOD_AND_DRINK")) == "Eating Out"
    assert c.categorize(f(merchant="Costco", plaid_category="GENERAL_MERCHANDISE")) == "Groceries"
    assert c.categorize(f(merchant="Costco", plaid_category="TRANSPORTATION",
                          plaid_category_detailed="TRANSPORTATION_GAS")) == "Transport"
    assert c.categorize(f(merchant="Shell", plaid_category="TRANSPORTATION",
                          plaid_category_detailed="TRANSPORTATION_GAS")) == "Transport"
    assert c.categorize(f(merchant="Lyft", plaid_category="TRANSPORTATION",
                          plaid_category_detailed="TRANSPORTATION_TAXIS_AND_RIDE_SHARES")) == "Transport"
    assert c.categorize(f(merchant=None, name="COSTCO WHSE #0423",
                          plaid_category="GENERAL_MERCHANDISE")) == "Groceries"
    assert c.categorize(f(merchant="Starbucks", plaid_category="FOOD_AND_DRINK")) == "Eating Out"
    assert c.categorize(f(merchant="Whole Foods", plaid_category="FOOD_AND_DRINK",
                          plaid_category_detailed="FOOD_AND_DRINK_GROCERIES")) == "Groceries"
    assert c.categorize(f(merchant="Acme", plaid_category="INCOME",
                          plaid_category_detailed="INCOME_SALARY", flow="Income")) == "Salary"
    assert c.categorize(f(merchant="Acme", plaid_category="INCOME",
                          plaid_category_detailed="INCOME_SOMETHING_NEW", flow="Income")) == "Other Income"
    # Merchant rules are expense-only: a paycheck from Uber is Salary, not Transport.
    assert c.categorize(f(merchant="Uber", plaid_category="INCOME",
                          plaid_category_detailed="INCOME_SALARY", flow="Income")) == "Salary"
    assert c.categorize(f(merchant="Discover", plaid_category="LOAN_PAYMENTS",
                          plaid_category_detailed="LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")) == "Card Payment"
    assert c.categorize(f(merchant="Venmo", plaid_category="TRANSFER_OUT",
                          plaid_category_detailed="TRANSFER_OUT_TRANSFER_OUT_FROM_APPS")) == "Payment Apps"


def test_shipped_config_merged_categories():
    cfg = load_yaml_config(Path(__file__).resolve().parent.parent / "config.yaml")
    c = Categorizer(cfg["categories"])
    assert c.categorize(f(merchant="DMV", plaid_category="GOVERNMENT_AND_NON_PROFIT",
                          plaid_category_detailed="GOVERNMENT_AND_NON_PROFIT_GOVERNMENT_DEPARTMENTS_AND_AGENCIES")) == "Health"
    assert c.categorize(f(merchant="DoorDash", plaid_category="FOOD_AND_DRINK")) == "Eating Out"


def test_shipped_config_coffee_and_apple():
    cfg = load_yaml_config(Path(__file__).resolve().parent.parent / "config.yaml")
    c = Categorizer(cfg["categories"])
    assert c.categorize(f(merchant="Blue Bottle", plaid_category="FOOD_AND_DRINK",
                          plaid_category_detailed="FOOD_AND_DRINK_COFFEE")) == "Eating Out"
    assert c.categorize(f(merchant="Apple", plaid_category="ENTERTAINMENT")) == "Bills & Subscriptions"
    assert c.categorize(f(merchant="Apple Store", plaid_category="GENERAL_MERCHANDISE")) == "Shopping"
    assert c.categorize(f(merchant="Applebee's", plaid_category="FOOD_AND_DRINK")) == "Eating Out"


def test_shipped_config_combined_buckets():
    cfg = load_yaml_config(Path(__file__).resolve().parent.parent / "config.yaml")
    c = Categorizer(cfg["categories"])
    for primary in ("PERSONAL_CARE", "MEDICAL"):
        assert c.categorize(f(merchant="X", plaid_category=primary)) == "Health"
    for primary in ("RENT_AND_UTILITIES", "BANK_FEES", "GENERAL_SERVICES"):
        assert c.categorize(f(merchant="X", plaid_category=primary)) == "Bills & Subscriptions"
    assert c.categorize(f(merchant="Netflix", plaid_category="ENTERTAINMENT")) == "Bills & Subscriptions"
    assert c.categorize(f(merchant="Home Depot", plaid_category="HOME_IMPROVEMENT")) == "Shopping"
    # Rent keeps its own category.
    assert c.categorize(f(merchant="Landlord", plaid_category="RENT_AND_UTILITIES",
                          plaid_category_detailed="RENT_AND_UTILITIES_RENT")) == "Rent"


def test_shipped_config_appfolio_is_rent():
    cfg = load_yaml_config(Path(__file__).resolve().parent.parent / "config.yaml")
    c = Categorizer(cfg["categories"])
    assert c.categorize(f(merchant="Appfolio", plaid_category="GENERAL_SERVICES")) == "Rent"
    assert c.categorize(f(merchant=None, name="APPFOLIO INC WEB PMTS",
                          plaid_category="RENT_AND_UTILITIES")) == "Rent"


def test_shipped_config_rideshare_is_transport():
    cfg = load_yaml_config(Path(__file__).resolve().parent.parent / "config.yaml")
    c = Categorizer(cfg["categories"])
    assert c.categorize(f(merchant="Lyft Ride",
                          plaid_category="PERSONAL_CARE")) == "Transport"
