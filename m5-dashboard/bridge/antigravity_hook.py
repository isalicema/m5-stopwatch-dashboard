#!/usr/bin/env python3
"""Forward normal top-level Antigravity completions to the local Bridge."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

if __package__:
    from .antigravity_activity import read_summary_rows
    from .claude_hook import DEFAULT_CONFIG, notify_bridge
else:
    from antigravity_activity import read_summary_rows
    from claude_hook import DEFAULT_CONFIG, notify_bridge


CLIENTS = ("antigravity", "antigravity-cli")
DEFAULT_STATE = DEFAULT_CONFIG.with_name("antigravity_hooks.db")
ROOT_QUERY = """SELECT 1 FROM conversation_summaries WHERE conversation_id = ?
                AND COALESCE(parent_conversation_id, '') = ''
                AND COALESCE(nesting_depth, 0) = 0"""


def top_level_conversation(event: dict, root: Path) -> str | None:
    conversation = event.get("conversationId")
    transcript = event.get("transcriptPath")
    if not isinstance(conversation, str) or not conversation or not isinstance(transcript, str):
        return None
    # Validate the client's routing metadata without opening a transcript.
    path = Path(transcript)
    client = next((name for name in CLIENTS if path.is_relative_to(
        root / name / "brain" / conversation
    )), None)
    if client is None:
        return None
    root_id = event.get("rootConversationId")
    if root_id:
        return conversation if root_id == conversation else None
    database = root / client / "conversation_summaries.db"
    return conversation if read_summary_rows(database, ROOT_QUERY, (conversation,)) else None


def completion_for_event(path: Path, root: Path, event: dict, now: int) -> dict | None:
    name = event.get("hookEventName")
    step = event.get("initialNumSteps")
    starting = (
        name == "PreInvocation" and event.get("invocationNum") == 0
        and type(step) is int and step >= 0
    )
    if not starting and name != "Stop":
        return None
    conversation = top_level_conversation(event, root)
    if not conversation:
        return None
    key = hashlib.sha256(conversation.encode()).hexdigest()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=0.35)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS turns (
            conversation TEXT PRIMARY KEY, step INTEGER NOT NULL,
            touched_at INTEGER NOT NULL, finished INTEGER NOT NULL)""")
        if starting:
            db.execute("DELETE FROM turns WHERE finished=1 AND touched_at < ?", (now - 86400,))
            db.execute("""INSERT INTO turns VALUES (?, ?, ?, 0)
                          ON CONFLICT(conversation) DO UPDATE
                          SET step=excluded.step, touched_at=excluded.touched_at, finished=0
                          WHERE excluded.step > turns.step""", (key, step, now))
            return None

        reason = event.get("terminationReason")
        normal = reason == "NO_TOOL_CALL" and not event.get("error")
        if normal and event.get("fullyIdle") is not True:
            return None
        # Claim the turn in one write transaction before notifying the Bridge.
        # A duplicate callback or a failed/canceled turn cannot claim it again.
        changed = db.execute("""UPDATE turns SET touched_at=?, finished=1
                                WHERE conversation=? AND finished=0""",
                             (now, key)).rowcount
        if not changed or not normal:
            return None
        step, = db.execute("SELECT step FROM turns WHERE conversation=?", (key,)).fetchone()
        receipt_id = hashlib.sha256(f"{key}:{step}".encode()).hexdigest()
        return {"id": receipt_id, "completed_at": now}


def main() -> int:
    try:
        event = json.load(sys.stdin)
        if isinstance(event, dict):
            configured = os.environ.get("M5_DASH_ANTIGRAVITY_STATE")
            path = Path(configured).expanduser() if configured else DEFAULT_STATE
            receipt = completion_for_event(path, Path.home() / ".gemini", event, int(time.time()))
            if receipt and not notify_bridge(receipt, "antigravity"):
                notify_bridge(receipt, "antigravity")
    except (OSError, sqlite3.Error, ValueError, TypeError):
        # This observer must not change the agent's execution.
        pass
    print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
