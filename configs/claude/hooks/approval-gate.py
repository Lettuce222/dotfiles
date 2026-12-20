#!/usr/bin/env python3
"""Claude Code hook: route permission prompts of workers to the orchestrator.

Workers are background sessions (`claude --bg`) that the orchestrator started.
Nobody watches their screen, so a permission dialog in a worker used to stall
it until the user attached to it. This hook makes such calls come back to the
worker as a denial that tells it to ask the orchestrator, and lets the call
through once the user approved it there (approvals.py).

  approval-gate.py permission   (PermissionRequest: a dialog is about to show)
    - a PreToolUse hook took a record for this very call (same session, tool
      and input), yet another PreToolUse hook asked, so the dialog shows ->
      allow, once (approvals.take_used)
    - a one-shot record for this session matches the call -> allow, consume it
    - the session is a worker -> deny, and tell the worker to report the call
      as 「要判断」 to the orchestrator and rerun it unchanged once approved
    - the session is the orchestrator running in the background (kind
      background) -> deny, and tell it to put the call to the user as a lazygtd
      approval question: nobody answers a dialog of a background session
    - otherwise (the orchestrator in a terminal, sessions outside the
      orchestrator) -> no decision, the dialog shows as before

  Both modes let the lazygtd calls of lazygtd_fast_lane.py through without a
  record (`git push origin <ref>:main` in a lazygtd checkout,
  scripts/install-local.sh; and in `permission` also `gh pr create|merge
  --repo Lettuce222/lazygtd`, whose prose external-post-guard.py checked).

  approval-gate.py pre          (PreToolUse)
    - a session other than the orchestrator that would write approval records
      (`approvals.py add`, the approvals directory) -> deny
    - a session other than the orchestrator that would answer a question of
      lazygtd (`lazygtd questions ID CHOICE`, `question-reply`,
      `question-reason`, `lazygtd_events.py record`) -> deny. The user answers
      in the lazygtd TUI, or the orchestrator writes the answer it asked for;
      a worker that answers its own question would skip the user.
    - any session that would run lazygtd-approval.py (the hook the lazygtd TUI
      calls with an approval) -> deny. It refuses callers other than the TUI
      anyway; this stops the attempt early.
    - a session other than the orchestrator that would register a lazygtd
      question of kind approval or send (`lazygtd question-import FILE`, the
      kind read from FILE) -> deny. Approvals are put to the user by the
      orchestrator.
    - a question of kind approval or send whose body file the TUI's hook would
      refuse, or whose plan (action type plan) approvals.load_plan rejects ->
      deny, so the user is not asked for an approval that cannot be written.
    - a one-shot record for this session matches the call -> allow, consume
      it. This covers calls that get no dialog but would be refused, such as
      auto mode classifier blocks. gh writes and MCP calls with prose are left
      to external-post-guard.py, and the UI and typing commands it stops
      (orca, osascript, tmux send-keys, ...) to agent-ui-guard.py; those
      hooks consume records for them themselves.

  approval-gate.py post         (PostToolUse, PostToolUseFailure)
    - the call ran: drop the marker its PreToolUse left, so a later call with
      the same input cannot pass the dialog on it (approvals.forget_used)

Sessions are told apart by `claude agents --json` (see approvals.py).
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


def imported_kinds(command, cwd=None):
    """Kinds of the question files `lazygtd question-import FILE` would register."""
    return {q.get("kind") for q in imported_questions(command, cwd)}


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


def imports_approval(tool_name, tool_input, cwd=None):
    if tool_name != "Bash":
        return False
    command = tool_input.get("command") or ""
    if "question-import" not in command:
        return False
    return bool(imported_kinds(command, cwd) & APPROVAL_KINDS)


def is_background_orchestrator(entry):
    return approvals.is_orchestrator(entry) and entry.get("kind") == "background"


def orchestrator_guidance(tool_name, tool_input, why):
    if tool_name == "AskUserQuestion":
        return (
            "background の窓口では AskUserQuestion に答える人がいないので、問いを止めました。"
            "窓口のスキルの「background の窓口」のとおり、承認の要らない問いは lazygtd の desk の問い"
            "（lazygtd question-import）で、承認は kind approval・send の問いで聞き、ターンを終えてください。"
        )
    lines = [
        "background の窓口では確認ダイアログに答える人がいないので、この操作を止めました。",
        f"止めた操作: {shown(tool_name, tool_input)}",
        "承認が要るなら、窓口のスキルの「承認をもらって実行する」のとおり lazygtd に承認の問いを出し、"
        "TUI の承認で書かれた記録を確かめてから、同じ呼び出しを 1 文字も変えずにやり直してください。",
    ]
    if why:
        lines.append(f"（{why}）")
    return "\n".join(lines)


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
        return (
            "worker は AskUserQuestion を使いません（ユーザーは worker の画面を見ていません）。"
            "同じ問いと選択肢を「要判断」として窓口（orchestrator）に SendMessage で報告し、止まってください。"
        )
    lines = [
        "worker では確認ダイアログに答える人がいないので、この操作を止めました。",
        f"止めた操作: {shown(tool_name, tool_input)}",
        "別の手で回り込まずに、「要判断」として窓口（orchestrator）に SendMessage で報告し、止まってください。"
        "報告には、実行しようとしたコマンドの全文（MCP ならツール名と引数）、目的、送る本文があればその下書きのファイルのリンクを書きます。",
        "窓口から承認が届いたら、同じコマンドを 1 文字も変えずに実行し直してください。窓口の承認の記録と一致する 1 回だけ通ります。",
    ]
    if why:
        lines.append(f"（{why}）")
    return "\n".join(lines)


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
    elif is_background_orchestrator(entry):
        emit(
            "PermissionRequest",
            {"decision": {"behavior": "deny", "message": orchestrator_guidance(tool_name, tool_input, why)}},
        )
    return 0


def on_pre(data):
    tool_name = data.get("tool_name") or ""
    tool_input = data.get("tool_input") or {}
    session_id = data.get("session_id")

    if writes_records(tool_name, tool_input) and not approvals.is_orchestrator(approvals.session_entry(session_id)):
        emit(
            "PreToolUse",
            {
                "permissionDecision": "deny",
                "permissionDecisionReason": "承認の記録を書けるのは窓口（orchestrator）だけです。"
                "承認が要る操作は「要判断」として窓口に報告し、窓口からの承認を待ってください。",
            },
        )
        return 0

    if writes_answers(tool_name, tool_input) and not approvals.is_orchestrator(approvals.session_entry(session_id)):
        emit(
            "PreToolUse",
            {
                "permissionDecision": "deny",
                "permissionDecisionReason": "lazygtd の問いに答えられるのは、人（lazygtd の TUI）と窓口（orchestrator）だけです。"
                "答えが要るときは、窓口に報告して待ってください。",
            },
        )
        return 0

    if runs_approval_hook(tool_name, tool_input):
        emit(
            "PreToolUse",
            {
                "permissionDecision": "deny",
                "permissionDecisionReason": "lazygtd-approval.py は、lazygtd の TUI でユーザーが承認したときに TUI が呼ぶものです。"
                "エージェントからは実行しません。承認が要るときは、窓口に報告して待ってください。",
            },
        )
        return 0

    if imports_approval(tool_name, tool_input, data.get("cwd")) and not approvals.is_orchestrator(
        approvals.session_entry(session_id)
    ):
        emit(
            "PreToolUse",
            {
                "permissionDecision": "deny",
                "permissionDecisionReason": "承認と送信の確認の問い（kind approval・send）を lazygtd に出すのは窓口（orchestrator）だけです。"
                "「要判断」か「送信の確認待ち」として窓口に報告してください。",
            },
        )
        return 0

    if tool_name == "Bash" and "question-import" in (tool_input.get("command") or ""):
        for question in imported_questions(tool_input.get("command") or "", data.get("cwd")):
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
                "permissionDecisionReason": "窓口で承認済みの操作です: " + (record.get("note") or record.get("id", "")),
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
