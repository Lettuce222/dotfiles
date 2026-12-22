#!/usr/bin/env python3
"""Claude Code PreToolUse hook (Bash): keep agents off the buttons people press.

A person approves an operation by pressing a button: an answer in the
Claude permission dialog, a question in the lazygtd TUI. An agent that could
press those buttons, or type into the session that asks, could approve its
own operation. This hook stops the commands that do that, in every session:

  - the Orca CLI, except the subcommands that only read (status, worktree
    ps/list/show/current, terminal list/read/show, agent list/show/read, the
    plugin commands that check a folder, repo list/show, project list,
    agent-context, help). Writes include `orca computer` (clicks and typing
    in Orca's window), `orca terminal send`, and `orca plugin dev request`,
    `dev load`, `install`, `update`, `enable`, `catalog add`, which call the
    panel's handlers or swap its code. `orca plugin shot --act` presses the
    panel's controls, so only a plain shot passes;
  - `osascript` scripts that drive the UI through System Events (click,
    keystroke, key code), that address a terminal app (do script, input
    text, send key) or that open a .command file, and `cliclick`;
  - tmux commands that type into a pane (send-keys, send-prefix,
    paste-buffer), that run commands from a file or stdin (source-file,
    `tmux -C`), or that have the server run a program (new-window,
    split-window, new-session, display-popup, respawn-pane and pipe-pane
    with a command, run-shell, if-shell, bind-key, set-hook, `#(...)`), on
    the server everyone works in. `-L` and `-S` pick another server, so
    tests that use them pass, unless they name the default one;
  - WezTerm: every `wezterm`, `wezterm-gui` and `wezterm-mux-server` call
    except the ones that only read (cli list, list-clients, get-text,
    get-pane-direction, show-keys, ls-fonts, help), and nc or socat on its
    socket;
  - starting a terminal: `open` of a terminal app, of a .command file or of
    an executable script, the app's own binary, and `ghostty` except its
    actions that only read.

A program started by a terminal app or by the tmux server is not under Claude
Code, so lazygtd-approval.py would take it for a person's terminal.

When a command is stopped, a one-shot approval for this exact call and this
session (approvals.py) lets it through once, as for gh writes. Without one the
hook asks: a person sees the dialog in an interactive session, and in a worker
approval-gate.py defers to the injected lazygtd hook or denies the request.
approval-gate.py leaves these calls to this hook, so the two never take the
same record.

Only the command line is read. Commands inside scripts the command runs, the
Orca CLI started through node, and code written to do the same are not seen.
Nor are edits of wezterm.lua, whose Lua can type into a pane once WezTerm
reads it: the agents run as the same user, so this catches mistakes and plain attempts;
it is not a sandbox.
"""

import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent

ORCA_READS = {
    "status": None,
    "agent-context": None,
    "help": None,
    "worktree": {"ps", "list", "show", "current"},
    "terminal": {"list", "read", "show"},
    "agent": {"list", "show", "read"},
    "plugin": {"list", "logs", "validate", "inspect", "test", "check", "types", "release-entry", "shot"},
    "repo": {"list", "show"},
    "project": {"list"},
}
# Global options of the Orca CLI that take a value.
ORCA_VALUE_OPTS = {"--environment", "--pairing-code"}
SHOT_ACTS = {"--act", "--scenario", "--in-place"}

# Terminal apps, by name and by bundle ID.
TERMINAL = (
    r"(?:ghostty|terminal|ターミナル|iterm2?|wezterm|alacritty|kitty|warp"
    r"|com\.mitchellh\.ghostty|com\.apple\.terminal|com\.googlecode\.iterm2|com\.github\.wez\.wezterm"
    r"|org\.alacritty|net\.kovidgoyal\.kitty|dev\.warp\.warp-stable)"
)
TERMINAL_APP = re.compile(rf"(?:^|/){TERMINAL}(?:\.app)?/*$", re.I)
TERMINAL_PATH = re.compile(rf"(?:^|/){TERMINAL}\.app(?:/*$|/contents/macos/)", re.I)
TERMINAL_URL = re.compile(r"(?:ssh|iterm2|warp):", re.I)
TERMINAL_FILE = re.compile(r"\.(?:command|tool|terminal)/*$", re.I)
# Executable files that `open` hands to a terminal to run.
SCRIPT_SUFFIXES = {"", ".sh", ".bash", ".zsh", ".csh", ".fish", ".pl"}

UI_SCRIPT = re.compile(
    r"system\s+events|\bkeystroke\b|\bkey\s*code\b|\bclick\b"
    r"|\b(?:do\s*script|input\s*text|send\s*key|send\s*mouse|perform\s*action)\b"
    rf"|\bapp(?:lication)?\s*(?:id\s*)?\(?\s*[\"'](?:[^\"'\n]*/)?{TERMINAL}(?:\.app)?/?[\"']"
    r"|\.(?:command|tool|terminal)[\"']",
    re.I,
)
# Asking for an app's ID or version does not reach its windows.
APP_FACT = re.compile(r"\b(?:id|version)\s+of\s+app(?:lication)?\s+\"[^\"]*\"", re.I)

TMUX_VALUE_OPTS = set("cfLST")
TMUX_TYPING = re.compile(
    r"(?:^|[\s;'\"{])(send-keys|send|send-prefix|paste-buffer|pasteb|source-file|source)(?=$|[\s;'\"}])"
)
TMUX_TYPING_NAMES = {"send-keys", "send", "send-prefix", "paste-buffer", "pasteb", "source-file", "source"}
# Commands that run a program only when one is given, with their options that take a value.
TMUX_STARTS = {
    "new-session": "ceFfnstxy",
    "new-window": "ceFnt",
    "split-window": "ceFlpt",
    "respawn-pane": "cet",
    "respawn-window": "cet",
    "display-popup": "bcdehsStTwxy",
    "pipe-pane": "t",
}
# Commands whose arguments are always commands to run, now or later.
TMUX_RUNS = {"run-shell", "if-shell", "bind-key", "set-hook", "confirm-before", "command-prompt", "display-menu"}
TMUX_SETS = {"set-option", "set-window-option"}
TMUX_ALIASES = {
    "new": "new-session", "neww": "new-window", "splitw": "split-window", "respawnp": "respawn-pane",
    "respawnw": "respawn-window", "popup": "display-popup", "pipep": "pipe-pane", "run": "run-shell",
    "if": "if-shell", "bind": "bind-key", "confirm": "confirm-before", "menu": "display-menu",
    "set": "set-option", "setw": "set-window-option", "display": "display-message",
}
TMUX_COMMANDS = sorted({*TMUX_STARTS, *TMUX_RUNS, *TMUX_SETS})
# Options whose value is a program that tmux runs.
TMUX_COMMAND_OPTIONS = ("default-command", "default-shell", "command-alias", "lock-command")
# A hook is an option too: a command at the start of the value, or after `;` or `{`.
TMUX_NESTED = re.compile(
    r"(?:^|[;{])\s*(" + "|".join(sorted({*TMUX_STARTS, *TMUX_RUNS, "neww", "splitw", "respawnp", "respawnw", "run", "if"}))
    + r")\s"
)
# Unlike `if` and `set`, these are no shell words, so on their own they follow an escaped `\;`.
TMUX_CHAINED = {*TMUX_COMMANDS, "neww", "splitw", "respawnp", "respawnw", "pipep", "setw"}


def load_guard():
    """external-post-guard.py, for its shell command splitting."""
    spec = importlib.util.spec_from_file_location("external_post_guard", HERE / "external-post-guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GUARD = load_guard()


def strip_wrappers(argv):
    i = 0
    while i < len(argv):
        if GUARD.ASSIGNMENT.match(argv[i]):
            i += 1
        elif argv[i] in GUARD.WRAPPERS:
            i += 1
            while i < len(argv) and (argv[i].startswith("-") or GUARD.ASSIGNMENT.match(argv[i])):
                i += 1
        else:
            break
    return argv[i:]


def calls(command, depth=0):
    """argv lists of every simple command, descending into sh -c, eval and $(...)."""
    out = []
    for argv in GUARD.simple_commands(command):
        if depth < 3:
            for tok in argv:
                for inner in GUARD.substitutions(tok):
                    out += calls(inner, depth + 1)
        argv = strip_wrappers(argv)
        if not argv:
            continue
        name = os.path.basename(argv[0])
        if depth < 3 and name in GUARD.SHELLS and "-c" in argv[1:-1]:
            out += calls(argv[argv.index("-c") + 1], depth + 1)
        elif depth < 3 and name == "eval":
            out += calls(" ".join(argv[1:]), depth + 1)
        else:
            out.append(argv)
    return out


def orca_problem(args):
    words = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--help", "-h", "--version"):
            return None
        if arg in ORCA_VALUE_OPTS:
            i += 2
            continue
        if not arg.startswith("-"):
            words.append(arg)
        i += 1
    if not words:
        return None
    group = words[0]
    if group not in ORCA_READS:
        return f"orca {group}"
    subs = ORCA_READS[group]
    if subs is None:
        return None
    sub = words[1] if len(words) > 1 else ""
    if sub not in subs:
        return f"orca {group} {sub}".rstrip()
    if (group, sub) == ("plugin", "shot") and any(a.split("=", 1)[0] in SHOT_ACTS for a in args):
        return "orca plugin shot --act"
    return None


def script_text(args):
    """The AppleScript or JXA that osascript would run, from -e or a file."""
    parts = []
    i = 0
    while i < len(args):
        if args[i] == "-e" and i + 1 < len(args):
            parts.append(args[i + 1])
            i += 2
        elif args[i] in ("-l", "-s") and i + 1 < len(args):
            i += 2
        elif args[i].startswith("-"):
            i += 1
        else:
            path = Path(args[i]).expanduser()
            try:
                parts.append(path.read_text(errors="replace"))
            except OSError:
                return None  # unreadable or stdin: cannot tell
            break
    if not parts:
        return None  # the script comes from stdin
    return "\n".join(parts)


def split_options(args, value_opts):
    """(option, value) pairs and the other arguments, up to the first argument that is no option."""
    opts = []
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        if args[i] == "--":
            i += 1
            break
        flags = args[i][1:]
        i += 1
        for j, f in enumerate(flags):
            if f not in value_opts:
                opts.append((f, ""))
                continue
            value = flags[j + 1 :]
            if not value and i < len(args):
                value = args[i]
                i += 1
            opts.append((f, value))
            break
    return opts, args[i:]


def other_tmux_server(opts):
    """Whether -L or -S picks a server other than the one everyone works in."""
    picked = [v for f, v in opts if f in "LS"]
    return bool(picked) and not any(v == "default" or v.endswith("/default") or "$TMUX" in v or "${TMUX" in v for v in picked)


def tmux_command_problem(argv):
    """One tmux command that makes the server run a program."""
    sub, args = argv[0], argv[1:]
    if any("#(" in a for a in args):
        return f"tmux {sub} の #(...)"
    name = TMUX_ALIASES.get(sub) or next((c for c in TMUX_COMMANDS if c.startswith(sub)), sub)
    if name in TMUX_RUNS:
        return f"tmux {sub}"
    if name in TMUX_STARTS and split_options(args, TMUX_STARTS[name])[1]:
        return f"tmux {sub} でのコマンドの起動"
    if name in TMUX_SETS:
        rest = split_options(args, "t")[1]
        option = rest[0].split("[")[0] if rest else ""
        if len(option) > 3 and any(o.startswith(option) for o in TMUX_COMMAND_OPTIONS):
            return f"tmux {sub} {option}"
        # A user option (@name) only holds text.
        if not option.startswith("@") and any(TMUX_NESTED.search(v) for v in rest[1:]):
            return f"tmux {sub} でのコマンドの登録"
    return None


def tmux_problem(args):
    opts, rest = split_options(args, TMUX_VALUE_OPTS)
    if other_tmux_server(opts):
        return None
    if any(f == "C" for f, _ in opts):
        return "tmux -C"
    if not rest:
        return None
    sub = rest[0]
    if sub in TMUX_TYPING_NAMES or (len(sub) >= 5 and "send-keys".startswith(sub)):
        return f"tmux {sub}"
    # Later commands of a chain (`\;`), and commands quoted for if-shell, run-shell, bind-key.
    for tok in rest[1:]:
        found = TMUX_TYPING.search(tok)
        if found:
            return f"tmux {found.group(1)}"
    # An argument that ends with `;` ends a command.
    argv = []
    for tok in [*rest, ";"]:
        argv += [tok.removesuffix(";")] if tok != ";" else []
        if tok.endswith(";"):
            found = tmux_command_problem(argv) if argv else None
            if found:
                return found
            argv = []
    return None


WEZTERM_NAMES = {"wezterm", "wezterm-gui", "wezterm-mux-server"}
WEZTERM_READS = {"help", "ls-fonts", "show-keys", "shell-completion"}
WEZTERM_CLI_READS = {"help", "list", "list-clients", "get-text", "get-pane-direction"}
WEZTERM_VALUE_OPTS = {"--config-file", "--config", "--class"}
WEZTERM_HELP = {"-h", "--help", "-V", "--version"}
WEZTERM_SOCKET = re.compile(r"WEZTERM_UNIX_SOCKET|wezterm/|gui-sock", re.I)


def skip_wezterm_options(args):
    """The arguments from the first subcommand, or from a help or version flag."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] not in WEZTERM_HELP:
        i += 2 if args[i] in WEZTERM_VALUE_OPTS else 1
    return args[i:]


def wezterm_problem(name, args):
    """Anything but a known read: with no subcommand, WezTerm opens a window."""
    rest = skip_wezterm_options(args)
    if rest and rest[0] in WEZTERM_HELP:
        return None
    if not rest or name == "wezterm-mux-server":
        return name
    # Help right after the subcommand only: later it may belong to the program to run.
    if rest[0] in WEZTERM_READS or rest[1:2] in (["-h"], ["--help"]):
        return None
    if rest[0] != "cli":
        return f"{name} {rest[0]}"
    sub = skip_wezterm_options(rest[1:])
    if not sub or sub[0] in WEZTERM_CLI_READS | WEZTERM_HELP or sub[1:2] in (["-h"], ["--help"]):
        return None
    return f"{name} cli {sub[0]}"


GHOSTTY_READS = re.compile(r"\+(?:list-[a-z-]+|show-[a-z-]+|validate-config|explain-config|version|help)$|--version$|--help$|-h$")


def ghostty_problem(args):
    """Anything but a known read: with other arguments, Ghostty opens a window."""
    if args and GHOSTTY_READS.match(args[0]):
        return None
    return f"ghostty {args[0]}" if args else "ghostty"


OPEN_VALUE_OPTS = "abiosu"
OPEN_LONG_VALUE_OPTS = {"--stdin", "--stdout", "--stderr", "--env", "--arch"}


def runs_in_terminal(target):
    """Whether `open <target>` starts a terminal app or runs the file in one."""
    if TERMINAL_URL.match(target):
        return True
    if target.lower().startswith("file:"):
        target = unquote(re.sub(r"^file:(//[^/]*)?", "", target, flags=re.I))
    elif re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target):
        return False
    if TERMINAL_PATH.search(target) or TERMINAL_FILE.search(target):
        return True
    path = Path(os.path.expanduser(target))
    return path.suffix.lower() in SCRIPT_SUFFIXES and path.is_file() and os.access(path, os.X_OK)


def open_problem(args):
    """`open` that starts a terminal. `open -R` only shows the file in Finder, `open -a <editor>` only edits it."""
    if "--args" in args:
        args = args[: args.index("--args")]
    apps, targets, other_app = [], [], False
    while args:
        if args[0].startswith("--") and args[0] != "--":
            if args[0] == "--url":
                targets += args[1:2]
            args = args[2 if args[0] in {*OPEN_LONG_VALUE_OPTS, "--url"} else 1 :]
            continue
        if not args[0].startswith("-"):
            targets.append(args[0])
            args = args[1:]
            continue
        if args[0] == "--":
            targets += args[1:]
            break
        # One option at a time: options may come after the files.
        flags = args[0]
        takes_next = flags[-1] in OPEN_VALUE_OPTS and not any(f in OPEN_VALUE_OPTS for f in flags[1:-1])
        opts, _ = split_options(args[: 2 if takes_next else 1], OPEN_VALUE_OPTS)
        args = args[2 if takes_next else 1 :]
        for flag, value in opts:
            if flag == "R":
                return None
            if flag in "ab":
                apps.append(value)
            elif flag == "u":
                targets.append(value)
            other_app = other_app or flag in "abetf"
    if any(TERMINAL_APP.search(a) or TERMINAL_PATH.search(a) for a in apps):
        return "open での端末の起動"
    if not other_app and any(runs_in_terminal(t) for t in targets):
        return "open での端末の起動"
    return None


HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
RAW_CALL = re.compile(
    r"(^|[\s;&|(`])(?:\S*/)?(orca|cliclick|osascript|(?i:ghostty|wezterm(-gui|-mux-server)?))(?=\s|$)"
    r"|\btmux\b.*\b(send|paste|source|" + "|".join(sorted({*TMUX_STARTS, *TMUX_RUNS})) + r")"
    rf"|\bopen\s.*(?i:-\w*[ab]\s*[\"']?(?:\S*/)?{TERMINAL}\b|{TERMINAL}\.app\b|\.command\b)"
)


def split_heredocs(command):
    """The command lines without heredoc bodies, and the bodies a shell would run.

    A heredoc body is data for the command's stdin (a script for python, a file for cat), not
    commands, and an apostrophe in it would make the whole line unreadable. A body fed to a shell
    (`sh <<EOF`) is commands, so it is read as such.
    """
    lines = command.split("\n")
    kept, run = [], []
    i = 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        for match in HEREDOC.finditer(line):
            word = match.group(2)
            body = []
            while i < len(lines) and lines[i].strip() != word:
                body.append(lines[i])
                i += 1
            i += 1  # the terminator
            before = line[: match.start()]
            if re.search(r"(^|[\s;&|(])(?:\S*/)?(sh|bash|zsh|dash|fish)(\s+-\S+)*\s*$", before):
                run.append("\n".join(body))
    return "\n".join(kept), run


def problems(command):
    command, scripts = split_heredocs(command)
    out = [p for script in scripts for p in problems(script)]
    try:
        argvs = calls(command)
    except ValueError:
        # Unparsable (unbalanced quotes): look at the raw text conservatively.
        if RAW_CALL.search(command):
            out.append("読めないコマンドの中の orca・osascript・cliclick・tmux・端末の起動")
        return out
    on_tmux = False  # whether the last tmux call was for the server everyone works in
    for argv in argvs:
        name = os.path.basename(argv[0])
        args = argv[1:]
        found = None
        if name == "orca":
            found = orca_problem(args)
        elif name == "cliclick":
            found = "cliclick"
        elif name == "osascript":
            text = script_text(args)
            if text is None or UI_SCRIPT.search(APP_FACT.sub("", text)):
                found = "osascript の UI や端末の操作"
        elif name == "tmux":
            found = tmux_problem(args)
            on_tmux = not other_tmux_server(split_options(args, TMUX_VALUE_OPTS)[0])
        elif name.lower() in WEZTERM_NAMES:  # macOS file names ignore case
            found = wezterm_problem(name.lower(), args)
        elif name.lower() == "ghostty":
            found = ghostty_problem(args)
        elif TERMINAL_PATH.search(argv[0]):
            found = "端末のアプリの起動"
        elif name == "open":
            found = open_problem(args)
        elif name in ("nc", "ncat", "socat") and any(WEZTERM_SOCKET.search(a) for a in args):
            found = "WezTerm の socket への接続"
        elif name in TMUX_TYPING_NAMES and name.startswith(("send", "paste")):
            # A tmux command after an escaped `\;`, split off by the shell splitter.
            found = f"tmux {name}"
        elif on_tmux and name in TMUX_CHAINED:
            found = tmux_command_problem(argv)
        if found:
            out.append(found)
    return out


def decide(decision, reason):
    json.dump(
        {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                "permissionDecisionReason": reason}},
        sys.stdout,
        ensure_ascii=False,
    )


def take_approval(data):
    sys.path.insert(0, str(HERE))
    sys.dont_write_bytecode = True  # keep __pycache__ out of the hooks directory
    try:
        import approvals
    except ImportError:
        return None, None
    return approvals.take(data.get("tool_name"), data.get("tool_input") or {}, data.get("session_id"), pre_tool_use=True)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if data.get("tool_name") != "Bash":
        return 0
    command = (data.get("tool_input") or {}).get("command") or ""
    if not re.search(r"orca|osascript|cliclick|tmux|send|paste|gui-sock|\bopen\b|(?i:wezterm|ghostty|\.app/)", command):
        return 0
    found = problems(command)
    if not found:
        return 0
    record, why = take_approval(data)
    if record:
        decide("allow", "承認済みの操作です: " + (record.get("note") or record.get("id", "")))
        return 0
    reason = (
        "人が押すボタンや、ほかのセッションへの入力に届く操作です（" + "、".join(dict.fromkeys(found)) + "）。"
        "エージェントが自分の操作を承認できないように止めています。実行してよいか、人が確かめてください。"
    )
    decide("ask", reason + (f"\n\n（{why}）" if why else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
