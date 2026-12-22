"""Shared agent launchers and the standalone lazygtd wrapper."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FISH_FN = ROOT / "configs" / "fish" / "functions" / "cw.fish"


@unittest.skipUnless(shutil.which("fish"), "fish が要る")
class LauncherTest(unittest.TestCase):
    def test_cw_dispatches_to_selected_cli_with_extra_directories(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            config = root / ".config"
            config.mkdir()
            assets = config / "dotfiles-agent"
            assets.mkdir()
            shutil.copy(ROOT / "configs/agent/select-cli.sh", assets)
            choice = assets / "cli.local"
            choice.write_text("codex\n")
            (config / "dotfiles-agent-cli").symlink_to(choice)
            for name in ("claude", "codex", "ghq"):
                command = root / name
                output = 'printf "%s\\n" "$0" "$@"' if name != "ghq" else 'echo "/repos/with spaces"'
                command.write_text(f"#!/bin/sh\n{output}\n")
                command.chmod(0o755)
            env = {**os.environ, "HOME": home, "PATH": f"{home}{os.pathsep}{os.environ['PATH']}"}
            env.pop("DOTFILES_AGENT", None)
            script = "source $argv[1]/agent.fish; source $argv[1]/cw.fish; cw spaces"
            command = ["fish", "--no-config", "-c", script, str(FISH_FN.parent)]
            for provider, override in (("codex", {}), ("claude", {"DOTFILES_AGENT": "claude"})):
                with self.subTest(provider=provider):
                    out = subprocess.run(
                        command, env={**env, **override}, capture_output=True, text=True, check=True
                    ).stdout.splitlines()
                    self.assertEqual(out, [str(root / provider), "--add-dir", "/repos/with spaces"])

    def test_lazygtd_is_independent_of_agent_selection(self):
        with tempfile.TemporaryDirectory() as home:
            command = Path(home) / "lazygtd"
            command.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            command.chmod(0o755)
            env = {**os.environ, "HOME": home, "PATH": home + os.pathsep + os.environ["PATH"]}
            for provider in ("claude", "codex"):
                result = subprocess.run(
                    ["fish", "--no-config", "-c",
                     "source $argv[1]/lazygtd.fish; lazygtd --agent-config 'with spaces'",
                     str(FISH_FN.parent)], env={**env, "DOTFILES_AGENT": provider},
                    capture_output=True, text=True, check=True)
                self.assertEqual(result.stdout.splitlines(), ["--agent-config", "with spaces"])
