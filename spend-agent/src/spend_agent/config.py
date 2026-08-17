"""Configuration for the spend agent.

Phase 1 only needs a couple of filesystem paths. Everything is overridable by
environment variable (loaded from a local ``.env`` if python-dotenv is
installed) so nothing is hardcoded and no secrets live in the repo.
"""

from __future__ import annotations

import os
from pathlib import Path

# Optional: load .env if python-dotenv is available. Never required for Phase 1.
try:  # pragma: no cover - trivial
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # noqa: BLE001
    pass


# Apple Messages database (read-only source of SMS). macOS default location.
MESSAGES_DB_PATH = Path(
    os.environ.get("MESSAGES_DB_PATH", "~/Library/Messages/chat.db")
).expanduser()

# Where the agent stores its own data. Kept inside the project by default so it
# is easy to find, and gitignored so it never gets committed.
DATA_DIR = Path(os.environ.get("SPEND_AGENT_DATA_DIR", "./data")).expanduser()
SPEND_DB_PATH = Path(
    os.environ.get("SPEND_DB_PATH", str(DATA_DIR / "spend.db"))
).expanduser()

# Which Messages "services" to treat as SMS. When you enable Text Message
# Forwarding, green-bubble texts arrive on the Mac with service "SMS".
SMS_SERVICES = tuple(
    s.strip() for s in os.environ.get("SMS_SERVICES", "SMS").split(",") if s.strip()
)
