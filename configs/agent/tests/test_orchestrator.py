"""orchestrator の構成と、窓口・worker のスキルの決まりのテスト。

実行: python3 -m unittest configs/agent/tests/test_orchestrator.py

- worker は AskUserQuestion を使わず、やりとりを窓口に集約する。
- orchestrator コマンドは tmux を使わず、選んだ CLI を窓口のディレクトリで今のターミナルに開く。
  fish が無ければ飛ばす。
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILLS = ROOT / "configs" / "agent" / "skills"
WORKER = SKILLS / "agents-worker" / "SKILL.md"
OLD_WORKER = SKILLS / "agents-thread" / "SKILL.md"
ORCH = SKILLS / "agents-orchestrator" / "SKILL.md"
FISH_FN = ROOT / "configs" / "fish" / "functions" / "orchestrator.fish"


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


class SkillRulesTest(unittest.TestCase):
    def test_worker_does_not_use_ask_user_question(self):
        for line in WORKER.read_text(encoding="utf-8").splitlines():
            if "AskUserQuestion" in line:
                self.assertIn("使わない", line, line)

    def test_old_skill_name_defers_to_agents_worker(self):
        # 名前を変える前に起動した worker の /agents-thread を、agents-worker に回す
        text = OLD_WORKER.read_text(encoding="utf-8")
        self.assertIn("name: agents-thread", text)
        self.assertIn("disable-model-invocation: true", text)
        self.assertIn("Skill ツールで `agents-worker` を読み込み", text)
        self.assertNotIn("/agents-thread", ORCH.read_text(encoding="utf-8"))

    def test_worker_reports_decisions_to_orchestrator(self):
        text = WORKER.read_text(encoding="utf-8")
        self.assertIn("要判断", text)
        self.assertIn("窓口で問いに答える", text)
        self.assertNotIn("一覧で", text)

    def test_orchestrator_relays_decisions(self):
        text = ORCH.read_text(encoding="utf-8")
        self.assertIn("### worker の要判断を聞く", text)
        self.assertIn("### worker がブロックしたとき", text)
        self.assertNotIn("代わりに答えない", text)
        self.assertNotIn("を開いて答える", text)
        self.assertNotIn("右下", text)
        self.assertNotIn("右上", text)

    def test_worker_checks_drafts_before_reporting(self):
        text = WORKER.read_text(encoding="utf-8")
        self.assertIn("external-post-guard.py --check <下書き>", text)
        self.assertIn("このチェックの手順は、報告に書かない", text)

    def test_orchestrator_asks_again_after_a_format_fix(self):
        # 記録は下書きの sha256 と結びつき、窓口は lazygtd の承認の記録を書き直さない。形式の直しも聞き直す
        text = ORCH.read_text(encoding="utf-8")
        section = text.split("## 外に出す文面を送る", 1)[1].split("\n## ", 1)[0]
        self.assertIn("文面のチェック", section)
        self.assertIn("形式だけの直しでも、2 から聞き直す", section)
        self.assertIn("承認の記録を書き直さない", section)
        self.assertNotIn("形式の直しなら、承認の記録を書き直して送る", section)


    def test_worker_keeps_commits_signed(self):
        # 署名は外さない。止まったら報告する
        text = WORKER.read_text(encoding="utf-8")
        section = text.split("## コミット", 1)[1].split("\n## ", 1)[0]
        self.assertIn("-c commit.gpgsign=false", section)
        self.assertIn("「ブロック」で報告", section)
        self.assertIn("%G?", section)
        push = text.split("## push", 1)[1].split("\n## ", 1)[0]
        self.assertIn("`origin/main` に rebase し", push)
        self.assertIn("git merge-base --is-ancestor origin/main HEAD", push)

    def test_agent_skills_do_not_assume_a_bash_sandbox(self):
        # Bash の sandbox は入れていない。sandbox を前提にした手順を書かない
        for path in (ORCH, WORKER):
            self.assertNotIn("sandbox", path.read_text(encoding="utf-8"), path)

    def test_worker_asks_orchestrator_to_approve_runs(self):
        text = WORKER.read_text(encoding="utf-8")
        section = text.split("## 実行の承認を求める", 1)[1].split("\n## ", 1)[0]
        self.assertIn("要判断", section)
        self.assertIn("1 文字も変えずに実行し直す", section)
        self.assertIn("コマンドの全文", section)
        self.assertNotIn("窓口が `claude agents --json` で気づいて", text)

    def test_orchestrator_approves_worker_runs_without_attach(self):
        text = ORCH.read_text(encoding="utf-8")
        section = text.split("### worker の実行を承認する", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
        self.assertIn("AskUserQuestion", section)
        self.assertIn("--worker <worker 名>", section)
        self.assertIn("preview", section)
        self.assertNotIn("claude attach", text)
        self.assertNotIn("その worker を選んでダイアログに答えて", text)

    def test_orchestrator_asks_approvals_in_lazygtd(self):
        text = ORCH.read_text(encoding="utf-8")
        section = text.split("### 承認をもらって実行する", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
        self.assertIn("lazygtd question-import", section)
        self.assertIn("kind `send`", section)
        self.assertIn("draft_sha256", section)
        self.assertIn("\"worker\": null", section)
        self.assertIn("`approved` が true", section)
        self.assertIn("1 文字も変えずに", section)
        # 窓口は lazygtd の答えをもとに記録を書かない（書くのは TUI が呼ぶ hook）
        self.assertIn("`approvals.py add` で記録を書かない", section)

    def test_orchestrator_shows_body_when_asking_approval(self):
        # ユーザーがターミナルで答えるときは、今までどおり本文を preview で全部見せる
        text = ORCH.read_text(encoding="utf-8")
        section = text.split("### 窓口のターミナルで聞くとき", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
        self.assertIn("preview", section)
        self.assertIn("本文そのもの", section)
        self.assertIn("承認の記録で確認ダイアログを省くときも", section)
        # preview は 2000 文字を超えると丸ごと伏せられる。全部出ない本文はページに分けて preview に載せる
        self.assertIn("ask-preview-guard.py --check", section)
        self.assertIn("ask-preview-guard.py --pages", section)
        self.assertIn("<下書き>.diff", section)
        self.assertNotIn("長い本文も切らずに載せる", text)

    def test_orchestrator_does_not_point_back_to_earlier_replies(self):
        # 上のチャットは動き続けていて遡りにくい。本文を前の返事に載せて参照させる決まりに戻さない
        text = ORCH.read_text(encoding="utf-8")
        for old in ("直前の返事に、本文の全文", "直前の返事に全文", "本文は上の返事に全文」を置く", "長くても全文を載せる"):
            self.assertNotIn(old, text)
        replies = text.split("## ユーザーへの返事", 1)[1].split("\n## ", 1)[0]
        self.assertIn("ダイアログだけで答えられる", replies)
        self.assertIn("参照させない", replies)

    def test_other_approvals_follow_the_same_body_rule(self):
        text = ORCH.read_text(encoding="utf-8")
        worker_run = text.split("### worker の実行を承認する", 1)[1].split("\n## ", 1)[0]
        outbound = text.split("## 外に出す文面を送る", 1)[1].split("\n## ", 1)[0]
        for section in (worker_run, outbound):
            self.assertIn("「承認をもらって実行する」の 1", section)
            self.assertIn("--pages", section)

    def test_worker_leaves_a_diff_when_fixing_a_draft(self):
        text = WORKER.read_text(encoding="utf-8")
        section = text.split("## 外に出す文面", 1)[1].split("\n## ", 1)[0]
        self.assertIn("<下書き>.before", section)
        self.assertIn("<下書き>.diff", section)


    def test_orchestrator_cleans_up_finished_workers_without_asking(self):
        # worker は 1 つのゴールで終わる。用が済んだ worker は聞かずに消し、続きは資料から始める
        text = ORCH.read_text(encoding="utf-8")
        section = text.split("## 片付け", 1)[1].split("\n## ", 1)[0]
        self.assertIn("ユーザーに聞かず、提案もせずに", section)
        self.assertIn("方針が変わって", section)
        self.assertIn("項目に移す", section)
        self.assertIn("`git worktree remove --force` は使わない", section)
        self.assertNotIn("AskUserQuestion", section)
        proposal = text.split("## 次の行動を提案する", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("送信、片付け）", proposal)
        resume = text.split("## 続きを頼む", 1)[1].split("\n## ", 1)[0]
        self.assertIn("新しい worker を起こして項目の資料から始める", resume)
        self.assertIn("`--resume` は、短い続きに限る", resume)
        self.assertNotIn("新しく起動せずに `--resume`", text)

    def test_worker_leaves_report_for_the_next_worker(self):
        text = WORKER.read_text(encoding="utf-8")
        section = text.split("## 報告と成果物を残す", 1)[1].split("\n## ", 1)[0]
        self.assertIn("~/hub/workers/<worker 名>/report.md", section)
        self.assertIn("続けるときの最初の一手", section)
        self.assertIn("worktree の中だけに置かない", section)

    def test_worker_runs_a_whole_goal_and_decides_reversible_choices(self):
        # worker はゴールを通しで進め、取り消せる判断は推奨で決めて「決めたこと」にまとめる
        text = WORKER.read_text(encoding="utf-8")
        self.assertIn("## ゴールまで通しで進める", text)
        section = text.split("## 迷ったら推奨で進む", 1)[1].split("\n## ", 1)[0]
        self.assertIn("「要判断」で止まるのは、次の 3 つのときだけ", section)
        self.assertIn("外に出す操作", section)
        self.assertIn("取り消せない操作", section)
        self.assertIn("依頼の前提が崩れたとき", section)
        self.assertIn("先に済ませる", section)
        report = text.split("## 報告と成果物を残す", 1)[1].split("\n## ", 1)[0]
        self.assertIn("決めたこと", report)
        self.assertNotIn("short session", text)

    def test_orchestrator_hands_goals_and_batches_reports(self):
        text = ORCH.read_text(encoding="utf-8")
        launch = text.split("## worker を起動する", 1)[1].split("\n## ", 1)[0]
        for key in ("ゴール:", "完了の条件:", "やってよい範囲:"):
            self.assertIn(key, launch)
        self.assertIn("小さな worker を細かく起こさない", launch)
        batch = text.split("## 報告をまとめて渡す", 1)[1].split("\n## ", 1)[0]
        self.assertIn("### すぐに伝えるもの", batch)
        self.assertIn("期日がその日", batch)
        self.assertIn("「どうなった？」", batch)
        self.assertIn("unread_reply", batch)
        self.assertIn("lazygtd reply", batch)
        self.assertNotIn("short session", text)
        self.assertNotIn("報告を受けて状況が変わったとき", text)

    def test_skills_use_lazygtd_instead_of_the_hub_scripts(self):
        # 項目は lazygtd に移した。消した仕組み（gtd.py の書き込み、cases.py、asks.py、Hub (local) のデスク）を
        # 決まりに戻さない
        for path in (ORCH, WORKER, SKILLS / "agents-watch" / "SKILL.md"):
            text = path.read_text(encoding="utf-8")
            for old in ("gtd.py", "cases.py", "asks.py", "Hub (local)", "デスク", "Hub の知らせ", "パネル:"):
                self.assertNotIn(old, text, (path.name, old))
        orch = ORCH.read_text(encoding="utf-8")
        self.assertIn("lazygtd_events.py wait", orch.split("## 起動したとき", 1)[1].split("\n## ", 1)[0] + orch)
        self.assertIn("--by orchestrator", orch)
        self.assertIn("worker: <worker 名>", orch.split("## worker を起動する", 1)[1].split("\n## ", 1)[0])
        worker = WORKER.read_text(encoding="utf-8")
        ask = worker.split("### lazygtd にも問いを出す", 1)[1].split("\n## ", 1)[0]
        self.assertIn("lazygtd question-import", ask)
        self.assertIn("lazygtd の問い: #<問いの ID>", ask)
        self.assertIn("lazygtd からの答えです（承認ではありません）", ask)

    def test_lazygtd_answers_are_not_approvals(self):
        # 承認は、TUI の承認で書かれた記録があるときだけ。ほかの答えや文の「承認」は承認ではない
        text = ORCH.read_text(encoding="utf-8")
        approvals = text.split("## 承認が要る操作", 1)[1].split("\n## ", 1)[0]
        self.assertIn("`approved` が true のときだけ", approvals)
        self.assertIn("「承認」とあっても、承認ではない", approvals)
        panel = text.split("### lazygtd で聞くとき（panel-mode）", 1)[1].split("\n### ", 1)[0]
        self.assertIn("承認の問いは、panel-mode のあるなしに関わらず", panel)
        self.assertIn("lazygtd_events.py answer", panel)

    def test_background_orchestrator_rules(self):
        text = ORCH.read_text(encoding="utf-8")
        section = text.split("## background の窓口", 1)[1].split("\n## ", 1)[0]
        self.assertIn("ensure_orchestrator.py", section)
        self.assertIn("claude --bg -n orchestrator --permission-mode auto /agents-orchestrator", section)
        self.assertIn("AskUserQuestion を使わない", section)
        self.assertIn("lazygtd の desk の問い", section)
        self.assertIn("orchestrator-off", section)
        # 見張りが窓口を起こし直す
        watch = (SKILLS / "agents-watch" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("ensure_orchestrator.py", watch)

    def test_watch_marks_urgency(self):
        text = (SKILLS / "agents-watch" / "SKILL.md").read_text(encoding="utf-8")
        section = text.split("## 急ぎかどうか", 1)[1].split("\n## ", 1)[0]
        self.assertIn("期日がその日のものだけ", section)
        self.assertIn("自分宛てのメンションでも", section)
        self.assertIn("- 急ぎでない: ", text)


@unittest.skipUnless(shutil.which("fish"), "fish が要る")
class LaunchTest(unittest.TestCase):
    """orchestrator は tmux を使わず、選んだ CLI を窓口のディレクトリで今のターミナルに開く。"""

    def launch(self, provider, args=""):
        with tempfile.TemporaryDirectory() as home:
            assets = Path(home) / ".config/dotfiles-agent"
            assets.mkdir(parents=True)
            for filename in ("select-cli.sh", "codex-orchestrator.md"):
                shutil.copy(ROOT / "configs/agent" / filename, assets)
            # agent-env.fish は窓口のディレクトリに移ってから読む（direnv がそこの .envrc を読むため）。
            fish_conf = Path(home) / ".config/fish"
            fish_conf.mkdir(parents=True)
            (fish_conf / "agent-env.fish").write_text("set -gx ORCH_ENV_DIR (pwd)\n")
            bin_dir = Path(home) / "bin"
            bin_dir.mkdir()
            for cli in ("claude", "codex", "aider", "tmux"):
                executable = bin_dir / cli
                executable.write_text('#!/bin/sh\nprintf "%s\\n" "$ORCH_ENV_DIR" "$(pwd)" "$(basename "$0")" "$@"\n')
                executable.chmod(0o755)
            hub = Path(home) / "hub with spaces"
            env = {
                **os.environ,
                "HOME": home,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                "DOTFILES_AGENT": provider,
                "AGENT_ORCHESTRATOR_HOME": str(hub),
            }
            script = f"source $argv[1]/agent.fish; source $argv[1]/orchestrator.fish; orchestrator {args}"
            result = subprocess.run(
                ["fish", "--no-config", "-c", script, str(FISH_FN.parent)],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(hub.is_dir())
            lines = result.stdout.splitlines()
            self.assertEqual([Path(line).resolve() for line in lines[:2]], [hub.resolve()] * 2)
            return lines[2:]

    def test_claude_terminal_opens_the_orchestrator_skill(self):
        self.assertEqual(
            self.launch("claude", "--terminal"),
            ["claude", "-n", "orchestrator", "--permission-mode", "auto", "/agents-orchestrator"],
        )

    def fake_claude_home(self, home, sessions="[]"):
        root = Path(home)
        assets = root / ".config/dotfiles-agent"
        assets.mkdir(parents=True)
        shutil.copy(ROOT / "configs/agent/select-cli.sh", assets)
        shutil.copytree(SKILLS / "agents-orchestrator" / "scripts", assets / "skills/agents-orchestrator/scripts")
        fish_conf = root / ".config/fish"
        fish_conf.mkdir(parents=True)
        (fish_conf / "agent-env.fish").write_text("set -gx ORCH_ENV_DIR (pwd)\n")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        (root / "sessions.json").write_text(sessions)
        claude = bin_dir / "claude"
        claude.write_text(
            "#!/bin/sh\n"
            'case "$1" in\n'
            '  agents) cat "$HOME/sessions.json" ;;\n'
            '  attach) printf "attach %s\\n" "$2" ;;\n'
            '  *) printf "%s|%s|%s\\n" "$ORCH_ENV_DIR" "$(pwd)" "$*" >> "$HOME/launch.log"\n'
            '     echo "backgrounded · abcd1234 · orchestrator" ;;\n'
            "esac\n"
        )
        claude.chmod(0o755)
        hub = root / "hub with spaces"
        env = {
            **os.environ,
            "HOME": home,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "DOTFILES_AGENT": "claude",
            "AGENT_ORCHESTRATOR_HOME": str(hub),
        }
        env.pop("CLAUDE", None)
        env.pop("AGENT_ORCHESTRATOR_NAME", None)
        return env, hub

    def run_fish(self, env, script):
        return subprocess.run(
            ["fish", "--no-config", "-c", f"source $argv[1]/agent.fish; source $argv[1]/orchestrator.fish; {script}",
             str(FISH_FN.parent)],
            env=env, capture_output=True, text=True, timeout=30,
        )

    def test_claude_starts_a_background_orchestrator_and_attaches(self):
        with tempfile.TemporaryDirectory() as home:
            env, hub = self.fake_claude_home(home)
            result = self.run_fish(env, "orchestrator")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ["attach abcd1234"])
            launch = (Path(home) / "launch.log").read_text().splitlines()
            self.assertEqual(len(launch), 1)
            env_dir, cwd, args = launch[0].split("|")
            self.assertEqual([Path(env_dir).resolve(), Path(cwd).resolve()], [hub.resolve()] * 2)
            self.assertEqual(args, "--bg -n orchestrator --permission-mode auto /agents-orchestrator")

    def test_claude_attaches_to_the_running_background_orchestrator(self):
        sessions = json.dumps([{"name": "orchestrator", "kind": "background", "pid": os.getpid(),
                                "id": "feed0001", "sessionId": "s", "startedAt": 1}])
        with tempfile.TemporaryDirectory() as home:
            env, _ = self.fake_claude_home(home, sessions)
            result = self.run_fish(env, "orchestrator")
            self.assertEqual(result.stdout.splitlines(), ["attach feed0001"])
            self.assertFalse((Path(home) / "launch.log").exists())
            # 動いている間は、端末の窓口を 2 つ目として開かない
            result = self.run_fish(env, "orchestrator --terminal")
            self.assertEqual(result.returncode, 1)
            self.assertIn("feed0001", result.stderr)
            self.assertFalse((Path(home) / "launch.log").exists())

    def run_lazygtd(self, home, env, args, help_text=""):
        lazygtd = Path(home) / "bin" / "lazygtd"
        lazygtd.write_text(
            '#!/bin/sh\n'
            + ('if [ "$1" = --help ]; then exit 1; fi\n' if help_text is None
               else f'if [ "$1" = --help ]; then echo "{help_text}"; exit 0; fi\n')
            + 'printf "lazygtd %s\\n" "$*"\n'
        )
        lazygtd.chmod(0o755)
        fn = ROOT / "configs/fish/functions/lazygtd.fish"
        return subprocess.run(
            ["fish", "--no-config", "-c",
             f"source $argv[1]/agent.fish; source {fn}; lazygtd {args}; sleep 0.1", str(FISH_FN.parent)],
            env=env, capture_output=True, text=True, timeout=30,
        )

    def wait_for(self, path, seconds=10):
        import time
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if path.exists():
                return True
            time.sleep(0.1)
        return False

    def test_opening_the_lazygtd_tui_wakes_the_background_orchestrator(self):
        with tempfile.TemporaryDirectory() as home:
            env, _ = self.fake_claude_home(home)
            result = self.run_lazygtd(home, env, "")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(self.wait_for(Path(home) / "launch.log"))
            self.assertIn("--bg -n orchestrator", (Path(home) / "launch.log").read_text())

    def test_lazygtd_cli_and_other_profiles_do_not_wake_it(self):
        with tempfile.TemporaryDirectory() as home:
            env, _ = self.fake_claude_home(home)
            for args in ("list --json", "--db /tmp/x.sqlite3", "--demo"):
                self.run_lazygtd(home, env, args)
            self.run_lazygtd(home, {**env, "AGENT_ORCHESTRATOR_AUTOSTART": "0"}, "")
            self.run_lazygtd(home, {**env, "DOTFILES_AGENT": "codex"}, "")
            self.assertFalse(self.wait_for(Path(home) / "launch.log", seconds=2))

    def test_lazygtd_tui_gets_only_the_flags_it_knows(self):
        with tempfile.TemporaryDirectory() as home:
            env, _ = self.fake_claude_home(home)
            env = {**env, "AGENT_ORCHESTRATOR_AUTOSTART": "0"}
            hook = Path(home) / ".claude/hooks/lazygtd-approval.py"
            hook.parent.mkdir(parents=True)
            hook.write_text("#!/bin/sh\n")
            hook.chmod(0o755)
            claude = Path(home) / "bin" / "claude"
            both = "--on-approval <P> --watch-agents <P>"
            cases = [
                ("", both, f"lazygtd --on-approval {hook} --watch-agents {claude}"),
                ("--db /tmp/x.sqlite3", both,
                 f"lazygtd --db /tmp/x.sqlite3 --on-approval {hook} --watch-agents {claude}"),
                ("--watch-agents /x/claude", both, f"lazygtd --on-approval {hook} --watch-agents /x/claude"),
                ("", "--on-approval <P>", f"lazygtd --on-approval {hook}"),
                ("", "", "lazygtd "),
                # --help が失敗しても、フラグを足さずに開く
                ("", None, "lazygtd "),
                ("list --json", both, "lazygtd list --json"),
            ]
            for args, help_text, want in cases:
                with self.subTest(args=args, help_text=help_text):
                    result = self.run_lazygtd(home, env, args, help_text)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.splitlines(), [want])

    def test_claude_does_not_open_beside_a_terminal_orchestrator(self):
        sessions = json.dumps([{"name": "orchestrator", "kind": "interactive", "pid": os.getpid(), "sessionId": "t"}])
        with tempfile.TemporaryDirectory() as home:
            env, _ = self.fake_claude_home(home, sessions)
            result = self.run_fish(env, "orchestrator")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("端末の窓口", result.stderr)
            self.assertFalse((Path(home) / "launch.log").exists())

    def test_codex_gets_the_orchestrator_prompt(self):
        out = self.launch("codex")
        self.assertEqual(out[0], "codex")
        prompt = (ROOT / "configs/agent/codex-orchestrator.md").read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual("\n".join(out[1:]), prompt)

    def test_custom_cli_launches_as_is(self):
        self.assertEqual(self.launch("aider"), ["aider"])


if __name__ == "__main__":
    unittest.main()
