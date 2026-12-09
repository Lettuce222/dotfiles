#!/usr/bin/env python3
"""One-shot approvals for operations the user approved in the orchestrator.

The orchestrator writes one record per approved operation right after the user
approves it (AskUserQuestion). external-post-guard.py and approval-gate.py
then let exactly that operation run without a permission prompt, once, before
the record expires.

Records live in ~/hub/state/approvals/<id>.json (AGENT_APPROVALS_DIR, or
$AGENT_ORCHESTRATOR_HOME/state/approvals). A record is honored only when:

  - it has not expired (default 30 minutes),
  - the call matches it exactly:
      Bash: the whole command string (surrounding whitespace aside), and every
            body file the command reads (--body-file, -F key=@file, --input)
            still has the hash it had when the record was written;
      MCP:  the tool name, every non-prose top-level field, and the hash of
            the prose (Slack text, comment body, ...) taken from the draft
            (a record without a draft matches only calls without prose).
            The body key may be a dotted path into nested objects, such as
            `body.value` (Confluence: body {"format": ..., "value": <prose>})
            or `fields.description` (Jira editJiraIssue). One of its parts
            must be a prose key. The string at the path is matched by hash,
            and the call with that string taken out must equal params
            exactly (params holds the rest of the nested object, such as
            {"body": {"format": "markdown"}}; a missing container is {}),
  - the call comes from the session the record is for. The hook's
    session_id is looked up in `claude agents --json`:
      a record without --worker is for the orchestrator (the entry named
        "orchestrator", AGENT_ORCHESTRATOR_NAME);
      a record with --worker <name> is for that background worker only, so
        a worker can run an operation the user approved in the orchestrator
        without a dialog nobody would answer.

A matching record is deleted before the call runs, so it works once. When a
PreToolUse hook took it, the PermissionRequest of that same call (shown anyway
when another PreToolUse hook answered "ask") is allowed through a short-lived
marker for the session, tool and exact input; see take_used.

Only the orchestrator writes records: `add` refuses unless the calling
session (CLAUDE_CODE_SESSION_ID) is the orchestrator, and approval-gate.py
denies tool calls from other sessions that would write records. Workers run as
the same user, so these checks catch mistakes; they are not a sandbox.

Records are also written by lazygtd-approval.py, the hook the lazygtd TUI
calls when the user approves a question of kind approval or send there. Those
records carry `question` (the lazygtd question ID) and `source: "lazygtd"`.

CLI (run by the orchestrator):
  approvals.py add bash --command '<exact command>' [--worker NAME] [--ttl SECONDS] [--note TEXT]
  approvals.py add mcp --tool <tool name> --params '<json of the other fields>'
                       [--body-file <draft> [--body-key text | body.value]] [--worker NAME] [--ttl] [--note]
  approvals.py add plan --file <plan.json> [--worker NAME] [--note TEXT]
      One record per call of the plan (see "plans" below).
  approvals.py plan <plan.json>
      Check a plan and print its sha256 and the list for the question body.
  approvals.py list
  approvals.py show --question N
      The unused record written for lazygtd question N, as JSON; exit 4 when there is none.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

DEFAULT_TTL = 30 * 60
PROSE_KEY = re.compile(r"^(body|description|commentBody|comment|text|message)$", re.I)


def approvals_dir():
    explicit = os.environ.get("AGENT_APPROVALS_DIR")
    if explicit:
        return Path(explicit).expanduser()
    home = os.environ.get("AGENT_ORCHESTRATOR_HOME") or "~/hub"
    return Path(home).expanduser() / "state" / "approvals"


def normalize(text):
    return text.replace("\r\n", "\n").strip()


def sha_text(text):
    return hashlib.sha256(normalize(text).encode()).hexdigest()


def sha_file(path):
    p = Path(path).expanduser()
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


def body_files(command):
    """Files a command reads its payload from: --body-file F, -F k=@F, --input F."""
    try:
        args = shlex.split(command)
    except ValueError:
        return []
    out = []
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else None
        if a in ("--body-file", "--input") and nxt is not None and nxt != "-":
            out.append(nxt)
        elif a.startswith(("--body-file=", "--input=")):
            out.append(a.split("=", 1)[1])
        elif a in ("-F", "--field") and nxt is not None:
            _, _, val = nxt.partition("=")
            if val.startswith("@") and val != "@-":
                out.append(val[1:])
    return list(dict.fromkeys(out))


# --- records ---------------------------------------------------------------


def new_record(kind, ttl, note, worker=None, **fields):
    now = time.time()
    return {
        "id": time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + "-" + uuid.uuid4().hex[:8],
        "kind": kind,
        "created_at": now,
        "expires_at": now + ttl,
        "note": note or "",
        "worker": worker or None,
        **fields,
    }


def bash_record(command, ttl=DEFAULT_TTL, note="", worker=None):
    files = {}
    for f in body_files(command):
        digest = sha_file(f)
        if digest is None:
            raise ValueError(f"本文のファイルが読めません: {f}")
        files[f] = digest
    return new_record("bash", ttl, note, worker, command=command.strip(), files=files)


def body_path(body_key):
    """The parts of a body key: "text" -> ["text"], "body.value" -> ["body", "value"].

    Raise ValueError unless every part is non-empty and one of them is a prose key.
    """
    if not isinstance(body_key, str):
        raise ValueError(f"--body-key は文字列にする: {body_key!r}")
    path = body_key.split(".")
    if any(not part for part in path) or not any(PROSE_KEY.match(part) for part in path):
        raise ValueError(f"--body-key は本文の key か、本文の key を通る道（body.value など）にする: {body_key}")
    return path


def pluck(node, path):
    """(value at path, deep copy of node without it), or (None, None) when the path is missing."""
    if not isinstance(node, dict) or path[0] not in node:
        return None, None
    rest = dict(node)
    if len(path) == 1:
        return rest.pop(path[0]), rest
    value, inner = pluck(node[path[0]], path[1:])
    if inner is None:
        return None, None
    rest[path[0]] = inner
    return value, rest


def with_containers(params, path):
    """params with the objects along path (all but the last part) filled in as {}."""
    out = dict(params)
    if len(path) > 1:
        inner = out.get(path[0], {})
        out[path[0]] = with_containers(inner if isinstance(inner, dict) else {}, path[1:])
    return out


def check_nested_params(params, path):
    """Raise ValueError unless params may stand beside a body at path."""
    node = params
    for part in path[:-1]:
        if part not in node:
            return
        node = node[part]
        if not isinstance(node, dict):
            raise ValueError(f"--params の {'.'.join(path[:-1])} は object にする（本文の道 {'.'.join(path)} の途中）")
    if path[-1] in node:
        raise ValueError(f"本文（{'.'.join(path)}）は --params に入れず --body-file で渡す")


def mcp_record(tool, params, body_file=None, body_key=None, ttl=DEFAULT_TTL, note="", worker=None):
    body = None
    if body_file is not None:
        p = Path(body_file).expanduser()
        if not p.is_file():
            raise ValueError(f"本文のファイルが読めません: {body_file}")
        body = p.read_text()
        body_file = str(p)
    extra = {"body_file": body_file} if body_file is not None else {}
    return mcp_record_text(tool, params, body, body_key, ttl, note, worker, **extra)


def mcp_record_text(tool, params, body=None, body_key=None, ttl=DEFAULT_TTL, note="", worker=None, **extra):
    """An MCP record whose body is given as text (None: a call without prose)."""
    if not isinstance(params, dict):
        raise ValueError("--params は JSON の object にする")
    path = body_path(body_key) if body_key is not None else None
    # A nested body (body.value) keeps the rest of its object (format) in params.
    nested_top = path[0] if path and len(path) > 1 else None
    if any(PROSE_KEY.match(k) and k != nested_top for k in params):
        raise ValueError("本文は --params に入れず --body-file で渡す")
    if path:
        check_nested_params(params, path)
    if body is None:
        if body_key is not None:
            raise ValueError("--body-key には --body-file も付ける")
        # A call without prose (a reaction, a status change).
        return new_record("mcp", ttl, note, worker, tool=tool, params=params, body_key=None, body_sha256=None, **extra)
    if not isinstance(body, str):
        raise ValueError("本文は文字列にする")
    return new_record(
        "mcp", ttl, note, worker, tool=tool, params=params, body_key=body_key, body_sha256=sha_text(body), **extra
    )


# --- plans: many calls approved at once --------------------------------------
#
# A plan is a JSON file listing MCP calls the user approves together (join many
# channels and post to each, say), so one question stands for all of them:
#
#   {"calls": [
#     {"tool": "mcp__slack__join_channel", "params": {"channel_id": "C1"}},
#     {"tool": "mcp__slack__send_message", "params": {"channel_id": "C1"},
#      "body_key": "text", "body": "<the message>"}
#   ]}
#
# Approving it writes one ordinary one-shot record per call (plan_records), so
# each call is matched as before (tool, every other field, the body's hash,
# the worker) and works once. A call the plan does not list gets no record.

PLAN_MAX_CALLS = 200
PLAN_TTL_PER_CALL = 60
PLAN_TTL_MAX = 3 * 60 * 60
PLAN_CALL_KEYS = {"tool", "params", "body_key", "body"}


def plan_ttl(count):
    """Seconds a plan's records live: 30 minutes plus a minute per call, at most 3 hours."""
    return min(PLAN_TTL_MAX, DEFAULT_TTL + PLAN_TTL_PER_CALL * count)


def load_plan(path):
    """The calls of a plan file. Raise ValueError unless every call could be recorded."""
    p = Path(path).expanduser()
    try:
        data = json.loads(p.read_text())
    except OSError:
        raise ValueError(f"計画のファイルが読めません: {path}")
    except ValueError:
        raise ValueError(f"計画のファイルが JSON ではありません: {path}")
    calls = data.get("calls") if isinstance(data, dict) else None
    if not isinstance(calls, list) or not calls:
        raise ValueError('計画は {"calls": [...]} の形で、呼び出しを 1 つ以上書く')
    if len(calls) > PLAN_MAX_CALLS:
        raise ValueError(f"計画の呼び出しは {PLAN_MAX_CALLS} 件までです（{len(calls)} 件）")
    for i, call in enumerate(calls, 1):
        if not isinstance(call, dict):
            raise ValueError(f"計画の {i} 件目が object ではありません")
        unknown = set(call) - PLAN_CALL_KEYS
        if unknown:
            raise ValueError(f"計画の {i} 件目に知らない key があります: {', '.join(sorted(unknown))}")
        if ("body" in call) != ("body_key" in call):
            raise ValueError(f"計画の {i} 件目: body と body_key は両方書くか、両方書かない")
        tool = call.get("tool")
        if not isinstance(tool, str) or not tool.startswith("mcp__"):
            raise ValueError(f"計画の {i} 件目: MCP のツール名ではありません: {tool!r}")
        try:
            mcp_record_text(tool, call.get("params", {}), call.get("body"), call.get("body_key"))
        except ValueError as e:
            raise ValueError(f"計画の {i} 件目: {e}")
    return calls


def plan_records(path, note="", worker=None):
    """One record per call of the plan, all living plan_ttl(len(calls)) seconds."""
    calls = load_plan(path)
    ttl = plan_ttl(len(calls))
    n = len(calls)
    return [
        mcp_record_text(
            call["tool"], call.get("params", {}), call.get("body"), call.get("body_key"), ttl,
            f"{note}（{i}/{n}）" if note else f"計画の {i}/{n} 件目", worker,
            plan=str(Path(path).expanduser()), step=i, steps=n,
        )
        for i, call in enumerate(calls, 1)
    ]


def plan_summary(path):
    """Text for the question body: the count, the lifetime and one line per call."""
    calls = load_plan(path)
    lines = [
        f"計画: {Path(path).expanduser()}",
        f"呼び出し: {len(calls)} 件（承認すると、1 件ずつ 1 回だけ使える記録を書く。{plan_ttl(len(calls)) // 60} 分で切れる）",
        "",
    ]
    for i, call in enumerate(calls, 1):
        params = json.dumps(call.get("params", {}), ensure_ascii=False, sort_keys=True)
        body = ""
        if call.get("body") is not None:
            first = next((ln.strip() for ln in call["body"].splitlines() if ln.strip()), "")
            body = f" / {call['body_key']}: {len(call['body'])} 文字「{first[:40]}」"
        lines.append(f"{i}. {call['tool']} {params}{body}")
    return "\n".join(lines)


def save(record, directory=None):
    d = directory or approvals_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{record['id']}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1))
    tmp.replace(path)
    return path


def load_all(directory=None, now=None):
    """Yield (path, record) for live records; delete expired or broken ones."""
    d = directory or approvals_dir()
    now = time.time() if now is None else now
    if not d.is_dir():
        return
    for path in sorted(d.glob("*.json")):
        try:
            rec = json.loads(path.read_text())
            expired = float(rec.get("expires_at", 0)) <= now
        except (OSError, ValueError, TypeError, AttributeError):
            expired = True
            rec = None
        if expired:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        yield path, rec


# --- matching --------------------------------------------------------------


def same_value(actual, expected):
    if actual == expected:
        return True
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def match(rec, tool_name, tool_input):
    """Return (matched, near_miss_reason)."""
    if rec.get("kind") == "bash":
        if tool_name != "Bash":
            return False, None
        if (tool_input.get("command") or "").strip() != rec.get("command"):
            return False, None
        for f, digest in (rec.get("files") or {}).items():
            if sha_file(f) != digest:
                return False, f"承認のあとに本文のファイルが変わりました: {f}"
        return True, None

    if rec.get("kind") == "mcp":
        if tool_name != rec.get("tool"):
            return False, None
        key = rec.get("body_key")
        if rec.get("body_sha256") is not None and key is not None and "." in key:
            return match_nested(rec, tool_input, key.split("."))
        prose = {k: v for k, v in tool_input.items() if PROSE_KEY.match(k)}
        others = {k: v for k, v in tool_input.items() if not PROSE_KEY.match(k)}
        params = rec.get("params") or {}
        if set(others) != set(params) or not all(same_value(others[k], params[k]) for k in params):
            return False, None
        if rec.get("body_sha256") is None:
            return not prose, None
        if key is not None:
            if set(prose) != {key}:
                return False, None
        elif len(prose) != 1:
            return False, None
        value = next(iter(prose.values()))
        if not isinstance(value, str) or sha_text(value) != rec.get("body_sha256"):
            return False, "承認のあとに本文が変わりました"
        return True, None

    return False, None


def match_nested(rec, tool_input, path):
    """An MCP call whose body sits at a dotted path (body.value, fields.description)."""
    value, rest = pluck(tool_input, path)
    if rest is None:
        return False, None
    if not same_value(rest, with_containers(rec.get("params") or {}, path)):
        return False, None
    if not isinstance(value, str) or sha_text(value) != rec.get("body_sha256"):
        return False, "承認のあとに本文が変わりました"
    return True, None


# --- sessions --------------------------------------------------------------


def orchestrator_name():
    return os.environ.get("AGENT_ORCHESTRATOR_NAME") or "orchestrator"


def agents(include_stopped=False):
    """Entries of `claude agents --json` (empty when claude is unavailable)."""
    claude = shutil.which("claude")
    if not claude:
        return []
    cmd = [claude, "agents", "--json"] + (["--all"] if include_stopped else [])
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False).stdout
        data = json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    return [a for a in data if isinstance(a, dict)] if isinstance(data, list) else []


def session_entry(session_id):
    """The `claude agents --json` entry of the running session with this id, or None."""
    if not session_id:
        return None
    for a in agents():
        if a.get("sessionId") == session_id:
            return a
    return None


def session_name(session_id):
    """Name of the running Claude Code session with this id, or None."""
    entry = session_entry(session_id)
    return entry.get("name") if entry else None


def is_orchestrator(entry):
    return bool(entry) and entry.get("name") == orchestrator_name()


def is_worker(entry):
    """A background session other than the orchestrator: a worker it started."""
    return (
        bool(entry)
        and entry.get("kind") == "background"
        and entry.get("name") not in (None, "", orchestrator_name())
    )


def allowed_for(rec, entry):
    """Whether the session described by entry may use the record."""
    worker = rec.get("worker") or rec.get("thread")  # "thread": records written before the rename
    if worker:
        return is_worker(entry) and entry.get("name") == worker
    return is_orchestrator(entry)


def take(tool_name, tool_input, session_id, directory=None, now=None, pre_tool_use=False):
    """Consume the record that approves this call for this session.

    pre_tool_use: the caller is a PreToolUse hook, so remember the use for the
    PermissionRequest of the same call (take_used).

    Returns (record, None) when approved, else (None, reason or None).
    """
    near_miss = None
    candidates = []
    for path, rec in load_all(directory, now):
        ok, why = match(rec, tool_name, tool_input)
        if ok:
            candidates.append((path, rec))
        elif why and not near_miss:
            near_miss = why
    if not candidates:
        return None, near_miss
    entry = session_entry(session_id)
    mine = [(p, r) for p, r in candidates if allowed_for(r, entry)]
    if not mine:
        return None, "承認の記録は、窓口か記録に書いた worker のセッションでだけ使えます"
    for path, rec in mine:
        try:
            path.unlink()
        except FileNotFoundError:
            continue  # someone else took it first
        if pre_tool_use:
            remember_used(rec, tool_name, tool_input, session_id, directory, now)
        return rec, None
    return None, near_miss


# --- records used in PreToolUse --------------------------------------------
#
# A PreToolUse "allow" does not always skip the dialog: when another PreToolUse
# hook (a plugin's, for example) answers "ask" for the same call, Claude Code
# still shows a PermissionRequest. The record is gone by then, so take() is
# remembered for that one call: a marker keyed by session, tool and the exact
# input, which the PermissionRequest of the same call consumes (take_used).
# PostToolUse and PostToolUseFailure drop it (forget_used), so a later call
# with the same input cannot use it; USED_TTL bounds a call that never ran.

USED_TTL = 60


def used_dir(directory=None):
    return (directory or approvals_dir()) / "used"


def call_key(tool_name, tool_input, session_id):
    raw = json.dumps([session_id, tool_name, tool_input], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def remember_used(rec, tool_name, tool_input, session_id, directory=None, now=None):
    if not session_id:
        return
    now = time.time() if now is None else now
    d = used_dir(directory)
    try:
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{call_key(tool_name, tool_input, session_id)}.json"
        tmp = path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(
            json.dumps({"id": rec.get("id"), "note": rec.get("note") or "", "expires_at": now + USED_TTL}, ensure_ascii=False)
        )
        tmp.replace(path)
    except OSError:
        pass  # without the marker a later dialog is denied, as before


def take_used(tool_name, tool_input, session_id, directory=None, now=None):
    """Consume the marker take() left for this very call. Returns the marker or None."""
    if not session_id:
        return None
    now = time.time() if now is None else now
    path = used_dir(directory) / f"{call_key(tool_name, tool_input, session_id)}.json"
    try:
        marker = json.loads(path.read_text())
        path.unlink()
    except (OSError, ValueError):
        return None
    try:
        if float(marker.get("expires_at", 0)) <= now:
            return None
    except (TypeError, ValueError, AttributeError):
        return None
    return marker


def forget_used(tool_name, tool_input, session_id, directory=None, now=None):
    """Drop the marker of a call that ran, and any expired markers."""
    d = used_dir(directory)
    if not d.is_dir():
        return
    if session_id:
        try:
            (d / f"{call_key(tool_name, tool_input, session_id)}.json").unlink()
        except OSError:
            pass
    now = time.time() if now is None else now
    for path in d.glob("*.json"):
        try:
            expired = float(json.loads(path.read_text()).get("expires_at", 0)) <= now
        except (OSError, ValueError, TypeError, AttributeError):
            expired = True
        if expired:
            try:
                path.unlink()
            except OSError:
                pass


def for_question(question, directory=None):
    """The live record lazygtd-approval.py wrote for a lazygtd question, or None."""
    for _, rec in load_all(directory):
        if rec.get("question") == question and rec.get("source") == "lazygtd":
            return rec
    return None


def has_records(directory=None):
    return any(True for _ in load_all(directory))


def writer_is_orchestrator():
    """`add` is run by the orchestrator's Bash, which sets CLAUDE_CODE_SESSION_ID."""
    return is_orchestrator(session_entry(os.environ.get("CLAUDE_CODE_SESSION_ID")))


WORKER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def worker_name_error(name):
    """Why name cannot be the worker of a record, or None.

    The worker need not exist yet: the orchestrator often asks for the approval
    first and starts the worker that runs it afterwards. A record for a name no
    session has is unused and expires, and only a background session with that
    name can take it (allowed_for), so the name's form is all that is checked.
    """
    if not isinstance(name, str) or not WORKER_NAME.fullmatch(name):
        return f"worker の名前の形ではありません: {name!r}（英数字・.・_・- の 64 文字まで）"
    if name == orchestrator_name():
        return f"worker に窓口の名前は書けません: {name}（窓口の記録は worker を書かない）"
    return None


# --- CLI -------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(prog="approvals.py", description="窓口で承認した操作を 1 回だけ通す記録")
    sub = ap.add_subparsers(dest="cmd", required=True)

    add = sub.add_parser("add")
    kinds = add.add_subparsers(dest="kind", required=True)
    for name in ("bash", "mcp", "plan"):
        p = kinds.add_parser(name)
        if name != "plan":  # a plan's records live plan_ttl(calls)
            p.add_argument("--ttl", type=int, default=DEFAULT_TTL, help="有効な秒数（既定 1800）")
        p.add_argument("--note", default="", help="何を承認したか（ダイアログの代わりに記録に残す）")
        p.add_argument(
            "--worker",
            "--thread",  # 名前を変える前の書き方。動いている窓口が古い決まりで書いても通す
            dest="worker",
            default=None,
            help="この記録を使える worker の名前（付けなければ窓口だけ）",
        )
        if name == "bash":
            p.add_argument("--command", required=True, help="実行するコマンドそのもの")
        elif name == "plan":
            p.add_argument("--file", required=True, help="計画のファイル（呼び出しごとに 1 件の記録を書く）")
        else:
            p.add_argument("--tool", required=True, help="MCP のツール名（mcp__…）")
            p.add_argument("--params", default="{}", help="本文以外の引数の JSON")
            p.add_argument("--body-file", default=None, help="本文の下書き（本文の無い呼び出しでは付けない）")
            p.add_argument("--body-key", default=None, help="本文を入れる key（text、body など）か、入れ子の道（body.value など）")

    sub.add_parser("list")
    show = sub.add_parser("show")
    show.add_argument("--question", type=int, required=True, help="lazygtd の問いの ID")
    plan = sub.add_parser("plan", help="計画のファイルを確かめ、問いの本文に載せる一覧と sha256 を出す")
    plan.add_argument("file")
    args = ap.parse_args(argv)

    if args.cmd == "plan":
        return check_plan(args.file)
    if args.cmd == "list":
        for _, rec in load_all():
            print(json.dumps(rec, ensure_ascii=False))
        return 0
    if args.cmd == "show":
        rec = for_question(args.question)
        if rec is None:
            print(f"approvals.py: lazygtd の問い #{args.question} の承認の記録はありません", file=sys.stderr)
            return 4
        print(json.dumps(rec, ensure_ascii=False))
        return 0

    if not writer_is_orchestrator():
        print("approvals.py: 承認の記録を書けるのは窓口（orchestrator）のセッションだけです", file=sys.stderr)
        return 3
    error = worker_name_error(args.worker) if args.worker is not None else None
    if error:
        print(f"approvals.py: {error}", file=sys.stderr)
        return 2
    try:
        if args.kind == "bash":
            recs = [bash_record(args.command, args.ttl, args.note, args.worker)]
        elif args.kind == "plan":
            recs = plan_records(args.file, args.note, args.worker)
        else:
            recs = [
                mcp_record(
                    args.tool, json.loads(args.params), args.body_file, args.body_key, args.ttl, args.note, args.worker
                )
            ]
    except ValueError as e:
        print(f"approvals.py: {e}", file=sys.stderr)
        return 2
    for rec in recs:
        print(save(rec))
    return 0


def check_plan(path):
    """`plan FILE`: check a plan (shape, and the prose rules of external-post-guard.py
    on every body), then print its sha256 and the list for the question body."""
    try:
        calls = load_plan(path)
    except ValueError as e:
        print(f"approvals.py: {e}", file=sys.stderr)
        return 2
    guard = None
    spec = importlib.util.spec_from_file_location("external_post_guard", Path(__file__).resolve().parent / "external-post-guard.py")
    if spec is not None and spec.loader is not None:
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
    status = 0
    for i, call in enumerate(calls, 1):
        found = guard.problems(call["body"]) if guard is not None and call.get("body") is not None else []
        if found:
            status = 1
            print(f"{i} 件目（{call['tool']}）:\n" + "\n".join(found), file=sys.stderr)
    if status:
        return status
    print(f"sha256: {sha_file(path)}")
    print(plan_summary(path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
