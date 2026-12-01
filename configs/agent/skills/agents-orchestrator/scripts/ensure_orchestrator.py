#!/usr/bin/env python3
"""background の窓口（claude --bg -n orchestrator）が動いていなければ起こす。

lazygtd の TUI を開いたとき（fish の lazygtd 関数）、orchestrator コマンド、見張りの worker が呼ぶ。
ユーザーは lazygtd を開くだけで、窓口が動いている状態にできる。

決め方（上から順に、当てはまったところで終わる）:
1. ${AGENT_ORCHESTRATOR_HOME:-~/hub}/state/orchestrator-off があれば、何もしない（止めておきたいとき）
2. 名前が orchestrator のセッションが動いていれば（`claude agents --json` の pid が生きている）、何もしない。
   端末で動く窓口（kind interactive）が動いていれば、background の窓口は起こさない。同じ名前のセッションが
   2 つあると、worker や見張りの SendMessage がどちらに届くか決まらないため
3. 止まった background の窓口があれば、いちばん新しいものを --resume で続ける（会話を引き継ぐ）。
   同じセッションを 15 分以内に続けたのにまた止まっていたら、続けても止まるとみなして 4 に進む
4. 新しく起動する: cd ~/hub && claude --bg -n orchestrator --permission-mode auto /agents-orchestrator

どちらも、続けた・起こした窓口に `/agents-orchestrator` を渡し、起動したときの手順（見張りの確かめ、
lazygtd の知らせを待つ、状況の一覧）をやり直させる。

同時に呼ばれても 2 つ起こさないよう、state/orchestrator-ensure.lock で 1 つずつにする。したことは state/orchestrator-ensure.log に 1 行ずつ残す。

Usage:
  ensure_orchestrator.py [--print-id] [--dry-run]
      --print-id  動いている（か、起こした）background の窓口の id を標準出力に出す。端末の窓口が動いている、
                  止めてある、などで出せないときは理由を標準エラーに出して終了コード 3
      --dry-run   起こさずに、何をするかだけを出す。--print-id と合わせると、background の窓口が
                  もう動いているときだけ id を出す（動いているかの確かめ）

環境変数: AGENT_ORCHESTRATOR_HOME、AGENT_ORCHESTRATOR_NAME（既定 orchestrator）、CLAUDE（実行ファイル）。
"""

from __future__ import annotations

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

Runner = Callable[[List[str], Path], Tuple[int, str]]


def hub_home() -> Path:
    env = os.environ.get("AGENT_ORCHESTRATOR_HOME")
    return Path(env).expanduser() if env else Path.home() / "hub"


def orchestrator_name() -> str:
    return os.environ.get("AGENT_ORCHESTRATOR_NAME") or "orchestrator"


def claude_bin() -> str:
    return os.environ.get("CLAUDE") or shutil.which("claude") or "claude"


def default_runner(args: List[str], cwd: Path) -> Tuple[int, str]:
    """claude を cwd で動かす。窓口の環境（mise・direnv）は agent-env.fish があれば取り込む。"""
    env_file = Path.home() / ".config/fish/agent-env.fish"
    fish = shutil.which("fish")
    if fish and env_file.is_file() and args[:1] != ["agents"]:
        quoted = " ".join(_fish_quote(a) for a in [claude_bin(), *args])
        cmd = [fish, "--no-config", "-c", f"source {_fish_quote(str(env_file))}; {quoted}"]
    else:
        cmd = [claude_bin(), *args]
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


def decide(sessions: List[dict], state: dict, name: str, now: float, alive=pid_alive) -> Tuple[str, Optional[dict]]:
    """("running" | "interactive" | "resume" | "start", 対象のセッション) を返す。"""
    mine = [s for s in sessions if s.get("name") == name]
    live = [s for s in mine if alive(s.get("pid"))]
    for s in sorted(live, key=lambda s: s.get("startedAt") or 0, reverse=True):
        if s.get("kind") == "background":
            return "running", s
    if live:
        return "interactive", live[0]
    stopped = [s for s in mine if s.get("kind") == "background" and s.get("sessionId")]
    if stopped:
        last = max(stopped, key=lambda s: s.get("startedAt") or 0)
        prev = state.get("resumed") or {}
        if prev.get("sessionId") == last["sessionId"] and now - float(prev.get("at") or 0) < RESUME_RETRY_SECONDS:
            return "start", None
        return "resume", last
    return "start", None


def ensure(run: Runner = default_runner, home: Optional[Path] = None, dry_run: bool = False,
           now: Optional[float] = None, alive=pid_alive) -> Tuple[str, Optional[str]]:
    """窓口を確かめて、要れば起こす。(したことの 1 行, background の窓口の id か None) を返す。"""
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
        what, target = decide(sessions, state, name, now, alive)
        if what == "running":
            return f"background の窓口が動いている（{target.get('id')}）", target.get("id")
        if what == "interactive":
            return f"端末の窓口（pid {target.get('pid')}）が動いているので、background の窓口は起こさない", None
        if what == "resume":
            args = ["--bg", "--resume", target["sessionId"], "--permission-mode", "auto", "/agents-orchestrator"]
        else:
            args = ["--bg", "-n", name, "--permission-mode", "auto", "/agents-orchestrator"]
        if dry_run:
            return "実行する: claude " + " ".join(args), None
        code, out = run(args, home)
        if code != 0:
            line = f"窓口を起こせなかった（claude {' '.join(args)}: {out.strip()[:300]}）"
            log(state_dir, line)
            return line, None
        m = ID_IN_OUTPUT.search(out)
        sid = m.group(1) if m else (target or {}).get("id")
        if what == "resume":
            state["resumed"] = {"sessionId": target["sessionId"], "at": now}
            line = f"止まっていた background の窓口を続けた（{sid}）"
        else:
            state.pop("resumed", None)
            line = f"background の窓口を起動した（{sid}）"
        save_state(state_path, state)
        log(state_dir, line)
        return line, sid


def main(argv: List[str]) -> int:
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__)
        return 0
    unknown = [a for a in argv if a not in ("--print-id", "--dry-run")]
    if unknown:
        print(f"ensure_orchestrator.py: 知らない引数: {' '.join(unknown)}", file=sys.stderr)
        return 2
    line, sid = ensure(dry_run="--dry-run" in argv)
    if "--print-id" in argv:
        if not sid:
            print(line, file=sys.stderr)
            return EXIT_UNAVAILABLE
        print(sid)
        return 0
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
