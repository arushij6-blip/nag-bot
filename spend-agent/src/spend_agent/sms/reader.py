"""Read-only reader for the Apple Messages database (``chat.db``).

Design constraints (from the spec):
  * Read-only. We NEVER write to chat.db.
  * Open in SQLite read-only *immutable* mode so we don't create or touch the
    WAL/SHM sidecar files and don't block Messages.app.
  * Process only messages newer than a durable cursor (the message ROWID).

Important macOS notes:
  * chat.db lives at ~/Library/Messages/chat.db and is protected by the
    system. The process reading it needs **Full Disk Access** (System Settings
    -> Privacy & Security -> Full Disk Access). Without it you'll get
    "unable to open database file" or an empty read even though the file
    exists. `check_access()` diagnoses this.
  * Apple stores message timestamps as nanoseconds since 2001-01-01 UTC
    (the "Mac absolute time" / Core Data epoch). We convert to real datetimes.
  * On modern macOS the plain-text `text` column is sometimes NULL and the
    body lives in the binary `attributedBody` column. We do a best-effort
    extraction for that case.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Iterable, Optional

# Core Data / Mac absolute time epoch: 2001-01-01 00:00:00 UTC.
_APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)


@dataclass
class SmsMessage:
    rowid: int
    text: str
    sender: Optional[str]        # handle id, e.g. "VM-ICICIB" or a phone number
    service: Optional[str]       # "SMS" | "iMessage" | ...
    date: Optional[str]          # ISO-8601 of when it was received
    is_from_me: bool


def _apple_time_to_iso(value: Optional[int]) -> Optional[str]:
    """Convert a Messages `date` value to an ISO string.

    Newer macOS stores nanoseconds; very old versions stored seconds. We detect
    by magnitude.
    """
    if not value:
        return None
    # > ~10^11 means nanoseconds (any plausible ns value is huge).
    seconds = value / 1_000_000_000 if value > 10**11 else value
    dt = _APPLE_EPOCH + timedelta(seconds=seconds)
    return dt.astimezone().isoformat()


_ATTR_TEXT_RE = re.compile(rb"NSString[\x00-\xff]{1,6}(.+?)\x86", re.DOTALL)


def _decode_attributed_body(blob: Optional[bytes]) -> Optional[str]:
    """Best-effort text extraction from the binary ``attributedBody`` column.

    This is a heuristic for the streamtyped archive Messages uses; it is only a
    fallback for when the plain `text` column is NULL.
    """
    if not blob:
        return None
    m = _ATTR_TEXT_RE.search(blob)
    if not m:
        return None
    try:
        raw = m.group(1)
        # Strip a leading length byte/marker if present, decode leniently.
        return raw.decode("utf-8", errors="ignore").lstrip("\x01\x02+ ").strip() or None
    except Exception:  # noqa: BLE001
        return None


def check_access(db_path: Path) -> dict:
    """Diagnose whether we can read chat.db. Returns a dict of findings.

    Never raises; intended for the `check_mac` script and for a friendly
    startup message.
    """
    result = {
        "path": str(db_path),
        "exists": db_path.exists(),
        "readable": False,
        "opened": False,
        "message_count": None,
        "needs_full_disk_access": None,
        "error": None,
    }
    if not db_path.exists():
        result["error"] = "chat.db not found at this path."
        return result

    # POSIX-readable?
    import os

    result["readable"] = os.access(db_path, os.R_OK)

    try:
        conn = _connect_ro(db_path)
        cur = conn.execute("SELECT COUNT(*) FROM message")
        result["message_count"] = cur.fetchone()[0]
        result["opened"] = True
        result["needs_full_disk_access"] = False
        conn.close()
    except sqlite3.OperationalError as e:  # typically the FDA symptom
        result["error"] = str(e)
        # "unable to open database file" / "authorization denied" => FDA.
        result["needs_full_disk_access"] = True
    except Exception as e:  # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"
    return result


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    """Open chat.db strictly read-only and immutable (no WAL side effects)."""
    uri = f"file:{db_path}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


# Only incoming messages (is_from_me = 0), optionally filtered by service.
_QUERY = """
SELECT
    m.ROWID              AS rowid,
    m.text               AS text,
    m.attributedBody     AS attributed_body,
    m.date               AS date,
    m.is_from_me         AS is_from_me,
    m.service            AS service,
    h.id                 AS sender
FROM message m
LEFT JOIN handle h ON m.handle_id = h.ROWID
WHERE m.ROWID > ?
  AND m.is_from_me = 0
  {service_clause}
ORDER BY m.ROWID ASC
LIMIT ?
"""


def read_new_messages(
    db_path: Path,
    since_rowid: int = 0,
    services: Optional[Iterable[str]] = ("SMS",),
    limit: int = 500,
) -> list[SmsMessage]:
    """Return incoming messages with ROWID greater than ``since_rowid``.

    ``services`` filters on the Messages `service` column; pass None to read
    every service (useful for debugging). Results are ordered by ROWID so the
    caller can advance its cursor to the last one it processed.
    """
    services = list(services) if services else None
    if services:
        placeholders = ",".join("?" for _ in services)
        service_clause = f"AND m.service IN ({placeholders})"
    else:
        service_clause = ""

    query = _QUERY.format(service_clause=service_clause)
    params: list = [since_rowid]
    if services:
        params.extend(services)
    params.append(limit)

    conn = _connect_ro(db_path)
    try:
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()

    out: list[SmsMessage] = []
    for r in rows:
        text = r["text"]
        if not text:
            text = _decode_attributed_body(r["attributed_body"])
        if not text:
            continue  # nothing to parse
        out.append(
            SmsMessage(
                rowid=r["rowid"],
                text=text,
                sender=r["sender"],
                service=r["service"],
                date=_apple_time_to_iso(r["date"]),
                is_from_me=bool(r["is_from_me"]),
            )
        )
    return out


def max_rowid(db_path: Path) -> int:
    """Current highest message ROWID — a good starting cursor if you only want
    to process messages that arrive from *now* on."""
    conn = _connect_ro(db_path)
    try:
        row = conn.execute("SELECT MAX(ROWID) AS mx FROM message").fetchone()
        return int(row["mx"] or 0)
    finally:
        conn.close()
