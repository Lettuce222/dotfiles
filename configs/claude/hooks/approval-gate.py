#!/usr/bin/env python3
"""Guard approval writes and relay Claude permission decisions.

PreToolUse blocks self-approval and validates worker requests. PermissionRequest
leaves lazygtd-managed prompts to its injected hook. Other background sessions
need an exact, one-shot TUI record or a pre-existing fast-lane rule. Interactive
sessions keep their native dialog. PostToolUse clears the per-call marker.
"""

import importlib.util
import json
import os
import re
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True  # keep __pycache__ out of the hooks directory
import approvals  # noqa: E402

try:
    import lazygtd_fast_lane  # noqa: E402
except ImportError:  # an older checkout without it: keep every approval
    lazygtd_fast_lane = None

RECORD_WRITE = re.compile(r"approvals\.py\b(?:(?![;&|\n]).)*\badd\b|state/approvals\b")
ANSWER_WRITE = re.compile(
    r"\blazygtd\b(?:(?![;&|\n]).)*(?:\bquestions\s+['\"]?\d|\bquestion-reply\b|\bquestion-reason\b)"
    r"|lazygtd_events\.py\b(?:(?![;&|\n]).)*\brecord\b"
)
# Running the TUI's approval hook: a command segment that starts with it, or with
# an interpreter, exec or env in front of it. Reading or committing the file passes.
RUNS_APPROVAL_HOOK = re.compile(
    r"(?:^|[;&|\n(`]|\$\()\s*(?:(?:env|exec|command|nohup|\w+=\S*)\s+)*"
    r"(?:\S*python3?(?:\.\d+)?\s+(?:-\S+\s+)*)?\S*lazygtd-approval\.py(?=\s|$|[;&|)<>])"
)
APPROVAL_KINDS = {"approval", "send"}
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
SHOWN_LIMIT = 300


def load_guard(name="external-post-guard.py"):
    spec = importlib.util.spec_from_file_location(name.removesuffix(".py").replace("-", "_"), HERE / name)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except (OSError, SyntaxError):
        return None
    return mod


def left_to_guard(tool_name, tool_input):
    """Calls external-post-guard.py decides on (and consumes records for)."""
    guard = load_guard()
    if guard is None:
        return False
    if tool_name == "Bash":
        command = tool_input.get("command") or ""
        ui_guard = load_guard("agent-ui-guard.py")
        if ui_guard is not None and ui_guard.problems(command):
            return True
        try:
            return bool(guard.gh_writes(command))
        except ValueError:
            return True  # unparsable; the guard checks it conservatively
    if tool_name.startswith("mcp__"):
        prose = []
        guard.collect_prose(tool_input, prose)
        return bool(prose)
    return False


def writes_records(tool_name, tool_input):
    if tool_name == "Bash":
        command = tool_input.get("command") or ""
        return bool(RECORD_WRITE.search(command)) or str(approvals.approvals_dir()) in command
    if tool_name in EDIT_TOOLS:
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not path:
            return False
        target = Path(path).expanduser().resolve()
        root = approvals.approvals_dir().expanduser().resolve()
        return target == root or root in target.parents
    return False


def writes_answers(tool_name, tool_input):
    if tool_name == "Bash":
        return bool(ANSWER_WRITE.search(tool_input.get("command") or ""))
    return False


def runs_approval_hook(tool_name, tool_input):
    return tool_name == "Bash" and bool(RUNS_APPROVAL_HOOK.search(tool_input.get("command") or ""))


def imported_questions(command, cwd=None):
    """The question files `lazygtd question-import FILE` would register."""
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    out = []
    for i, word in enumerate(words[:-1]):
        if word != "question-import":
            continue
        path = Path(words[i + 1]).expanduser()
        if not path.is_absolute() and cwd:
            path = Path(cwd) / path
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            out.append(data)
    return out


def same_file(a, b):
    return os.path.realpath(os.path.expanduser(a)) == os.path.realpath(os.path.expanduser(b))


def unapprovable_body(question):
    """A body file the question's command reads but lazygtd-approval.py would refuse, or None.

    The TUI's hook only approves a command whose body files are the question's draft
    (draft_path and draft_sha256), so the user's answer would fail. Caught at import.
    """
    if question.get("kind") not in APPROVAL_KINDS or not isinstance(question.get("command"), str):
        return None
    action = question.get("action")
    if isinstance(action, dict) and action.get("type") not in (None, "bash"):
        return None
    try:
        files = approvals.body_files(question["command"])
    except ValueError:
        return None
    draft = question.get("draft_path")
    for f in files:
        if not isinstance(draft, str) or not same_file(f, draft):
            return f
    return None


def plan_error(question):
    """Why lazygtd-approval.py would refuse the plan of a question with action type plan, or None."""
    action = question.get("action")
    if question.get("kind") not in APPROVAL_KINDS or not isinstance(action, dict) or action.get("type") != "plan":
        return None
    draft = question.get("draft_path")
    if not isinstance(draft, str):
        return "計画の承認には、計画のファイルを draft_path に書きます"
    try:
        approvals.load_plan(draft)
    except ValueError as e:
        return str(e)
    return None


def shown(tool_name, tool_input):
    if tool_name == "Bash":
        text = tool_input.get("command") or ""
    else:
        text = json.dumps(tool_input, ensure_ascii=False)
    text = text.strip()
    if len(text) > SHOWN_LIMIT:
        text = text[:SHOWN_LIMIT] + "…"
    return f"{tool_name}: {text}"


def worker_guidance(tool_name, tool_input, why):
    if tool_name == "AskUserQuestion":
        return "バックグラウンドでは回答できません。質問と選択肢を作業報告に残して停止してください。"
    lines = [
        "許可が必要なため操作を止めました。",
        f"止めた操作: {shown(tool_name, tool_input)}",
        "操作と目的を作業報告に残してください。ユーザーが確認するまで再実行しないでください。",
    ]
    if why:
        lines.append(f"（{why}）")
    return "\n".join(lines)


def managed_permission():
    # Routing only. Never grant anything on the strength of environment variables.
    return (os.environ.get("LAZYGTD_WORKER_HOOKS") == "1"
            and os.path.isabs(os.environ.get("LAZYGTD_DB", ""))
            and all(re.fullmatch(r"[1-9][0-9]*", os.environ.get(k, ""))
                    for k in ("LAZYGTD_ITEM", "LAZYGTD_RUN")))


def fast_lane(tool_name, tool_input, data, include_gh):
    """True for the lazygtd calls that need no approval (lazygtd_fast_lane.py)."""
    if lazygtd_fast_lane is None or tool_name != "Bash":
        return False
    command = tool_input.get("command") or ""
    if include_gh and lazygtd_fast_lane.gh_allowed(command):
        return True
    return lazygtd_fast_lane.bash_allowed(command, data.get("cwd"))


def emit(event, body):
    json.dump({"hookSpecificOutput": {"hookEventName": event, **body}}, sys.stdout, ensure_ascii=False)


def on_permission(data):
    if managed_permission():
        return 0
    tool_name = data.get("tool_name") or ""
    tool_input = data.get("tool_input") or {}
    if fast_lane(tool_name, tool_input, data, include_gh=True):
        emit("PermissionRequest", {"decision": {"behavior": "allow"}})
        return 0
    # The dialog of a call whose record a PreToolUse hook already took: another
    # PreToolUse hook asked anyway. Checked first so a second record is kept.
    if approvals.take_used(tool_name, tool_input, data.get("session_id")):
        emit("PermissionRequest", {"decision": {"behavior": "allow"}})
        return 0
    record, why = approvals.take(tool_name, tool_input, data.get("session_id"))
    if record:
        emit("PermissionRequest", {"decision": {"behavior": "allow"}})
        return 0
    entry = approvals.session_entry(data.get("session_id"))
    if approvals.is_worker(entry):
        emit(
            "PermissionRequest",
            {"decision": {"behavior": "deny", "message": worker_guidance(tool_name, tool_input, why)}},
        )
    return 0


def on_pre(data):
    tool_name = data.get("tool_name") or ""
    tool_input = data.get("tool_input") or {}
    session_id = data.get("session_id")

    if writes_records(tool_name, tool_input) or runs_approval_hook(tool_name, tool_input):
        emit("PreToolUse", {"permissionDecision": "deny",
                            "permissionDecisionReason": "承認の記録はユーザーが承認したときに lazygtd の TUI が書きます。"})
        return 0
    if writes_answers(tool_name, tool_input):
        emit("PreToolUse", {"permissionDecision": "deny",
                            "permissionDecisionReason": "lazygtd の問いにはユーザーが TUI で回答します。"})
        return 0

    if tool_name == "Bash" and "question-import" in (tool_input.get("command") or ""):
        for question in imported_questions(tool_input.get("command") or "", data.get("cwd")):
            if question.get("kind") in APPROVAL_KINDS:
                action = question.get("action")
                worker = action.get("worker") if isinstance(action, dict) else None
                if not approvals.allowed_for({"worker": worker}, approvals.session_entry(session_id)):
                    emit("PreToolUse", {"permissionDecision": "deny",
                                        "permissionDecisionReason": "承認の依頼には自分の worker 名を action.worker に指定してください。"})
                    return 0
            body = unapprovable_body(question)
            if body:
                emit(
                    "PreToolUse",
                    {
                        "permissionDecision": "deny",
                        "permissionDecisionReason": f"問いのコマンドが本文のファイル（{body}）を読みますが、問いの下書きではありません。"
                        "このままでは、ユーザーが TUI で承認しても lazygtd-approval.py が断ります。"
                        "問いに draft_path（そのファイルの絶対パス）と draft_sha256（shasum -a 256 の値）を足してから登録してください。",
                    },
                )
                return 0
            error = plan_error(question)
            if error:
                emit(
                    "PreToolUse",
                    {
                        "permissionDecision": "deny",
                        "permissionDecisionReason": f"問いの計画を、ユーザーが TUI で承認しても lazygtd-approval.py が断ります: {error}"
                        "。`python3 ~/.claude/hooks/approvals.py plan <計画>` で確かめて直してから登録してください。",
                    },
                )
                return 0

    # gh writes are left to external-post-guard.py, which checks the prose first.
    if fast_lane(tool_name, tool_input, data, include_gh=False):
        emit("PreToolUse", {"permissionDecision": "allow", "permissionDecisionReason": lazygtd_fast_lane.REASON})
        return 0

    if not approvals.has_records() or left_to_guard(tool_name, tool_input):
        return 0
    record, _ = approvals.take(tool_name, tool_input, session_id, pre_tool_use=True)
    if record:
        emit(
            "PreToolUse",
            {
                "permissionDecision": "allow",
                "permissionDecisionReason": "TUI で承認済みの操作です: " + (record.get("note") or record.get("id", "")),
            },
        )
    return 0


def on_post(data):
    approvals.forget_used(data.get("tool_name") or "", data.get("tool_input") or {}, data.get("session_id"))
    return 0


MODES = {"pre": on_pre, "permission": on_permission, "post": on_post}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    mode = argv[0] if argv else ""
    if mode not in MODES:
        print("usage: approval-gate.py pre|permission|post", file=sys.stderr)
        return 0  # never block a tool call because of a wiring mistake
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    return MODES[mode](data)


if __name__ == "__main__":
    sys.exit(main())
