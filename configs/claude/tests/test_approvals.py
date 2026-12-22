"""TUI の承認の記録（approvals.py）と、それを使う hook（external-post-guard.py、
approval-gate.py）のテスト。

実行: python3 -m unittest configs/claude/tests/test_approvals.py

hook と approvals.py をサブプロセスで呼ぶ。`claude agents --json` は PATH に置いた
偽の claude が返す。テスト用の承認記録は一時ディレクトリ内だけに作成する。
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
GUARD = HOOKS / "external-post-guard.py"
GATE = HOOKS / "approval-gate.py"
APPROVALS = HOOKS / "approvals.py"

sys.path.insert(0, str(HOOKS))
import approvals
sys.path.pop(0)

ORCH = "sess-orchestrator"  # A legacy display name must confer no privileges.
WORKER = "sess-worker"
OTHER_WORKER = "sess-other-worker"
INTERACTIVE = "sess-interactive"
BG_ORCH = "sess-bg-orchestrator"
WORKER_NAME = "impl-x-y"
SLACK = "mcp__slack__send_message"


class ApprovalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.dir = root / "approvals"
        bindir = root / "bin"
        bindir.mkdir()
        agents = root / "agents.json"
        agents.write_text(
            json.dumps(
                [
                    {"sessionId": ORCH, "name": "orchestrator", "kind": "interactive", "status": "busy"},
                    {"sessionId": WORKER, "name": WORKER_NAME, "kind": "background", "status": "busy"},
                    {"sessionId": OTHER_WORKER, "name": "impl-x-z", "kind": "background", "status": "busy"},
                    {"sessionId": INTERACTIVE, "name": "dotfiles-1a", "kind": "interactive", "status": "busy"},
                    {"sessionId": BG_ORCH, "name": "orchestrator", "kind": "background", "status": "busy"},
                ]
            )
        )
        fake = bindir / "claude"
        fake.write_text(f"#!/bin/sh\ncat '{agents}'\n")
        fake.chmod(0o755)
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("LAZYGTD_") and k != "CLAUDE_CODE_SESSION_ID"},
            "AGENT_APPROVALS_DIR": str(self.dir),
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
        }
        self.draft = root / "draft.md"
        self.draft.write_text("レビューありがとうございます。直しました。\n")

    def tearDown(self):
        self.tmp.cleanup()

    # --- helpers ---

    def add(self, kind, *args):
        """Build fixtures through the same constructors as the TUI hook."""
        fields = dict(zip(args[::2], args[1::2]))
        worker = fields.get("--worker", "impl-x-z")
        ttl = int(fields.get("--ttl", approvals.DEFAULT_TTL))
        note = fields.get("--note", "")
        try:
            if kind == "bash":
                records = [approvals.bash_record(fields["--command"], ttl, note, worker)]
            elif kind == "plan":
                records = approvals.plan_records(fields["--file"], note, worker)
            else:
                self.assertEqual(kind, "mcp")
                records = [approvals.mcp_record(fields["--tool"], json.loads(fields.get("--params", "{}")),
                                                fields.get("--body-file"), fields.get("--body-key"), ttl, note, worker)]
        except ValueError as error:
            return subprocess.CompletedProcess(args, 2, "", str(error))
        paths = [str(approvals.save(record, self.dir)) for record in records]
        return subprocess.CompletedProcess(args, 0, "\n".join(paths), "")

    def approve(self, *args):
        r = self.add(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return Path(r.stdout.strip())

    def run_hook(self, script, mode, tool_input, tool_name, session):
        payload = {"tool_name": tool_name, "tool_input": tool_input, "session_id": session}
        return subprocess.run(
            [sys.executable, str(script), *mode],
            input=json.dumps(payload),
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def hook(self, tool_input, tool_name="Bash", session=OTHER_WORKER):
        return self.run_hook(GUARD, [], tool_input, tool_name, session)

    def gate(self, mode, tool_input, tool_name="Bash", session=WORKER):
        return self.run_hook(GATE, [mode], tool_input, tool_name, session)

    def decision(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]

    def permission(self, r):
        """PermissionRequest の behavior。決めなかったとき（ダイアログのまま）は None。"""
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return None
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PermissionRequest")
        return out["decision"]["behavior"]

    def records(self):
        return sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []

    # --- Bash ---

    def test_matching_command_is_allowed_once(self):
        cmd = f"gh pr comment 12 --body-file {self.draft}"
        self.approve("bash", "--command", cmd, "--note", "#12 への返信")
        self.assertEqual(self.decision(self.hook({"command": cmd})), "allow")
        self.assertEqual(self.records(), [])
        # 2 回目はダイアログに戻る
        self.assertEqual(self.decision(self.hook({"command": cmd})), "ask")

    def test_command_without_body_is_allowed(self):
        self.approve("bash", "--command", "gh pr ready 12")
        self.assertEqual(self.decision(self.hook({"command": "  gh pr ready 12 "})), "allow")

    def test_other_command_asks_and_keeps_the_record(self):
        self.approve("bash", "--command", "gh pr ready 12")
        self.assertEqual(self.decision(self.hook({"command": "gh pr ready 13"})), "ask")
        self.assertEqual(self.decision(self.hook({"command": "gh pr merge 12"})), "ask")
        self.assertEqual(len(self.records()), 1)

    def test_expired_record_asks_and_is_removed(self):
        self.approve("bash", "--command", "gh pr ready 12", "--ttl", "1")
        time.sleep(1.2)
        self.assertEqual(self.decision(self.hook({"command": "gh pr ready 12"})), "ask")
        self.assertEqual(self.records(), [])

    def test_changed_body_file_asks(self):
        cmd = f"gh pr comment 12 --body-file {self.draft}"
        self.approve("bash", "--command", cmd)
        self.draft.write_text("書き換えた本文\n")
        r = self.hook({"command": cmd})
        self.assertEqual(self.decision(r), "ask")
        self.assertIn("変わりました", r.stdout)

    def test_worker_session_cannot_use_the_record(self):
        self.approve("bash", "--command", "gh pr ready 12")
        r = self.hook({"command": "gh pr ready 12"}, session=WORKER)
        self.assertEqual(self.decision(r), "ask")
        self.assertIn("worker", r.stdout)
        self.assertEqual(len(self.records()), 1)

    def test_text_rules_still_block_approved_commands(self):
        cmd = "gh pr comment 12 --body 'see ABC-1'"
        self.approve("bash", "--command", cmd)
        r = self.hook({"command": cmd})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(self.records()), 1)

    def test_writing_the_record_is_not_a_gh_write(self):
        cmd = f"python3 ~/.claude/hooks/approvals.py add bash --command 'gh pr comment 12 --body-file {self.draft}'"
        r = self.hook({"command": cmd})
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_missing_body_file_is_rejected(self):
        r = self.add("bash", "--command", "gh pr comment 1 --body-file /nope.md")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.records(), [])

    # --- MCP ---

    def slack_input(self, text=None, **extra):
        return {
            "channel_id": "C1",
            "thread_ts": "1730000000.000100",
            "text": self.draft.read_text().strip() if text is None else text,
            **extra,
        }

    def approve_slack(self):
        self.approve(
            "mcp",
            "--tool",
            SLACK,
            "--params",
            json.dumps({"channel_id": "C1", "thread_ts": "1730000000.000100"}),
            "--body-file",
            str(self.draft),
            "--body-key",
            "text",
        )

    def test_mcp_matching_call_is_allowed_once(self):
        self.approve_slack()
        self.assertEqual(self.decision(self.hook(self.slack_input(), tool_name=SLACK)), "allow")
        self.assertEqual(self.decision(self.hook(self.slack_input(), tool_name=SLACK)), "ask")

    def test_mcp_other_destination_asks(self):
        self.approve_slack()
        other = {**self.slack_input(), "channel_id": "C2"}
        self.assertEqual(self.decision(self.hook(other, tool_name=SLACK)), "ask")
        extra = self.slack_input(reply_broadcast=True)
        self.assertEqual(self.decision(self.hook(extra, tool_name=SLACK)), "ask")
        self.assertEqual(self.decision(self.hook(self.slack_input(), tool_name="mcp__slack__other")), "ask")
        self.assertEqual(len(self.records()), 1)

    def test_mcp_changed_text_asks(self):
        self.approve_slack()
        r = self.hook(self.slack_input(text="別の文面"), tool_name=SLACK)
        self.assertEqual(self.decision(r), "ask")
        self.assertIn("変わりました", r.stdout)

    def test_mcp_params_must_not_hold_the_body(self):
        r = self.add(
            "mcp", "--tool", SLACK, "--params", json.dumps({"channel_id": "C1", "text": "x"}), "--body-file", str(self.draft)
        )
        self.assertEqual(r.returncode, 2)

    # --- MCP: 入れ子の本文（Confluence の body.value、Jira の fields.description） ---

    CONFLUENCE = "mcp__plugin_x_atlassian__createConfluenceContent"
    PAGE = {"cloudId": "c1", "parent": {"spaceId": "123"}, "contentType": "page", "title": "議事録"}

    def page_input(self, value=None, **body):
        value = self.draft.read_text().strip() if value is None else value
        return {**self.PAGE, "body": {"format": "markdown", "value": value, **body}}

    def approve_page(self, params=None):
        params = {**self.PAGE, "body": {"format": "markdown"}} if params is None else params
        return self.add(
            "mcp", "--tool", self.CONFLUENCE, "--params", json.dumps(params),
            "--body-file", str(self.draft), "--body-key", "body.value",
        )

    def test_mcp_nested_body_is_allowed_once(self):
        self.assertEqual(self.approve_page().returncode, 0)
        r = self.hook(self.page_input(), tool_name=self.CONFLUENCE)
        self.assertEqual(self.decision(r), "allow", r.stdout)
        self.assertEqual(self.decision(self.hook(self.page_input(), tool_name=self.CONFLUENCE)), "ask")

    def test_mcp_nested_body_needs_the_rest_of_the_object_to_match(self):
        self.assertEqual(self.approve_page().returncode, 0)
        for call in (
            self.page_input(format="html"),
            self.page_input(extra="x"),
            {**self.page_input(), "title": "別の題"},
            {**self.page_input(), "draft": True},
            {**self.PAGE, "body": self.draft.read_text().strip()},
            {**self.PAGE, "body": {"format": "markdown"}, "text": self.draft.read_text().strip()},
        ):
            self.assertEqual(self.decision(self.hook(call, tool_name=self.CONFLUENCE)), "ask", call)
        r = self.hook(self.page_input("別の本文"), tool_name=self.CONFLUENCE)
        self.assertEqual(self.decision(r), "ask")
        self.assertIn("変わりました", r.stdout)
        self.assertEqual(len(self.records()), 1)

    def test_mcp_nested_body_without_other_fields(self):
        # params に body が無ければ、body は {"value": 本文} だけと一致する
        self.assertEqual(self.approve_page(self.PAGE).returncode, 0)
        self.assertEqual(self.decision(self.hook(self.page_input(), tool_name=self.CONFLUENCE)), "ask")
        call = {**self.PAGE, "body": {"value": self.draft.read_text()}}
        self.assertEqual(self.decision(self.hook(call, tool_name=self.CONFLUENCE)), "allow")

    def test_mcp_nested_body_key_and_params_are_checked(self):
        bad = [
            ({**self.PAGE, "body": {"format": "markdown", "value": "本文"}}, "body.value"),
            ({**self.PAGE, "body": "markdown"}, "body.value"),
            ({**self.PAGE, "body": {"format": "markdown"}, "text": "x"}, "body.value"),
            ({**self.PAGE, "body": {"format": "markdown"}}, "body"),
            (self.PAGE, "parent.value"),
            (self.PAGE, "body..value"),
        ]
        for params, key in bad:
            r = self.add(
                "mcp", "--tool", self.CONFLUENCE, "--params", json.dumps(params),
                "--body-file", str(self.draft), "--body-key", key,
            )
            self.assertEqual(r.returncode, 2, (params, key))
        self.assertEqual(self.records(), [])

    def test_mcp_body_under_a_non_prose_object(self):
        # Jira の editJiraIssue は本文を fields.description に入れる
        tool = "mcp__plugin_x_atlassian__editJiraIssue"
        params = {"cloudId": "c1", "issueIdOrKey": "ABC-1", "fields": {"labels": ["x"]}}
        self.approve("mcp", "--tool", tool, "--params", json.dumps(params),
                     "--body-file", str(self.draft), "--body-key", "fields.description")
        call = {**params, "fields": {"labels": ["x"], "description": self.draft.read_text()}}
        self.assertEqual(self.decision(self.hook({**params, "fields": {"labels": ["y"], "description": self.draft.read_text()}}, tool_name=tool)), "ask")
        self.assertEqual(self.decision(self.hook(call, tool_name=tool)), "allow")

    def test_worker_nested_body_is_allowed_by_the_guard(self):
        self.assertEqual(
            self.add(
                "mcp", "--tool", self.CONFLUENCE, "--params", json.dumps({**self.PAGE, "body": {"format": "markdown"}}),
                "--body-file", str(self.draft), "--body-key", "body.value", "--worker", WORKER_NAME,
            ).returncode,
            0,
        )
        # approval-gate.py は本文のある MCP を external-post-guard.py に任せる
        self.assertEqual(self.gate("pre", self.page_input(), tool_name=self.CONFLUENCE).stdout, "")
        self.assertEqual(self.decision(self.hook(self.page_input(), tool_name=self.CONFLUENCE, session=WORKER)), "allow")

    def test_no_session_can_issue_approvals_via_cli(self):
        for writer in (WORKER, INTERACTIVE, ORCH, BG_ORCH, ""):
            r = subprocess.run([sys.executable, str(APPROVALS), "add", "bash", "--command", "example"],
                               env={**self.env, "CLAUDE_CODE_SESSION_ID": writer}, capture_output=True)
            self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.records(), [])

    def test_unscoped_legacy_approval_cannot_be_used(self):
        rec = approvals.bash_record("example")
        approvals.save(rec, self.dir)
        for session in (WORKER, BG_ORCH, ORCH, INTERACTIVE):
            self.assertNotEqual(self.permission(self.gate("permission", {"command": "example"}, session=session)), "allow")
        self.assertEqual(len(self.records()), 1)

    def test_gate_denies_record_writes_in_every_session(self):
        cmds = [
            "python3 ~/.claude/hooks/approvals.py add bash --command 'git push --force'",
            "cp x.json ~/hub/state/approvals/x.json",
            f"cp x.json {self.dir}/x.json",
        ]
        for cmd in cmds:
            for session in (WORKER, INTERACTIVE, ORCH, BG_ORCH):
                self.assertEqual(self.decision(self.gate("pre", {"command": cmd}, session=session)), "deny", cmd)
        write = {"file_path": str(self.dir / "x.json"), "content": "{}"}
        self.assertEqual(self.decision(self.gate("pre", write, tool_name="Write", session=WORKER)), "deny")
        r = self.gate("pre", {"command": "python3 ~/.claude/hooks/approvals.py list"}, session=WORKER)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        other = {"file_path": str(Path(self.tmp.name) / "notes.md"), "content": "x"}
        r = self.gate("pre", other, tool_name="Write", session=WORKER)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_gate_denies_answering_lazygtd_questions_in_every_session(self):
        answers = ("lazygtd questions 12 1",
                   "lazygtd --db /tmp/t.sqlite3 questions '12' 2",
                   "lazygtd question-reply 12 'そうしてください'",
                   "lazygtd question-reason 12 まだ",
                   "python3 ~/.claude/skills/agents-orchestrator/scripts/lazygtd_events.py record 12 1")
        for command in answers:
            for session in (WORKER, INTERACTIVE, ORCH, BG_ORCH):
                self.assertEqual(self.decision(self.gate("pre", {"command": command}, session=session)), "deny", (command, session))
        for command in ("lazygtd questions",
                        "lazygtd question-import /tmp/q.json",
                        "lazygtd show 12 --with conversation",
                        "python3 ~/.claude/skills/agents-orchestrator/scripts/lazygtd_events.py answer 12"):
            r = self.gate("pre", {"command": command}, session=WORKER)
            self.assertEqual((r.returncode, r.stdout), (0, ""), f"a worker may still run: {command}")

    # --- worker の確認ダイアログ（PermissionRequest） ---

    def test_worker_dialog_is_denied_with_guidance(self):
        r = self.gate("permission", {"command": "git push --force origin HEAD"})
        self.assertEqual(self.permission(r), "deny")
        message = json.loads(r.stdout)["hookSpecificOutput"]["decision"]["message"]
        self.assertIn("作業報告", message)
        self.assertNotIn("SendMessage", message)
        self.assertIn("git push --force origin HEAD", message)
        self.assertNotIn("orchestrator", message)

    def test_interactive_sessions_keep_the_dialog(self):
        for session in (ORCH, INTERACTIVE, "sess-unknown"):
            r = self.gate("permission", {"command": "git push --force origin HEAD"}, session=session)
            self.assertIsNone(self.permission(r), session)

    def test_worker_record_allows_that_worker_once(self):
        cmd = "git push --force origin HEAD"
        self.approve("bash", "--command", cmd, "--worker", WORKER_NAME)
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd})), "allow")
        self.assertEqual(self.records(), [])
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd})), "deny")

    def test_worker_record_allows_in_pre_tool_use(self):
        cmd = "rm -rf build"
        self.approve("bash", "--command", cmd, "--worker", WORKER_NAME)
        self.assertEqual(self.decision(self.gate("pre", {"command": cmd})), "allow")
        self.assertEqual(self.records(), [])
        r = self.gate("pre", {"command": cmd})
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_worker_record_is_not_for_other_sessions_or_commands(self):
        cmd = "git push --force origin HEAD"
        self.approve("bash", "--command", cmd, "--worker", WORKER_NAME)
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd}, session=OTHER_WORKER)), "deny")
        self.assertIsNone(self.permission(self.gate("permission", {"command": cmd}, session=ORCH)))
        self.assertIsNone(self.permission(self.gate("permission", {"command": cmd}, session=INTERACTIVE)))
        r = self.gate("pre", {"command": cmd}, session=OTHER_WORKER)
        self.assertEqual(r.stdout, "")
        other = self.gate("permission", {"command": "git push --force origin main"})
        self.assertEqual(self.permission(other), "deny")
        self.assertEqual(len(self.records()), 1)

    def test_other_workers_record_is_not_for_this_worker(self):
        cmd = "git push --force origin HEAD"
        self.approve("bash", "--command", cmd)
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd})), "deny")
        self.assertEqual(len(self.records()), 1)

    def test_expired_worker_record_is_denied(self):
        cmd = "git push --force origin HEAD"
        self.approve("bash", "--command", cmd, "--worker", WORKER_NAME, "--ttl", "1")
        time.sleep(1.2)
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd})), "deny")
        self.assertEqual(self.records(), [])

    def test_worker_gh_write_with_record_is_allowed_by_the_guard(self):
        cmd = f"gh pr comment 12 --body-file {self.draft}"
        self.approve("bash", "--command", cmd, "--worker", WORKER_NAME)
        # gh の書き込みは external-post-guard.py が記録を使う。gate の pre は触らない
        r = self.gate("pre", {"command": cmd})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.decision(self.hook({"command": cmd}, session=WORKER)), "allow")
        self.assertEqual(self.records(), [])

    def test_worker_gh_write_without_record_asks_then_is_denied(self):
        cmd = f"gh pr comment 12 --body-file {self.draft}"
        self.assertEqual(self.decision(self.hook({"command": cmd}, session=WORKER)), "ask")
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd})), "deny")

    def test_old_thread_record_still_works(self):
        # 名前を変える前の"thread" の key で書かれた記録も通す
        cmd = "git push --force origin HEAD"
        path = self.approve("bash", "--command", cmd, "--worker", WORKER_NAME)
        rec = json.loads(path.read_text())
        self.assertEqual(rec["worker"], WORKER_NAME)
        self.assertNotIn("thread", rec)
        rec["thread"] = rec.pop("worker")
        path.write_text(json.dumps(rec))
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd}, session=OTHER_WORKER)), "deny")
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd})), "allow")
        self.assertEqual(self.records(), [])

    def test_worker_mcp_record_without_body(self):
        tool = "mcp__slack__add_reaction"
        params = {"channel_id": "C1", "timestamp": "1.2", "name": "eyes"}
        self.approve("mcp", "--tool", tool, "--params", json.dumps(params), "--worker", WORKER_NAME)
        self.assertEqual(self.permission(self.gate("permission", {**params, "name": "+1"}, tool_name=tool)), "deny")
        self.assertEqual(self.permission(self.gate("permission", params, tool_name=tool)), "allow")
        self.assertEqual(self.records(), [])

    # --- PreToolUse で使った記録と、同じ呼び出しの PermissionRequest ---
    # ほかの PreToolUse hook（プラグインのものなど）が ask を返すと、こちらが allow でも
    # ダイアログ（PermissionRequest）が出る。記録はもう無いので、使った印で 1 度だけ通す。

    UPLOAD = "mcp__example__begin_upload"

    def upload_input(self):
        return {"name": "report", "group_id": 7, "files": [{"path": "index.html", "bytes": 10}],
                "description": self.draft.read_text().strip()}

    def approve_upload(self):
        params = {k: v for k, v in self.upload_input().items() if k != "description"}
        self.approve(
            "mcp", "--tool", self.UPLOAD, "--params", json.dumps(params),
            "--body-file", str(self.draft), "--body-key", "description", "--worker", WORKER_NAME,
        )

    def used(self):
        d = self.dir / "used"
        return sorted(d.glob("*.json")) if d.is_dir() else []

    def test_mcp_record_taken_in_pre_tool_use_also_passes_the_dialog_once(self):
        self.approve_upload()
        tin = self.upload_input()
        # 1 回目: PreToolUse で guard が記録を使い、続く PermissionRequest も通る
        self.assertEqual(self.gate("pre", tin, tool_name=self.UPLOAD).stdout, "")
        self.assertEqual(self.decision(self.hook(tin, tool_name=self.UPLOAD, session=WORKER)), "allow")
        self.assertEqual(self.records(), [])
        self.assertEqual(self.permission(self.gate("permission", tin, tool_name=self.UPLOAD)), "allow")
        self.assertEqual(self.used(), [])
        # 2 回目: 記録も印も無いので、guard は ask、ダイアログは断る
        self.assertEqual(self.decision(self.hook(tin, tool_name=self.UPLOAD, session=WORKER)), "ask")
        self.assertEqual(self.permission(self.gate("permission", tin, tool_name=self.UPLOAD)), "deny")

    def test_bash_record_taken_in_pre_tool_use_also_passes_the_dialog_once(self):
        cmd = "git push --force origin HEAD"
        self.approve("bash", "--command", cmd, "--worker", WORKER_NAME)
        self.assertEqual(self.decision(self.gate("pre", {"command": cmd})), "allow")
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd})), "allow")
        self.assertEqual(self.gate("pre", {"command": cmd}).stdout, "")
        self.assertEqual(self.permission(self.gate("permission", {"command": cmd})), "deny")

    def test_used_record_is_only_for_the_same_session_and_input(self):
        self.approve_upload()
        tin = self.upload_input()
        self.assertEqual(self.decision(self.hook(tin, tool_name=self.UPLOAD, session=WORKER)), "allow")
        changed = {**tin, "group_id": 8}
        self.assertEqual(self.permission(self.gate("permission", changed, tool_name=self.UPLOAD)), "deny")
        other = self.gate("permission", tin, tool_name=self.UPLOAD, session=OTHER_WORKER)
        self.assertEqual(self.permission(other), "deny")
        self.assertEqual(self.permission(self.gate("permission", tin, tool_name="mcp__example__other")), "deny")
        self.assertEqual(len(self.used()), 1)
        self.assertEqual(self.permission(self.gate("permission", tin, tool_name=self.UPLOAD)), "allow")

    def test_a_call_that_ran_drops_its_used_record(self):
        # ダイアログ無しで実行された呼び出しの印は、PostToolUse で消える。
        # 同じ入力の次の呼び出しが、その印でダイアログを通ることはない
        self.approve_upload()
        tin = self.upload_input()
        self.assertEqual(self.decision(self.hook(tin, tool_name=self.UPLOAD, session=WORKER)), "allow")
        self.assertEqual(len(self.used()), 1)
        r = self.gate("post", tin, tool_name=self.UPLOAD)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.used(), [])
        self.assertEqual(self.permission(self.gate("permission", tin, tool_name=self.UPLOAD)), "deny")

    def test_expired_used_record_is_denied(self):
        self.approve_upload()
        tin = self.upload_input()
        self.assertEqual(self.decision(self.hook(tin, tool_name=self.UPLOAD, session=WORKER)), "allow")
        [marker] = self.used()
        data = json.loads(marker.read_text())
        data["expires_at"] = time.time() - 1
        marker.write_text(json.dumps(data))
        self.assertEqual(self.permission(self.gate("permission", tin, tool_name=self.UPLOAD)), "deny")
        self.assertEqual(self.used(), [])

    def test_used_record_does_not_count_as_a_live_record(self):
        self.approve_upload()
        self.assertEqual(self.decision(self.hook(self.upload_input(), tool_name=self.UPLOAD, session=WORKER)), "allow")
        r = subprocess.run([sys.executable, str(APPROVALS), "list"], env=self.env, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    # --- lazygtd の承認 ---

    def test_legacy_name_does_not_grant_privileges(self):
        self.env["AGENT_ORCHESTRATOR_NAME"] = WORKER_NAME
        for session in (BG_ORCH, WORKER):
            r = self.gate("permission", {"command": "example"}, session=session)
            self.assertEqual(self.permission(r), "deny")
            self.assertNotIn("orchestrator", r.stdout)

    def test_managed_worker_defers_without_allowing_or_consuming_a_record(self):
        self.env["LAZYGTD_WORKER_HOOKS"] = "1"
        call = {"command": "example"}
        self.assertEqual(self.permission(self.gate("permission", call)), "deny")
        self.env.update(LAZYGTD_ITEM="1", LAZYGTD_RUN="2", LAZYGTD_DB=str(self.dir / "test.db"))
        self.approve("bash", "--command", "example", "--worker", WORKER_NAME)
        self.assertIsNone(self.permission(self.gate("permission", call)))
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.decision(self.gate("pre", {"command": "lazygtd questions 1 1"})), "deny")
        self.assertEqual(self.decision(self.gate("pre", {"command": "approvals.py add bash"})), "deny")

    def test_background_questions_stop_with_a_report(self):
        for session in (WORKER, BG_ORCH):
            r = self.gate("permission", {}, tool_name="AskUserQuestion", session=session)
            self.assertEqual(self.permission(r), "deny")
            self.assertIn("作業報告", r.stdout)
        self.assertIsNone(self.permission(self.gate("permission", {}, tool_name="AskUserQuestion", session=ORCH)))

    def test_no_session_runs_the_tui_approval_hook(self):
        for cmd in (
            "~/.claude/hooks/lazygtd-approval.py < q.json",
            "python3 ~/.claude/hooks/lazygtd-approval.py",
            "cat q.json | env X=1 /Users/x/.claude/hooks/lazygtd-approval.py",
            "echo ok && python3 -I configs/claude/hooks/lazygtd-approval.py",
        ):
            for session in (ORCH, WORKER, INTERACTIVE):
                self.assertEqual(self.decision(self.gate("pre", {"command": cmd}, session=session)), "deny", (cmd, session))
        for cmd in (
            "git add configs/claude/hooks/lazygtd-approval.py",
            "python3 -m unittest configs/claude/tests/test_lazygtd_approval.py",
            "sed -n 1,20p configs/claude/hooks/lazygtd-approval.py",
        ):
            self.assertEqual(self.gate("pre", {"command": cmd}, session=WORKER).stdout.strip(), "", cmd)

    def test_only_named_worker_can_request_its_own_approval(self):
        root = Path(self.tmp.name)
        for kind in ("approval", "send", "worker"):
            (root / f"{kind}.json").write_text(json.dumps({"kind": kind, "title": "x", "body": "x"}))
        for kind in ("approval", "send"):
            cmd = f"lazygtd question-import {root / (kind + '.json')}"
            self.assertEqual(self.decision(self.gate("pre", {"command": cmd})), "deny", kind)
            self.assertEqual(self.decision(self.gate("pre", {"command": cmd}, session=ORCH)), "deny")
            (root / f"{kind}.json").write_text(json.dumps({"kind": kind, "action": {"worker": WORKER_NAME}}))
            self.assertEqual(self.gate("pre", {"command": cmd}).stdout.strip(), "")
            self.assertEqual(self.decision(self.gate("pre", {"command": cmd}, session=OTHER_WORKER)), "deny")
        worker_question = f"lazygtd question-import {root / 'worker.json'}"
        self.assertEqual(self.gate("pre", {"command": worker_question}).stdout.strip(), "")

    def test_approval_question_with_a_body_file_needs_its_draft(self):
        # lazygtd-approval.py refuses such a question when the user approves it, so the import stops it.
        root = Path(self.tmp.name)
        body = root / "pr-body.md"
        body.write_text("本文\n")
        other = root / "other.md"
        other.write_text("x\n")
        pr = f"gh pr create --repo o/r --head b --title t --body-file {body}"

        def imported(name, **question):
            path = root / f"{name}.json"
            question.setdefault("action", {"type": "bash"})["worker"] = WORKER_NAME
            path.write_text(json.dumps({"kind": "approval", "title": "x", "body": "x", **question}))
            r = self.gate("pre", {"command": f"lazygtd question-import {path}"}, session=WORKER)
            return self.decision(r) if r.stdout.strip() else None

        self.assertEqual(imported("no-draft", command=pr, action={"type": "bash", "worker": "w-1"}), "deny")
        self.assertEqual(imported("no-action", command=pr), "deny")
        self.assertEqual(imported("other-draft", command=pr, draft_path=str(other), draft_sha256="0"), "deny")
        self.assertEqual(
            imported("send", command=pr, kind="send", destination="https://example.com/x", draft_path=str(other), draft_sha256="0"),
            "deny",
        )
        self.assertIsNone(imported("with-draft", command=pr, draft_path=str(body), draft_sha256="0"))
        self.assertIsNone(imported("no-body", command="gh pr ready 3 --repo o/r"))
        self.assertIsNone(imported("mcp", action={"type": "mcp", "tool": "mcp__x__y", "params": {}}))
        r = self.gate("pre", {"command": f"lazygtd question-import {root / 'no-draft.json'}"}, session=WORKER)
        self.assertIn("draft_path", json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"])

    # --- 計画: 多くの呼び出しを 1 つの承認で ---

    JOIN = "mcp__slack__join_channel"

    def write_plan(self, n=3):
        calls = []
        for i in range(1, n + 1):
            calls.append({"tool": self.JOIN, "params": {"channel_id": f"C{i}"}})
            calls.append({"tool": SLACK, "params": {"channel_id": f"C{i}"}, "body_key": "text", "body": f"C{i} へのお知らせです。"})
        plan = Path(self.tmp.name) / "plan.json"
        plan.write_text(json.dumps({"calls": calls}, ensure_ascii=False, indent=1))
        return plan

    def test_plan_lets_each_planned_call_through_once(self):
        plan = self.write_plan(3)
        self.approve("plan", "--file", str(plan), "--worker", WORKER_NAME, "--note", "お知らせ")
        self.assertEqual(len(self.records()), 6)
        for i in (1, 2, 3):
            join = {"channel_id": f"C{i}"}
            send = {"channel_id": f"C{i}", "text": f"C{i} へのお知らせです。"}
            self.assertEqual(self.decision(self.gate("pre", join, tool_name=self.JOIN)), "allow")
            self.assertEqual(self.gate("pre", send, tool_name=SLACK).stdout, "")  # 本文は guard に任せる
            self.assertEqual(self.decision(self.hook(send, tool_name=SLACK, session=WORKER)), "allow")
            # 実行された（PostToolUse）。2 回目は通らない
            self.gate("post", join, tool_name=self.JOIN)
            self.gate("post", send, tool_name=SLACK)
            self.assertEqual(self.gate("pre", join, tool_name=self.JOIN).stdout, "")
            self.assertEqual(self.permission(self.gate("permission", join, tool_name=self.JOIN)), "deny")
            self.assertEqual(self.decision(self.hook(send, tool_name=SLACK, session=WORKER)), "ask")
        self.assertEqual(self.records(), [])

    def test_plan_does_not_cover_other_calls_bodies_or_sessions(self):
        plan = self.write_plan(2)
        self.approve("plan", "--file", str(plan), "--worker", WORKER_NAME)
        # 計画に無い送り先、本文違い、計画に無いツール
        outside = {"channel_id": "C9", "text": "C1 へのお知らせです。"}
        self.assertEqual(self.decision(self.hook(outside, tool_name=SLACK, session=WORKER)), "ask")
        changed = {"channel_id": "C1", "text": "C1 へのお知らせです。追記"}
        self.assertEqual(self.decision(self.hook(changed, tool_name=SLACK, session=WORKER)), "ask")
        self.assertEqual(self.permission(self.gate("permission", {"channel_id": "C9"}, tool_name=self.JOIN)), "deny")
        self.assertEqual(
            self.permission(self.gate("permission", {"channel_id": "C1"}, tool_name="mcp__slack__leave_channel")), "deny"
        )
        # 記録に書いた worker でなければ使えない
        self.assertEqual(self.permission(self.gate("permission", {"channel_id": "C1"}, tool_name=self.JOIN, session=OTHER_WORKER)), "deny")
        self.assertEqual(len(self.records()), 4)

    def test_plan_lifetime_grows_with_the_calls_up_to_a_limit(self):
        hooks = str(APPROVALS.parent)
        sys.path.insert(0, hooks)
        try:
            import approvals
        finally:
            sys.path.remove(hooks)
        self.assertEqual(approvals.plan_ttl(1), 31 * 60)
        self.assertEqual(approvals.plan_ttl(75), 105 * 60)
        self.assertEqual(approvals.plan_ttl(150), 3 * 60 * 60)
        self.assertEqual(approvals.plan_ttl(200), 3 * 60 * 60)
        r = self.add("plan", "--file", str(self.write_plan(1)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(r.stdout.split()), 2)  # 呼び出しごとに 1 行
        rec = json.loads(Path(r.stdout.split()[0]).read_text())
        self.assertEqual(rec["expires_at"] - rec["created_at"], approvals.plan_ttl(2))

    def test_plan_check_prints_the_list_and_catches_prose_problems(self):
        plan = self.write_plan(2)
        r = subprocess.run([sys.executable, str(APPROVALS), "plan", str(plan)], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sha256: " + hashlib.sha256(plan.read_bytes()).hexdigest(), r.stdout)
        self.assertIn("呼び出し: 4 件", r.stdout)
        self.assertIn(f"4. {SLACK}", r.stdout)
        data = json.loads(plan.read_text())
        data["calls"][1]["body"] = "12/9 に送ります"
        plan.write_text(json.dumps(data, ensure_ascii=False))
        r = subprocess.run([sys.executable, str(APPROVALS), "plan", str(plan)], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("2 件目", r.stderr)

    def test_worker_cannot_write_plan_records(self):
        plan = self.write_plan(1)
        r = self.gate("pre", {"command": f"python3 ~/.claude/hooks/approvals.py add plan --file {plan}"})
        self.assertEqual(self.decision(r), "deny")

    def test_import_of_a_broken_plan_question_is_denied(self):
        root = Path(self.tmp.name)
        good = self.write_plan(1)
        bad = root / "bad-plan.json"
        bad.write_text(json.dumps({"calls": [{"tool": SLACK, "params": {"text": "本文"}}]}))

        def imported(name, draft):
            path = root / f"{name}.json"
            q = {"kind": "send", "title": "x", "body": "x", "destination": "2 件", "action": {"type": "plan", "worker": WORKER_NAME}}
            if draft:
                q.update(draft_path=str(draft), draft_sha256="0")
            path.write_text(json.dumps(q))
            r = self.gate("pre", {"command": f"lazygtd question-import {path}"}, session=WORKER)
            return self.decision(r) if r.stdout.strip() else None

        self.assertIsNone(imported("good", good))
        self.assertEqual(imported("bad", bad), "deny")
        self.assertEqual(imported("none", None), "deny")

    def test_show_finds_only_the_record_written_for_a_lazygtd_question(self):
        path = self.approve("bash", "--command", "git push origin HEAD:main")
        show = lambda n: subprocess.run(
            [sys.executable, str(APPROVALS), "show", "--question", str(n)],
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(show(7).returncode, 4)
        rec = json.loads(path.read_text())
        rec.update(question=7, source="lazygtd")
        path.write_text(json.dumps(rec))
        r = show(7)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["command"], "git push origin HEAD:main")
        self.assertEqual(show(8).returncode, 4)


if __name__ == "__main__":
    unittest.main()
