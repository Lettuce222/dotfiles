#!/usr/bin/env python3
"""One-shot approvals issued by the optional lazygtd TUI hook.

Records are scoped to one named background worker. Unscoped legacy records
are never accepted. No CLI command can issue a record. Use list, show
--question N or plan FILE to inspect records and validate a plan.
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
    return Path.home() / "hub" / "state" / "approvals"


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


def is_worker(entry):
    return bool(entry) and entry.get("kind") == "background"


def allowed_for(rec, entry):
    """An exact, named worker is required even for older records."""
    worker = rec.get("worker") or rec.get("thread")
    return worker_name_error(worker) is None and is_worker(entry) and entry.get("name") == worker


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
        return None, "承認の記録は、記録に書いた worker のセッションでだけ使えます"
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


WORKER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def worker_name_error(name):
    """Only explicitly named background sessions may use records."""
    if not isinstance(name, str) or not WORKER_NAME.fullmatch(name):
        return f"worker の名前の形ではありません: {name!r}（英数字・.・_・- の 64 文字まで）"
    return None


# --- CLI -------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(prog="approvals.py", description="TUI で承認した操作を 1 回だけ通す記録")
    sub = ap.add_subparsers(dest="cmd", required=True)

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
