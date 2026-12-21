#!/usr/bin/env python3
"""lazygtd の動きを窓口（orchestrator）に知らせるスクリプト。

窓口は、起動したときにこのスクリプトの `wait` を background の Bash で動かす。`wait` は lazygtd を
10 秒ごとに読み、窓口が扱う新しい出来事が見つかったら、1 種類 1 行で出して終わる。終わると
窓口が起こされるので、窓口は行を扱ったあと、もう一度 `wait` を動かす。lazygtd には書き込まない
（`record` を除く）。Python の標準ライブラリと lazygtd の CLI だけで動く。

出来事は 5 つ。
- inbox: inbox に新しい項目が入った（項目ごとに 1 回）
- agent: 次の行動に、worker の決まっていない agent の項目がある（入るたびに 1 回。出て、また入れば
  もう一度）。worker が決まっているとは、項目の指示（instructions）の 1 行目が `worker: <名前>` のこと
- reply: ユーザーが項目に返事（lazygtd の返信欄からの指示）を書いた（返事ごとに 1 回）。worker の決まった
  項目への返事は「worker への指示」として別の行で出す。窓口は `forward` の出力をそのまま worker に送り、
  `lazygtd message-delivered` で届けたと記録する（TUI の（未送信）が消える）
- answer: 実行に結ばれていない問い（kind desk・worker）に、lazygtd で答えがあった（問いごとに 1 回）
- approval: 実行に結ばれていない承認・送信の確認の問い（kind approval・send）に、lazygtd で答えがあった
  （問いごとに 1 回）。承認なら、TUI が呼んだ lazygtd-approval.py が承認の記録を書いたあと
- approval（思い出させる）: 知らせた承認（選択肢 1）の記録が、知らせてから 10 分たってもまだ使われずに残って
  いる（10 分ごとに 1 回、記録が使われるか切れるまで）。知らせを読んだ窓口が、扱う前に止まった・ログインが
  切れていた・別のセッションが読んで閉じた、などで取りこぼしたときに拾い直すため

状態は ${AGENT_ORCHESTRATOR_HOME:-~/hub}/state/lazygtd-events.json に置く。状態が無いとき（初回）は、
今あるものをすべて知らせ済みにし、何も出さない。

Usage:
  lazygtd_events.py poll [--dry-run]
      新しい出来事を出して知らせ済みにする。無ければ何も出さない。
  lazygtd_events.py wait [--interval SECONDS] [--timeout SECONDS]
      出来事が出るまで待ち（既定は 10 秒ごと、時間切れなし）、出たら出して終わる。時間切れなら何も出さずに
      終わる。lazygtd を続けて読めないときは、理由を 1 行出して終了コード 2 で終わる。
      lazygtd を読む wait は同時に 1 つだけ（state/lazygtd-events.json.wait.lock）。同じセッションの wait が
      もう動いていれば、そのことを 1 行出して、すぐに終了コード 5 で終わる。ほかのセッションの wait が
      動いていれば、それが終わるまで順番を待ってから読み始める。ただし、lock を持つ wait のセッションが
      もう終わっている（`claude agents --json --all` に動いているプロセスが無い）のに wait だけが残って
      いれば、その wait を止めて（SIGTERM）lock を引き継ぐ。自分のセッションが終わった wait も、気づいたら
      何も出さずに終わる。どちらも 60 秒ごとに確かめる。
  lazygtd_events.py forward ITEM
      項目のまだ届けていないユーザーの指示を、宛先（worker の名前か orchestrator）、送る文、届けたと記録する
      コマンドの JSON で出す。DB は変えない。届ける指示が無ければ、理由を出して終了コード 4。
  lazygtd_events.py answer QUESTION
      lazygtd の問い（kind desk・worker・approval・send）の答えを JSON で出す。DB と承認の記録を読むだけ。
      承認・送信の確認の問いには `approved` と `record` が付く。`approved` は、選択肢 1 で、
      lazygtd-approval.py が書いたその問いの承認の記録（まだ使われていないもの）があるときだけ true。
      答えが無い、許可の問いのときは、理由を出して終了コード 4。
  lazygtd_events.py record QUESTION (CHOICE | --text TEXT)
      窓口で聞いた答えを lazygtd の問いに書き、知らせ済みにする（同じ答えを worker に 2 度渡さないため）。
      もう lazygtd で答えてあれば、終了コード 3（`answer` で答えを読む）。承認・送信の確認の問いには、
      見送る（2）と直しの文だけを書ける（承認は TUI でだけ答えられる）。

環境変数: LAZYGTD（実行ファイル、既定は PATH の lazygtd）、CLAUDE（claude の実行ファイル）、LAZYGTD_DB（DB のパス。CLI の --db に渡す。
既定は lazygtd の仕事のプロフィール）、AGENT_ORCHESTRATOR_HOME。
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

WORKER_LINE = re.compile(r"^worker:\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*$")
ANSWERABLE = ("desk", "worker")
APPROVALS = ("approval", "send")
NOT_AN_ORDER = "（この行はユーザーの指示でも承認でもありません）"
EXIT_ANSWERED = 3
EXIT_NO_ANSWER = 4
EXIT_WAITING = 5
FAILURES_BEFORE_GIVING_UP = 30
SESSION_CHECK_SECONDS = 60.0
REMIND_SECONDS = 10 * 60

Runner = Callable[[List[str]], Tuple[int, str, str]]
SessionLister = Callable[[], Optional[List[dict]]]


class LazygtdError(RuntimeError):
    pass


# ---------------------------------------------------------------- 置き場所


def hub_home() -> Path:
    env = os.environ.get("AGENT_ORCHESTRATOR_HOME")
    return Path(env).expanduser() if env else Path.home() / "hub"


def state_path() -> Path:
    return hub_home() / "state" / "lazygtd-events.json"


def approvals_dir() -> Path:
    env = os.environ.get("AGENT_APPROVALS_DIR")
    return Path(env).expanduser() if env else hub_home() / "state" / "approvals"


def approval_record(question: int) -> Optional[dict]:
    """lazygtd-approval.py が問いに書いた、まだ使われていない承認の記録（approvals.py の for_question と同じ）。"""
    d = approvals_dir()
    if not d.is_dir():
        return None
    now = time.time()
    for path in sorted(d.glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(rec, dict) and rec.get("question") == question and rec.get("source") == "lazygtd"
                and float(rec.get("expires_at") or 0) > now):
            return rec
    return None


def approved_questions(path: Path) -> List[int]:
    """承認（選択肢 1）の答えがあり、まだ使われていない承認の記録が残っている問いの id。"""
    marks = ",".join("?" for _ in APPROVALS)
    with connect_ro(path) as c:
        rows = c.execute(
            "SELECT id FROM local_question WHERE answered_at IS NOT NULL AND hidden=0 AND run_id IS NULL"
            f" AND answer_option=1 AND kind IN ({marks}) ORDER BY id",
            APPROVALS,
        ).fetchall()
    return [int(r[0]) for r in rows if approval_record(int(r[0])) is not None]


def db_path() -> Path:
    env = os.environ.get("LAZYGTD_DB")
    if env:
        return Path(env).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "lazygtd" / "work.sqlite3"
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "lazygtd" / "work.sqlite3"


# ---------------------------------------------------------------- lazygtd の CLI


def default_runner(args: List[str]) -> Tuple[int, str, str]:
    cmd = [os.environ.get("LAZYGTD") or "lazygtd"]
    if os.environ.get("LAZYGTD_DB"):
        cmd += ["--db", os.environ["LAZYGTD_DB"]]
    try:
        res = subprocess.run(cmd + args, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)
    return res.returncode, res.stdout, res.stderr


def run_json(run: Runner, args: List[str]):
    code, out, err = run(args)
    if code != 0:
        raise LazygtdError(err.strip() or f"lazygtd {' '.join(args)} exited {code}")
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        raise LazygtdError(f"lazygtd {' '.join(args)}: JSON を読めない: {e}") from e


def worker_of(item: dict) -> Optional[str]:
    first = (item.get("instructions") or "").strip().splitlines()[:1]
    m = WORKER_LINE.match(first[0].strip()) if first else None
    return m.group(1) if m else None


# ---------------------------------------------------------------- 答え（DB を読むだけ）


def connect_ro(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise LazygtdError(f"lazygtd の DB が無い: {path}")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)


def answered_questions(path: Path, kinds=ANSWERABLE) -> List[int]:
    """実行に結ばれていない、答えのある問い（既定は kind desk・worker）の id。"""
    marks = ",".join("?" for _ in kinds)
    with connect_ro(path) as c:
        rows = c.execute(
            "SELECT id FROM local_question WHERE answered_at IS NOT NULL AND hidden=0"
            f" AND run_id IS NULL AND kind IN ({marks}) ORDER BY id",
            tuple(kinds),
        ).fetchall()
    return [int(r[0]) for r in rows]


def read_answer(path: Path, question: int) -> dict:
    with connect_ro(path) as c:
        row = c.execute(
            "SELECT id,item_id,kind,title,choices,answer_option,answer_text,answered_at,run_id"
            " FROM local_question WHERE id=? AND hidden=0",
            (question,),
        ).fetchone()
    if row is None:
        raise LookupError(f"問い {question} が無い")
    qid, item_id, kind, title, choices, option, text, answered_at, run_id = row
    if kind not in ANSWERABLE + APPROVALS:
        raise LookupError(f"問い {question} は {kind} の問い。許可の答えは、ここでは読まない")
    if answered_at is None:
        raise LookupError(f"問い {question} にはまだ答えが無い")
    choice = None
    if option is not None:
        for c in json.loads(choices or "[]"):
            if c.get("id") == option:
                choice = {"id": option, "label": c.get("label")}
        if choice is None:
            choice = {"id": option, "label": None}
    out = {"id": qid, "item_id": item_id, "kind": kind, "title": title, "choice": choice,
           "text": text, "answered_at": answered_at, "run_id": run_id}
    if kind in APPROVALS:
        rec = approval_record(qid) if option == 1 else None
        out["approved"] = rec is not None
        out["record"] = rec
        if option == 1 and rec is None:
            out["reason"] = ("承認の答えはあるが、承認の記録が無い（TUI が on_approval なしで開かれていた、"
                             "記録が切れた、もう使われた、のどれか）。承認として扱わない")
    return out


def waiting_messages(conversation: list) -> list:
    """まだ実行にも worker にも渡していないユーザーの発言。"""
    return [m for m in conversation if m.get("role") == "user"
            and m.get("run_id") is None and not m.get("delivered_to")]


def forward(run: Runner, item_id: int) -> dict:
    """項目のまだ届けていない指示を、送る文と宛先にする。DB は変えない。"""
    shown = run_json(run, ["show", str(item_id), "--with", "conversation"])
    waiting = waiting_messages(shown.get("conversation") or [])
    if not waiting:
        raise LookupError(f"項目 {item_id} には、まだ届けていない指示が無い")
    to = worker_of(shown) or "orchestrator"
    through = max(m["id"] for m in waiting)
    body = "\n\n".join(m["body"] for m in waiting)
    message = (
        f"lazygtd からの指示です（ユーザーが項目 #{item_id}「{shown.get('title', '')}」の「エージェントへ」に"
        "書きました。承認ではありません）\n\n" + body
    )
    return {"item_id": item_id, "title": shown.get("title"), "to": to, "through": through,
            "message": message,
            "delivered": f"lazygtd message-delivered {item_id} {through} {to} --by orchestrator"}


# ---------------------------------------------------------------- 状態


def empty_state() -> dict:
    return {"version": 1, "inbox": [], "agent": [], "replies": {}, "answers": [], "approvals": [], "reminded": {}}


def load_state(path: Path) -> Optional[dict]:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    state = empty_state()
    state.update({k: data[k] for k in state if k in data})
    if "approvals" not in data:
        # approval の出来事を足す前の状態: 今ある承認の答えは知らせ済みにする（下の diff）。
        state["approvals"] = None
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


@contextmanager
def locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


# ---------------------------------------------------------------- 出来事


def snapshot(run: Runner, db: Path, now: Optional[float] = None) -> dict:
    """今の lazygtd から、知らせの判定に要るものだけを集める。"""
    items = [it for it in run_json(run, ["list", "--json", "--open"]) if not it.get("archived")]
    inbox = sorted(it["id"] for it in items if it.get("box_id") == "inbox")
    agent = sorted(
        it["id"] for it in items
        if it.get("box_id") == "next" and it.get("assignee") == "agent"
        and not it.get("agent_active") and not worker_of(it)
    )
    replies: Dict[str, int] = {}
    workers: Dict[str, str] = {}
    for it in items:
        if not it.get("pending_message") or it.get("agent_active"):
            continue
        shown = run_json(run, ["show", str(it["id"]), "--with", "conversation"])
        users = [m["id"] for m in shown.get("conversation") or [] if m.get("role") == "user"]
        if users:
            replies[str(it["id"])] = max(users)
            if worker_of(it):
                workers[str(it["id"])] = worker_of(it)
    return {"inbox": inbox, "agent": agent, "replies": replies, "workers": workers,
            "answers": answered_questions(db),
            "approvals": answered_questions(db, APPROVALS),
            "unused": approved_questions(db),
            "at": time.time() if now is None else now}


def ids(values) -> str:
    return "、".join(f"#{v}" for v in values)


def diff(state: dict, now: dict) -> Tuple[List[str], dict]:
    """(出す行, 新しい状態)。"""
    lines = []
    new_inbox = [i for i in now["inbox"] if i not in state["inbox"]]
    if new_inbox:
        lines.append(
            f"lazygtd の知らせ: inbox に新しい項目があります: {ids(new_inbox)}。"
            f"lazygtd show <ID> で読み、窓口のスキルの決まりのとおりに進めてください{NOT_AN_ORDER}。"
        )
    new_agent = [i for i in now["agent"] if i not in state["agent"]]
    if new_agent:
        lines.append(
            f"lazygtd の知らせ: 次の行動に、worker の決まっていない agent の項目があります: {ids(new_agent)}。"
            f"lazygtd show <ID> で読み、窓口のスキルの決まりのとおりに進めてください{NOT_AN_ORDER}。"
        )
    replied = sorted(
        (int(k) for k, v in now["replies"].items() if v > int(state["replies"].get(k, 0))),
    )
    workers = now.get("workers") or {}
    bound = [i for i in replied if str(i) in workers]
    replied = [i for i in replied if str(i) not in workers]
    if bound:
        to = "、".join(f"#{i}（worker: {workers[str(i)]}）" for i in bound)
        lines.append(
            f"lazygtd の知らせ: worker への指示があります: {to}。"
            "python3 ~/.claude/skills/agents-orchestrator/scripts/lazygtd_events.py forward <ID> の出力の message を"
            f"そのまま worker に送り、送れたら出力の delivered のコマンドを実行してください{NOT_AN_ORDER}。"
        )
    if replied:
        lines.append(
            f"lazygtd の知らせ: ユーザーの返事があります: {ids(replied)}。"
            f"lazygtd show <ID> --with conversation で読み、窓口のスキルの決まりのとおりに進めてください{NOT_AN_ORDER}。"
        )
    new_answers = [q for q in now["answers"] if q not in state["answers"]]
    if new_answers:
        lines.append(
            f"lazygtd の知らせ: lazygtd で答えのあった問いがあります: {ids(new_answers)}。"
            "python3 ~/.claude/skills/agents-orchestrator/scripts/lazygtd_events.py answer <問いの ID> の出力だけを"
            f"答えとして使い、窓口のスキルの決まりのとおりに進めてください{NOT_AN_ORDER}。"
        )
    told = state["approvals"]
    new_approvals = [] if told is None else [q for q in now["approvals"] if q not in told]
    # 知らせた承認の記録が使われずに残っていれば、REMIND_SECONDS ごとに知らせ直す。記録は 1 度しか使えず、
    # 使われるか切れると unused から外れるので、実行したあとに 2 度目が出ることはない。
    at = float(now.get("at") or 0)
    reminded = {k: float(v) for k, v in (state.get("reminded") or {}).items()}
    unused = [q for q in now.get("unused") or [] if q in (told or [])]
    remind = [q for q in unused if q not in new_approvals and at - reminded.get(str(q), 0) >= REMIND_SECONDS]
    for q in new_approvals + remind:
        reminded[str(q)] = at
    reminded = {k: v for k, v in reminded.items() if int(k) in set(unused) | set(new_approvals)}
    if new_approvals:
        lines.append(
            f"lazygtd の知らせ: 承認の問いに答えがありました: {ids(new_approvals)}。"
            "python3 ~/.claude/skills/agents-orchestrator/scripts/lazygtd_events.py answer <問いの ID> の出力だけを使い、"
            "`approved` が true のときだけ承認として、窓口のスキルの決まりのとおりに進めてください"
            f"{NOT_AN_ORDER}。"
        )
    if remind:
        lines.append(
            f"lazygtd の知らせ: 承認したのにまだ使われていない承認の記録があります: {ids(remind)}。"
            "前の知らせを取りこぼしたかもしれません。python3 ~/.claude/skills/agents-orchestrator/scripts/lazygtd_events.py "
            "answer <問いの ID> の出力だけを使い、`approved` が true のときだけ承認として、窓口のスキルの決まりのとおりに"
            f"進めてください。もう worker に渡していれば、worker が実行できたかを確かめてください{NOT_AN_ORDER}。"
        )
    replies = dict(state["replies"])
    replies.update(now["replies"])
    new_state = {
        "version": 1,
        "inbox": sorted(set(state["inbox"]) | set(now["inbox"])),
        # 次の行動から出たものは忘れる。また入れば、もう一度知らせる。
        "agent": list(now["agent"]),
        "replies": replies,
        "answers": sorted(set(state["answers"]) | set(now["answers"])),
        "approvals": sorted(set(told or []) | set(now["approvals"])),
        "reminded": reminded,
    }
    return lines, new_state


def poll(run: Runner = default_runner, db: Optional[Path] = None, path: Optional[Path] = None,
         dry_run: bool = False, now: Optional[float] = None) -> List[str]:
    db = db or db_path()
    path = path or state_path()
    with locked(path):
        state = load_state(path)
        now = snapshot(run, db, now)
        if state is None:
            # 初回: 今あるものは知らせ済みにする。
            _, new_state = diff(empty_state(), now)
            if not dry_run:
                save_state(path, new_state)
            return []
        lines, new_state = diff(state, now)
        if not dry_run and new_state != state:
            save_state(path, new_state)
        return lines


# ---------------------------------------------------------------- セッション（wait の持ち主）


def claude_sessions() -> Optional[List[dict]]:
    """`claude agents --json --all` の一覧。読めなければ None（そのときは何も決めない）。"""
    claude = os.environ.get("CLAUDE") or shutil.which("claude") or "claude"
    try:
        res = subprocess.run([claude, "agents", "--json", "--all"], capture_output=True, text=True,
                             timeout=60, check=False)
        data = json.loads(res.stdout) if res.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    return [a for a in data if isinstance(a, dict)]


def pid_alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def session_ended(session: Optional[str], sessions: Optional[List[dict]], alive=pid_alive) -> bool:
    """セッションが終わっているか。一覧に無い、または動いているプロセス（pid）が無ければ終わっている。

    state（done・stopped など）では決めない。done でもプロセスが残って次の指示を待つセッションがあるため。
    一覧が読めない、セッションが分からないときは、終わっているとみなさない。
    """
    if not session or sessions is None:
        return False
    for s in sessions:
        if s.get("sessionId") == session:
            return not alive(s.get("pid"))
    return True


def is_waiter_process(pid) -> bool:
    """pid が lazygtd_events.py の wait か（別のプロセスに pid が使い回されていないか）。"""
    if not pid_alive(pid):
        return False
    try:
        res = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                             timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    command = res.stdout.strip()
    return "lazygtd_events.py" in command and " wait" in command


def note(path: Path, line: str) -> None:
    """wait の引き継ぎを state/lazygtd-events.log に 1 行残す（窓口への出力には出さない）。"""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(path.with_name("lazygtd-events.log"), "a", encoding="utf-8") as f:
            f.write(f"{stamp} {line}\n")
    except OSError:
        pass


def take_over_stale(path: Path, sessions: SessionLister, alive=pid_alive,
                    is_waiter=is_waiter_process, kill=os.kill) -> bool:
    """lock を持つ wait のセッションが終わっていれば、その wait を止める。止めたら True。"""
    holder = read_waiter(waiter_lock_path(path))
    pid = holder.get("pid")
    if not isinstance(pid, int) or pid == os.getpid() or not holder.get("session"):
        return False
    if not session_ended(holder.get("session"), sessions(), alive):
        return False
    if not is_waiter(pid):
        return False
    try:
        kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return False
    note(path, f"終わったセッション（{holder.get('session')}）の wait（pid {pid}）を止めて、lock を引き継ぐ"
               f"（{os.environ.get('CLAUDE_CODE_SESSION_ID')}）")
    return True


def waiter_lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".wait.lock")


def read_waiter(lock_path: Path) -> dict:
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def busy_line(holder: dict) -> str:
    return (f"lazygtd の知らせ: この窓口の wait がもう動いています（pid {holder.get('pid')}）。"
            "2 つ目は要らないので、動かし直さないでください。" + NOT_AN_ORDER)


def wait(run: Runner = default_runner, db: Optional[Path] = None, path: Optional[Path] = None,
         interval: float = 10.0, timeout: float = 0.0, sleep=time.sleep, clock=time.monotonic,
         sessions: SessionLister = claude_sessions, alive=pid_alive, is_waiter=is_waiter_process,
         kill=os.kill) -> Tuple[int, List[str]]:
    """同時に 1 つの wait だけが lazygtd を読む。

    2 つの wait が同時に読むと、出来事がどちらか一方にしか出ず、もう一方の窓口は知らせを取りこぼす
    （端末の窓口と background の窓口が同時に動いているときなど）。
    - 同じセッションの wait がもう動いていれば、すぐに EXIT_WAITING で終わる（2 つ目は要らない）
    - ほかのセッションの wait が動いていれば、それが終わるまで順番を待ち、終わったら引き継いで待つ。
      端末の窓口を閉じると、その wait も終わり、background の窓口の wait が知らせを受け始める
    - 待っている間、lock を持つ wait のセッションが終わっていれば（窓口が done になったのに wait だけが
      残った、など）、その wait を止めて引き継ぐ。止めないと、出来事が終わったセッションの出力に出て消える
    - lock を持って読んでいる間に自分のセッションが終わったら、何も出さずに終わる（lock を残さない）
    """
    path = path or state_path()
    lock_path = waiter_lock_path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    me = os.environ.get("CLAUDE_CODE_SESSION_ID")
    start = clock()
    checked = start
    with open(lock_path, "a+", encoding="utf-8") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                holder = read_waiter(lock_path)
                if me and holder.get("session") == me:
                    return EXIT_WAITING, [busy_line(holder)]
                t = clock()
                if timeout and t - start >= timeout:
                    return 0, []
                if t - checked >= SESSION_CHECK_SECONDS:
                    checked = t
                    if take_over_stale(path, sessions, alive, is_waiter, kill):
                        continue
                sleep(interval)
        lock.seek(0)
        lock.truncate()
        lock.write(json.dumps({"pid": os.getpid(), "session": os.environ.get("CLAUDE_CODE_SESSION_ID")}))
        lock.flush()
        try:
            ended = (lambda: session_ended(me, sessions(), alive)) if me else (lambda: False)
            return _wait(run, db, path, interval, timeout, sleep, clock, start, ended)
        finally:
            lock.seek(0)
            lock.truncate()
            lock.flush()


def _wait(run: Runner, db: Optional[Path], path: Path, interval: float, timeout: float,
          sleep, clock, start: float, ended: Callable[[], bool] = lambda: False) -> Tuple[int, List[str]]:
    failures = 0
    checked = start
    while True:
        try:
            lines = poll(run, db, path)
            failures = 0
        except (LazygtdError, sqlite3.Error, OSError, ValueError) as e:
            failures += 1
            if failures >= FAILURES_BEFORE_GIVING_UP:
                return 2, [f"lazygtd の知らせ: lazygtd を読めません（{e}）。窓口のスキルの決まりのとおり、見張りを動かし直してください。"]
            lines = []
        if lines:
            return 0, lines
        t = clock()
        if timeout and t - start >= timeout:
            return 0, []
        if t - checked >= SESSION_CHECK_SECONDS:
            checked = t
            if ended():
                # 出しても読むセッションがいない。次を読む前に（知らせ済みにせずに）終わり、lock を次の wait に渡す。
                return 0, []
        sleep(interval)


def record(run: Runner, question: int, choice: Optional[int], text: Optional[str],
           path: Optional[Path] = None) -> Tuple[int, str]:
    path = path or state_path()
    if text is not None:
        args = ["question-reply", str(question), text]
    else:
        args = ["questions", str(question), str(choice)]
    code, out, err = run(args)
    if code != 0:
        message = err.strip() or out.strip()
        if "承認は TUI" in message:
            return 1, f"問い {question} は承認の問い。承認は lazygtd の TUI でだけ答えられる（ここで書けるのは見送る 2 だけ）。"
        if "すでに回答" in message:
            return EXIT_ANSWERED, f"問い {question} は、もう lazygtd で答えてあります。lazygtd_events.py answer {question} で読んでください。"
        return 1, message or f"lazygtd {' '.join(args)} exited {code}"
    with locked(path):
        state = load_state(path)
        if state is not None and question not in state["answers"] + (state["approvals"] or []):
            state["answers"] = sorted(set(state["answers"]) | {question})
            if state["approvals"] is not None:
                state["approvals"] = sorted(set(state["approvals"]) | {question})
            save_state(path, state)
    return 0, f"問い {question} に答えを書きました。"


# ---------------------------------------------------------------- CLI


def _take(args: List[str], flag: str) -> Optional[str]:
    if flag in args:
        i = args.index(flag)
        try:
            value = args[i + 1]
        except IndexError:
            raise SystemExit(f"{flag} の値が無い")
        del args[i:i + 2]
        return value
    return None


def main(argv: List[str]) -> int:
    args = list(argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd = args.pop(0)
    try:
        if cmd == "poll":
            for line in poll(dry_run="--dry-run" in args):
                print(line)
            return 0
        if cmd == "wait":
            # 窓口のセッションが閉じられたとき（SIGTERM・SIGHUP）も finally を通り、wait.lock の持ち主の記録を消す。
            for sig in (signal.SIGTERM, signal.SIGHUP):
                signal.signal(sig, lambda *_: sys.exit(0))
            interval = float(_take(args, "--interval") or 10)
            timeout = float(_take(args, "--timeout") or 0)
            code, lines = wait(interval=interval, timeout=timeout)
            for line in lines:
                print(line, flush=True)
            return code
        if cmd == "forward":
            try:
                print(json.dumps(forward(default_runner, int(args[0])), ensure_ascii=False))
            except LookupError as e:
                print(str(e).strip("'\""), file=sys.stderr)
                return EXIT_NO_ANSWER
            return 0
        if cmd == "answer":
            try:
                print(json.dumps(read_answer(db_path(), int(args[0])), ensure_ascii=False))
            except LookupError as e:
                print(str(e).strip("'\""), file=sys.stderr)
                return EXIT_NO_ANSWER
            return 0
        if cmd == "record":
            text = _take(args, "--text")
            question = int(args[0])
            choice = None if text is not None else int(args[1])
            code, message = record(default_runner, question, choice, text)
            print(message, file=sys.stderr if code else sys.stdout)
            return code
    except (IndexError, ValueError):
        print(f"lazygtd_events.py {cmd}: 引数が違う（--help を見る）", file=sys.stderr)
        return 2
    except (LazygtdError, sqlite3.Error, OSError) as e:
        print(f"lazygtd_events.py {cmd}: {e}", file=sys.stderr)
        return 2
    print(f"知らないコマンド: {cmd}（--help を見る）", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
