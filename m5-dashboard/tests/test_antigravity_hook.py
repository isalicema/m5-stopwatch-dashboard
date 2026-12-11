import importlib.util
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from bridge.antigravity_hook import completion_for_event
from bridge.app import dispatch_completion_action, record_completion
from bridge.discovery import build_completion_event
from bridge.state import DashboardState


INSTALLER = Path(__file__).resolve().parents[1] / "scripts/install.py"
SPEC = importlib.util.spec_from_file_location("stopwatch_install", INSTALLER)
install = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(install)


class AntigravityHookTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state_path = self.root / "turns.db"

    def event(self, name, conversation="root", client="antigravity", **changes):
        return {
            "hookEventName": name,
            "conversationId": conversation,
            "rootConversationId": conversation,
            "transcriptPath": str(
                self.root / client / "brain" / conversation
                / ".system_generated/logs/trajectory.jsonl"
            ),
            "lastUserInput": "private input",
            **changes,
        }

    def process(self, event):
        return completion_for_event(self.state_path, self.root, event, 100)

    def begin(self, step, **fields):
        return self.process(self.event("PreInvocation", invocationNum=0,
                                       initialNumSteps=step, **fields))

    def stop(self, **fields):
        values = {"fullyIdle": True, "terminationReason": "NO_TOOL_CALL", **fields}
        return self.process(self.event("Stop", **values))

    def test_each_desktop_and_cli_turn_is_claimed_even_with_repeated_prompt(self):
        seen = set()
        for client, conversation in (("antigravity", "desktop"), ("antigravity-cli", "cli")):
            for step in (1, 4):
                self.begin(step, client=client, conversation=conversation)
                receipt = self.stop(client=client, conversation=conversation)
                self.assertEqual(set(receipt), {"id", "completed_at"})
                seen.add(receipt["id"])
                self.begin(step, client=client, conversation=conversation)
                self.assertIsNone(self.stop(client=client, conversation=conversation))
        self.assertEqual(len(seen), 4)

    def test_no_animation_for_cancellation_failure_or_work_still_running(self):
        self.assertIsNone(self.stop())
        self.begin(1)
        self.assertIsNone(self.stop(fullyIdle=False))
        self.assertIsNotNone(self.stop())
        for step, reason in enumerate(("USER_CANCELED", "ERROR", "MAX_INVOCATIONS",
                                       "MAX_TOKEN_BUDGET_EXCEEDED", "TERMINAL_CUSTOM_HOOK"), 2):
            self.begin(step)
            self.assertIsNone(self.stop(terminationReason=reason))
            self.assertIsNone(self.stop())

    def test_filters_subagents_and_checks_summary_metadata_without_root_field(self):
        self.begin(1, rootConversationId="parent")
        self.assertIsNone(self.stop())
        client = self.root / "antigravity"
        client.mkdir()
        with closing(sqlite3.connect(client / "conversation_summaries.db")) as database, database:
            database.execute("CREATE TABLE conversation_summaries (conversation_id, parent_conversation_id, nesting_depth)")
            database.execute("INSERT INTO conversation_summaries VALUES ('root', '', 0)")
        self.begin(1, rootConversationId=None)
        self.assertIsNotNone(self.stop(rootConversationId=None))

    def test_authenticated_retry_does_not_create_a_second_device_sequence(self):
        state = DashboardState()
        sink = Mock()
        callbacks = {"antigravity": lambda payload: record_completion(
            state, "antigravity", None, [sink], payload
        )}
        self.begin(1)
        receipt = self.stop()
        self.begin(2)
        next_receipt = self.stop()
        path = "/api/internal/completion/antigravity"
        self.assertEqual(dispatch_completion_action(path, "", "token", receipt, callbacks)[0], 401)
        for payload in (receipt, receipt, next_receipt):
            self.assertEqual(dispatch_completion_action(path, "token", "token", payload, callbacks)[0], 200)
        compact = state.device_snapshot()["antigravity"]
        sequences = compact["completion_sequences"]
        self.assertEqual(len(sequences), 2)
        self.assertLess(sequences[0], sequences[1])
        self.assertNotIn(receipt["id"], json.dumps(compact))
        self.assertEqual(build_completion_event("antigravity"), b"M5DASH_EVENT_V1|completion|antigravity")

    def test_install_is_idempotent_and_preserves_other_hook_groups(self):
        target = self.root / "hooks.json"
        other = {"existing": {"Stop": [{"command": "my-hook"}]}}
        target.write_text(json.dumps(other))
        paths = {"antigravity_hooks": target, "installed_app": self.root / "App with spaces"}
        with patch.object(install, "copy_app"), patch.object(install, "print", create=True):
            install.install_antigravity_completion_hook(paths)
            before = target.read_bytes()
            install.install_antigravity_completion_hook(paths)
        self.assertEqual(before, target.read_bytes())
        installed = json.loads(before)
        self.assertEqual(installed["existing"], other["existing"])
        hooks = installed["m5-stopwatch-completion"]
        self.assertEqual(hooks["PreInvocation"], hooks["Stop"])
        self.assertIn("antigravity_hook.py", hooks["Stop"][0]["command"])
