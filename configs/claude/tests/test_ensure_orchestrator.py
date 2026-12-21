"""ensure_orchestrator.py（background の窓口が無ければ起こす）のテスト。

実行: python3 -m unittest configs/claude/tests/test_ensure_orchestrator.py
"""

import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "configs/claude/skills/agents-orchestrator/scripts/ensure_orchestrator.py"
spec = importlib.util.spec_from_file_location("ensure_orchestrator", SCRIPT)
ensure_orchestrator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ensure_orchestrator)

LIVE = {101, 102}


def alive(pid):
    return pid in LIVE


class FakeClaude:
    def __init__(self, sessions, launch_output="backgrounded · abcd1234 · orchestrator\n", launch_code=0,
                 launched=None):
        self.sessions = sessions
        self.launch_output = launch_output
        self.launch_code = launch_code
        self.launched = launched  # 起こしたあとの一覧に出るセッション
        self.calls = []

    def __call__(self, args, cwd):
        self.calls.append((args, cwd))
        if args[:1] == ["agents"]:
            return 0, json.dumps(self.sessions)
        if self.launched and self.launch_code == 0:
            self.sessions = self.sessions + [self.launched]
        return self.launch_code, self.launch_output

    def launches(self):
        return [a for a, _ in self.calls if a[:1] != ["agents"]]


def bg(name="orchestrator", pid=None, sid="s-1", started=1, id_="aaaa1111", cwd=None):
    entry = {"name": name, "kind": "background", "sessionId": sid, "startedAt": started, "id": id_}
    if cwd:
        entry["cwd"] = str(cwd)
    if pid:
        entry["pid"] = pid
    return entry


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "hub"
        self.daemon_log = Path(self.tmp.name) / "daemon.log"
        env = mock.patch.dict(os.environ, {"AGENT_ORCHESTRATOR_NAME": "",
                                           "CLAUDE_DAEMON_LOG": str(self.daemon_log)})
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
        self.assertIn("起動した: abcd1234（名前 orchestrator）", (self.home / "state/orchestrator-ensure.log").read_text())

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
            fake.launches(),
            [["--bg", "--resume", "new", "-n", "orchestrator", "--permission-mode", "auto", "/agents-orchestrator"]],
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

    def log(self):
        return (self.home / "state/orchestrator-ensure.log").read_text(encoding="utf-8")

    def test_follows_a_resumed_copy_that_got_another_id_and_name(self):
        # --resume が写しを作り、名前が orchestrator-<話題> になった。名前で探すと見失い、30 分ごとに
        # 元のセッションをまた続けて、窓口が増えていた
        orig = bg(sid="6eada3f0-x", id_="6eada3f0", started=1)
        copy = bg(name="orchestrator-freeclass-reply-13", sid="938a76c1-x", id_="938a76c1", started=5, pid=101,
                  cwd="/somewhere/else")
        out = ("note: session 6eada3f0 is already running in the background, so this started a copy as 938a76c1. "
               "`claude attach 6eada3f0` opens the original.\nbackgrounded · 6eada3f0 · orchestrator\n")
        fake = FakeClaude([orig], launch_output=out, launched=copy)
        line, sid = self.run_ensure(fake, now=1000.0)
        self.assertEqual(sid, "938a76c1")
        self.assertIn("938a76c1（名前 orchestrator-freeclass-reply-13）", self.log())
        self.assertIn("写し", line)
        self.assertIn("名前が orchestrator になっていない", line)
        # 30 分後: 写しが動いていれば、何もしない（cwd が ~/hub でなくても、系譜で分かる）
        fake2 = FakeClaude([orig, copy])
        line, sid = self.run_ensure(fake2, now=1000.0 + 30 * 60)
        self.assertEqual(fake2.launches(), [])
        self.assertEqual(sid, "938a76c1")
        # 写しが止まったら、元ではなく写し（いちばん新しい会話）を続ける
        stopped = dict(copy)
        stopped.pop("pid")
        fake3 = FakeClaude([orig, stopped])
        self.run_ensure(fake3, now=1000.0 + 60 * 60)
        self.assertEqual(fake3.launches()[0][:5], ["--bg", "--resume", "938a76c1-x", "-n", "orchestrator"])

    def test_starts_fresh_when_a_resumed_copy_died_again(self):
        orig = bg(sid="orig-x", id_="0rig0001", started=1)
        copy = bg(name="orchestrator", sid="copy-x", id_="c0py0001", started=5, pid=101, cwd=self.home)
        self.run_ensure(FakeClaude([orig], launched=copy), now=1000.0)
        stopped = dict(copy)
        stopped.pop("pid")
        fake = FakeClaude([orig, stopped])
        self.run_ensure(fake, now=1000.0 + 60)
        self.assertEqual(fake.launches()[0][:3], ["--bg", "-n", "orchestrator"])

    def test_counts_orchestrator_copies_in_the_hub_made_before_the_lineage(self):
        orig = bg(sid="6eada3f0-x", id_="6eada3f0", started=1)
        copy = bg(name="orchestrator-freeclass-announce-13", sid="c49b-x", id_="c49b1212", started=5, pid=101,
                  cwd=self.home)
        fake = FakeClaude([orig, copy])
        line, sid = self.run_ensure(fake)
        self.assertEqual(fake.launches(), [])
        self.assertEqual(sid, "c49b1212")

    def test_does_not_count_a_worker_named_like_the_orchestrator(self):
        worker = bg(name="orchestrator-docs", sid="w", id_="w1", pid=101, cwd=self.home / "workers/orchestrator-docs")
        fake = FakeClaude([worker])
        self.run_ensure(fake)
        self.assertEqual(fake.launches()[0][:3], ["--bg", "-n", "orchestrator"])

    def test_keeps_the_newest_of_several_live_copies_and_logs_the_others_once(self):
        older = bg(name="orchestrator-a", sid="o", id_="938a76c1", started=5, pid=101, cwd=self.home)
        newer = bg(name="orchestrator-b", sid="n", id_="c49b1212", started=9, pid=102, cwd=self.home)
        fake = FakeClaude([older, newer])
        line, sid = self.run_ensure(fake)
        self.assertEqual(sid, "c49b1212")
        self.assertEqual(fake.launches(), [])
        self.assertIn("claude stop 938a76c1（名前 orchestrator-a）", line)
        self.assertIn("claude stop 938a76c1", self.log())
        self.run_ensure(FakeClaude([older, newer]))
        self.assertEqual(self.log().count("claude stop 938a76c1"), 1)
        # 片付いたら、また写しが増えたときにもう一度残す
        self.run_ensure(FakeClaude([newer]))
        self.run_ensure(FakeClaude([older, newer]))
        self.assertEqual(self.log().count("claude stop 938a76c1"), 2)

    def test_records_the_launched_session_in_the_lineage(self):
        woke = bg(sid="abcd-full", id_="abcd1234", started=9, pid=101, cwd=self.home)
        fake = FakeClaude([], launched=woke)
        self.run_ensure(fake)
        state = json.loads((self.home / "state/orchestrator-ensure.json").read_text())
        self.assertEqual(state["lineage"][-1]["sessionId"], "abcd-full")
        self.assertEqual(state["lineage"][-1]["name"], "orchestrator")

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


class AuthAndWaitTest(DecideTest):
    LOGGED_OUT = (
        "[2026-12-18T07:40:39.666Z] [supervisor] auth: proactive refresh succeeded\n"
        "[2026-12-18T16:13:08.837Z] [supervisor] auth: proactive refresh failed, signalling re-auth required\n"
        "[2026-12-18T16:13:08.839Z] [supervisor] auth: headless daemon cannot complete OAuth — run `claude auth login`\n"
        "[2026-12-18T21:24:51.313Z] [supervisor] auth: no token found, will re-check keychain every 30s\n"
    )

    def test_auth_problem_follows_the_last_auth_line(self):
        self.assertIsNone(ensure_orchestrator.auth_problem(self.daemon_log))  # ログが無い
        self.daemon_log.write_text(self.LOGGED_OUT)
        with mock.patch.dict(os.environ, {"TZ": "Asia/Tokyo"}):
            time.tzset()
            self.addCleanup(time.tzset)
            self.assertEqual(ensure_orchestrator.auth_problem(self.daemon_log), "2026-12-19 01:13")
        with open(self.daemon_log, "a") as f:
            f.write("[2026-12-21T02:34:36.382Z] [supervisor] auth: token found via keychain re-check\n")
        self.assertIsNone(ensure_orchestrator.auth_problem(self.daemon_log))

    def test_ensure_adds_the_login_warning(self):
        self.daemon_log.write_text(self.LOGGED_OUT)
        fake = FakeClaude([bg(pid=101)])
        line, sid = self.run_ensure(fake)
        self.assertEqual(sid, "aaaa1111")
        self.assertIn("ログインが切れている", line)
        self.assertIn("claude auth login", line)

    def test_tells_when_the_wait_is_missing_twice_in_a_row(self):
        fake = FakeClaude([bg(pid=101)])
        (self.home / "state").mkdir(parents=True)

        def ensure(waiting):
            return ensure_orchestrator.ensure(run=fake, home=self.home, now=1000.0, alive=alive,
                                              waiting=lambda _: waiting)[0]

        self.assertNotIn("wait が動いていない", ensure(False))  # 知らせを扱っている途中かもしれない
        self.assertIn("lazygtd の wait が動いていない", ensure(False))
        self.assertNotIn("wait が動いていない", ensure(True))
        self.assertNotIn("wait が動いていない", ensure(False))

    def test_waiter_running_follows_the_wait_lock(self):
        import fcntl
        state = self.home / "state"
        state.mkdir(parents=True)
        self.assertFalse(ensure_orchestrator.waiter_running(state))
        with open(state / "lazygtd-events.json.wait.lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertTrue(ensure_orchestrator.waiter_running(state))
        self.assertFalse(ensure_orchestrator.waiter_running(state))


class LaunchCommandTest(unittest.TestCase):
    def test_launches_claude_by_name_after_the_agent_env(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"CLAUDE": ""}):
            env_file = Path(d) / "agent-env.fish"
            env_file.write_text("")
            cmd = ensure_orchestrator.launch_command(["--bg", "-n", "orchestrator"], "/bin/fish", env_file)
            # 絶対パスでなく名前で呼ぶ（agent-env.fish が足すマシン固有の claude の関数を使う）
            self.assertEqual(cmd, ["/bin/fish", "--no-config", "-c",
                                   f"source '{env_file}'; 'claude' '--bg' '-n' 'orchestrator'"])

    def test_lists_sessions_and_runs_without_fish_directly(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"CLAUDE": "/x/claude"}):
            env_file = Path(d) / "agent-env.fish"
            env_file.write_text("")
            self.assertEqual(ensure_orchestrator.launch_command(["agents", "--json"], "/bin/fish", env_file),
                             ["/x/claude", "agents", "--json"])
            self.assertEqual(ensure_orchestrator.launch_command(["--bg"], None, env_file), ["/x/claude", "--bg"])
            self.assertEqual(ensure_orchestrator.launch_command(["--bg"], "/bin/fish", Path(d) / "none"),
                             ["/x/claude", "--bg"])
            self.assertEqual(ensure_orchestrator.launch_command(["--bg"], "/bin/fish", env_file)[3],
                             f"source '{env_file}'; '/x/claude' '--bg'")
