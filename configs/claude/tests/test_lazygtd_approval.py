"""lazygtd の TUI が承認のときに呼ぶ hook（lazygtd-approval.py）のテスト。

実行: python3 -m unittest configs/claude/tests/test_lazygtd_approval.py

プロセスの親子は偽の読み取り（pid → (親の pid, 実行ファイル, 引数)）で作る。記録は一時フォルダに書く。
"""

import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
sys.path.insert(0, str(HOOKS))
sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("lazygtd_approval", HOOKS / "lazygtd-approval.py")
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)
import approvals  # noqa: E402

LAZYGTD = "/Users/someone/.local/bin/lazygtd"
FISH = "/opt/homebrew/Cellar/fish/4.3.3/bin/fish"
ORCA = "/Applications/Orca Agents.app/Contents/MacOS/Orca Agents"
CLAUDE = "/Users/someone/.local/share/claude/versions/2.1.332"


def tree(*procs):
    """procs は上へ向かう (実行ファイル, 引数) の並び。pid は 100, 101, … で、最後の親は 1。"""
    table = {}
    for i, (path, args) in enumerate(procs):
        pid = 100 + i
        table[pid] = (pid + 1 if i + 1 < len(procs) else 1, path, args)
    return lambda pid: table[pid]


def check(*procs):
    hook.check_tui(start=100, read=tree(*procs), trusted={LAZYGTD})


class ProcessTreeTest(unittest.TestCase):
    def test_a_person_s_terminal_passes(self):
        check((LAZYGTD, "lazygtd"), (FISH, "-fish -l"), ("/usr/bin/login", "login -flpq u"), (ORCA, "Orca Agents"))
        check((LAZYGTD, "lazygtd"), ("/bin/zsh", "-zsh"), ("/opt/homebrew/bin/tmux", "tmux new -s main"))

    def test_anything_else_is_refused(self):
        cases = {
            "parent is not lazygtd": [("/bin/zsh", "zsh"), (FISH, "fish"), ("/usr/bin/login", "login")],
            "lazygtd under a pty driver": [(LAZYGTD, "lazygtd"), ("/usr/bin/script", "script -q"), (FISH, "fish"),
                                           ("/usr/bin/login", "login")],
            "lazygtd under python": [(LAZYGTD, "lazygtd"), ("/usr/bin/python3", "python3 drive.py"),
                                     ("/opt/homebrew/bin/tmux", "tmux")],
            "under Claude Code": [(LAZYGTD, "lazygtd"), ("/bin/zsh", "zsh -c"), (CLAUDE, "claude bg-spare"),
                                  ("/usr/bin/login", "login")],
            "under the claude link": [(LAZYGTD, "lazygtd"), ("/bin/zsh", "zsh"), ("/x/bin/claude", "claude"),
                                      ("/usr/bin/login", "login")],
            "under node claude-code": [(LAZYGTD, "lazygtd"), ("/bin/zsh", "zsh"),
                                       ("/usr/local/bin/node", "node /x/@anthropic-ai/claude-code/cli.js"),
                                       ("/usr/bin/login", "login")],
            "another tmux server": [(LAZYGTD, "lazygtd"), (FISH, "fish"), ("/opt/homebrew/bin/tmux", "tmux -L test new")],
            "another tmux socket": [(LAZYGTD, "lazygtd"), (FISH, "fish"), ("/opt/homebrew/bin/tmux", "tmux -S/tmp/s new")],
            "no terminal": [(LAZYGTD, "lazygtd"), (FISH, "fish")],
        }
        for name, procs in cases.items():
            with self.subTest(name), self.assertRaises(hook.Refused):
                check(*procs)


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.dir = root / "approvals"
        self.token = root / "token"
        self.token.write_text("ab" * 32)
        self.draft = root / "draft.md"
        self.draft.write_text("レビューありがとうございます。\n")
        self.digest = hashlib.sha256(self.draft.read_bytes()).hexdigest()
        self.checked = []

    def tearDown(self):
        self.tmp.cleanup()

    def question(self, **fields):
        q = {"question": 7, "kind": "approval", "item_id": 12, "run_id": None, "title": "push する",
             "body": "x", "choice": {"id": 1, "label": "承認する"}, "command": "git push --force origin HEAD",
             "draft_path": None, "draft_sha256": None, "destination": None, "action": {"type":"bash", "worker":"impl-x"}, "token": "ab" * 32}
        q.update(fields)
        return q

    def run_hook(self, question, tui=True):
        def check():
            self.checked.append(True)
            if not tui:
                raise hook.Refused("TUI ではない")
        err = io.StringIO()
        old = sys.stderr
        sys.stderr = err
        try:
            code = hook.main(
                stdin=io.StringIO(json.dumps(question)),
                env={"LAZYGTD_APPROVAL_TOKEN_FILE": str(self.token)},
                check=check,
                directory=self.dir,
            )
        finally:
            sys.stderr = old
        return code, err.getvalue()

    def records(self):
        return [rec for _, rec in approvals.load_all(self.dir)]

    def test_a_bash_approval_writes_a_scoped_record_once(self):
        code, err = self.run_hook(self.question())
        self.assertEqual(code, 0, err)
        [rec] = self.records()
        self.assertEqual(rec["command"], "git push --force origin HEAD")
        self.assertEqual((rec["question"], rec["item"], rec["source"], rec["worker"]), (7, 12, "lazygtd", "impl-x"))
        self.assertIn("#7", rec["note"])
        # 同じ問いでもう 1 件は書かない
        self.assertEqual(self.run_hook(self.question())[0], 0)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(approvals.for_question(7, self.dir)["id"], rec["id"])

    def test_no_default_recipient(self):
        for action in (None, {"type": "bash"}, {"type": "bash", "worker": None}):
            self.assertEqual(self.run_hook(self.question(action=action))[0], 1)
        self.assertEqual(self.records(), [])

    def test_a_worker_approval_is_for_that_worker(self):
        code, err = self.run_hook(self.question(action={"type": "bash", "worker": "impl-x"}))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.records()[0]["worker"], "impl-x")

    def test_a_worker_that_has_not_started_yet_can_be_approved(self):
        # まだ居ない名前でも記録を書く（lazygtd の問い #10）
        send = dict(question=10, kind="send", destination="example.invalid/pr/660", draft_path=str(self.draft),
                    draft_sha256=self.digest, command=f"gh pr edit 660 --repo o/r --body-file {self.draft}",
                    action={"type": "bash", "worker": "chore-roadmap-660-edit"})
        code, err = self.run_hook(self.question(**send))
        self.assertEqual(code, 0, err)
        [rec] = self.records()
        self.assertEqual((rec["question"], rec["worker"]), (10, "chore-roadmap-660-edit"))
        # その名前の background セッションだけが使える
        call = {"command": send["command"]}
        worker = {"kind": "background", "name": "chore-roadmap-660-edit"}
        self.assertFalse(approvals.allowed_for(rec, {"kind": "background", "name": "impl-x"}))
        self.assertFalse(approvals.allowed_for(rec, {"kind": "background", "name": "orchestrator"}))
        self.assertTrue(approvals.allowed_for(rec, worker))
        self.assertTrue(approvals.match(rec, "Bash", call)[0])

    def test_a_worker_name_must_be_a_name(self):
        for i, name in enumerate(["", " ", "a b", "x;rm", "-x", None, "a" * 65, 3]):
            code, err = self.run_hook(self.question(question=20 + i, action={"type": "bash", "worker": name}))
            self.assertEqual(code, 1, name)
            self.assertIn("action.worker", err)
        self.assertEqual(self.records(), [])

    def test_a_send_by_gh_needs_the_draft_as_its_only_body(self):
        send = dict(kind="send", destination="example.invalid/pr/1", draft_path=str(self.draft),
                    draft_sha256=self.digest, command=f"gh pr comment 1 --body-file {self.draft}")
        code, err = self.run_hook(self.question(**send))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.records()[0]["files"], {str(self.draft): self.digest})
        other = Path(self.tmp.name) / "other.md"
        other.write_text("ほかの本文")
        for i, fields in enumerate([
            {"command": f"gh pr comment 1 --body-file {other}"},
            {"command": "gh pr comment 1 --body x"},
            {"draft_sha256": "0" * 64},
            {"draft_path": None},
        ]):
            code, _ = self.run_hook(self.question(question=20 + i, **{**send, **fields}))
            self.assertEqual(code, 1, fields)
        # 問いに下書きが無いのに本文のファイルを読むコマンド
        self.assertEqual(self.run_hook(self.question(question=30, command=f"gh pr comment 1 --body-file {other}"))[0], 1)

    def test_a_changed_draft_is_refused(self):
        send = dict(kind="send", destination="x", draft_path=str(self.draft), draft_sha256=self.digest,
                    command=f"gh pr comment 1 --body-file {self.draft}")
        self.draft.write_text("書き換えた本文")
        self.assertEqual(self.run_hook(self.question(**send))[0], 1)
        self.assertEqual(self.records(), [])

    def test_an_mcp_send_takes_the_draft_as_its_body(self):
        action = {"type": "mcp", "tool": "mcp__slack__send_message", "params": {"channel_id": "C1"},
                  "body_key": "text", "worker": "impl-x"}
        send = dict(kind="send", destination="#c1", draft_path=str(self.draft), draft_sha256=self.digest,
                    command=None, action=action)
        code, err = self.run_hook(self.question(**send))
        self.assertEqual(code, 0, err)
        [rec] = self.records()
        self.assertEqual((rec["tool"], rec["params"], rec["body_key"]), (action["tool"], {"channel_id": "C1"}, "text"))
        ok, _ = approvals.match(rec, action["tool"], {"channel_id": "C1", "text": self.draft.read_text()})
        self.assertTrue(ok)
        for i, bad in enumerate([
            {"action": {**action, "tool": "Bash"}},
            {"action": {**action, "params": {"channel_id": "C1", "text": "本文"}}},
            {"action": {**action, "body_key": None}},
            {"command": "echo"},
            {"action": {**action, "type": "other"}},
        ]):
            self.assertEqual(self.run_hook(self.question(question=40 + i, **{**send, **bad}))[0], 1, bad)

    def write_plan(self, calls):
        plan = Path(self.tmp.name) / "plan.json"
        plan.write_text(json.dumps({"calls": calls}, ensure_ascii=False, indent=1))
        return plan, hashlib.sha256(plan.read_bytes()).hexdigest()

    def plan_question(self, plan, digest, **fields):
        q = self.question(kind="send", destination="3 件（一覧は計画）", draft_path=str(plan),
                          draft_sha256=digest, command=None, action={"type": "plan", "worker": "impl-x"})
        q.update(fields)
        return q

    def test_a_plan_writes_one_record_per_call(self):
        calls = [
            {"tool": "mcp__slack__join_channel", "params": {"channel_id": "C1"}},
            {"tool": "mcp__slack__send_message", "params": {"channel_id": "C1"}, "body_key": "text", "body": "お知らせ 1"},
            {"tool": "mcp__slack__send_message", "params": {"channel_id": "C2"}, "body_key": "text", "body": "お知らせ 2"},
        ]
        plan, digest = self.write_plan(calls)
        code, err = self.run_hook(self.plan_question(plan, digest))
        self.assertEqual(code, 0, err)
        recs = sorted(self.records(), key=lambda r: r["step"])
        self.assertEqual([r["step"] for r in recs], [1, 2, 3])
        for rec, call in zip(recs, calls):
            self.assertEqual((rec["question"], rec["source"], rec["worker"], rec["steps"]), (7, "lazygtd", "impl-x", 3))
            self.assertEqual(rec["expires_at"] - rec["created_at"], approvals.plan_ttl(3))
            tin = {**call["params"], **({call["body_key"]: call["body"]} if "body" in call else {})}
            self.assertTrue(approvals.match(rec, call["tool"], tin)[0])
        # もう一度呼ばれても、同じ問いの記録は書き足さない
        self.assertEqual(self.run_hook(self.plan_question(plan, digest))[0], 0)
        self.assertEqual(len(self.records()), 3)

    def test_a_plan_that_changed_or_is_broken_is_refused(self):
        plan, digest = self.write_plan([{"tool": "mcp__slack__join_channel", "params": {"channel_id": "C1"}}])
        plan.write_text(plan.read_text() + "\n")
        self.assertEqual(self.run_hook(self.plan_question(plan, digest))[0], 1)
        for i, calls in enumerate([
            [],
            [{"tool": "Bash", "params": {}}],
            [{"tool": "mcp__slack__send_message", "params": {"channel_id": "C1", "text": "本文"}}],
            [{"tool": "mcp__slack__send_message", "params": {"channel_id": "C1"}, "body": "本文"}],
            [{"tool": "mcp__slack__join_channel", "params": {}, "extra": 1}],
        ]):
            plan, digest = self.write_plan(calls)
            self.assertEqual(self.run_hook(self.plan_question(plan, digest, question=60 + i))[0], 1, calls)
        plan, digest = self.write_plan([{"tool": "mcp__slack__join_channel", "params": {}}])
        self.assertEqual(self.run_hook(self.plan_question(plan, digest, question=70, draft_path=None))[0], 1)
        self.assertEqual(self.records(), [])

    def test_an_mcp_send_with_a_nested_body(self):
        # Confluence のページ作成: 本文は body.value、format は params の body に書く
        tool = "mcp__plugin_brucke_brucke-atlassian__createConfluenceContent"
        params = {"cloudId": "c1", "parent": {"spaceId": "123"}, "contentType": "page", "title": "議事録",
                  "body": {"format": "markdown"}}
        action = {"type": "mcp", "tool": tool, "params": params, "body_key": "body.value", "worker": "impl-x"}
        send = dict(kind="send", destination="Confluence", draft_path=str(self.draft), draft_sha256=self.digest,
                    command=None, action=action)
        code, err = self.run_hook(self.question(**send))
        self.assertEqual(code, 0, err)
        [rec] = self.records()
        call = {**params, "body": {"format": "markdown", "value": self.draft.read_text()}}
        self.assertTrue(approvals.match(rec, tool, call)[0])
        self.assertFalse(approvals.match(rec, tool, {**call, "body": {"format": "html", "value": self.draft.read_text()}})[0])
        for i, bad in enumerate([
            {"action": {**action, "params": {**params, "body": {"format": "markdown", "value": "本文"}}}},
            {"action": {**action, "body_key": "parent.value"}},
            {"action": {**action, "body_key": "body"}},
        ]):
            self.assertEqual(self.run_hook(self.question(question=50 + i, **{**send, **bad}))[0], 1, bad)

    def test_refused_without_the_tui_the_token_or_an_approving_answer(self):
        self.assertEqual(self.run_hook(self.question(), tui=False)[0], 1)
        self.assertEqual(self.run_hook(self.question(token="cd" * 32))[0], 1)
        self.assertEqual(self.run_hook(self.question(choice={"id": 2, "label": "見送る"}))[0], 1)
        self.assertEqual(self.run_hook(self.question(kind="worker"))[0], 1)
        code, err = self.run_hook(self.question(), tui=False)
        self.assertTrue(err.startswith("lazygtd-approval: "), err)
        self.assertEqual(self.records(), [])

    def test_the_token_is_checked_before_the_process_tree(self):
        self.run_hook(self.question(token="cd" * 32))
        self.assertEqual(self.checked, [])


if __name__ == "__main__":
    unittest.main()
