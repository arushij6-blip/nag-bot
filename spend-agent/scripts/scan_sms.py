#!/usr/bin/env python3
"""Phase 1 end-to-end (no DB): read new SMS from Apple Messages, detect the
financial ones, and print them as structured transactions.

    python scripts/scan_sms.py            # read chat.db, print new bank SMS
    python scripts/scan_sms.py --demo     # run with built-in sample SMS (any OS)
    python scripts/scan_sms.py --all      # don't filter by SMS service
    python scripts/scan_sms.py --since 0  # start cursor (default: 0 = all history)

This is the "one command" for Phase 1. It does NOT write to a database yet
(that's Phase 2) — the cursor is printed so you can see how it would advance.
On a Mac this requires Full Disk Access; run `scripts/check_mac.py` first.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from spend_agent import config  # noqa: E402
from spend_agent.sms.parser import parse_transaction  # noqa: E402
from spend_agent.sms.reader import (  # noqa: E402
    SmsMessage,
    check_access,
    read_new_messages,
)

# A few sample incoming SMS so the pipeline can be demoed on any machine.
_DEMO = [
    SmsMessage(1, "ICICI Bank Acct XX123 debited for Rs 1,299.00 on 17-Aug-26; Swiggy credited. UPI:123456789012.", "VM-ICICIB", "SMS", "2026-08-17T20:41:00+05:30", False),
    SmsMessage(2, "123456 is your OTP for Amazon. Do not share.", "VM-AMAZON", "SMS", "2026-08-17T20:42:00+05:30", False),
    SmsMessage(3, "Spent Rs.450 On HDFC Bank Card 5678 At UBER On 2026-08-17:21:10:00.", "VM-HDFCBK", "SMS", "2026-08-17T21:10:00+05:30", False),
    SmsMessage(4, "Are we still on for dinner?", "+919812345678", "iMessage", "2026-08-17T21:15:00+05:30", False),
]


def _print_tx(msg: SmsMessage) -> bool:
    tx = parse_transaction(msg.text)
    if tx is None:
        return False
    # Enrich with provenance the DB layer will use in Phase 2.
    out = tx.to_dict()
    out["source_message_id"] = msg.rowid
    out["sms_sender"] = msg.sender
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="use built-in sample SMS")
    ap.add_argument("--all", action="store_true", help="do not filter by SMS service")
    ap.add_argument("--since", type=int, default=0, help="only messages with ROWID > this")
    ap.add_argument("--limit", type=int, default=500)
    args = ap.parse_args()

    if args.demo:
        messages = _DEMO
        print(f"[demo] scanning {len(messages)} sample message(s)\n")
    else:
        access = check_access(config.MESSAGES_DB_PATH)
        if not access["opened"]:
            print("Cannot read Apple Messages database:", file=sys.stderr)
            print(json.dumps(access, indent=2), file=sys.stderr)
            if access.get("needs_full_disk_access"):
                print(
                    "\n→ Grant Full Disk Access to your terminal / python, then retry.\n"
                    "  See scripts/check_mac.py for details.",
                    file=sys.stderr,
                )
            print("\n(Tip: run with --demo to try the pipeline on any machine.)", file=sys.stderr)
            return 1
        services = None if args.all else config.SMS_SERVICES
        messages = read_new_messages(
            config.MESSAGES_DB_PATH, since_rowid=args.since,
            services=services, limit=args.limit,
        )
        print(f"Read {len(messages)} new incoming message(s) since ROWID {args.since}.\n")

    tx_count = 0
    last_rowid = args.since
    for msg in messages:
        last_rowid = max(last_rowid, msg.rowid)
        if _print_tx(msg):
            tx_count += 1

    print("─" * 60)
    print(f"{tx_count} transaction(s) detected out of {len(messages)} message(s).")
    print(f"Next cursor (last_processed_message_id) would be: {last_rowid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
