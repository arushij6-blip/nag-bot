#!/usr/bin/env python3
"""Parse one or more SMS strings from the command line (Phase 1 test mode).

Usage:
    python scripts/test_sms.py "Your A/c XXXX1234 is debited by INR 1,299..."
    python scripts/test_sms.py            # runs the built-in sample corpus

Prints the structured transaction as JSON, or explains why the SMS was not
treated as a transaction. No database, no network, no LLM.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from spend_agent.sms.parser import (  # noqa: E402
    is_transaction_candidate,
    parse_transaction,
)

SAMPLES = [
    "ICICI Bank Acct XX123 debited for Rs 1,299.00 on 17-Aug-26; Swiggy credited. UPI:123456789012. Call 18002662 for dispute.",
    "Sent Rs.450.00 From HDFC Bank A/C x1234 To UBER On 17/08/26 Ref 123456789012 Not You? Call 18002586161",
    "Dear Customer, Your a/c no. XX1234 is credited by Rs.50,000.00 on 01-08-26 by salary. Ref 111222333444 -SBI",
    "123456 is your OTP for txn of Rs 1299 at Amazon. Do not share it with anyone.",
]


def report(text: str) -> bool:
    """Print the parse result for one SMS. Returns True if it was a transaction."""
    print("─" * 72)
    print("SMS:", text)
    if not is_transaction_candidate(text):
        print("→ not a transaction candidate (skipped)")
        return False
    tx = parse_transaction(text)
    if tx is None:
        print("→ looked like a transaction but failed validation")
        return False
    print("→ TRANSACTION:")
    print(json.dumps(tx.to_dict(), indent=2, ensure_ascii=False))
    if tx.missing:
        print(f"  (missing fields: {', '.join(tx.missing)})")
    return True


def main(argv: list[str]) -> int:
    texts = argv[1:] if len(argv) > 1 else SAMPLES
    if len(argv) <= 1:
        print("No SMS provided — running built-in sample corpus.\n")
    found = sum(report(t) for t in texts)
    print("─" * 72)
    print(f"{found}/{len(texts)} message(s) parsed as transactions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
