#!/usr/bin/env python3
"""on_approval of the lazygtd TUI: turn an approval given there into a record.

The orchestrator puts an approval to the user as a lazygtd question of kind
`approval` (run a command) or `send` (send a draft), with the whole command,
the draft and an `action` object. When the user reads it to the end in the
TUI and approves, lazygtd runs this file (`lazygtd --on-approval <this>`) with
the question as JSON on standard input. This file writes the one-shot record
of approvals.py from that question, exactly as it was shown, so the call it
describes runs once without a dialog (orchestrator) or a refusal (worker).

The question's `action`:

  {"type": "bash", "worker": null | "<worker name>"}
      Runs the question's `command`. A draft, if any, must be the only body
      file the command reads (--body-file and the like).
  {"type": "mcp", "tool": "mcp__…", "params": {…}, "body_key": "text",
   "worker": null | "<worker name>"}
      Calls the MCP tool with `params` and, if the question has a draft, the
      draft as the `body_key` argument. `body_key` may be a dotted path into
      nested objects; params then holds the rest of them:
        {"params": {"cloudId": "…", "body": {"format": "markdown"}}, "body_key": "body.value"}
      approves body {"format": "markdown", "value": <draft>} (approvals.py).

  {"type": "plan", "worker": null | "<worker name>"}
      Approves every MCP call of the plan file given as the question's draft
      (approvals.py, "plans"): one one-shot record per call, so the user
      approves many calls (join and post to many channels) in one question.
      The draft's sha256 ties the records to the plan the user read.

  Without `action`, a question with a command is {"type": "bash", "worker": null}.
  `worker` null means the orchestrator runs it. A worker name need not be
  running yet: the orchestrator may start that worker after the approval.

The record is written only when this runs from the lazygtd TUI a person is
using. The process tree is checked, the way asks.py once checked that an
answer came from the Hub panel:

  - the parent is the lazygtd executable (~/.local/bin/lazygtd),
  - lazygtd's parent is a shell (fish, zsh, bash, sh), not a pty driver
    (script, expect, python),
  - no process above it is Claude Code,
  - above it there is a terminal login (/usr/bin/login, as in Orca's
    terminals) or the usual tmux server (no -L or -S).

The token lazygtd puts in LAZYGTD_APPROVAL_TOKEN_FILE is also checked; it
catches wiring mistakes, not other processes. Agents run as the same user, so
these checks stop mistakes and plain attempts (calling this file, answering
from the CLI, driving a TUI in a pty); they are not a sandbox. approval-gate.py
also stops Claude sessions from running this file.

Exit 0 when the record is written (or was already written for this
question); otherwise exit 1 with the reason on the first line of standard
error, which lazygtd shows. lazygtd keeps the question open then.
"""

import ctypes
import ctypes.util
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import approvals  # noqa: E402

SHELLS = {"fish", "zsh", "bash", "sh"}
LOGIN = "/usr/bin/login"
MAX_DEPTH = 64


class Refused(Exception):
    pass


# --- the process tree ------------------------------------------------------


def _libproc():
    path = ctypes.util.find_library("proc")
    return ctypes.CDLL(path) if path else None


def executable(pid):
    """The real path of the process's executable, or None."""
    try:
        lib = _libproc()
    except OSError:
        lib = None
    if lib is not None:
        buf = ctypes.create_string_buffer(4096)
        if lib.proc_pidpath(int(pid), buf, ctypes.sizeof(buf)) > 0:
            return os.path.realpath(buf.value.decode("utf-8", "replace"))
        return None
    try:
        return os.path.realpath(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        return None


def _ps(pid, field):
    try:
        out = subprocess.run(
            ["ps", "-ww", "-o", f"{field}=", "-p", str(pid)],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return out.strip() or None


def read_process(pid):
    """(parent pid, executable path, command line) of a process."""
    ppid = _ps(pid, "ppid")
    try:
        ppid = int(ppid) if ppid is not None else None
    except ValueError:
        ppid = None
    return ppid, executable(pid), _ps(pid, "args") or ""


def chain(start, read=read_process):
    """[(pid, path, args)] from start up to (not including) pid 1."""
    out = []
    pid = start
    while pid and pid > 1 and len(out) < MAX_DEPTH:
        ppid, path, args = read(pid)
        out.append((pid, path, args))
        if ppid is None:
            raise Refused(f"プロセス {pid} の親を読めません")
        pid = ppid
    return out


def is_claude(path, args):
    """Claude Code: the `claude` link, a versioned build under …/claude/versions/,
    a process started as `claude …`, or the npm package under node."""
    if path and (os.path.basename(path) == "claude" or f"{os.sep}claude{os.sep}versions{os.sep}" in path):
        return True
    args = args or ""
    first = args.split(maxsplit=1)[0] if args.strip() else ""
    return os.path.basename(first) == "claude" or "claude-code" in args or "@anthropic-ai/claude" in args


def is_default_tmux_server(path, args):
    if not path or os.path.basename(path) != "tmux":
        return False
    try:
        words = shlex.split(args)
    except ValueError:
        return False
    return not any(w in ("-L", "-S") or w.startswith(("-L", "-S")) for w in words[1:])


def trusted_lazygtd():
    return {os.path.realpath(os.path.expanduser("~/.local/bin/lazygtd"))}


def check_tui(start=None, read=read_process, trusted=None):
    """Raise Refused unless this runs from the lazygtd TUI in a person's terminal."""
    procs = chain(os.getppid() if start is None else start, read)
    if len(procs) < 2:
        raise Refused("lazygtd の TUI から呼ばれていません")
    trusted = trusted_lazygtd() if trusted is None else trusted
    (_, parent, _), (_, shell, _) = procs[0], procs[1]
    if parent not in trusted:
        raise Refused(f"lazygtd の TUI から呼ばれていません（親: {parent}）")
    if not shell or os.path.basename(shell) not in SHELLS:
        raise Refused(f"lazygtd がシェルから起動されていません（{shell}）")
    for _, path, args in procs:
        if is_claude(path, args):
            raise Refused("lazygtd が Claude Code の下で動いています")
    if not any(path == LOGIN or is_default_tmux_server(path, args) for _, path, args in procs):
        raise Refused("lazygtd が人の端末（login か いつもの tmux）の下で動いていません")


# --- the question ----------------------------------------------------------


def check_token(question, env):
    path = env.get("LAZYGTD_APPROVAL_TOKEN_FILE")
    if not path:
        raise Refused("LAZYGTD_APPROVAL_TOKEN_FILE がありません")
    try:
        token = Path(path).read_text().strip()
    except OSError:
        raise Refused("token のファイルを読めません")
    if not token or token != question.get("token"):
        raise Refused("token が合いません")


def text(value, what):
    if not isinstance(value, str) or not value.strip():
        raise Refused(f"{what} がありません")
    return value


def same_file(a, b):
    return os.path.realpath(os.path.expanduser(a)) == os.path.realpath(os.path.expanduser(b))


def build_records(question):
    """The approvals.py records the question approves (one, or one per call of a plan)."""
    kind = question.get("kind")
    if kind not in ("approval", "send"):
        raise Refused(f"承認の問いではありません（kind {kind}）")
    if (question.get("choice") or {}).get("id") != 1:
        raise Refused("承認の答えではありません")
    qid = question.get("question")
    if not isinstance(qid, int):
        raise Refused("問いの ID がありません")
    action = question.get("action")
    command = question.get("command")
    if action is None:
        action = {"type": "bash", "worker": None}
    if not isinstance(action, dict):
        raise Refused("action は object です")
    worker = action.get("worker")
    if worker is not None:
        # まだ起動していない worker でもよい（窓口は承認のあとに起動する）。
        error = approvals.worker_name_error(worker)
        if error:
            raise Refused(f"action.worker: {error}")
    draft = question.get("draft_path")
    digest = question.get("draft_sha256")
    if draft is not None:
        text(draft, "draft_path")
        if approvals.sha_file(draft) != digest:
            raise Refused("下書きが問いの sha256 と合いません")
    elif kind == "send":
        raise Refused("送信の確認に下書きがありません")
    note = f"lazygtd の問い #{qid}: {question.get('title') or ''}".strip()

    kind_of_action = action.get("type")
    if kind_of_action == "bash":
        command = text(command, "command")
        files = approvals.body_files(command)
        if draft is None and files:
            raise Refused(f"コマンドが問いに無い本文のファイルを読みます: {files[0]}")
        if draft is not None:
            if not files or any(not same_file(f, draft) for f in files):
                raise Refused("コマンドが読む本文のファイルは、問いの下書きだけにしてください")
        try:
            rec = approvals.bash_record(command, note=note, worker=worker)
        except ValueError as e:
            raise Refused(str(e))
        if draft is not None and any(d != digest for d in rec["files"].values()):
            raise Refused("下書きが問いの sha256 と合いません")
    elif kind_of_action == "mcp":
        if command is not None:
            raise Refused("MCP の承認に command は書きません")
        tool = text(action.get("tool"), "action.tool")
        if not tool.startswith("mcp__"):
            raise Refused(f"MCP のツール名ではありません: {tool}")
        params = action.get("params", {})
        body_key = action.get("body_key")
        if (draft is None) != (body_key is None):
            raise Refused("MCP の本文には draft_path と action.body_key の両方が要ります")
        try:
            rec = approvals.mcp_record(tool, params, draft, body_key, note=note, worker=worker)
        except ValueError as e:
            raise Refused(str(e))
    elif kind_of_action == "plan":
        if command is not None:
            raise Refused("計画の承認に command は書きません")
        if draft is None:
            raise Refused("計画の承認には、計画のファイルを draft_path に書きます")
        try:
            recs = approvals.plan_records(draft, note=note, worker=worker)
        except ValueError as e:
            raise Refused(str(e))
        if approvals.sha_file(draft) != digest:  # changed while it was read
            raise Refused("下書きが問いの sha256 と合いません")
        return [{**r, "question": qid, "item": question.get("item_id"), "source": "lazygtd"} for r in recs]
    else:
        raise Refused(f"action.type は bash か mcp か plan です: {kind_of_action}")
    rec.update(question=qid, item=question.get("item_id"), source="lazygtd")
    return [rec]


def main(stdin=None, env=None, check=check_tui, directory=None):
    env = os.environ if env is None else env
    try:
        try:
            question = json.load(stdin or sys.stdin)
        except ValueError:
            raise Refused("問いの JSON を読めません")
        if not isinstance(question, dict):
            raise Refused("問いの JSON を読めません")
        check_token(question, env)
        check()
        if approvals.for_question(question.get("question"), directory) is not None:
            print("この問いの承認の記録は、もう書いてあります", file=sys.stderr)
            return 0
        for rec in build_records(question):
            approvals.save(rec, directory)
    except Refused as e:
        print(f"lazygtd-approval: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
