"""agent-ui-guard.py のテスト。

実行: python3 -m unittest configs/claude/tests/test_agent_ui_guard.py

hook をサブプロセスで呼ぶだけで、orca・osascript・tmux は動かさない。承認の記録は
一時フォルダーに置き、`claude agents --json` は PATH に置いた偽の claude が返す。
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
HOOK = HOOKS / "agent-ui-guard.py"
GATE = HOOKS / "approval-gate.py"
APPROVALS = HOOKS / "approvals.py"

ORCH = "sess-orchestrator"
WORKER = "sess-worker"
WORKER_NAME = "impl-x-y"


class AgentUiGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.root = root
        self.dir = root / "approvals"
        bindir = root / "bin"
        bindir.mkdir()
        agents = root / "agents.json"
        agents.write_text(
            json.dumps(
                [
                    {"sessionId": ORCH, "name": "orchestrator", "kind": "interactive", "status": "busy"},
                    {"sessionId": WORKER, "name": WORKER_NAME, "kind": "background", "status": "busy"},
                ]
            )
        )
        fake = bindir / "claude"
        fake.write_text(f"#!/bin/sh\ncat '{agents}'\n")
        fake.chmod(0o755)
        self.env = {
            **{k: v for k, v in os.environ.items() if k not in ("AGENT_ORCHESTRATOR_NAME", "CLAUDE_CODE_SESSION_ID")},
            "AGENT_APPROVALS_DIR": str(self.dir),
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, script, args, command, session=WORKER, tool_name="Bash"):
        payload = {"tool_name": tool_name, "tool_input": {"command": command}, "session_id": session}
        return subprocess.run(
            [sys.executable, str(script), *args],
            input=json.dumps(payload),
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def decision(self, command, session=WORKER):
        r = self.run_script(HOOK, [], command, session)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return None
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]

    def assertStopped(self, command):
        self.assertEqual(self.decision(command), "ask", command)

    def assertPasses(self, command):
        self.assertIsNone(self.decision(command), command)

    # --- Orca の CLI ---

    def test_orca_reads_pass(self):
        for command in (
            "orca status --json",
            "orca worktree ps --json",
            "orca terminal read --terminal t1 --json",
            "orca agent list",
            "orca plugin list",
            "orca plugin logs lettuce222.hub-local",
            "orca plugin validate configs/orca/plugins/hub",
            "orca plugin inspect . --json",
            "orca plugin shot lettuce222.hub-local --out /tmp/x.png --json",
            "orca repo list",
            "orca project list --json",
            "orca agent-context --json",
            "orca plugin dev request --help",
            "orca --help",
            "orca",
            "/Applications/Orca.app/Contents/Resources/bin/orca worktree ps",
            "orca --environment local worktree ps",
        ):
            self.assertPasses(command)

    def test_orca_writes_are_stopped(self):
        for command in (
            "orca computer click --x 10 --y 20",
            "orca computer type-text hello",
            "orca terminal send --terminal t1 --text yes --enter",
            "orca plugin dev request lettuce222.hub-local approve '{}'",
            "orca plugin dev load ~/.config/orca/plugins/hub --approve ap1-x",
            "orca plugin dev reload",
            "orca plugin install ~/.config/orca/plugins/hub",
            "orca plugin update lettuce222.hub-local --approve ap1-x",
            "orca plugin enable lettuce222.hub-local --approve ap1-x",
            "orca plugin catalog add https://example.com/c.json --approve x",
            "orca plugin open lettuce222.hub-local",
            "orca plugin shot lettuce222.hub-local --act '[{\"press\":{\"text\":\"承認\"}}]'",
            "orca plugin shot lettuce222.hub-local --scenario approve",
            "orca repo add --path ~/hub --kind folder",
            "/Applications/Orca.app/Contents/Resources/bin/orca terminal send --text x",
            "cd /tmp && orca computer click --x 1 --y 1",
            "env FOO=1 orca terminal send --text x",
            "sh -c 'orca terminal send --text x'",
            "echo $(orca computer click --x 1 --y 1)",
            "orca --environment local computer click --x 1 --y 1",
        ):
            self.assertStopped(command)

    def test_heredoc_bodies_are_data_unless_a_shell_runs_them(self):
        script = "python3 - <<'EOF'\nprint(\"orca-milestone's card\")\nrun('orca terminal send')\nEOF\necho done"
        self.assertPasses(script)
        self.assertPasses("cat > /tmp/x.md <<EOF\nthe plugin's orca computer click\nEOF")
        self.assertStopped("bash <<'EOF'\norca computer click --x 1 --y 1\nEOF")
        self.assertStopped("python3 - <<'EOF'\nx = 1\nEOF\norca terminal send --text y")

    def test_unreadable_command_is_read_as_text(self):
        self.assertStopped("orca terminal send --text 'it''s")
        self.assertPasses("echo \"orca-milestone's\" 'x")

    def test_orca_in_text_is_not_a_call(self):
        self.assertPasses("echo 'orca computer click'")
        self.assertPasses("git log --grep 'orca terminal send'")
        self.assertPasses("grep -rn orca configs/orca")

    # --- osascript と cliclick ---

    def test_osascript_ui_scripting_is_stopped(self):
        self.assertStopped("osascript -e 'tell application \"System Events\" to keystroke \"1\"'")
        self.assertStopped("osascript -e 'tell application \"Orca\" to activate' -e 'click at {10, 10}'")
        self.assertStopped("osascript -l JavaScript -e \"Application('System Events').keyCode(36)\"")
        self.assertStopped("cliclick c:100,200")

    def test_osascript_script_file_is_read(self):
        ui = self.root / "ui.applescript"
        ui.write_text('tell application "System Events" to key code 36\n')
        plain = self.root / "plain.applescript"
        plain.write_text('display notification "done"\n')
        self.assertStopped(f"osascript {ui}")
        self.assertPasses(f"osascript {plain}")
        self.assertStopped(f"osascript {self.root / 'missing.applescript'}")
        self.assertStopped("osascript < script.applescript")

    def test_osascript_without_ui_passes(self):
        self.assertPasses("osascript -e 'display notification \"done\" with title \"Claude\"'")

    # --- tmux ---

    def test_tmux_typing_is_stopped(self):
        for command in (
            "tmux send-keys -t orchestrator:0.0 1 Enter",
            "tmux send -t %3 y",
            "tmux send-k -t %3 y",
            "tmux paste-buffer -t %3",
            "tmux pasteb -t %3",
            "tmux send-prefix -t %3",
            "tmux source-file /tmp/keys.conf",
            "tmux list-panes \\; send-keys -t %3 y",
            "tmux if-shell true 'send-keys -t %3 y'",
            "tmux -C attach",
            "/usr/bin/tmux -f /dev/null send-keys -t %3 y",
        ):
            self.assertStopped(command)

    def test_tmux_on_another_server_and_reads_pass(self):
        for command in (
            "tmux -L test send-keys -t t:0 hi Enter",
            "tmux -S /tmp/x/sock paste-buffer",
            "tmux list-panes -a",
            "tmux capture-pane -p -t %3",
            "tmux display -p '#{pane_id}'",
        ):
            self.assertPasses(command)

    # --- WezTerm ---

    def test_wezterm_control_is_stopped(self):
        app = "/Applications/WezTerm.app/Contents/MacOS"
        for command in (
            "wezterm cli send-text --pane-id 0 --no-paste y",
            "wezterm cli spawn -- fish",
            "wezterm cli split-pane",
            "wezterm cli kill-pane --pane-id 0",
            "wezterm cli activate-pane --pane-id 0",
            "wezterm cli proxy",
            "wezterm cli --prefer-mux --class x send-text y",
            "wezterm cli send-text -- --help",
            "wezterm -n --config-file /tmp/x.lua cli send-text y",
            "wezterm --config 'a=1' start",
            "wezterm",
            "wezterm start -- fish -c lazygtd --help",
            "wezterm connect unix",
            "wezterm ssh localhost",
            "wezterm-gui",
            "wezterm-gui start",
            "wezterm-mux-server --daemonize",
            f"{app}/wezterm cli send-text y",
            f"{app}/wezterm-gui & disown",
            "/applications/wezterm.app/contents/macos/WezTerm-GUI start",
            "WEZTERM_UNIX_SOCKET=/tmp/gui-sock-1 wezterm cli send-text y",
            "printf y | wezterm cli send-text --pane-id 0",
            "nohup wezterm start",
            "fish -c 'wezterm cli send-text y'",
            "bash <<'EOF'\nwezterm cli send-text y\nEOF",
            "wezterm cli send-text 'it''s",
            "open -a WezTerm",
            "open -na wezterm --args start -- fish",
            "open -aWezTerm",
            "open -b com.github.wez.wezterm",
            "open /Applications/WezTerm.app",
            "open /Applications/WezTerm.app/",
            "open -a /Applications/WezTerm.app x.command",
            f"open {app}/wezterm-gui",
            "nc -U ~/.local/share/wezterm/gui-sock-123",
            "nc -U \"$WEZTERM_UNIX_SOCKET\"",
            "socat - UNIX-CONNECT:/tmp/gui-sock-123",
        ):
            self.assertStopped(command)

    def test_wezterm_reads_pass(self):
        for command in (
            "wezterm --version",
            "wezterm -V",
            "wezterm --help",
            "wezterm start --help",
            "wezterm cli --help",
            "wezterm cli send-text --help",
            "wezterm cli list --format json",
            "wezterm cli get-text --pane-id 0",
            "wezterm --config-file configs/wezterm/wezterm.lua show-keys --lua",
            "wezterm ls-fonts",
            "cat ~/.config/wezterm/wezterm.lua",
            "grep -rn 'wezterm cli send-text' configs",
            "git diff -- configs/wezterm/wezterm.lua",
            "git commit -m 'feat(wezterm): open -a WezTerm'",
            "brew info --cask wezterm",
            "ls /Applications/WezTerm.app",
            "pgrep -fl wezterm-gui",
            "open https://wezterm.org/config/files.html",
            "open https://github.com/wezterm/wezterm",
            "open ~/.config/wezterm",
            "open ~/.config/wezterm/wezterm.lua",
            "open -R /Applications/WezTerm.app",
            "open -a Safari https://github.com/wezterm/wezterm/issues/1",
            "nc -z localhost 80",
        ):
            self.assertPasses(command)

    # --- ほかの端末 ---

    def test_osascript_on_a_terminal_is_stopped(self):
        for script in (
            'tell application "Ghostty" to input text "y" to terminal 1',
            'tell application "Ghostty" to send key "enter" to terminal 1',
            'tell app "Terminal" to do script "lazygtd"',
            'tell application id "com.apple.Terminal" to activate',
            'tell application "/Applications/Ghostty.app" to activate',
            'tell application "iTerm2" to create window with default profile',
            'tell application "Finder" to open POSIX file "/tmp/x.command"',
            'Application("Terminal").doScript("lazygtd")',
        ):
            self.assertStopped(f"osascript -e '{script}'")

    def test_osascript_about_a_terminal_passes(self):
        for script in (
            'display notification "Ghostty と Terminal の設定を直した" with title "Claude"',
            'id of application "Ghostty"',
            'get version of app "Terminal"',
            'tell application "Finder" to get name of front window',
            'tell application "Safari" to get URL of front document',
            'set volume 3',
        ):
            self.assertPasses(f"osascript -e '{script}'")

    def test_starting_a_terminal_is_stopped(self):
        script = self.root / "run-me"
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
        for command in (
            "open -a Ghostty",
            "open -na Ghostty --args -e /tmp/x.sh",
            "open -n -a Ghostty.app",
            "open -aTerminal /tmp/x.sh",
            "open -a terminal .",
            "open . -a Terminal",
            "open -b com.apple.Terminal",
            "open -nbcom.mitchellh.ghostty",
            "open /System/Applications/Utilities/Terminal.app",
            "open -a iTerm",
            "open /tmp/x.command",
            "open -g './my x.command'",
            "open file:///tmp/my%20x.command",
            "open -u file:///tmp/x.command",
            "open --env A=1 /tmp/x.tool",
            "open -- /tmp/x.command",
            "open ssh://localhost",
            f"open {script}",
            "/usr/bin/open -a Ghostty",
            "sh -c 'open -a Terminal x'",
            "open -a Ghostty 'it''s",
            "ghostty",
            "ghostty -e lazygtd",
            "ghostty +new-window",
            "/Applications/Ghostty.app/Contents/MacOS/ghostty -e lazygtd",
            "/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal &",
        ):
            self.assertStopped(command)

    def test_ordinary_open_passes(self):
        page = self.root / "page.html"
        page.write_text("<p>")
        page.chmod(0o755)
        notes = self.root / "notes"
        notes.write_text("x")
        for command in (
            "open .",
            "open /tmp",
            "open terminal",
            "open ~/ghostty",
            f"open {page}",
            f"open {notes}",
            "open report.pdf",
            "open https://example.com/x.command",
            "open 'https://ghostty.org/docs?a=Terminal.app'",
            "open -a Safari https://example.com",
            "open -a 'Google Chrome' page.html --args --incognito",
            "open -a TextEdit x.command",
            "open -e x.command",
            "open -R x.command",
            "open -a Safari --args Terminal.app",
            "ghostty +show-config --default --docs",
            "ghostty +list-keybinds",
            "ghostty --version",
            "/Applications/Ghostty.app/Contents/MacOS/ghostty +validate-config",
            "cat ~/.config/ghostty/config",
            "ls /Applications/Ghostty.app/Contents/MacOS/",
            "gh pr list --state open --search 'Terminal'",
            "git commit -m 'feat: open -a Ghostty'",
        ):
            self.assertPasses(command)

    def test_tmux_running_a_program_is_stopped(self):
        for command in (
            "tmux new-window /tmp/x.sh",
            "tmux neww -d -n w -c /tmp 'lazygtd'",
            "tmux new-w x",
            "tmux split-window -h -l 30% -- fish -c x",
            "tmux splitw x",
            "tmux split x",
            "tmux new-session -d -s s /tmp/x.sh",
            "tmux new -ds s x",
            "tmux display-popup -E -w 90% lazygtd",
            "tmux popup -E x",
            "tmux respawn-pane -k -t %3 x",
            "tmux pipe-pane -I -t %3 'echo y'",
            "tmux run-shell /tmp/x.sh",
            "tmux run -b x",
            "tmux if-shell true 'neww x'",
            "tmux bind-key x new-window y",
            "tmux set-hook -g after-new-window 'run x'",
            "tmux set -g after-new-window 'run x'",
            "tmux set-option -g default-command /tmp/x.sh",
            "tmux display -p '#(/tmp/x.sh)'",
            "tmux list-panes \\; new-window x",
            "tmux 'list-panes;' run x",
            "tmux -L default new-window x",
            "tmux -S /private/tmp/tmux-501/default send-keys y",
            "tmux -S \"${TMUX%%,*}\" send-keys y",
            "tmux new-window 'it''s",
        ):
            self.assertStopped(command)

    def test_tmux_without_a_program_passes(self):
        for command in (
            "tmux new-window -n pr -c /tmp",
            "tmux split-window -v -c /tmp",
            "tmux new-session -d -s work -c /tmp",
            "tmux new-session -A -s work",
            "tmux display-message -p '#{session_name}:#{window_index}'",
            "tmux list-windows -F '#{window_name}'",
            "tmux list-panes -a -F '#{pane_pid} #{pane_current_command}'",
            "tmux show-options -g default-command",
            "tmux show-hooks -g",
            "tmux list-keys",
            "tmux set -g mouse on",
            "tmux set -g default-size 80x24",
            "tmux setw -t w automatic-rename off",
            "tmux set-option -p @state 'if done'",
            "tmux rename-window 'new-window x'",
            "tmux load-buffer -w /tmp/x",
            "tmux has-session -t work",
            "tmux kill-window -t work:1",
            "tmux -L test new-session -d -s s 'sleep 9' \\; split-window 'sleep 9'",
            "tmux -Ltest run-shell x",
            "tmux -S /tmp/x/sock new-window x",
            "grep -n 'tmux new-window x' configs/tmux/tmux.conf",
            "man tmux | grep -A5 new-window",
        ):
            self.assertPasses(command)

    def test_unrelated_commands_pass(self):
        self.assertPasses("git status")
        self.assertPasses("ls ~/.config/orca/plugins")
        self.assertPasses("python3 -m unittest")

    def test_other_tools_are_ignored(self):
        r = self.run_script(HOOK, [], "orca computer click", tool_name="Write")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    # --- 承認の記録 ---

    def approve(self, command, worker=None):
        args = ["add", "bash", "--command", command] + (["--worker", worker] if worker else [])
        r = subprocess.run(
            [sys.executable, str(APPROVALS), *args],
            env={**self.env, "CLAUDE_CODE_SESSION_ID": ORCH},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def records(self):
        return sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []

    def test_record_lets_the_call_through_once(self):
        command = "orca plugin update lettuce222.hub-local --approve ap1-x"
        self.approve(command, worker=WORKER_NAME)
        self.assertEqual(self.decision(command), "allow")
        self.assertEqual(self.records(), [])
        self.assertEqual(self.decision(command), "ask")

    def test_record_is_for_its_session_only(self):
        command = "orca plugin update lettuce222.hub-local --approve ap1-x"
        self.approve(command, worker=WORKER_NAME)
        self.assertEqual(self.decision(command, session=ORCH), "ask")
        self.assertEqual(len(self.records()), 1)

    def test_gate_leaves_these_calls_to_the_guard(self):
        command = "orca plugin update lettuce222.hub-local --approve ap1-x"
        self.approve(command, worker=WORKER_NAME)
        r = self.run_script(GATE, ["pre"], command)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.decision(command), "allow")


if __name__ == "__main__":
    unittest.main()
