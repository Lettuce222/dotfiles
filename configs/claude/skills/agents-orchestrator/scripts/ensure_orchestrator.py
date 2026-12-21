#!/usr/bin/env python3
"""background の窓口（claude --bg -n orchestrator）が動いていなければ起こす。

lazygtd の TUI を開いたとき（fish の lazygtd 関数）、orchestrator コマンド、見張りの worker が呼ぶ。
ユーザーは lazygtd を開くだけで、窓口が動いている状態にできる。

窓口とみなすセッション（`claude agents --json --all` の行）:
- 名前が orchestrator のもの
- このスクリプトが起こした・続けたもの（state/orchestrator-ensure.json の lineage に sessionId と id を残す）。
  `claude --bg --resume` は、元のセッションがまだ動いているとみなされると、新しい id の写しを作る。写しの
  名前は元の名前のままにならないことがある（orchestrator-<話題> など）ので、名前だけでは見失う
- 作業場所が ~/hub の background のセッションで、名前が `orchestrator-` で始まるもの（lineage を残す前に
  できた写し。worker は ~/hub/workers/<名前> か worktree で動くので、ここには入らない）

決め方（上から順に、当てはまったところで終わる）:
1. ${AGENT_ORCHESTRATOR_HOME:-~/hub}/state/orchestrator-off があれば、何もしない（止めておきたいとき）
2. background の窓口が動いていれば（pid が生きている）、何もしない。動いている写しが 2 つ以上あれば、
   いちばん新しいもの（startedAt）を窓口とし、ほかの写しの id と名前と止め方をログに 1 回残す（自分では
   止めない。会話の途中かもしれないため）。
   端末で動く窓口（kind interactive）が動いていれば、background の窓口は起こさない。同じ名前のセッションが
   2 つあると、worker や見張りの SendMessage がどちらに届くか決まらないため
3. 止まった background の窓口があれば、いちばん新しいものを
   `claude --bg --resume <sessionId> -n orchestrator` で続ける（会話を引き継ぎ、名前を orchestrator に保つ）。
   同じセッションを 15 分以内に続けたのにまた止まっていたら、続けても止まるとみなして 4 に進む
4. 新しく起動する: cd ~/hub && claude --bg -n orchestrator --permission-mode auto /agents-orchestrator

どちらも、続けた・起こした窓口に `/agents-orchestrator` を渡し、起動したときの手順（見張りの確かめ、
lazygtd の知らせを待つ、状況の一覧）をやり直させる。起こしたあとに一覧を読み直して、起きたセッションの
id と名前を lineage とログに残す。

あわせて、次の 2 つを確かめて行に足す（どちらも窓口が動いていても知らせを受けられない状態）。
- background の Claude のログイン切れ: daemon のログ（~/.claude/daemon.log、CLAUDE_DAEMON_LOG で変わる）の
  最後の auth の行が、再認証を求める行（re-auth required、no token found など）なら「注意: …」の行を足す。
  ログインが切れると、窓口も見張りも、起こされるたびに「Login reached its time limit」で何もせずに終わる
- 窓口の lazygtd の wait が、2 回続けて確かめても動いていない（state/lazygtd-events.json.wait.lock を誰も
  持っていない）: 「lazygtd の wait が動いていない」を足す。見張りはこの行を窓口に送り、動かし直させる

同時に呼ばれても 2 つ起こさないよう、state/orchestrator-ensure.lock で 1 つずつにする。したことは state/orchestrator-ensure.log に 1 行ずつ残す。

Usage:
  ensure_orchestrator.py --check-auth
      ログインの確かめだけをする。切れていれば「注意: …」の行を出す。終了コードは常に 0
  ensure_orchestrator.py [--print-id] [--dry-run]
      --print-id  動いている（か、起こした）background の窓口の id を標準出力に出す。端末の窓口が動いている、
                  止めてある、などで出せないときは理由を標準エラーに出して終了コード 3
      --dry-run   起こさずに、何をするかだけを出す。--print-id と合わせると、background の窓口が
                  もう動いているときだけ id を出す（動いているかの確かめ）

環境変数: AGENT_ORCHESTRATOR_HOME、AGENT_ORCHESTRATOR_NAME（既定 orchestrator）、CLAUDE（実行ファイル）、
CLAUDE_DAEMON_LOG（daemon のログ）。
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

RESUME_RETRY_SECONDS = 15 * 60
EXIT_UNAVAILABLE = 3
ID_IN_OUTPUT = re.compile(r"·\s*([0-9a-f]{6,})\s*·")
# 「note: session <id> is already running in the background, so this started a copy as <id>」
COPY_IN_OUTPUT = re.compile(r"started a copy as\s+([0-9a-f]{6,})")
LINEAGE_KEEP = 20
DAEMON_LOG_TAIL = 256 * 1024
# daemon のログの auth の行。先に BAD を見る（"no token found" は "token found" を含む）。
AUTH_BAD = ("re-auth required", "cannot complete OAuth", "no token found")
AUTH_GOOD = ("refresh succeeded", "token found")
LOG_STAMP = re.compile(r"^\[([0-9T:\-]+)")

Runner = Callable[[List[str], Path], Tuple[int, str]]


def hub_home() -> Path:
    env = os.environ.get("AGENT_ORCHESTRATOR_HOME")
    return Path(env).expanduser() if env else Path.home() / "hub"


def orchestrator_name() -> str:
    return os.environ.get("AGENT_ORCHESTRATOR_NAME") or "orchestrator"


def claude_bin() -> str:
    return os.environ.get("CLAUDE") or shutil.which("claude") or "claude"


def launch_command(args: List[str], fish: Optional[str], env_file: Path) -> List[str]:
    """claude を起動するコマンド。

    窓口・worker は daemon の環境で動き、daemon は最初に起こした claude の環境を受け継ぐ。端末で打った
    claude と同じもの（マシン固有の fish の関数を含む）で起こすため、agent-env.fish を読んだ子の fish で
    claude を名前で呼ぶ（実行ファイルの絶対パスで呼ぶと、fish の関数を飛ばす）。agent-env.fish は、窓口の
    ディレクトリの mise・direnv と、マシン固有の関数の置き場所を取り込む。一覧（agents）は読むだけなので
    直接呼ぶ。
    CLAUDE を指定したときは、その実行ファイルを使う。
    """
    if not fish or not env_file.is_file() or args[:1] == ["agents"]:
        return [claude_bin(), *args]
    claude = os.environ.get("CLAUDE") or "claude"
    quoted = " ".join(_fish_quote(a) for a in [claude, *args])
    return [fish, "--no-config", "-c", f"source {_fish_quote(str(env_file))}; {quoted}"]


def default_runner(args: List[str], cwd: Path) -> Tuple[int, str]:
    """claude を cwd で動かす（launch_command）。"""
    cmd = launch_command(args, shutil.which("fish"), Path.home() / ".config/fish/agent-env.fish")
    try:
        res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return res.returncode, res.stdout + res.stderr


def _fish_quote(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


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


def list_sessions(run: Runner, cwd: Path) -> List[dict]:
    code, out = run(["agents", "--json", "--all"], cwd)
    try:
        data = json.loads(out) if code == 0 else []
    except ValueError:
        data = []
    return [a for a in data if isinstance(a, dict)] if isinstance(data, list) else []


def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def log(state_dir: Path, line: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(state_dir / "orchestrator-ensure.log", "a", encoding="utf-8") as f:
            f.write(f"{stamp} {line}\n")
    except OSError:
        pass


def daemon_log_path() -> Path:
    env = os.environ.get("CLAUDE_DAEMON_LOG")
    return Path(env).expanduser() if env else Path.home() / ".claude" / "daemon.log"


def auth_problem(path: Optional[Path] = None) -> Optional[str]:
    """daemon のログの最後の auth の行が再認証を求めていれば、切れた時刻（ログの UTC）を返す。"""
    path = path or daemon_log_path()
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - DAEMON_LOG_TAIL))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    since = None
    for line in text.splitlines():
        if "auth:" not in line:
            continue
        if any(b in line for b in AUTH_BAD):
            if since is None:
                m = LOG_STAMP.match(line)
                since = _local_time(m.group(1)) if m else "?"
        elif any(g in line for g in AUTH_GOOD):
            since = None
    return since


def _local_time(stamp: str) -> str:
    """daemon のログの UTC の時刻を、手元の時刻（YYYY-MM-DD HH:MM）にする。"""
    try:
        t = dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return stamp
    return t.astimezone().strftime("%Y-%m-%d %H:%M")


def auth_warning(path: Optional[Path] = None) -> Optional[str]:
    since = auth_problem(path)
    if since is None:
        return None
    return (f"注意: background の Claude のログインが切れている（daemon のログで {since} から）。"
            "窓口も見張りも、起こされても何もできない。手元のターミナルで `claude auth login` を実行する")


def waiter_running(state_dir: Path) -> bool:
    """lazygtd_events.py wait が lock（state/lazygtd-events.json.wait.lock）を持っているか。"""
    path = state_dir / "lazygtd-events.json.wait.lock"
    if not path.exists():
        return False
    with open(path, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def lineage_of(state: dict) -> List[dict]:
    entries = state.get("lineage")
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def is_orchestrator(s: dict, name: str, home: Path, lineage: List[dict]) -> bool:
    """窓口のセッションか（名前、このスクリプトが起こした系譜、~/hub の orchestrator- の写し）。"""
    if s.get("name") == name:
        return True
    if s.get("kind") != "background":
        return False
    for e in lineage:
        if (e.get("sessionId") and e.get("sessionId") == s.get("sessionId")) or (e.get("id") and e.get("id") == s.get("id")):
            return True
    cwd = s.get("cwd")
    return bool(str(s.get("name") or "").startswith(f"{name}-") and cwd and Path(cwd) == home)


def newest_first(sessions: List[dict]) -> List[dict]:
    return sorted(sessions, key=lambda s: s.get("startedAt") or 0, reverse=True)


def decide(sessions: List[dict], state: dict, name: str, now: float, alive=pid_alive,
           home: Optional[Path] = None) -> Tuple[str, Optional[dict], List[dict]]:
    """("running" | "interactive" | "resume" | "start", 対象のセッション, ほかに動いている background の写し) を返す。"""
    home = home or hub_home()
    lineage = lineage_of(state)
    mine = [s for s in sessions if is_orchestrator(s, name, home, lineage)]
    live = newest_first([s for s in mine if alive(s.get("pid"))])
    live_bg = [s for s in live if s.get("kind") == "background"]
    if live_bg:
        return "running", live_bg[0], live_bg[1:]
    if live:
        return "interactive", live[0], []
    stopped = [s for s in mine if s.get("kind") == "background" and s.get("sessionId")]
    if stopped:
        last = newest_first(stopped)[0]
        prev = state.get("resumed") or {}
        if prev.get("sessionId") == last["sessionId"] and now - float(prev.get("at") or 0) < RESUME_RETRY_SECONDS:
            return "start", None, []
        # 続けたら写しとして起き、その写しもすぐ止まった: 続けても止まるとみなす
        woke = lineage[-1] if lineage else {}
        if woke.get("sessionId") == last["sessionId"] and now - float(woke.get("at") or 0) < RESUME_RETRY_SECONDS:
            return "start", None, []
        return "resume", last, []
    return "start", None, []


def describe(s: dict) -> str:
    return f"{s.get('id')}（名前 {s.get('name')}）"


def launched_session(out: str, before: List[dict], after: List[dict], home: Path,
                     target: Optional[dict]) -> dict:
    """起こしたセッションの行（id、sessionId、名前）。一覧で見つからなければ出力から id だけを拾う。"""
    known = {s.get("sessionId") for s in before}
    new = newest_first([s for s in after if s.get("sessionId") not in known
                        and s.get("kind") == "background" and s.get("cwd") and Path(s["cwd"]) == home])
    copy = COPY_IN_OUTPUT.search(out)
    if copy:
        for s in after:
            if s.get("id") == copy.group(1):
                return s
        return {"id": copy.group(1)}
    if new:
        return new[0]
    m = ID_IN_OUTPUT.search(out)
    if m:
        for s in after:
            if s.get("id") == m.group(1):
                return s
        return {"id": m.group(1)}
    return dict(target or {})


def remember(state: dict, s: dict, now: float) -> None:
    entry = {k: s[k] for k in ("id", "sessionId", "name") if s.get(k)}
    if not entry:
        return
    entry["at"] = now
    state["lineage"] = (lineage_of(state) + [entry])[-LINEAGE_KEEP:]


def ensure(run: Runner = default_runner, home: Optional[Path] = None, dry_run: bool = False,
           now: Optional[float] = None, alive=pid_alive, daemon_log: Optional[Path] = None,
           waiting=waiter_running) -> Tuple[str, Optional[str]]:
    """窓口を確かめて、要れば起こす。(したことの行, background の窓口の id か None) を返す。"""
    line, sid = _ensure(run, home, dry_run, now, alive, waiting)
    warning = auth_warning(daemon_log)
    return (f"{line}\n{warning}" if warning else line), sid


def _ensure(run: Runner, home: Optional[Path], dry_run: bool, now: Optional[float], alive,
            waiting) -> Tuple[str, Optional[str]]:
    home = home or hub_home()
    if not home.is_dir():
        home.mkdir(parents=True, exist_ok=True)
        home.chmod(0o700)
    state_dir = home / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    name = orchestrator_name()
    if (state_dir / "orchestrator-off").exists():
        return "止めてある（state/orchestrator-off がある）ので起こさない", None

    with open(state_dir / "orchestrator-ensure.lock", "a") as lock:
        # 同時に呼ばれたら、先の呼び出しが終わるのを待ってから確かめる（先に起こした窓口が見える）。
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = time.time() if now is None else now
        state_path = state_dir / "orchestrator-ensure.json"
        state = load_state(state_path)
        sessions = list_sessions(run, home)
        what, target, extras = decide(sessions, state, name, now, alive, home)
        if what == "running":
            line = f"background の窓口が動いている: {describe(target)}"
            if extras:
                line += (f"。窓口の写しがほかにも {len(extras)} 個動いている。いちばん新しいものを窓口とする。"
                         "ほかは止める: " + "、".join(f"claude stop {s.get('id')}（名前 {s.get('name')}）" for s in extras))
            seen = sorted(str(s.get("id")) for s in extras)
            changed = False
            if seen != state.get("extras", []):
                if extras and not dry_run:
                    log(state_dir, line)
                state["extras"] = seen
                changed = True
            # 窓口が知らせを扱う間は wait が止まっているので、2 回続けて動いていないときだけ知らせる。
            missing = not waiting(state_dir)
            if missing and state.get("wait_missing"):
                line += ("\nlazygtd の wait が動いていない（窓口が lazygtd の知らせを受けられない）。窓口に、"
                         "lazygtd_events.py wait --timeout 3000 を background の Bash で動かし直すよう送る")
            if missing != bool(state.get("wait_missing")):
                state["wait_missing"] = missing
                changed = True
            if changed and not dry_run:
                save_state(state_path, state)
            return line, target.get("id")
        if what == "interactive":
            return f"端末の窓口（pid {target.get('pid')}）が動いているので、background の窓口は起こさない", None
        if what == "resume":
            args = ["--bg", "--resume", target["sessionId"], "-n", name, "--permission-mode", "auto",
                    "/agents-orchestrator"]
        else:
            args = ["--bg", "-n", name, "--permission-mode", "auto", "/agents-orchestrator"]
        if dry_run:
            return "実行する: claude " + " ".join(args), None
        code, out = run(args, home)
        if code != 0:
            line = f"窓口を起こせなかった（claude {' '.join(args)}: {out.strip()[:300]}）"
            log(state_dir, line)
            return line, None
        woke = launched_session(out, sessions, list_sessions(run, home), home, target)
        woke.setdefault("name", name)  # 一覧に出ていなければ、付けた名前（-n）
        sid = woke.get("id")
        remember(state, woke, now)
        if what == "resume":
            state["resumed"] = {"sessionId": target["sessionId"], "at": now}
            line = f"止まっていた background の窓口（{target.get('id')}）を続けた: {describe(woke)}"
            if sid and sid != target.get("id"):
                line += "。元のセッションが動いているとみなされ、写しとして起きた"
        else:
            state.pop("resumed", None)
            line = f"background の窓口を起動した: {describe(woke)}"
        if woke.get("name") and woke.get("name") != name:
            line += f"。名前が {name} になっていない（SendMessage の宛先と承認の記録は名前で結ぶ）"
        save_state(state_path, state)
        log(state_dir, line)
        return line, sid


def main(argv: List[str]) -> int:
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__)
        return 0
    unknown = [a for a in argv if a not in ("--print-id", "--dry-run", "--check-auth")]
    if unknown:
        print(f"ensure_orchestrator.py: 知らない引数: {' '.join(unknown)}", file=sys.stderr)
        return 2
    if "--check-auth" in argv:
        warning = auth_warning()
        if warning:
            print(warning)
        return 0
    line, sid = ensure(dry_run="--dry-run" in argv)
    if "--print-id" in argv:
        if not sid:
            print(line, file=sys.stderr)
            return EXIT_UNAVAILABLE
        print(sid)
        warning = auth_warning()
        if warning:
            print(warning, file=sys.stderr)
        return 0
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
