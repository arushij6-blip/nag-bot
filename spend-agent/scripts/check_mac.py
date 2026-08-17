#!/usr/bin/env python3
"""macOS environment diagnostics for the spend agent (run this first).

Checks:
  1. Are we actually on macOS?
  2. Does ~/Library/Messages/chat.db exist?
  3. Is it POSIX-readable, and can SQLite open it (Full Disk Access)?
  4. Can we read messages, and what services / senders are present?

This is safe: it only reads, never writes. If access is blocked it tells you
exactly which permission to grant.
"""

import platform
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from spend_agent import config  # noqa: E402
from spend_agent.sms.reader import check_access, read_new_messages  # noqa: E402


def main() -> int:
    print("=" * 64)
    print("Spend Agent — macOS environment check")
    print("=" * 64)

    system = platform.system()
    print(f"OS:            {system} {platform.release()}")
    print(f"Python:        {platform.python_version()}")
    print(f"chat.db path:  {config.MESSAGES_DB_PATH}")

    if system != "Darwin":
        print("\n⚠  This is not macOS. The SMS reader needs Apple Messages on a Mac.")
        print("   The parser and tests still run here; use scan_sms.py --demo.")
        return 0

    print("\n[1/2] Access check")
    access = check_access(config.MESSAGES_DB_PATH)
    for k in ("exists", "readable", "opened", "message_count"):
        print(f"   {k:16}: {access[k]}")

    if not access["exists"]:
        print("\n✗ chat.db not found. Open Messages.app at least once and, on iPhone,")
        print("  enable Settings → Messages → Text Message Forwarding → your Mac.")
        return 1

    if not access["opened"]:
        print(f"\n✗ Could not open chat.db: {access['error']}")
        if access["needs_full_disk_access"]:
            print(
                "\n→ This is the Full Disk Access restriction.\n"
                "  System Settings → Privacy & Security → Full Disk Access →\n"
                "  add your terminal app (Terminal / iTerm) AND, if you run it\n"
                "  directly, the python binary. Then fully quit and reopen the\n"
                "  terminal and re-run this script."
            )
        return 1

    print("\n✓ chat.db is readable. Total messages:", access["message_count"])

    print("\n[2/2] Sample read (incoming SMS, newest few)")
    msgs = read_new_messages(config.MESSAGES_DB_PATH, since_rowid=0,
                             services=config.SMS_SERVICES, limit=1000)
    print(f"   incoming SMS-service messages found: {len(msgs)}")
    for m in msgs[-3:]:
        preview = (m.text[:60] + "…") if len(m.text) > 60 else m.text
        print(f"   • ROWID {m.rowid} [{m.service}] from {m.sender}: {preview!r}")

    if not msgs:
        print("\n   (No SMS-service messages yet. Make sure Text Message Forwarding")
        print("    is on and send yourself a test SMS. Try --all in scan_sms.py to")
        print("    see iMessage traffic too.)")

    print("\nAll good. Next: python scripts/scan_sms.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
