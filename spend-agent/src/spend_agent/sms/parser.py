"""Deterministic transaction parser for bank / UPI SMS messages.

Phase 1 scope: turn a raw SMS string into a structured transaction using
regex + rules only. No LLM. Designed so that bank-specific parsers can be
registered later without touching the generic path.

Pipeline (see module `pipeline` for the wired-together version):

    is_transaction_candidate(text)   -> bool   cheap gate
    parse_transaction(text)          -> ParsedTransaction | None
    validate_transaction(parsed)     -> bool

The generic parser handles the common Indian bank / UPI shapes. When a bank
needs special handling, register a callable in ``BANK_PARSERS`` keyed by a
bank code; the generic parser result is passed in so the bank parser only has
to override what it knows better.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Callable, Optional

# India Standard Time. Bank SMS timestamps are local and rarely carry an
# offset, so we attach IST rather than guessing UTC.
IST = timezone(timedelta(hours=5, minutes=30))


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------
@dataclass
class ParsedTransaction:
    amount: Optional[float] = None
    currency: Optional[str] = None
    transaction_type: Optional[str] = None  # "debit" | "credit"
    merchant: Optional[str] = None
    bank: Optional[str] = None
    card_last_four: Optional[str] = None
    account_last_four: Optional[str] = None
    timestamp: Optional[str] = None  # ISO-8601 string
    transaction_reference: Optional[str] = None
    raw_sms: Optional[str] = None
    # Which parser produced this, useful for debugging / future tuning.
    parser: str = "generic"
    # Fields we could not extract; helps decide whether to escalate to an LLM.
    missing: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("missing", None)
        return d


# --------------------------------------------------------------------------
# Keyword vocabularies
# --------------------------------------------------------------------------
DEBIT_KEYWORDS = (
    "debited",
    "debit",
    "spent",
    "purchase",
    "paid",
    "withdrawn",
    "withdrawal",
    "sent",
    "transfer to",
    "transferred to",
    "deducted",
)
CREDIT_KEYWORDS = (
    "credited",
    "credit",
    "received",
    "deposited",
    "refund",
    "refunded",
)

# Any of these present => the message *mentions* money moving.
ACTION_KEYWORDS = DEBIT_KEYWORDS + CREDIT_KEYWORDS + ("transaction", "txn", "upi")

# If any of these appear the message is almost certainly NOT a completed
# transaction (OTP, promo, autopay reminder, balance enquiry, etc.).
NEGATIVE_KEYWORDS = (
    "otp",
    "one time password",
    "one-time password",
    "do not share",
    "never share",
    "will be debited",
    "will be deducted",
    "is due",
    "due on",
    "reminder",
    "cashback",
    "cash back",
    "discount",
    "% off",
    "offer",
    "reward point",
    "win ",
    "apply now",
    "click here",
    "activate",
    "e-mandate",
    "emandate",
    "mandate",
    "requesting",
    "has requested",
    "collect request",
    "avl bal",  # bare balance enquiry — only excluded if no action verb (handled below)
)

CURRENCY_MAP = {
    "inr": "INR",
    "rs": "INR",
    "rs.": "INR",
    "₹": "INR",
    "usd": "USD",
    "$": "USD",
}

KNOWN_BANKS = {
    "ICICI": ("icici",),
    "HDFC": ("hdfc",),
    "SBI": ("sbi", "state bank"),
    "AXIS": ("axis",),
    "KOTAK": ("kotak",),
    "YES": ("yes bank",),
    "IDFC": ("idfc",),
    "PNB": ("pnb", "punjab national"),
    "BOB": ("bank of baroda", "bob"),
    "INDUSIND": ("indusind",),
    "CANARA": ("canara",),
    "RBL": ("rbl",),
    "AU": ("au small", "au bank"),
    "FEDERAL": ("federal bank",),
}


# --------------------------------------------------------------------------
# Regexes (compiled once)
# --------------------------------------------------------------------------
# Amount: an optional currency token immediately before a number, OR a bare
# number we only trust when a currency token is nearby. We first try the
# currency-prefixed form because it is unambiguous.
# The first alternative requires at least one comma group so it only matches
# genuinely grouped amounts (1,23,456.78); otherwise a plain "2500.00" would
# be truncated to "250" by the 3-digit lead. Bare amounts use the second alt.
_AMOUNT_NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"
_AMOUNT_WITH_CUR = re.compile(
    rf"(?P<cur>INR|Rs\.?|₹|USD|\$)\s*(?P<amt>{_AMOUNT_NUM})",
    re.IGNORECASE,
)
# Number followed by a trailing currency word: "1299 INR".
_AMOUNT_CUR_SUFFIX = re.compile(
    rf"(?P<amt>{_AMOUNT_NUM})\s*(?P<cur>INR|Rs\.?|₹)",
    re.IGNORECASE,
)

# Last-four of a card / account. We capture the label so we can tell card vs
# account apart. Masks look like XX1234, x1234, XXXXXX1234, ****1234, ...1234.
_LAST_FOUR = re.compile(
    r"(?P<label>a/?c(?:count)?(?:\s*(?:no\.?|number))?|acct|card|ending(?:\s*in)?|xx+|no\.?)"
    r"[\s:.\-]*"
    r"(?:x+|\*+|\d)*?"          # optional mask characters
    r"(?P<digits>\d{3,4})\b",
    re.IGNORECASE,
)

# Transaction reference: UPI/IMPS/NEFT ref numbers, txn ids.
_REFERENCE = re.compile(
    r"(?:upi(?:\s*ref(?:erence)?)?(?:\s*(?:no|id))?|ref(?:erence)?(?:\s*(?:no|id))?|"
    r"imps|neft|rrn|txn\s*(?:id|no))"
    r"[\s:.\-/]*(?P<ref>\d{6,})",
    re.IGNORECASE,
)

# Merchant candidates, tried in priority order.
_MERCHANT_PATTERNS = (
    re.compile(r"info[:\s]+(?:upi/)?(?P<m>[A-Za-z0-9&._@ -]{2,40}?)(?:[/.;]|\bavl\b|$)", re.IGNORECASE),
    re.compile(r"\btransfer(?:red)?\s+to\s+(?P<m>[A-Za-z0-9&._@ -]{2,40}?)(?:[/.;]|\bref\b|\bon\b|$)", re.IGNORECASE),
    re.compile(r"\bto\s+(?P<m>[A-Za-z0-9&._ -]{2,40}?)(?:[/.;]|\bon\b|\bref\b|\bupi\b|$)", re.IGNORECASE),
    re.compile(r"\bat\s+(?P<m>[A-Za-z0-9&._ -]{2,40}?)(?:[/.;]|\bon\b|\bref\b|$)", re.IGNORECASE),
    re.compile(r"\b(?P<m>[A-Za-z0-9&._-]{2,30})\s+credited", re.IGNORECASE),
)
# UPI VPA like swiggy@icici -> "swiggy"
_VPA = re.compile(r"\b(?P<handle>[A-Za-z0-9._-]{2,40})@[A-Za-z]{2,}\b")

# Date/time formats we attempt, most specific first.
_DATE_PATTERNS = [
    (re.compile(r"\b(\d{4}-\d{2}-\d{2})[:\sT](\d{2}:\d{2}:\d{2})"), "%Y-%m-%d %H:%M:%S"),
    (re.compile(r"\b(\d{2}[/-]\d{2}[/-]\d{2,4})\s+(\d{2}:\d{2}:\d{2})"), "%d-%m-%y %H:%M:%S"),
    (re.compile(r"\b(\d{2}[/-]\d{2}[/-]\d{2,4})\s+(\d{2}:\d{2})"), "%d-%m-%y %H:%M"),
    (re.compile(r"\b(\d{2}[- ]?[A-Za-z]{3}[- ]?\d{2,4})\s+(\d{2}:\d{2}:\d{2})"), "%d-%b-%y %H:%M:%S"),
    (re.compile(r"\b(\d{2}[- ]?[A-Za-z]{3}[- ]?\d{2,4})\s+(\d{2}:\d{2})"), "%d-%b-%y %H:%M"),
    (re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"), "%Y-%m-%d"),
    (re.compile(r"\b(\d{2}[/-]\d{2}[/-]\d{4})\b"), "%d-%m-%Y"),
    (re.compile(r"\b(\d{2}[/-]\d{2}[/-]\d{2})\b"), "%d-%m-%y"),
    (re.compile(r"\b(\d{2}[- ]?[A-Za-z]{3}[- ]?\d{4})\b"), "%d-%b-%Y"),
    (re.compile(r"\b(\d{2}[- ]?[A-Za-z]{3}[- ]?\d{2})\b"), "%d-%b-%y"),
]


# --------------------------------------------------------------------------
# Step 1: candidate gate
# --------------------------------------------------------------------------
def is_transaction_candidate(text: str) -> bool:
    """Cheap deterministic gate: does this SMS look like a real transaction?

    We require (a) a currency-attached amount, (b) a debit/credit action
    verb, and (c) the absence of strong "this is not a transaction" markers
    (OTP, promo, autopay reminder, bare balance enquiry).
    """
    if not text:
        return False
    low = text.lower()

    has_action = any(k in low for k in (DEBIT_KEYWORDS + CREDIT_KEYWORDS))
    if not has_action:
        return False

    # Must have a currency-anchored amount somewhere.
    if not (_AMOUNT_WITH_CUR.search(text) or _AMOUNT_CUR_SUFFIX.search(text)):
        return False

    for neg in NEGATIVE_KEYWORDS:
        if neg == "avl bal":
            continue  # balance line can co-exist with a real debit; don't drop on it alone
        if neg in low:
            return False

    return True


# --------------------------------------------------------------------------
# Step 2: field extractors
# --------------------------------------------------------------------------
def _normalize_amount(raw: str) -> float:
    return float(raw.replace(",", ""))


def _normalize_currency(token: str) -> str:
    return CURRENCY_MAP.get(token.strip().lower(), token.upper())


def extract_amount(text: str) -> tuple[Optional[float], Optional[str]]:
    m = _AMOUNT_WITH_CUR.search(text)
    if m:
        return _normalize_amount(m.group("amt")), _normalize_currency(m.group("cur"))
    m = _AMOUNT_CUR_SUFFIX.search(text)
    if m:
        return _normalize_amount(m.group("amt")), _normalize_currency(m.group("cur"))
    return None, None


def extract_type(text: str) -> Optional[str]:
    low = text.lower()
    # Look for the earliest-appearing action keyword to decide direction.
    best_pos = None
    best_type = None
    for kw in DEBIT_KEYWORDS:
        pos = low.find(kw)
        if pos != -1 and (best_pos is None or pos < best_pos):
            best_pos, best_type = pos, "debit"
    for kw in CREDIT_KEYWORDS:
        pos = low.find(kw)
        if pos != -1 and (best_pos is None or pos < best_pos):
            best_pos, best_type = pos, "credit"
    return best_type


def extract_bank(text: str) -> Optional[str]:
    low = text.lower()
    for code, needles in KNOWN_BANKS.items():
        if any(n in low for n in needles):
            return code
    return None


def extract_last_four(text: str) -> tuple[Optional[str], Optional[str]]:
    """Return (card_last_four, account_last_four)."""
    card = None
    account = None
    for m in _LAST_FOUR.finditer(text):
        label = m.group("label").lower()
        digits = m.group("digits")
        if "card" in label:
            card = card or digits
        else:
            account = account or digits
    return card, account


def extract_reference(text: str) -> Optional[str]:
    m = _REFERENCE.search(text)
    return m.group("ref") if m else None


_MERCHANT_STOPWORDS = {
    "a/c", "ac", "acct", "account", "bank", "upi", "ref", "info", "avl", "bal",
    "your", "card", "the", "no", "on", "is", "was", "by", "from", "has", "been",
    "a", "an", "you", "me",
}


def _clean_merchant(raw: str) -> Optional[str]:
    m = raw.strip(" .-_/;:").strip()
    if not m:
        return None
    if m.lower() in _MERCHANT_STOPWORDS:
        return None
    # Drop trailing masked-account fragments like "XX1234".
    if re.fullmatch(r"[xX*]+\d+", m):
        return None
    return m


def extract_merchant(text: str) -> Optional[str]:
    for pat in _MERCHANT_PATTERNS:
        m = pat.search(text)
        if m:
            cand = _clean_merchant(m.group("m"))
            if cand:
                return cand
    # Fall back to a UPI VPA handle.
    m = _VPA.search(text)
    if m:
        return _clean_merchant(m.group("handle"))
    return None


def extract_timestamp(text: str) -> Optional[str]:
    for pat, fmt in _DATE_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        parts = " ".join(g for g in m.groups() if g)
        # Normalize separators so a single strptime format matches.
        norm = parts.replace("/", "-").replace(" ", "-", parts.count(" ") - fmt.count(" ")) if " " in fmt else parts.replace("/", "-")
        # Simpler + robust: rebuild string to match fmt separators.
        candidate = _reformat_for_strptime(m.groups(), fmt)
        try:
            dt = datetime.strptime(candidate, fmt)
        except ValueError:
            continue
        dt = dt.replace(tzinfo=IST)
        return dt.isoformat()
    return None


def _reformat_for_strptime(groups: tuple, fmt: str) -> str:
    """Rebuild a candidate datetime string with '-' date separators and a
    single space before any time component, so it matches our strptime fmts."""
    cleaned = [g for g in groups if g]
    date_part = cleaned[0].replace("/", "-").replace(" ", "-")
    if len(cleaned) == 2:
        return f"{date_part} {cleaned[1]}"
    return date_part


# --------------------------------------------------------------------------
# Step 3: generic parser
# --------------------------------------------------------------------------
def parse_generic(text: str) -> ParsedTransaction:
    amount, currency = extract_amount(text)
    card, account = extract_last_four(text)
    tx = ParsedTransaction(
        amount=amount,
        currency=currency,
        transaction_type=extract_type(text),
        merchant=extract_merchant(text),
        bank=extract_bank(text),
        card_last_four=card,
        account_last_four=account,
        timestamp=extract_timestamp(text),
        transaction_reference=extract_reference(text),
        raw_sms=text,
        parser="generic",
    )
    return tx


# --------------------------------------------------------------------------
# Bank-specific parser registry (extension point)
# --------------------------------------------------------------------------
# A bank parser takes (text, generic_result) and returns a ParsedTransaction.
# It only needs to override fields it knows how to extract better.
BankParser = Callable[[str, ParsedTransaction], ParsedTransaction]
BANK_PARSERS: dict[str, BankParser] = {}


def register_bank_parser(bank_code: str) -> Callable[[BankParser], BankParser]:
    def deco(fn: BankParser) -> BankParser:
        BANK_PARSERS[bank_code.upper()] = fn
        return fn
    return deco


# --------------------------------------------------------------------------
# Step 4: validation
# --------------------------------------------------------------------------
REQUIRED_FIELDS = ("amount", "transaction_type")


def validate_transaction(tx: ParsedTransaction) -> bool:
    """A parse is usable only if we have at least an amount and a direction,
    and the amount is a sane positive number."""
    if tx.amount is None or tx.amount <= 0:
        return False
    if tx.transaction_type not in ("debit", "credit"):
        return False
    return True


def _compute_missing(tx: ParsedTransaction) -> list:
    missing = []
    for f in ("amount", "currency", "transaction_type", "merchant", "bank",
              "timestamp", "transaction_reference"):
        if getattr(tx, f) is None:
            missing.append(f)
    if tx.card_last_four is None and tx.account_last_four is None:
        missing.append("instrument_last_four")
    return missing


# --------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------
def parse_transaction(text: str) -> Optional[ParsedTransaction]:
    """Full parse. Returns a validated ParsedTransaction, or None if the SMS
    is not a (parseable) transaction."""
    if not is_transaction_candidate(text):
        return None

    tx = parse_generic(text)

    # Give a registered bank parser a chance to refine.
    bank = tx.bank
    if bank and bank in BANK_PARSERS:
        tx = BANK_PARSERS[bank](text, tx)

    if not validate_transaction(tx):
        return None

    tx.missing = _compute_missing(tx)
    return tx
