"""Messages to send later.

Each one is a row in the store's key-value table (`sched.<id>`), so it survives
a restart. A loop wakes every few seconds and sends what is due. One that is
more than GRACE seconds late, because the server was down, is marked `missed`
rather than sent: a "good morning" arriving at midnight is worse than none.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger(__name__)

PREFIX = "sched."
TICK = 10
GRACE = 3600
MAX_PENDING = 200
MAX_TEXT = 4000


def parse_when(when: str = "", in_minutes: float = 0, now: float | None = None) -> float:
    """Epoch seconds from an ISO-8601 time or a delay. Naive times are server-local."""
    now = time.time() if now is None else now
    if in_minutes:
        if in_minutes < 0:
            raise ValueError("in_minutes must be positive")
        return now + in_minutes * 60
    if not when:
        raise ValueError("give `when` (ISO-8601) or `in_minutes`")
    try:
        dt = datetime.fromisoformat(when.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"cannot read {when!r} as an ISO-8601 time") from exc
    return (dt.astimezone() if dt.tzinfo is None else dt).timestamp()


def _public(row: dict[str, Any]) -> dict[str, Any]:
    out = {k: row.get(k) for k in ("id", "to", "chat_jid", "text", "status",
                                   "error", "message_id")}
    out["run_at"] = datetime.fromtimestamp(
        row["run_at"], timezone.utc).astimezone().isoformat(timespec="seconds")
    return out


async def add(store, chat_jid: str, text: str, run_at: float,
              now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    text = (text or "").strip()
    if not text:
        raise ValueError("text is empty")
    if len(text) > MAX_TEXT:
        raise ValueError(f"text is longer than {MAX_TEXT} characters")
    if run_at <= now:
        raise ValueError("that time is already past")
    if len(await list_rows(store, "pending")) >= MAX_PENDING:
        raise ValueError(f"already {MAX_PENDING} messages waiting")
    row = {"id": secrets.token_hex(4), "chat_jid": chat_jid, "to": chat_jid,
           "text": text, "run_at": run_at, "status": "pending", "created": now}
    await store.put_kv(PREFIX + row["id"], row)
    return row


async def list_rows(store, status: str = "") -> list[dict[str, Any]]:
    rows = []
    for key in await store.list_kv(PREFIX):
        row = await store.get_kv(key)
        if row and (not status or row.get("status") == status):
            rows.append(row)
    return sorted(rows, key=lambda r: r["run_at"])


async def cancel(store, sched_id: str) -> dict[str, Any]:
    row = await store.get_kv(PREFIX + sched_id.strip())
    if not row:
        raise ValueError(f"no scheduled message {sched_id!r}")
    if row["status"] != "pending":
        raise ValueError(f"already {row['status']}; only pending ones can be cancelled")
    row["status"] = "cancelled"
    await store.put_kv(PREFIX + row["id"], row)
    return row


async def run_due(rt, now: float | None = None) -> int:
    """Send everything due. Returns how many were sent."""
    now = time.time() if now is None else now
    if rt.wa is None or not rt.wa.sync.state.ready:
        return 0
    sent = 0
    for row in await list_rows(rt.store, "pending"):
        if row["run_at"] > now:
            break
        key = PREFIX + row["id"]
        if now - row["run_at"] > GRACE:
            row["status"] = "missed"
            await rt.store.put_kv(key, row)
            continue
        row["status"] = "sending"  # persisted first: a crash must not double-send
        await rt.store.put_kv(key, row)
        try:
            res = await rt.wa.send_text(row["chat_jid"], row["text"], None)
            row["status"] = "sent"
            row["message_id"] = (res or {}).get("message_id")
            sent += 1
        except Exception as exc:
            log.warning("scheduled send %s failed: %s", row["id"], exc)
            row["status"], row["error"] = "failed", str(exc)[:300]
        await rt.store.put_kv(key, row)
    return sent


async def loop(rt) -> None:
    while True:
        try:
            await run_due(rt)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(TICK)
