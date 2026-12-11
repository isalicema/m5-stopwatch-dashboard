"""Read current top-level Antigravity tasks without opening conversations."""

from __future__ import annotations

import sqlite3
import subprocess
import threading
from contextlib import closing
from pathlib import Path


ACTIVE = {"CASCADE_RUN_STATUS_RUNNING", "CASCADE_RUN_STATUS_BUSY"}
SUMMARY_QUERY = """SELECT conversation_id, title, status, killed, julianday(last_modified_time)
                   FROM conversation_summaries
                   WHERE COALESCE(parent_conversation_id, '') = ''"""


def running_clients() -> set[str]:
    listing = subprocess.run(
        ["/bin/ps", "-axo", "comm="], capture_output=True, text=True, check=True, timeout=2
    )
    clients = set()
    for command in listing.stdout.splitlines():
        executable = Path(command.strip()).name
        if executable == "Antigravity":
            clients.add("antigravity")
        elif executable in {"agy", "agy-cli"}:
            clients.add("antigravity-cli")
    return clients


def _wal_has_frames(wal: Path) -> bool:
    try:
        return wal.stat().st_size > 32
    except FileNotFoundError:
        return False


def read_summary_rows(database: Path, query: str, parameters: tuple = ()) -> list:
    wal = database.with_name(database.name + "-wal")
    has_wal = _wal_has_frames(wal)
    # SQLite cannot open some quiescent WAL-mode databases read-only without
    # creating a shared-memory file. Read a stable, checkpointed file directly.
    version = database.stat().st_mtime_ns
    suffix = "?mode=ro" if has_wal else "?mode=ro&immutable=1"
    with closing(sqlite3.connect(database.as_uri() + suffix, uri=True, timeout=0.15)) as connection:
        result = connection.execute(query, parameters).fetchall()
    if not has_wal and (database.stat().st_mtime_ns != version or _wal_has_frames(wal)):
        raise sqlite3.OperationalError("Antigravity session database is changing")
    return result


def read_activity(root: Path, clients: set[str]) -> dict:
    summaries = {}
    for client in sorted(clients):
        database = root / client / "conversation_summaries.db"
        for task_id, title, status, killed, timestamp in read_summary_rows(database, SUMMARY_QUERY):
            if not task_id or timestamp is None:
                continue
            active = not killed and status in ACTIVE
            previous = summaries.get(task_id)
            if previous is None or (timestamp, not active) > (previous[0], not previous[1]):
                summaries[task_id] = (timestamp, active, title)

    tasks = sorted(
        ((timestamp, task_id, title) for task_id, (timestamp, active, title)
         in summaries.items() if active),
        reverse=True,
    )
    return {
        "active_count": len(tasks),
        "tasks": [
            {"title": " ".join(str(title or "").split())[:48] or "当前任务", "status": "working"}
            for _, _, title in tasks[:3]
        ],
    }


class AntigravityActivityMonitor(threading.Thread):
    daemon = True

    def __init__(self, on_state):
        super().__init__(name="m5-antigravity-activity")
        self.on_state = on_state
        self.root = Path.home() / ".gemini"
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                clients = running_clients()
                try:
                    activity = read_activity(self.root, clients)
                except sqlite3.OperationalError:
                    if self._stop_event.wait(0.15):
                        break
                    activity = read_activity(self.root, clients)
            except (sqlite3.Error, OSError, subprocess.SubprocessError):
                activity = {"active_count": None, "tasks": []}
            self.on_state(activity)
            self._stop_event.wait(3)
