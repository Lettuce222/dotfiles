"""gh-wrapper-env.py のテスト。

実行: python3 -m unittest configs/claude/tests/test_gh_wrapper_env.py

hook をサブプロセスで呼ぶ。fish は PATH に置いた偽物を使い、本物の設定は読まない。
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "gh-wrapper-env.py"


def make_exe(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class GhWrapperEnvTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.wrapper = self.tmp / "wrapper"
        self.wrapper.mkdir()
        make_exe(self.wrapper / "gh", "#!/bin/sh\necho wrapper\n")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.env_file = self.tmp / "env.sh"
        self.env_file.write_text("")

    def tearDown(self):
        subprocess.run(["rm", "-rf", str(self.tmp)], check=False)

    def run_hook(self, extra_env=None, fish_value=None):
        if fish_value is not None:
            make_exe(self.bin / "fish", f"#!/bin/sh\nprintf '%s' '{fish_value}'\n")
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.tmp), "CLAUDE_ENV_FILE": str(self.env_file)}
        env.update(extra_env or {})
        return subprocess.run(
            [sys.executable, str(HOOK)],
            input=json.dumps({"hook_event_name": "SessionStart", "source": "startup"}),
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def resolved_gh(self):
        """env file を読んだ sh で、mise の gh より前にラッパーが見つかるか。"""
        mise = self.tmp / "mise"
        mise.mkdir()
        make_exe(mise / "gh", "#!/bin/sh\necho mise\n")
        script = f". {self.env_file}; gh"
        res = subprocess.run(
            ["/bin/sh", "-c", script], capture_output=True, text=True, env={"PATH": f"{mise}:/usr/bin:/bin"}, check=False
        )
        return res.stdout.strip()

    def test_env_var_puts_wrapper_first(self):
        r = self.run_hook({"AGENT_GH_WRAPPER_DIR": str(self.wrapper)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"export AGENT_GH_WRAPPER_DIR={self.wrapper}", self.env_file.read_text())
        self.assertEqual(self.resolved_gh(), "wrapper")

    def test_falls_back_to_fish_config(self):
        r = self.run_hook(fish_value=str(self.wrapper))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.resolved_gh(), "wrapper")

    def test_tilde_is_expanded(self):
        r = self.run_hook({"AGENT_GH_WRAPPER_DIR": "~/wrapper"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(self.wrapper), self.env_file.read_text())

    def test_path_with_space_is_quoted(self):
        spaced = self.tmp / "my wrapper"
        spaced.mkdir()
        make_exe(spaced / "gh", "#!/bin/sh\necho spaced\n")
        self.run_hook({"AGENT_GH_WRAPPER_DIR": str(spaced)})
        self.assertEqual(self.resolved_gh(), "spaced")

    def test_nothing_written_without_value(self):
        r = self.run_hook(fish_value="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.env_file.read_text(), "")

    def test_nothing_written_when_wrapper_missing(self):
        os.remove(self.wrapper / "gh")
        r = self.run_hook({"AGENT_GH_WRAPPER_DIR": str(self.wrapper)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.env_file.read_text(), "")

    def test_without_env_file_does_nothing(self):
        r = self.run_hook({"AGENT_GH_WRAPPER_DIR": str(self.wrapper), "CLAUDE_ENV_FILE": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.env_file.read_text(), "")


if __name__ == "__main__":
    unittest.main()
