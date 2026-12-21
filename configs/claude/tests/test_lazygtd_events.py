"""agents-orchestrator の lazygtd_events.py のテスト。

実行: python3 -m unittest configs/claude/tests/test_lazygtd_events.py

知らせの判定は、作りものの lazygtd（runner の差し替え）と作りものの DB で確かめる。lazygtd が
PATH にあれば、一時の DB で本物の CLI を通しても確かめる。
"""

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "agents-orchestrator" / "scripts" / "lazygtd_events.py"

spec = importlib.util.spec_from_file_location("lazygtd_events", SCRIPT)
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

QUESTION_TABLE = (
    "CREATE TABLE local_question(id INTEGER PRIMARY KEY, item_id INTEGER, kind TEXT, title TEXT,"
    " choices TEXT, hidden INTEGER, answer_option INTEGER, answer_text TEXT, answered_at INTEGER, run_id INTEGER)"
)


def item(iid, box="next", assignee="me", **extra):
    base = {"id": iid, "revision": 1, "title": f"t{iid}", "box_id": box, "done": False, "archived": False,
            "assignee": assignee, "instructions": "", "pending_message": False, "agent_active": False}
    base.update(extra)
    return base


class FakeLazygtd:
    def __init__(self, items=(), conversations=None):
        self.items = list(items)
        self.conversations = conversations or {}
        self.calls = []
        self.answer_code = (0, "", "")

    def __call__(self, args):
        self.calls.append(args)
        if args[:2] == ["list", "--json"]:
            return 0, json.dumps(self.items), ""
        if args[0] == "show":
            iid = int(args[1])
            shown = dict(next(i for i in self.items if i["id"] == iid))
            shown["conversation"] = self.conversations.get(iid, [])
            return 0, json.dumps(shown), ""
        if args[0] in ("questions", "question-reply"):
            return self.answer_code
        return 1, "", f"unexpected {args}"


class EventsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state = root / "state" / "lazygtd-events.json"
        self.db = root / "work.sqlite3"
        with sqlite3.connect(self.db) as c:
            c.execute(QUESTION_TABLE)

    def add_question(self, qid, kind="worker", option=None, text=None, answered=False, run_id=None, hidden=0):
        choices = json.dumps([{"id": 1, "label": "A にする", "recommended": True},
                              {"id": 2, "label": "B にする", "recommended": False}])
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO local_question VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (qid, 1, kind, f"q{qid}", choices, hidden, option, text, 100 if answered else None, run_id))

    def poll(self, fake):
        return ev.poll(fake, self.db, self.state)

    def test_first_poll_marks_everything_told(self):
        fake = FakeLazygtd([item(1, "inbox"), item(2, assignee="agent")])
        self.assertEqual(self.poll(fake), [])
        self.assertTrue(self.state.exists())
        self.assertEqual(self.poll(fake), [])

    def test_new_inbox_item_is_told_once(self):
        fake = FakeLazygtd([item(1, "inbox")])
        self.poll(fake)
        fake.items.append(item(5, "inbox"))
        lines = self.poll(fake)
        self.assertEqual(len(lines), 1)
        self.assertIn("inbox に新しい項目があります: #5。", lines[0])
        self.assertIn("ユーザーの指示でも承認でもありません", lines[0])
        self.assertEqual(self.poll(fake), [])

    def test_agent_item_without_worker(self):
        fake = FakeLazygtd([])
        self.poll(fake)
        fake.items = [item(3, assignee="agent"), item(4, assignee="agent", instructions="worker: impl-x\n報告"),
                      item(6, assignee="agent", agent_active=True), item(7, "waiting", assignee="agent")]
        lines = self.poll(fake)
        self.assertEqual(len(lines), 1)
        self.assertIn("agent の項目があります: #3。", lines[0])
        self.assertEqual(self.poll(fake), [])

    def test_agent_item_told_again_after_it_leaves_next(self):
        fake = FakeLazygtd([])
        self.poll(fake)
        fake.items = [item(3, assignee="agent")]
        self.assertEqual(len(self.poll(fake)), 1)
        fake.items = [item(3, assignee="me")]
        self.assertEqual(self.poll(fake), [])
        fake.items = [item(3, assignee="agent")]
        self.assertEqual(len(self.poll(fake)), 1)

    def test_user_reply_is_told_per_message(self):
        fake = FakeLazygtd([item(8, pending_message=True)], {8: [{"id": 1, "role": "user"}]})
        self.poll(fake)
        self.assertEqual(self.poll(fake), [])
        fake.conversations[8] = [{"id": 1, "role": "user"}, {"id": 2, "role": "agent"}]
        self.assertEqual(self.poll(fake), [])
        fake.conversations[8].append({"id": 3, "role": "user"})
        lines = self.poll(fake)
        self.assertEqual(len(lines), 1)
        self.assertIn("ユーザーの返事があります: #8。", lines[0])

    def test_reply_to_a_bound_item_is_an_instruction_for_its_worker(self):
        bound = item(8, assignee="agent", pending_message=True, instructions="worker: impl-x\nほか")
        fake = FakeLazygtd([bound, item(9, pending_message=True)],
                           {8: [{"id": 1, "role": "user"}], 9: [{"id": 2, "role": "user"}]})
        self.poll(fake)
        fake.conversations[8].append({"id": 3, "role": "user"})
        fake.conversations[9].append({"id": 4, "role": "user"})
        lines = self.poll(fake)
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("worker への指示があります: #8（worker: impl-x）。", lines[0])
        self.assertIn("forward <ID>", lines[0])
        self.assertIn("ユーザーの返事があります: #9。", lines[1])
        self.assertEqual(self.poll(fake), [])

    def test_forward_builds_the_message_and_the_delivered_command(self):
        bound = item(8, assignee="agent", instructions="worker: impl-x", title="直す")
        fake = FakeLazygtd([bound], {8: [
            {"id": 1, "role": "user", "body": "前のもの", "run_id": None, "delivered_to": "impl-x"},
            {"id": 2, "role": "agent", "body": "返事", "run_id": None},
            {"id": 3, "role": "user", "body": "B にして", "run_id": None, "delivered_to": None},
            {"id": 4, "role": "user", "body": "急ぎで", "run_id": None},
        ]})
        out = ev.forward(fake, 8)
        self.assertEqual(out["to"], "impl-x")
        self.assertEqual(out["through"], 4)
        self.assertTrue(out["message"].startswith("lazygtd からの指示です（ユーザーが項目 #8「直す」"))
        self.assertIn("承認ではありません", out["message"])
        self.assertTrue(out["message"].endswith("B にして\n\n急ぎで"))
        self.assertNotIn("前のもの", out["message"])
        self.assertEqual(out["delivered"], "lazygtd message-delivered 8 4 impl-x --by orchestrator")
        self.assertFalse(any(c[0] != "show" for c in fake.calls))

    def test_forward_without_a_worker_goes_to_the_orchestrator(self):
        fake = FakeLazygtd([item(9)], {9: [{"id": 5, "role": "user", "body": "どう？", "run_id": None}]})
        self.assertEqual(ev.forward(fake, 9)["to"], "orchestrator")
        fake.conversations[9][0]["delivered_to"] = "orchestrator"
        with self.assertRaises(LookupError):
            ev.forward(fake, 9)

    def test_items_without_pending_message_are_not_read(self):
        fake = FakeLazygtd([item(8)])
        self.poll(fake)
        self.assertFalse(any(c[0] == "show" for c in fake.calls))

    def test_answer_of_a_worker_question(self):
        fake = FakeLazygtd([])
        self.add_question(1, answered=True, option=1)
        self.poll(fake)
        self.add_question(2, answered=True, option=2)
        self.add_question(3, kind="approval", answered=True, option=1)
        self.add_question(4, answered=True, option=1, run_id=9)
        self.add_question(5, answered=False)
        lines = self.poll(fake)
        self.assertEqual(len(lines), 2)
        self.assertIn("問いがあります: #2。", lines[0])
        self.assertIn("lazygtd_events.py answer", lines[0])
        # 承認の問いは別の行で知らせる
        self.assertIn("承認の問いに答えがありました: #3。", lines[1])
        self.assertIn("`approved` が true のときだけ", lines[1])
        self.assertEqual(self.poll(fake), [])

    def test_read_answer(self):
        self.add_question(2, answered=True, option=2)
        self.assertEqual(ev.read_answer(self.db, 2)["choice"], {"id": 2, "label": "B にする"})
        self.add_question(6, answered=True, text="C にしてほしい")
        got = ev.read_answer(self.db, 6)
        self.assertIsNone(got["choice"])
        self.assertEqual(got["text"], "C にしてほしい")

    def test_read_answer_refuses_permissions_and_open_questions(self):
        self.add_question(3, kind="permission", answered=True, option=1)
        self.add_question(5)
        self.add_question(7, answered=True, option=1, hidden=1)
        for qid in (3, 5, 7, 99):
            with self.assertRaises(LookupError):
                ev.read_answer(self.db, qid)

    def write_record(self, question, source="lazygtd", expires=None):
        d = Path(self.tmp.name) / "approvals"
        d.mkdir(exist_ok=True)
        rec = {"id": f"r{question}", "kind": "bash", "command": "git push", "question": question,
               "source": source, "expires_at": expires if expires is not None else 4102444800}
        (d / f"r{question}-{source}.json").write_text(json.dumps(rec))
        return rec

    def test_an_approval_is_approved_only_with_its_record(self):
        with mock.patch.dict(os.environ, {"AGENT_APPROVALS_DIR": str(Path(self.tmp.name) / "approvals")}):
            self.add_question(3, kind="approval", answered=True, option=1)
            got = ev.read_answer(self.db, 3)
            self.assertFalse(got["approved"])
            self.assertIn("承認の記録が無い", got["reason"])
            # 窓口の approvals.py add の記録（source の無いもの）や、切れた記録は数えない
            self.write_record(3, source="orchestrator")
            self.write_record(3, source="lazygtd", expires=1)
            self.assertFalse(ev.read_answer(self.db, 3)["approved"])
            rec = self.write_record(3)
            got = ev.read_answer(self.db, 3)
            self.assertTrue(got["approved"])
            self.assertEqual(got["record"]["id"], rec["id"])
            # 見送ったもの・直しを頼んだものは承認ではない
            self.add_question(4, kind="send", answered=True, option=2)
            self.add_question(5, kind="send", answered=True, text="短くして")
            self.write_record(4)
            self.assertFalse(ev.read_answer(self.db, 4)["approved"])
            got = ev.read_answer(self.db, 5)
            self.assertFalse(got["approved"])
            self.assertEqual(got["text"], "短くして")

    def test_answers_to_approvals_before_the_upgrade_are_not_told(self):
        fake = FakeLazygtd([])
        self.poll(fake)
        self.add_question(3, kind="approval", answered=True, option=1)
        old = json.loads(self.state.read_text())
        del old["approvals"]
        self.state.write_text(json.dumps(old))
        self.assertEqual(self.poll(fake), [])
        self.add_question(4, kind="send", answered=True, option=2)
        self.assertIn("#4。", self.poll(fake)[0])

    def test_an_unused_approval_is_told_again_every_ten_minutes(self):
        # 知らせを読んだ窓口が扱う前に止まっても、記録が残っていれば拾い直せる
        with mock.patch.dict(os.environ, {"AGENT_APPROVALS_DIR": str(Path(self.tmp.name) / "approvals")}):
            fake = FakeLazygtd([])
            ev.poll(fake, self.db, self.state, now=0)
            self.add_question(3, kind="approval", answered=True, option=1)
            self.add_question(4, kind="send", answered=True, option=2)
            self.write_record(3)
            self.write_record(4)
            told = ev.poll(fake, self.db, self.state, now=100)
            self.assertEqual(len(told), 1)
            self.assertIn("#3、#4。", told[0])
            self.assertEqual(ev.poll(fake, self.db, self.state, now=100 + 9 * 60), [])
            again = ev.poll(fake, self.db, self.state, now=100 + 10 * 60)
            self.assertEqual(len(again), 1)
            # 見送った #4 は、記録があっても承認ではないので知らせ直さない
            self.assertIn("まだ使われていない承認の記録があります: #3。", again[0])
            self.assertEqual(ev.poll(fake, self.db, self.state, now=100 + 15 * 60), [])
            self.assertEqual(len(ev.poll(fake, self.db, self.state, now=100 + 20 * 60)), 1)
            # 記録が使われたら（approvals/used に移る）、もう出さない
            (Path(self.tmp.name) / "approvals" / "r3-lazygtd.json").unlink()
            self.assertEqual(ev.poll(fake, self.db, self.state, now=100 + 40 * 60), [])
            self.assertEqual(json.loads(self.state.read_text())["reminded"], {})

    def test_an_expired_approval_is_not_told_again(self):
        with mock.patch.dict(os.environ, {"AGENT_APPROVALS_DIR": str(Path(self.tmp.name) / "approvals")}):
            fake = FakeLazygtd([])
            ev.poll(fake, self.db, self.state, now=0)
            self.add_question(3, kind="approval", answered=True, option=1)
            self.write_record(3, expires=1)
            self.assertEqual(len(ev.poll(fake, self.db, self.state, now=100)), 1)
            self.assertEqual(ev.poll(fake, self.db, self.state, now=100 + 30 * 60), [])

    def test_record_does_not_approve(self):
        fake = FakeLazygtd([])
        fake.answer_code = (1, "", "lazygtd: 承認は TUI で答えてください（CLI からは 2: 見送るだけを書けます）")
        code, message = ev.record(fake, 3, 1, None, self.state)
        self.assertEqual(code, 1)
        self.assertIn("TUI でだけ", message)

    def test_record_marks_the_answer_told(self):
        fake = FakeLazygtd([])
        self.poll(fake)
        code, _ = ev.record(fake, 2, 1, None, self.state)
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls[-1], ["questions", "2", "1"])
        self.add_question(2, answered=True, option=1)
        self.assertEqual(self.poll(fake), [])

    def test_record_reports_an_answer_made_in_lazygtd(self):
        fake = FakeLazygtd([])
        fake.answer_code = (1, "", "lazygtd: この問いにはすでに回答があります")
        code, message = ev.record(fake, 2, None, "自由な答え", self.state)
        self.assertEqual(code, ev.EXIT_ANSWERED)
        self.assertEqual(fake.calls[-1], ["question-reply", "2", "自由な答え"])
        self.assertIn("answer 2", message)

    def test_wait_returns_when_something_is_new(self):
        fake = FakeLazygtd([])
        self.poll(fake)
        sleeps = []

        def sleep(_):
            sleeps.append(1)
            if len(sleeps) == 2:
                fake.items.append(item(9, "inbox"))

        code, lines = ev.wait(fake, self.db, self.state, interval=0, sleep=sleep)
        self.assertEqual(code, 0)
        self.assertEqual(len(sleeps), 2)
        self.assertIn("#9", lines[0])

    def test_wait_gives_up_after_repeated_failures(self):
        def broken(_):
            return 1, "", "database is locked"

        code, lines = ev.wait(broken, self.db, self.state, interval=0, sleep=lambda _: None)
        self.assertEqual(code, 2)
        self.assertIn("database is locked", lines[0])

    def test_wait_times_out_quietly(self):
        fake = FakeLazygtd([])
        self.poll(fake)
        ticks = iter([0, 5, 11])
        code, lines = ev.wait(fake, self.db, self.state, interval=0, timeout=10,
                              sleep=lambda _: None, clock=lambda: next(ticks))
        self.assertEqual((code, lines), (0, []))

    def hold_waiter(self, holder):
        import fcntl
        lock_path = ev.waiter_lock_path(self.state)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        f = open(lock_path, "a+", encoding="utf-8")
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        f.write(json.dumps(holder))
        f.flush()
        return f

    def test_wait_queues_behind_another_session_and_takes_over(self):
        # 端末の窓口と background の窓口が同時に読むと、出来事が片方にしか出ない
        import fcntl
        fake = FakeLazygtd([])
        self.poll(fake)
        fake.items.append(item(9, "inbox"))
        held = self.hold_waiter({"pid": 4242, "session": "other-session"})
        sleeps = []

        def sleep(_):
            sleeps.append(1)
            # 順番を待っている間は lazygtd を読まない（出来事は待っている側に出る）
            self.assertEqual(fake.calls, [])
            if len(sleeps) == 3:
                fcntl.flock(held, fcntl.LOCK_UN)  # 端末の窓口が閉じた

        fake.calls.clear()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, lines = ev.wait(fake, self.db, self.state, interval=0, sleep=sleep)
        self.assertEqual(code, 0)
        self.assertEqual(len(sleeps), 3)
        self.assertIn("#9", lines[0])

    def test_queued_wait_times_out_quietly(self):
        self.hold_waiter({"pid": 4242, "session": "other-session"})
        ticks = iter([0, 5, 11])
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, lines = ev.wait(FakeLazygtd([]), self.db, self.state, interval=0, timeout=10,
                                  sleep=lambda _: None, clock=lambda: next(ticks))
        self.assertEqual((code, lines), (0, []))

    def test_wait_says_when_its_own_session_already_waits(self):
        self.hold_waiter({"pid": 4242, "session": "me"})
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, lines = ev.wait(FakeLazygtd([]), self.db, self.state, interval=0, sleep=lambda _: None)
        self.assertEqual(code, ev.EXIT_WAITING)
        self.assertIn("この窓口の wait がもう動いています", lines[0])

    def test_wait_releases_the_waiter_lock_when_done(self):
        fake = FakeLazygtd([])
        self.poll(fake)
        fake.items.append(item(9, "inbox"))
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, _ = ev.wait(fake, self.db, self.state, interval=0, sleep=lambda _: None)
            self.assertEqual(code, 0)
            fake.items.append(item(10, "inbox"))
            code, lines = ev.wait(fake, self.db, self.state, interval=0, sleep=lambda _: None)
        self.assertEqual(code, 0)
        self.assertIn("#10", lines[0])

    def test_wait_takes_over_from_a_wait_whose_session_ended(self):
        # 窓口が done になっても wait だけが残り、lock を持ったままになる。出来事が終わった
        # セッションの出力に出て消えないよう、残った wait を止めて引き継ぐ
        import fcntl
        fake = FakeLazygtd([])
        self.poll(fake)
        fake.items.append(item(9, "inbox"))
        held = self.hold_waiter({"pid": 4242, "session": "gone-session"})
        ticks = iter(range(0, 10000, 30))
        killed = []

        def kill(pid, sig):
            killed.append((pid, sig))
            fcntl.flock(held, fcntl.LOCK_UN)  # 止まった wait の lock は OS が外す

        sessions = [{"sessionId": "gone-session", "state": "done"},  # pid が無い: 終わっている
                    {"sessionId": "me", "pid": 101}]
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, lines = ev.wait(fake, self.db, self.state, interval=0, sleep=lambda _: None,
                                  clock=lambda: next(ticks), sessions=lambda: sessions,
                                  alive=lambda pid: pid in (101, 4242), is_waiter=lambda pid: pid == 4242,
                                  kill=kill)
        self.assertEqual(killed, [(4242, ev.signal.SIGTERM)])
        self.assertEqual(code, 0)
        self.assertIn("#9", lines[0])
        self.assertIn("pid 4242", (self.state.parent / "lazygtd-events.log").read_text(encoding="utf-8"))

    def test_wait_keeps_queueing_behind_a_live_session(self):
        held = self.hold_waiter({"pid": 4242, "session": "other-session"})
        ticks = iter([0, 61, 122, 183, 244])
        listings = []

        def sessions():
            listings.append(1)
            # done でもプロセスが残っていれば、まだ動いているセッション
            return [{"sessionId": "other-session", "state": "done", "pid": 202}]

        def kill(pid, sig):
            raise AssertionError("動いているセッションの wait は止めない")

        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, lines = ev.wait(FakeLazygtd([]), self.db, self.state, interval=0, timeout=200,
                                  sleep=lambda _: None, clock=lambda: next(ticks), sessions=sessions,
                                  alive=lambda pid: pid == 202, is_waiter=lambda pid: True, kill=kill)
        self.assertEqual((code, lines), (0, []))
        self.assertEqual(len(listings), 3)
        self.assertTrue(held)

    def test_wait_does_not_take_over_when_sessions_cannot_be_listed(self):
        self.hold_waiter({"pid": 4242, "session": "other-session"})
        ticks = iter([0, 61, 122])

        def kill(pid, sig):
            raise AssertionError("一覧が読めないときは止めない")

        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, _ = ev.wait(FakeLazygtd([]), self.db, self.state, interval=0, timeout=100,
                              sleep=lambda _: None, clock=lambda: next(ticks), sessions=lambda: None,
                              alive=lambda pid: True, is_waiter=lambda pid: True, kill=kill)
        self.assertEqual(code, 0)

    def test_wait_does_not_kill_a_reused_pid(self):
        self.hold_waiter({"pid": 4242, "session": "gone-session"})
        ticks = iter([0, 61, 122])

        def kill(pid, sig):
            raise AssertionError("wait でないプロセスは止めない")

        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, _ = ev.wait(FakeLazygtd([]), self.db, self.state, interval=0, timeout=100,
                              sleep=lambda _: None, clock=lambda: next(ticks), sessions=lambda: [],
                              alive=lambda pid: True, is_waiter=lambda pid: False, kill=kill)
        self.assertEqual(code, 0)

    def test_wait_ends_quietly_when_its_own_session_ended(self):
        fake = FakeLazygtd([])
        self.poll(fake)
        ticks = iter(range(0, 10000, 30))
        sleeps = []

        def sessions():
            fake.items.append(item(9, "inbox"))  # 終わったあとに入った出来事は、次の窓口に残す
            return [{"sessionId": "me", "state": "done"}]

        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "me"}):
            code, lines = ev.wait(fake, self.db, self.state, interval=0, sleep=sleeps.append,
                                  clock=lambda: next(ticks), sessions=sessions,
                                  alive=lambda pid: False)
        self.assertEqual(len(sleeps), 1)  # 60 秒ごとに確かめる
        self.assertEqual((code, lines), (0, []))
        # 知らせ済みにしていないので、次の wait（新しい窓口）に出る
        self.assertIn("#9", self.poll(fake)[0])
        self.assertEqual(ev.read_waiter(ev.waiter_lock_path(self.state)), {})

    def test_session_ended(self):
        listing = [{"sessionId": "a", "pid": 1}, {"sessionId": "b", "state": "done"}]
        alive = lambda pid: pid == 1  # noqa: E731
        self.assertFalse(ev.session_ended("a", listing, alive))
        self.assertTrue(ev.session_ended("b", listing, alive))
        self.assertTrue(ev.session_ended("c", listing, alive))  # claude rm で消えた
        self.assertFalse(ev.session_ended("c", None, alive))
        self.assertFalse(ev.session_ended(None, listing, alive))

    def test_worker_of(self):
        self.assertEqual(ev.worker_of({"instructions": "worker: impl-a.b_c\n本文"}), "impl-a.b_c")
        self.assertIsNone(ev.worker_of({"instructions": "本文\nworker: impl-x"}))
        self.assertIsNone(ev.worker_of({"instructions": ""}))


@unittest.skipUnless(shutil.which("lazygtd"), "lazygtd が PATH に無い")
class RealLazygtdTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.db = root / "t.sqlite3"
        self.state = root / "state" / "lazygtd-events.json"
        self.env = mock.patch.dict(os.environ, {"LAZYGTD_DB": str(self.db)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def lz(self, *args):
        res = subprocess.run(["lazygtd", "--db", str(self.db), *args], capture_output=True, text=True, check=True)
        return json.loads(res.stdout) if res.stdout.strip().startswith(("{", "[")) else res.stdout

    def test_forward_then_delivered_clears_the_pending_message(self):
        help_text = subprocess.run(["lazygtd", "--help"], capture_output=True, text=True).stdout
        if "message-delivered" not in help_text:
            self.skipTest("この lazygtd には message-delivered が無い")
        added = self.lz("add", "worker の項目", "--box", "next", "--assignee", "agent")
        bound = self.lz("instruct", str(added["id"]), str(added["revision"]), "worker: impl-x")
        sent = self.lz("message", str(added["id"]), str(bound["revision"]), "B にして")
        self.assertTrue(sent["pending_message"])
        out = ev.forward(ev.default_runner, added["id"])
        self.assertEqual(out["to"], "impl-x")
        done = self.lz(*out["delivered"].split()[1:])
        self.assertFalse(done["pending_message"])
        with self.assertRaises(LookupError):
            ev.forward(ev.default_runner, added["id"])

    def test_end_to_end(self):
        self.lz("add", "最初")
        self.assertEqual(ev.poll(ev.default_runner, self.db, self.state), [])
        added = self.lz("add", "頼みごと", "--box", "next", "--assignee", "agent")
        self.lz("message", str(added["id"]), str(added["revision"]), "こうしてほしい")
        question = Path(self.tmp.name) / "q.json"
        question.write_text(json.dumps({"item_id": added["id"], "kind": "worker", "title": "どちら",
                                        "body": "本文", "choices": [{"id": 1, "label": "A", "recommended": True},
                                                                {"id": 2, "label": "B", "recommended": False}]}))
        qid = int(str(self.lz("question-import", str(question))).strip())
        lines = ev.poll(ev.default_runner, self.db, self.state)
        self.assertEqual(len(lines), 2, lines)
        self.assertIn(f"#{added['id']}", lines[0])
        self.assertIn("ユーザーの返事", lines[1])
        self.lz("questions", str(qid), "2")
        lines = ev.poll(ev.default_runner, self.db, self.state)
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(ev.read_answer(self.db, qid)["choice"], {"id": 2, "label": "B"})
        self.assertEqual(ev.poll(ev.default_runner, self.db, self.state), [])


if __name__ == "__main__":
    unittest.main()
