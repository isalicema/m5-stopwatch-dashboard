from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from bridge.ai_usage_client import fetch_ai_usage
from bridge.antigravity_activity import read_activity
from bridge.state import DashboardState


class AntigravityTests(unittest.TestCase):
    def test_snapshot_joins_gemini_week_and_independent_usage_without_private_fields(self):
        series = {"today": {"date": "2026-12-12"}, "channels": [
            {"id": "antigravity", "daily": [0], "total": 421},
        ]}
        quotas = {"channels": [{"id": "antigravity", "status": "dormant", "windows": [
            {"label": "Claude/GPT 7天", "usedPct": 90},
            {"label": "Gemini 5小时", "usedPct": 55},
            {"label": "Gemini 7天", "usedPct": 0},
        ]}]}
        with patch("bridge.ai_usage_client._today", return_value="2026-12-12"), patch(
            "bridge.ai_usage_client._fetch_json", side_effect=[series, {}, quotas]
        ):
            usage = fetch_ai_usage({})
        state = DashboardState()
        state.set_ai_usage(usage)
        state.set_antigravity_activity({"active_count": 5, "tasks": [
            {"id": "private", "title": "Current task", "status": "working", "messages": ["private"]},
        ]})
        self.assertEqual(state.device_snapshot()["antigravity"], {
            "today_tokens": 0, "lifetime_tokens": 421, "week_used_percent": 0,
            "quota_stale": True, "active_count": 5,
            "tasks": [{"title": "Current task", "status": "working"}],
        })
        state.set_ai_usage({**usage, "connected": False})
        self.assertNotIn("week_used_percent", state.device_snapshot()["antigravity"])
        state.set_antigravity_activity({"active_count": None, "tasks": []})
        self.assertIsNone(state.device_snapshot()["antigravity"]["active_count"])

    def test_activity_counts_only_latest_running_roots_and_limits_details(self):
        active = "CASCADE_RUN_STATUS_RUNNING"
        busy = "CASCADE_RUN_STATUS_BUSY"
        idle = "CASCADE_RUN_STATUS_IDLE"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for source, rows in {
                "antigravity": [
                    ("stopped", "Old active", active, 0, "2026-12-12 10:00:00", ""),
                    ("b", "Busy", busy, 0, "2026-12-12 10:02:00", ""),
                    ("c", "Third", active, 0, "2026-12-12 10:01:00", ""),
                    ("d", "Fourth", active, 0, "2026-12-12 10:00:00", ""),
                    ("child", "Subagent", active, 0, "2026-12-12 10:09:00", "b"),
                    ("killed", "Killed", busy, 1, "2026-12-12 10:10:00", ""),
                ],
                "antigravity-cli": [
                    ("stopped", "Now idle", idle, 0, "2026-12-12 10:05:00", ""),
                    ("a", " First\n task ", active, 0, "2026-12-12 10:03:00", None),
                    ("b", "Busy", busy, 0, "2026-12-12 10:02:00", ""),
                ],
            }.items():
                path = root / source
                path.mkdir()
                with sqlite3.connect(path / "conversation_summaries.db") as connection:
                    connection.execute(
                        "CREATE TABLE conversation_summaries (conversation_id, title, status, "
                        "killed, last_modified_time, parent_conversation_id)"
                    )
                    connection.executemany("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?)", rows)
            result = read_activity(root, {"antigravity", "antigravity-cli"})
            self.assertEqual(result["active_count"], 4)
            self.assertEqual([row["title"] for row in result["tasks"]], ["First task", "Busy", "Third"])
            self.assertEqual(read_activity(root, set()), {"active_count": 0, "tasks": []})
            with self.assertRaises(OSError):
                read_activity(root, {"missing"})
