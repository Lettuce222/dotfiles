"""ensure_orchestrator.py（background の窓口が無ければ起こす）のテスト。

実行: python3 -m unittest configs/agent/tests/test_ensure_orchestrator.py
"""

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "configs/agent/skills/agents-orchestrator/scripts/ensure_orchestrator.py"
spec = importlib.util.spec_from_file_location("ensure_orchestrator", SCRIPT)
ensure_orchestrator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ensure_orchestrator)

LIVE = {101, 102}


def alive(pid):
    return pid in LIVE


class FakeClaude:
    def __init__(self, sessions, launch_output="backgrounded · abcd1234 · orchestrator\n", launch_code=0):
        self.sessions = sessions
        self.launch_output = launch_output
        self.launch_code = launch_code
        self.calls = []

    def __call__(self, args, cwd):
        self.calls.append((args, cwd))
        if args[:1] == ["agents"]:
            return 0, json.dumps(self.sessions)
        return self.launch_code, self.launch_output

    def launches(self):
        return [a for a, _ in self.calls if a[:1] != ["agents"]]


def bg(name="orchestrator", pid=None, sid="s-1", started=1, id_="aaaa1111"):
    entry = {"name": name, "kind": "background", "sessionId": sid, "startedAt": started, "id": id_}
    if pid:
        entry["pid"] = pid
    return entry


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "hub"
        env = mock.patch.dict(os.environ, {"AGENT_ORCHESTRATOR_NAME": ""})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_ensure(self, fake, now=1000.0):
        return ensure_orchestrator.ensure(run=fake, home=self.home, now=now, alive=alive)

    def test_starts_a_new_background_orchestrator_in_the_hub(self):
        fake = FakeClaude([bg(name="impl-x", pid=101)])
        line, sid = self.run_ensure(fake)
        self.assertEqual(sid, "abcd1234")
        self.assertEqual(
            fake.launches(), [["--bg", "-n", "orchestrator", "--permission-mode", "auto", "/agents-orchestrator"]]
        )
        self.assertEqual(fake.calls[-1][1], self.home)
        self.assertIn("起動した", line)
        self.assertIn("起動した（abcd1234）", (self.home / "state/orchestrator-ensure.log").read_text())

    def test_does_nothing_while_a_background_orchestrator_runs(self):
        fake = FakeClaude([bg(pid=101, id_="feed0001")])
        line, sid = self.run_ensure(fake)
        self.assertEqual(sid, "feed0001")
        self.assertEqual(fake.launches(), [])

    def test_does_not_start_a_second_session_beside_a_terminal_orchestrator(self):
        # 同じ名前が 2 つあると、SendMessage の宛先が決まらない
        fake = FakeClaude([{"name": "orchestrator", "kind": "interactive", "pid": 102, "sessionId": "t"}])
        line, sid = self.run_ensure(fake)
        self.assertIsNone(sid)
        self.assertEqual(fake.launches(), [])
        self.assertIn("端末の窓口", line)

    def test_resumes_the_latest_stopped_background_orchestrator(self):
        fake = FakeClaude([bg(sid="old", started=1), bg(sid="new", started=5, pid=999)])
        line, _ = self.run_ensure(fake)
        self.assertEqual(
            fake.launches(), [["--bg", "--resume", "new", "--permission-mode", "auto", "/agents-orchestrator"]]
        )
        self.assertIn("続けた", line)

    def test_starts_fresh_when_a_recent_resume_died_again(self):
        fake = FakeClaude([bg(sid="new", started=5)])
        self.run_ensure(fake, now=1000.0)
        fake2 = FakeClaude([bg(sid="new", started=5)])
        self.run_ensure(fake2, now=1000.0 + 60)
        self.assertEqual(fake2.launches()[0][:3], ["--bg", "-n", "orchestrator"])
        # 15 分を過ぎていれば、また続けてみる
        fake3 = FakeClaude([bg(sid="new", started=5)])
        self.run_ensure(fake3, now=1000.0 + 60 + 16 * 60)
        self.assertEqual(fake3.launches()[0][:3], ["--bg", "--resume", "new"])

    def test_off_switch_keeps_it_stopped(self):
        (self.home / "state").mkdir(parents=True)
        (self.home / "state/orchestrator-off").touch()
        fake = FakeClaude([])
        line, sid = self.run_ensure(fake)
        self.assertIsNone(sid)
        self.assertEqual(fake.calls, [])

    def test_reports_a_failed_launch(self):
        fake = FakeClaude([], launch_output="Workspace not trusted.", launch_code=1)
        line, sid = self.run_ensure(fake)
        self.assertIsNone(sid)
        self.assertIn("Workspace not trusted", line)

    def test_dry_run_launches_nothing(self):
        fake = FakeClaude([])
        line, sid = ensure_orchestrator.ensure(run=fake, home=self.home, dry_run=True, alive=alive)
        self.assertEqual(fake.launches(), [])
        self.assertIn("claude --bg -n orchestrator", line)

    def test_name_follows_the_environment(self):
        with mock.patch.dict(os.environ, {"AGENT_ORCHESTRATOR_NAME": "desk"}):
            fake = FakeClaude([bg(pid=101)])  # orchestrator という名前の別物は数えない
            self.run_ensure(fake)
        self.assertEqual(fake.launches()[0][:3], ["--bg", "-n", "desk"])


if __name__ == "__main__":
    unittest.main()
