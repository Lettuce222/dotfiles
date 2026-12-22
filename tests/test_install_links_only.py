"""install.sh --links-only / --dry-run のテスト。

実行: python3 -m unittest tests/test_install_links_only.py

一時ディレクトリに install.sh と小さな configs を置き、別の一時ディレクトリを HOME にして実行する。
brew・fish・chsh などは PATH の先頭に置いた偽物に差し替え、呼ばれたら記録する。
"""

import json
import os
import pty
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INSTALL_SH = Path(__file__).resolve().parents[1] / "install.sh"
INSTALLERS = ["brew", "fish", "chsh", "sudo", "curl", "mise", "npm", "defaults"]


class InstallTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="install-links-only-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = self.tmp / "dotfiles"
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.log = self.tmp / "installers.log"
        self.make_repo(self.repo)
        self.make_stubs()

    def make_repo(self, repo):
        configs = repo / "configs"
        (configs / "foo").mkdir(parents=True)
        (configs / "foo" / "config").write_text("foo\n")
        (configs / "bar").mkdir()
        (configs / "claude").mkdir()
        (configs / "claude" / "statusline.sh").write_text("#!/bin/sh\n")
        (configs / "claude" / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"command": "a"}]}}))
        (configs / "claude" / "skills" / "demo").mkdir(parents=True)
        (configs / "claude" / "skills" / "agents-worker").mkdir()
        (configs / "claude" / "CLAUDE.md").write_text("# Claude\n")
        (configs / "codex").mkdir()
        (configs / "codex" / "AGENTS.md").write_text("# Codex\n")
        (configs / "agent").mkdir()
        shutil.copy(INSTALL_SH.parent / "configs" / "agent" / "select-cli.sh", configs / "agent")
        (configs / "claude" / "hooks").mkdir()
        (configs / "claude" / "hooks" / "guard.py").write_text("print()\n")
        (configs / "hammerspoon").mkdir()
        shutil.copy(INSTALL_SH, repo / "install.sh")

    def make_textlint_config(self):
        config = self.repo / "configs/textlint"
        config.mkdir()
        for name in ("package.json", "package-lock.json"):
            (config / name).write_text("{}\n")
        return config

    def make_stubs(self):
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name in INSTALLERS:
            stub = self.bin / name
            stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n')
            stub.chmod(0o755)

    def run_install(self, *args, repo=None, check=True, platform="Darwin", agent=None, codex_home=None,
                    tty_input=None):
        repo = repo or self.repo
        env = {
            "HOME": str(self.home),
            "PATH": os.pathsep.join([str(self.bin), str(Path(sys.executable).parent), "/usr/bin", "/bin"]),
            "SHELL": str(self.bin / "fish"),
            "TMPDIR": str(self.tmp),
        }
        uname = self.bin / "uname"
        uname.write_text(f"#!/bin/sh\nprintf '%s\\n' {platform}\n")
        uname.chmod(0o755)
        if agent is not None:
            env["DOTFILES_AGENT"] = agent
        if codex_home is not None:
            env["CODEX_HOME"] = str(codex_home)
        command = ["sh", str(repo / "install.sh"), *args]
        if tty_input is None:
            r = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
        else:
            # stdin と stderr を端末にし、初回の選択を尋ねさせる。
            master, slave = pty.openpty()
            try:
                with subprocess.Popen(command, env=env, stdin=slave, stderr=slave,
                                      stdout=subprocess.PIPE) as child:
                    os.write(master, tty_input.encode())
                    out, _ = child.communicate(timeout=30)
                    chunks = []
                    while select.select([master], [], [], 0)[0]:
                        chunks.append(os.read(master, 4096))
                    r = subprocess.CompletedProcess(command, child.returncode, out.decode(),
                                                    b"".join(chunks).decode())
            finally:
                os.close(master)
                os.close(slave)
        if check:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def installer_calls(self):
        return self.log.read_text() if self.log.exists() else ""

    def link(self, rel):
        return os.readlink(self.home / rel)

    def snapshot(self):
        out = {}
        for path in sorted(self.home.rglob("*")):
            rel = str(path.relative_to(self.home))
            if path.is_symlink():
                out[rel] = ("link", os.readlink(path))
            elif path.is_file():
                out[rel] = ("file", path.read_text())
            else:
                out[rel] = ("dir",)
        return out


class InstallLinksOnlyTest(InstallTestCase):
    def test_links_everything_and_reports_each_change(self):
        r = self.run_install("--links-only")
        configs = self.repo / "configs"
        self.assertEqual(self.link(".config/foo"), str(configs / "foo"))
        self.assertEqual(self.link(".config/bar"), str(configs / "bar"))
        self.assertFalse((self.home / ".config" / "claude").exists())
        self.assertFalse((self.home / ".config" / "agent").exists())
        self.assertFalse((self.home / ".config" / "codex").exists())
        self.assertEqual(self.link(".claude/statusline.sh"), str(configs / "claude" / "statusline.sh"))
        self.assertFalse((self.home / ".claude" / "settings.json").is_symlink())
        self.assertEqual(self.link(".claude/CLAUDE.md"), str(configs / "claude" / "CLAUDE.md"))
        self.assertEqual(self.link(".claude/skills/demo"), str(configs / "claude" / "skills" / "demo"))
        self.assertEqual(self.link(".claude/hooks/guard.py"), str(configs / "claude" / "hooks" / "guard.py"))
        self.assertEqual(self.link(".hammerspoon"), str(configs / "hammerspoon"))
        self.assertTrue(os.access(configs / "claude" / "hooks" / "guard.py", os.X_OK))

        settings = json.loads((self.home / ".claude" / "settings.json").read_text())
        self.assertEqual(settings, {"hooks": {"Stop": [{"command": "a"}]}})

        lines = r.stdout.splitlines()
        self.assertIn(f"link {self.home}/.config/foo -> {configs}/foo", lines)
        self.assertIn(f"write {self.home}/.claude/settings.json", lines)
        self.assertNotIn("変更なし", r.stdout)
        self.assertEqual(self.installer_calls(), "")

    def test_second_run_changes_nothing(self):
        self.run_install("--links-only")
        before = self.snapshot()
        r = self.run_install("--links-only")
        self.assertEqual(r.stdout, "変更なし\n")
        self.assertEqual(self.snapshot(), before)
        r = self.run_install("--dry-run")
        self.assertEqual(r.stdout, "(dry-run) 変更なし\n")

    def test_dry_run_changes_nothing(self):
        r = self.run_install("--dry-run")
        self.assertEqual(list(self.home.iterdir()), [])
        choice = self.repo / "configs/agent/cli.local"
        self.assertFalse(choice.exists())
        self.assertIn(f"(dry-run) write {choice} (claude)", r.stdout)
        self.assertIn(f"(dry-run) link {self.home}/.config/foo -> {self.repo}/configs/foo", r.stdout.splitlines())
        self.assertIn(f"(dry-run) write {self.home}/.claude/settings.json", r.stdout.splitlines())
        self.assertEqual(self.installer_calls(), "")

    def test_never_replaces_real_files(self):
        (self.home / ".config" / "foo").mkdir(parents=True)
        (self.home / ".config" / "foo" / "mine").write_text("keep\n")
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "CLAUDE.md").write_text("keep\n")
        (self.home / ".hammerspoon").write_text("keep\n")

        r = self.run_install("--links-only")

        self.assertEqual((self.home / ".config" / "foo" / "mine").read_text(), "keep\n")
        self.assertEqual(sorted(p.name for p in (self.home / ".config" / "foo").iterdir()), ["mine"])
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "keep\n")
        self.assertEqual((self.home / ".hammerspoon").read_text(), "keep\n")
        self.assertIn(f"skip: {self.home}/.config/foo is not a symlink", r.stdout)
        self.assertIn(f"skip: {self.home}/.claude/CLAUDE.md is not a symlink", r.stdout)
        self.assertIn(f"skip: {self.home}/.hammerspoon is not a symlink", r.stdout)
        # The rest is still linked.
        self.assertTrue((self.home / ".config" / "bar").is_symlink())

    def test_relinks_symlinks_that_point_elsewhere(self):
        (self.home / ".config").mkdir()
        (self.home / ".config" / "foo").symlink_to("/nonexistent/old")
        r = self.run_install("--links-only")
        self.assertEqual(self.link(".config/foo"), str(self.repo / "configs" / "foo"))
        self.assertIn(
            f"relink {self.home}/.config/foo -> {self.repo}/configs/foo (was /nonexistent/old)", r.stdout.splitlines()
        )

    def test_rewrites_generated_settings_with_a_diff_summary(self):
        self.run_install("--links-only")
        local = self.repo / "configs" / "claude" / "settings.local.json"
        local.write_text(json.dumps({"hooks": {"PreToolUse": [{"command": "guard"}]}, "model": "x"}))

        r = self.run_install("--dry-run")
        self.assertIn(f"(dry-run) rewrite {self.home}/.claude/settings.json:", r.stdout)
        self.assertNotIn("PreToolUse", (self.home / ".claude" / "settings.json").read_text())

        r = self.run_install("--links-only")
        self.assertIn(f"rewrite {self.home}/.claude/settings.json:", r.stdout)
        self.assertIn('    + hooks.PreToolUse: [{"command": "guard"}]', r.stdout)
        self.assertIn('    + model: "x"', r.stdout)
        settings = (self.home / ".claude" / "settings.json").read_text()
        self.assertIn("PreToolUse", settings)
        self.assertEqual((self.home / ".claude" / "settings.json.generated").read_text(), settings)
        self.assertEqual(self.run_install("--links-only").stdout, "変更なし\n")

    def test_keeps_settings_changed_outside_install(self):
        self.run_install("--links-only")
        dest = self.home / ".claude" / "settings.json"
        edited = json.dumps({"hooks": {"Stop": [{"command": "a"}]}, "enabledPlugins": {"p": True}})
        dest.write_text(edited)

        r = self.run_install("--links-only")

        self.assertEqual(dest.read_text(), edited)
        self.assertEqual(list((self.home / ".claude").glob("settings.json.bak.*")), [])
        self.assertIn(f"skip: {dest} was changed outside install.sh", r.stdout)
        self.assertIn("    - enabledPlugins", r.stdout)

    def test_does_not_link_backups(self):
        claude = self.repo / "configs" / "claude"
        (claude / "settings.local.json.bak.20261110142011").write_text("{}")
        (claude / "statusline.sh.bak").write_text("")
        self.run_install("--links-only")
        self.assertEqual(sorted(p.name for p in (self.home / ".claude").glob("*.bak*")), [])
        self.assertTrue((self.home / ".claude" / "statusline.sh").is_symlink())

    def test_replaces_old_settings_symlink(self):
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "settings.json").symlink_to(self.repo / "configs" / "claude" / "settings.json")
        r = self.run_install("--links-only")
        self.assertFalse((self.home / ".claude" / "settings.json").is_symlink())
        self.assertIn(f"replace symlink {self.home}/.claude/settings.json with generated settings", r.stdout)

    def test_refuses_to_run_from_a_worktree(self):
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.hooksPath=/dev/null"]
        subprocess.run([*git, "init", "-q", str(self.repo)], check=True)
        subprocess.run([*git, "-C", str(self.repo), "add", "."], check=True)
        subprocess.run([*git, "-C", str(self.repo), "commit", "-qm", "init"], check=True)
        worktree = self.tmp / "wt"
        subprocess.run([*git, "-C", str(self.repo), "worktree", "add", "-q", str(worktree)], check=True)

        r = self.run_install("--dry-run", repo=worktree, check=False)

        self.assertEqual(r.returncode, 1)
        self.assertIn("not a git worktree", r.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_rejects_unknown_options(self):
        r = self.run_install("--link-only", check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Usage:", r.stderr)
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(self.installer_calls(), "")

    def test_full_install_still_runs_the_installers(self):
        r = self.run_install()
        self.assertIn("Phase 2", r.stdout)
        self.assertIn("fish -c", self.installer_calls())
        self.assertEqual(self.link(".config/foo"), str(self.repo / "configs" / "foo"))

    @unittest.skipUnless(shutil.which("fish"), "fish が要る")
    def test_full_linux_setup_installs_codex_without_macos_tools(self):
        fish = shlex.quote(shutil.which("fish"))
        (self.bin / "fish").write_text(f'#!/bin/sh\nexec {fish} --no-config "$@"\n')
        self.make_textlint_config()
        curl = self.bin / "curl"
        curl.write_text(
            '#!/bin/sh\n'
            f'printf "%s\\n" "$*" >> {shlex.quote(str(self.log))}\n'
            'if [ "$2" = https://chatgpt.com/codex/install.sh ]; then\n'
            '  printf "%s\\n" \'mkdir -p "$HOME/.local/bin"\' \'ln -s /usr/bin/true "$HOME/.local/bin/codex"\'\n'
            '  exit 0\n'
            'fi\n'
            'while [ "$#" -gt 1 ]; do\n'
            '  if [ "$1" = --output ]; then output=$2; shift; fi\n'
            '  shift\n'
            'done\n'
            'case "$1" in https://raw.githubusercontent.com/Lettuce222/lazygtd/*/install.sh) ;; *) exit 1;; esac\n'
            'echo \'mkdir -p "$HOME/.local/bin"; ln -s /usr/bin/true "$HOME/.local/bin/lazygtd"\' > "$output"\n'
        )
        url = "https://raw.githubusercontent.com/Lettuce222/lazygtd/"
        self.run_install(platform="Linux", agent="codex")
        self.assertEqual(self.installer_calls().count(url), 1)
        self.assertTrue(os.access(self.home / ".local/bin/lazygtd", os.X_OK))
        self.assertRegex(self.installer_calls(), r"lazygtd/[0-9a-f]{40}/install\.sh")
        # A second full setup must leave an independently managed binary alone.
        self.run_install(platform="Linux", agent="codex")
        self.assertEqual(self.installer_calls().count(url), 1)

        self.assertTrue((self.home / ".local/bin/codex").is_file())
        self.assertFalse((self.home / ".claude").exists())
        calls = self.installer_calls()
        self.assertIn("https://chatgpt.com/codex/install.sh", calls)
        self.assertNotIn("brew ", calls)
        self.assertNotIn("defaults ", calls)

    @unittest.skipUnless(shutil.which("fish"), "fish が要る")
    def test_partial_lazygtd_download_is_never_executed(self):
        fish = shlex.quote(shutil.which("fish"))
        (self.bin / "fish").write_text(f'#!/bin/sh\nexec {fish} --no-config "$@"\n')
        self.make_textlint_config()
        (self.bin / "claude").symlink_to("/usr/bin/true")
        (self.bin / "curl").write_text(
            '#!/bin/sh\n'
            'while [ "$#" -gt 1 ]; do\n'
            '  if [ "$1" = --output ]; then\n'
            '    echo \'touch "$HOME/partial"\' > "$2"\n'
            '    echo "$2" > "$HOME/download-path"\n'
            '    exit 18\n'
            '  fi\n'
            '  shift\n'
            'done\n'
            'exit 1\n'
        )
        result = self.run_install(platform="Linux", agent="claude")
        self.assertIn("lazygtd installation skipped", result.stderr)
        self.assertFalse((self.home / "partial").exists())
        self.assertFalse(Path((self.home / "download-path").read_text().strip()).exists())
        self.assertIn("npm ci", self.installer_calls())

    @unittest.skipUnless(shutil.which("fish"), "fish が要る")
    def test_textlint_installs_outside_the_checkout_for_both_agents(self):
        config = self.make_textlint_config()
        data = self.home / ".local/share/textlint"
        fish = shlex.quote(shutil.which("fish"))
        (self.bin / "fish").write_text(f'#!/bin/sh\nexec {fish} --no-config "$@"\n')
        for agent in ("codex", "claude"):
            with self.subTest(agent=agent):
                (self.bin / agent).symlink_to("/usr/bin/true")
                (config / "package-lock.json").write_text(json.dumps({"name": agent}))
                self.run_install("--links-only", agent=agent)
                self.assertNotIn("npm ci", self.installer_calls())
                self.run_install(platform="Linux", agent=agent)
                self.assertIn(f"mise exec -C {self.home} -- env -C {data} npm ci", self.installer_calls())
                self.assertEqual(self.link(".config/textlint"), str(config))
                for name in ("package.json", "package-lock.json"):
                    self.assertEqual((data / name).read_bytes(), (config / name).read_bytes())
                self.assertFalse((config / "node_modules").exists())
                self.log.write_text("")

    def test_linux_links_codex_assets_without_touching_claude(self):
        assets = self.repo / "configs" / "agent"
        (assets / "cli.local").write_text("codex\n")
        self.run_install("--links-only", platform="Linux")
        self.assertEqual(self.link(".config/dotfiles-agent-cli"), str(assets / "cli.local"))
        self.assertEqual((assets / "cli.local").read_text(), "codex\n")
        self.assertEqual(self.link(".config/dotfiles-agent"), str(assets))
        self.assertEqual(self.link(".codex/AGENTS.md"), str(self.repo / "configs/codex/AGENTS.md"))
        self.assertFalse((self.home / ".agents/skills").exists())
        self.assertFalse((self.home / ".claude").exists())
        self.assertEqual(self.run_install("--links-only", platform="Linux").stdout, "変更なし\n")

    def test_removes_only_old_dotfiles_skill_links_across_both_clis(self):
        source = self.repo / "configs/agent/skills"
        claude = self.home / ".claude/skills"
        codex = self.home / ".agents/skills"
        for directory in (claude, codex):
            directory.mkdir(parents=True)
            (directory / "demo").symlink_to(source / "demo")
            (directory / "retired").symlink_to(source / "retired")
            (directory / "mine").symlink_to(self.home / "elsewhere")
            (directory / "local").mkdir()

        before = self.snapshot()
        plan = self.run_install("--dry-run", agent="codex")
        self.assertIn(f"remove {codex}/demo", plan.stdout)
        self.assertEqual(self.snapshot(), before)
        self.run_install("--links-only", agent="codex")
        self.assertFalse((codex / "demo").is_symlink())
        self.assertEqual(os.readlink(claude / "demo"), str(self.repo / "configs/claude/skills/demo"))
        for directory in (claude, codex):
            self.assertFalse((directory / "retired").is_symlink())
            self.assertEqual(os.readlink(directory / "mine"), str(self.home / "elsewhere"))
            self.assertTrue((directory / "local").is_dir())
        self.assertEqual(self.run_install("--links-only", agent="codex").stdout, "変更なし\n")
        self.run_install("--links-only", agent="claude")
        self.assertTrue((claude / "agents-worker").is_symlink())
        self.assertEqual(sorted(p.name for p in codex.iterdir()), ["local", "mine"])

    def test_prunes_only_dangling_links_to_removed_config_and_hook_sources(self):
        config = self.home / ".config"
        hooks = self.home / ".claude/hooks"
        config.mkdir()
        hooks.mkdir(parents=True)
        retired = [config / name for name in ("ghostty", "tmux")]
        for link in retired:
            link.symlink_to(self.repo / "configs" / link.name)
        hook = hooks / "update-tmux-window-title.sh"
        hook.symlink_to(self.repo / "configs/claude/hooks" / hook.name)
        (config / "orca").symlink_to(self.home / "elsewhere")
        (config / "other").symlink_to(self.repo / "configs/other")
        (hooks / "clear-tmux-window-title.sh").write_text("mine")
        before = self.snapshot()
        self.assertIn("remove", self.run_install("--dry-run", agent="codex").stdout)
        self.assertEqual(self.snapshot(), before)
        self.run_install("--links-only", agent="codex")
        for link in [*retired, hook]:
            self.assertFalse(link.is_symlink())
        self.assertTrue((config / "orca").is_symlink())
        self.assertTrue((config / "other").is_symlink())
        self.assertEqual((hooks / "clear-tmux-window-title.sh").read_text(), "mine")
        self.assertEqual(self.run_install("--links-only", agent="codex").stdout, "変更なし\n")

    def test_codex_selection_migrates_existing_claude_links_only(self):
        configs = self.repo / "configs"
        claude = self.home / ".claude"
        (claude / "hooks").mkdir(parents=True)
        (claude / "CLAUDE.md").symlink_to(configs / "agent/AGENTS.md")
        (claude / "hooks/guard.py").symlink_to(configs / "agent/hooks/guard.py")
        (claude / "hooks/mine").symlink_to(self.home / "my-hook")
        self.run_install("--links-only", agent="codex")
        self.assertEqual(self.link(".claude/CLAUDE.md"), str(configs / "claude/CLAUDE.md"))
        self.assertEqual(self.link(".claude/hooks/guard.py"), str(configs / "claude/hooks/guard.py"))
        self.assertEqual(self.link(".claude/hooks/mine"), str(self.home / "my-hook"))
        self.assertFalse((claude / "settings.json").exists())
        self.assertFalse((claude / "skills").exists())

    def test_both_choices_migrate_shared_instructions_to_independent_files(self):
        configs = self.repo / "configs"
        profile = self.home / "custom-codex"
        profile.mkdir()
        claude = self.home / ".claude"
        claude.mkdir()
        for provider in ("claude", "codex"):
            with self.subTest(provider=provider):
                for dest in (profile / "AGENTS.md", claude / "CLAUDE.md"):
                    dest.unlink(missing_ok=True)
                    dest.symlink_to(configs / "agent/AGENTS.md")
                self.run_install("--links-only", agent=provider, codex_home=profile)
                self.assertEqual((profile / "AGENTS.md").read_text(), "# Codex\n")
                self.assertEqual((claude / "CLAUDE.md").read_text(), "# Claude\n")
                self.assertFalse((self.home / ".codex").exists())
                self.assertEqual(self.run_install("--links-only", agent=provider, codex_home=profile).stdout,
                                 "変更なし\n")

    def test_codex_unlinks_legacy_skills_directory_without_modifying_claude(self):
        source = self.repo / "configs/agent/skills"
        codex = self.home / ".agents/skills"
        codex.parent.mkdir()
        codex.symlink_to(source)
        self.run_install("--links-only", agent="claude")
        self.assertFalse(codex.is_symlink())
        self.assertTrue((self.home / ".claude/skills/demo").is_dir())

    def test_first_interactive_setup_uses_claude_on_enter(self):
        r = self.run_install("--links-only", tty_input="\n")
        self.assertIn("Claude Code (default)", r.stderr)
        self.assertIn("その他", r.stderr)
        self.assertEqual((self.repo / "configs/agent/cli.local").read_text(), "claude\n")
        self.assertTrue((self.home / ".claude/CLAUDE.md").is_file())

    def test_empty_file_prompts_for_codex_and_existing_choice_is_reused(self):
        choice = self.repo / "configs/agent/cli.local"
        choice.write_text("\n")
        r = self.run_install("--links-only", tty_input="9\n2\n")
        self.assertIn("1、2、3 のいずれか", r.stderr)
        self.assertTrue((self.home / ".codex/AGENTS.md").is_file())
        self.assertEqual(choice.read_text(), "codex\n")
        r = self.run_install("--links-only", tty_input="")
        self.assertNotIn("選択 [1]", r.stderr)
        self.assertEqual(choice.read_text(), "codex\n")

    def test_interactive_setup_accepts_a_custom_command_without_installing_it(self):
        fish = shutil.which("fish")
        if fish is None:
            self.skipTest("fish が要る")
        (self.bin / "fish").write_text(f'#!/bin/sh\nexec {shlex.quote(fish)} --no-config "$@"\n')
        self.make_textlint_config()
        (self.bin / "lazygtd").symlink_to("/usr/bin/true")
        r = self.run_install(platform="Linux", tty_input="3\naider;false\naider-chat\n")
        self.assertIn("use a single command name", r.stderr)
        self.assertIn("aider-chat is not installed automatically", r.stdout)
        self.assertEqual((self.repo / "configs/agent/cli.local").read_text(), "aider-chat\n")
        self.assertFalse((self.home / ".claude").exists())
        self.assertFalse((self.home / ".codex").exists())
        self.assertNotIn("curl", self.installer_calls())

    def test_noninteractive_setup_defaults_to_claude_on_linux(self):
        self.run_install("--links-only", platform="Linux")
        self.assertEqual((self.repo / "configs/agent/cli.local").read_text(), "claude\n")

    def test_interactive_dry_run_never_prompts(self):
        r = self.run_install("--dry-run", tty_input="")
        self.assertNotIn("選択 [1]", r.stderr)
        self.assertFalse((self.repo / "configs/agent/cli.local").exists())

    def test_abandoned_selection_does_not_write_files(self):
        r = self.run_install("--links-only", check=False, tty_input="\x04")
        self.assertEqual(r.returncode, 1)
        self.assertIn("選択を中止", r.stderr)
        self.assertFalse((self.repo / "configs/agent/cli.local").exists())
        self.assertEqual(list(self.home.iterdir()), [])

    def test_machine_setting_and_env_override(self):
        choice = self.home / ".config" / "dotfiles-agent-cli"
        source = self.repo / "configs/agent/cli.local"
        choice.parent.mkdir()
        choice.write_text("codex\n")
        codex_home = self.home / "codex-profile"
        plan = self.run_install("--dry-run", codex_home=codex_home).stdout
        self.assertIn(f"link {codex_home}/AGENTS.md", plan)
        self.assertFalse(codex_home.exists())
        self.assertNotIn(".claude/", plan)
        self.assertIn(f"move {choice} to {source}", plan)
        self.assertFalse(source.exists())
        self.assertFalse(choice.is_symlink())
        self.run_install("--links-only", agent="claude")
        self.assertTrue((self.home / ".claude/CLAUDE.md").exists())
        self.assertFalse((self.home / ".codex").exists())
        self.assertEqual(self.link(".config/dotfiles-agent-cli"), str(source))
        self.assertEqual(choice.read_text(), "codex\n")
        self.assertEqual(source.read_text(), "codex\n")

    def test_checkout_choice_wins_and_legacy_file_is_backed_up(self):
        source = self.repo / "configs/agent/cli.local"
        source.write_text("codex\n")
        choice = self.home / ".config/dotfiles-agent-cli"
        choice.parent.mkdir()
        choice.write_text("claude\n")

        self.run_install("--links-only")

        self.assertEqual(self.link(".config/dotfiles-agent-cli"), str(source))
        self.assertEqual(source.read_text(), "codex\n")
        self.assertTrue((self.home / ".codex/AGENTS.md").is_file())
        self.assertEqual([p.read_text() for p in choice.parent.glob("dotfiles-agent-cli.bak.*/choice")], ["claude\n"])

    def test_env_override_does_not_seed_local_file_with_override(self):
        self.run_install("--links-only", agent="codex")
        choice = self.home / ".config/dotfiles-agent-cli"
        self.assertEqual(choice.read_text(), "claude\n")
        self.assertTrue((self.home / ".codex/AGENTS.md").is_file())

    def test_rejects_invalid_agent_before_writing(self):
        r = self.run_install("--links-only", agent="other --flag", check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("use a single command name", r.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_existing_codex_instructions_and_skills_survive_full_install(self):
        codex_home = self.home / "codex-profile"
        codex_home.mkdir()
        (codex_home / "AGENTS.md").write_text("mine\n")
        (codex_home / "config.toml").write_text("# mine\n")
        existing_skill = self.home / ".agents/skills/demo"
        existing_skill.mkdir(parents=True)
        (existing_skill / "SKILL.md").write_text("mine\n")
        r = self.run_install(agent="codex", codex_home=codex_home)
        self.assertIn(f"skip: {codex_home}/AGENTS.md already exists", r.stderr)
        self.assertEqual((codex_home / "AGENTS.md").read_text(), "mine\n")
        self.assertEqual((codex_home / "config.toml").read_text(), "# mine\n")
        self.assertEqual([p.name for p in existing_skill.iterdir()], ["SKILL.md"])
        self.assertFalse((self.home / ".claude").exists())

    def test_repairs_dangling_claude_hooks_link_with_backup(self):
        hooks = self.home / ".claude" / "hooks"
        hooks.parent.mkdir()
        hooks.symlink_to("/nix/store/gone/.claude/hooks")
        self.assertIn("back up dangling link", self.run_install("--dry-run").stdout)
        self.assertTrue(hooks.is_symlink())
        self.run_install("--links-only")
        self.assertFalse(hooks.is_symlink())
        self.assertTrue((hooks / "guard.py").is_file())
        # Python 3.9 の glob は末尾が固定名のときにリンク切れを除外する。
        backups = [directory / "link" for directory in hooks.parent.glob("hooks.bak.*")]
        self.assertEqual(len(backups), 1)
        self.assertEqual(os.readlink(backups[0]), "/nix/store/gone/.claude/hooks")


class GitIgnoreTest(InstallTestCase):
    """configs/git/ignore.shared から gitignore 済みの configs/git/ignore を書くテスト。"""

    # Claude Code が ~/.config/git/ignore に書き足す形（空行と 1 行）
    CLAUDE_APPEND = "\n**/.claude/.cc-writes/\n"

    def make_repo(self, repo):
        super().make_repo(repo)
        (repo / "configs" / "git").mkdir()
        self.shared = repo / "configs" / "git" / "ignore.shared"
        self.shared.write_text("**/.claude/settings.local.json\n**/.claude/worktrees/\n")
        self.dest = repo / "configs" / "git" / "ignore"

    def block(self, body):
        return (
            "# >>> dotfiles: configs/git/ignore.shared から install.sh が書く。ここから下の区切りまでは直さない\n"
            f"{body}# <<< dotfiles\n"
        )

    def check_ignore(self, path):
        # git が ~/.config/git/ignore（configs/git への symlink の先）を読むかを、Claude Code と同じ方法で確かめる。
        work = self.tmp / "work"
        if not (work / ".git").exists():
            subprocess.run(["git", "init", "-q", str(work)], check=True)
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        r = subprocess.run(["git", "-C", str(work), "check-ignore", "-q", "--", path], env=env, check=False)
        return r.returncode == 0

    def test_writes_the_shared_rules_into_a_block(self):
        r = self.run_install("--links-only")
        self.assertEqual(self.dest.read_text(), self.block(self.shared.read_text()))
        self.assertIn(f"write {self.dest} from {self.shared}", r.stdout.splitlines())
        self.assertEqual(self.link(".config/git"), str(self.repo / "configs" / "git"))
        self.assertTrue(self.check_ignore(".claude/worktrees/x"))
        self.assertFalse(self.check_ignore(".claude/.cc-writes/sample-file.txt"))

    def test_keeps_lines_appended_by_other_tools(self):
        self.run_install("--links-only")
        with self.dest.open("a") as f:
            f.write(self.CLAUDE_APPEND)
        self.assertTrue(self.check_ignore(".claude/.cc-writes/sample-file.txt"))

        # 変わっていなければ書き直さない
        self.assertEqual(self.run_install("--links-only").stdout, "変更なし\n")

        self.shared.write_text("**/.claude/worktrees/\n.DS_Store\n")
        r = self.run_install("--dry-run")
        self.assertIn(f"(dry-run) update {self.dest} from {self.shared}", r.stdout.splitlines())
        self.assertNotIn(".DS_Store", self.dest.read_text())

        r = self.run_install("--links-only")
        self.assertIn(f"update {self.dest} from {self.shared}", r.stdout.splitlines())
        self.assertEqual(self.dest.read_text(), self.block("**/.claude/worktrees/\n.DS_Store\n") + self.CLAUDE_APPEND)
        self.assertTrue(self.check_ignore(".claude/.cc-writes/sample-file.txt"))
        self.assertTrue(self.check_ignore(".DS_Store"))
        self.assertFalse(self.check_ignore(".claude/settings.local.json"))
        self.assertEqual(self.run_install("--links-only").stdout, "変更なし\n")

    def test_keeps_an_old_file_without_a_block_below_the_block(self):
        self.dest.write_text("**/.claude/worktrees/\n" + self.CLAUDE_APPEND)
        self.run_install("--links-only")
        self.assertEqual(
            self.dest.read_text(), self.block(self.shared.read_text()) + "**/.claude/worktrees/\n" + self.CLAUDE_APPEND
        )

    def test_shared_file_without_a_trailing_newline(self):
        self.shared.write_text("a\nb")
        self.run_install("--links-only")
        self.assertEqual(self.dest.read_text(), self.block("a\nb\n"))

    def test_full_install_writes_the_file(self):
        r = self.run_install()
        self.assertIn(f"Generated {self.dest}", r.stdout)
        self.assertEqual(self.dest.read_text(), self.block(self.shared.read_text()))


class RepositoryLayoutTest(unittest.TestCase):
    def test_global_gitignore_is_not_tracked(self):
        root = INSTALL_SH.parent
        self.assertTrue((root / "configs" / "git" / "ignore.shared").is_file())
        r = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "-q", "--no-index", "configs/git/ignore"], check=False
        )
        self.assertEqual(r.returncode, 0, "configs/git/ignore must be gitignored")

    def test_backups_next_to_config_files_are_not_tracked(self):
        root = INSTALL_SH.parent
        r = subprocess.run(
            [
                "git", "-C", str(root), "check-ignore", "-q", "--no-index",
                "configs/claude/settings.local.json.bak.20261110142011",
            ],
            check=False,
        )
        self.assertEqual(r.returncode, 0, "*.bak.<timestamp> must be gitignored")

    def test_hook_scripts_are_executable_in_git(self):
        # install.sh chmod +x every hook; a 100644 hook leaves a mode change in the checkout.
        root = INSTALL_SH.parent
        r = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-s", "--", "configs/claude/hooks"],
            capture_output=True, text=True, check=True,
        )
        modes = {line.split("\t")[1]: line.split()[0] for line in r.stdout.splitlines()}
        self.assertTrue(modes)
        self.assertEqual({path: mode for path, mode in modes.items() if mode != "100755"}, {})


if __name__ == "__main__":
    unittest.main()
