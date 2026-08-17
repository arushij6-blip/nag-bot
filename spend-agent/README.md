# Personal Spend Agent

A local-first personal spend tracker for macOS.

```
iPhone → SMS → Mac Messages → parser → SQLite → AI agent → WhatsApp
                                                     ↑
                                          WhatsApp question ┘
```

Everything runs on your Mac. Raw SMS and the SQLite database never leave the
machine; the LLM is used only where it adds value (ambiguous categorization,
natural-language questions) — never for deterministic parsing or arithmetic.

## Status: Phase 1 (SMS → structured transaction, printed)

Implemented so far:

- **Deterministic SMS parser** (`src/spend_agent/sms/parser.py`) — regex/rules,
  no LLM. Detects whether an SMS is a financial transaction and extracts
  amount, currency, type, merchant, bank, card/account last-four, timestamp,
  and reference. A clean extension point (`register_bank_parser`) lets
  bank-specific parsers be added later without touching the generic path.
- **Read-only Messages reader** (`src/spend_agent/sms/reader.py`) — opens
  `~/Library/Messages/chat.db` strictly read-only + immutable, converts Apple
  timestamps, and reads only messages newer than a durable ROWID cursor.
- **CLI scripts** to test and run the pipeline.
- **Unit tests** covering real-world Indian bank / UPI SMS shapes and negative
  cases (OTP, promos, autopay reminders, balance enquiries).

Not yet built (later phases): SQLite storage, deduplication, categorization,
WhatsApp, the AI agent, `launchd`.

## Quick start

```bash
cd spend-agent

# Run the tests (works on any OS)
uv run --with pytest python -m pytest -q      # or: pytest -q

# Parse a single SMS
python scripts/test_sms.py "Your A/c XXXX1234 is debited by INR 1,299.00 at SWIGGY on 17-08-26. UPI Ref 908070605040."

# Try the whole pipeline without a Mac
python scripts/scan_sms.py --demo
```

On your Mac:

```bash
# 1. Diagnose access to Apple Messages (tells you if Full Disk Access is needed)
python scripts/check_mac.py

# 2. The Phase 1 "one command": read new bank SMS and print structured transactions
python scripts/scan_sms.py
```

## Required macOS permission: Full Disk Access

`~/Library/Messages/chat.db` is protected by macOS. The process that reads it
(your terminal app, and/or the `python` binary) must be granted **Full Disk
Access**:

1. System Settings → Privacy & Security → **Full Disk Access**.
2. Add your terminal (Terminal.app / iTerm) — and the `python` binary if you
   run it directly.
3. Fully quit and reopen the terminal, then re-run `scripts/check_mac.py`.

Also, for bank SMS to reach your Mac at all: on the iPhone, enable
**Settings → Messages → Text Message Forwarding → your Mac**. Forwarded SMS
arrive in Messages with service `SMS` (green bubbles), which is what the reader
filters on.

We never write to `chat.db` (opened `mode=ro&immutable=1`).

## Layout

```
src/spend_agent/
  config.py            paths & settings (env-overridable, no secrets)
  sms/parser.py        transaction detection + field extraction (+ bank registry)
  sms/reader.py        read-only chat.db reader with ROWID cursor
scripts/
  check_mac.py         macOS access diagnostics
  test_sms.py          parse SMS strings from the CLI
  scan_sms.py          read new SMS and print structured transactions
tests/
  test_sms_parser.py   parser unit tests
```
