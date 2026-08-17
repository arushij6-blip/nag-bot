"""Unit tests for the deterministic SMS transaction parser.

Sample SMS strings are modeled on real Indian bank / UPI notification formats
(ICICI, HDFC, SBI, Axis, Kotak, generic UPI). No real account data is used.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from spend_agent.sms.parser import (  # noqa: E402
    is_transaction_candidate,
    parse_transaction,
    validate_transaction,
    parse_generic,
    extract_amount,
    extract_timestamp,
)


# --------------------------------------------------------------------------
# Positive transaction samples
# --------------------------------------------------------------------------
DEBIT_SAMPLES = [
    # ICICI UPI debit
    (
        "ICICI Bank Acct XX123 debited for Rs 1,299.00 on 17-Aug-26; Swiggy "
        "credited. UPI:123456789012. Call 18002662 for dispute.",
        {"amount": 1299.0, "currency": "INR", "transaction_type": "debit",
         "bank": "ICICI", "transaction_reference": "123456789012"},
    ),
    # HDFC UPI sent
    (
        "Sent Rs.1299.00 From HDFC Bank A/C x1234 To SWIGGY On 17/08/26 "
        "Ref 123456789012 Not You? Call 18002586161",
        {"amount": 1299.0, "currency": "INR", "transaction_type": "debit",
         "bank": "HDFC", "account_last_four": "1234"},
    ),
    # HDFC card spend
    (
        "Spent Rs.450 On HDFC Bank Card 5678 At UBER On 2026-08-17:20:41:00. "
        "Avl Limit Rs 50000.",
        {"amount": 450.0, "currency": "INR", "transaction_type": "debit",
         "bank": "HDFC", "card_last_four": "5678"},
    ),
    # SBI debit
    (
        "Dear SBI User, your A/c X1234 debited by Rs.2500.0 on 17Aug26 "
        "transfer to AMAZON Ref No 987654321098. If not done, click sbi.co.in",
        {"amount": 2500.0, "currency": "INR", "transaction_type": "debit",
         "bank": "SBI", "transaction_reference": "987654321098"},
    ),
    # Axis debit
    (
        "Debit INR 799.00 A/c no. XX1234 17-08-26 20:41:00 ZOMATO "
        "UPI/P2M/123456789012. Not you? SMS BLOCK to 91XXXX. -Axis Bank",
        {"amount": 799.0, "currency": "INR", "transaction_type": "debit",
         "bank": "AXIS"},
    ),
    # Rupee symbol
    (
        "Your a/c XX9999 is debited by ₹150 at BLINKIT on 16-08-26. "
        "UPI Ref 555666777888. -Kotak",
        {"amount": 150.0, "currency": "INR", "transaction_type": "debit",
         "bank": "KOTAK", "transaction_reference": "555666777888"},
    ),
    # Generic UPI VPA merchant
    (
        "Rs.60.00 debited from a/c XX1234 to swiggy@icici on 17-08-26. "
        "UPI Ref 123123123123",
        {"amount": 60.0, "currency": "INR", "transaction_type": "debit"},
    ),
]

CREDIT_SAMPLES = [
    (
        "Dear Customer, Your a/c no. XX1234 is credited by Rs.50000.00 on "
        "01-08-26 by salary. Ref 111222333444 -SBI",
        {"amount": 50000.0, "currency": "INR", "transaction_type": "credit",
         "bank": "SBI"},
    ),
    (
        "INR 250.00 credited to your ICICI Bank Account XX123 on 10-Aug-26. "
        "UPI:444555666777. Received from JOHN.",
        {"amount": 250.0, "currency": "INR", "transaction_type": "credit",
         "bank": "ICICI"},
    ),
]


# --------------------------------------------------------------------------
# Negative samples (must NOT be classified as transactions)
# --------------------------------------------------------------------------
NON_TRANSACTION_SAMPLES = [
    "123456 is your OTP for txn of Rs 1299 at Amazon. Do not share it with anyone.",
    "Get 10% cashback up to Rs 500 when you spend Rs 5000 on your HDFC card. Apply now!",
    "Reminder: Your credit card bill of Rs 12,340 is due on 25-Aug-26. Pay now.",
    "Avl Bal in A/c XX1234 is Rs 45,000.00 as on 17-Aug-26.",
    "Rs 999 will be debited from your account for Netflix on 20-Aug-26 via e-mandate.",
    "Hi! Just checking in. Are we still on for dinner tonight?",
    "Your parcel has been delivered. Rate your experience.",
]


@pytest.mark.parametrize("text,expected", DEBIT_SAMPLES + CREDIT_SAMPLES)
def test_transactions_are_detected_and_parsed(text, expected):
    assert is_transaction_candidate(text) is True
    tx = parse_transaction(text)
    assert tx is not None, f"expected a parse for: {text}"
    for field, value in expected.items():
        assert getattr(tx, field) == value, (
            f"{field}: expected {value!r}, got {getattr(tx, field)!r}\nSMS: {text}"
        )


@pytest.mark.parametrize("text", NON_TRANSACTION_SAMPLES)
def test_non_transactions_are_rejected(text):
    assert is_transaction_candidate(text) is False, f"should not be a candidate: {text}"
    assert parse_transaction(text) is None


def test_amount_with_commas_and_paise():
    amt, cur = extract_amount("debited for Rs 1,23,456.78")
    assert amt == 123456.78
    assert cur == "INR"


def test_amount_without_currency_is_not_trusted():
    # A bare number with no currency anchor should not be picked up as amount.
    amt, cur = extract_amount("your order 4567 has shipped")
    assert amt is None
    assert cur is None


def test_type_uses_first_action_keyword():
    # "debited ... credited" -> debit wins because it appears first.
    tx = parse_generic("A/c XX1 debited Rs 100; merchant credited. -Bank")
    assert tx.transaction_type == "debit"


def test_card_vs_account_distinction():
    tx = parse_generic("Spent Rs 100 on Card 4321 at Cafe on 01-08-26")
    assert tx.card_last_four == "4321"
    assert tx.account_last_four is None


def test_validate_rejects_zero_amount():
    tx = parse_generic("Rs 0 debited")
    assert validate_transaction(tx) is False


def test_timestamp_parsing_iso_with_time():
    ts = extract_timestamp("on 2026-08-17:20:41:00 at merchant")
    assert ts is not None
    assert ts.startswith("2026-08-17T20:41:00")
    assert "+05:30" in ts


def test_timestamp_parsing_dd_mon_yy():
    ts = extract_timestamp("on 17-Aug-26 at merchant")
    assert ts is not None
    assert ts.startswith("2026-08-17")


def test_missing_fields_tracked():
    tx = parse_transaction("Rs.60.00 debited from a/c XX1234 on 17-08-26.")
    assert tx is not None
    # No merchant / reference in this one — should be flagged as missing.
    assert "merchant" in tx.missing or tx.merchant is None


def test_to_dict_shape():
    tx = parse_transaction(DEBIT_SAMPLES[0][0])
    d = tx.to_dict()
    assert set(["amount", "currency", "transaction_type", "merchant", "bank",
                "card_last_four", "account_last_four", "timestamp",
                "transaction_reference", "raw_sms"]).issubset(d.keys())
    assert "missing" not in d
