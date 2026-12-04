"""popup の leaf のリンクを開く仕組みのテスト。

- configs/tmux/scripts/link-opener/open: leaf が呼ぶ open の代わり。宛先を URL にして open-link.sh へ回す。
- configs/tmux/scripts/leaf-click.py: 普通の左クリックを Ctrl+左クリックに変えて leaf に渡す。

実行: python3 -m unittest tests/test_leaf_links.py
"""

import importlib.util
import os
import pty
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "configs" / "tmux" / "scripts"
OPENER = SCRIPTS / "link-opener" / "open"
LEAF_CLICK = SCRIPTS / "leaf-click.py"


def load_leaf_click():
    spec = importlib.util.spec_from_file_location("leaf_click", LEAF_CLICK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OpenerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="link-opener-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        for name in ["tmux", "open"]:
            stub = self.bin / name
            stub.write_text(f'#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done > "{self.log}"\n')
            stub.chmod(0o755)
        self.cwd = self.tmp / "notes"
        self.cwd.mkdir()

    def run_opener(self, target, client="client0", current=None, name="open"):
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", HOME=str(self.tmp))
        env.pop("OPEN_LINK_CLIENT", None)
        env.pop("OPEN_LINK_CURRENT", None)
        if client:
            env["OPEN_LINK_CLIENT"] = client
        if current:
            env["OPEN_LINK_CURRENT"] = current
        script = OPENER.parent / name
        subprocess.run(["sh", str(script), target], env=env, cwd=self.cwd, check=True)
        return self.log.read_text().splitlines() if self.log.exists() else []

    def run_shell_url(self, target, **kwargs):
        """tmux run-shell に渡したコマンドを分解し、open-link.sh に渡した URL を返す。"""
        args = self.run_opener(target, **kwargs)
        self.assertEqual(args[:2], ["run-shell", "-b"])
        bash, script, client, url = shlex.split(args[2])
        self.assertEqual(bash, "bash")
        self.assertEqual(Path(script).resolve(), (SCRIPTS / "open-link.sh").resolve())
        self.assertEqual(client, "client0")
        return url

    def test_web_url_is_passed_as_is(self):
        self.assertEqual(self.run_shell_url("https://example.com/a?b=c#d"), "https://example.com/a?b=c#d")

    def test_file_url_is_passed_as_is(self):
        self.assertEqual(self.run_shell_url("file:///tmp/a%20b.md#L3"), "file:///tmp/a%20b.md#L3")

    def test_relative_path_is_resolved_from_leaf_directory(self):
        url = self.run_shell_url("sub/it's.md#L2")
        self.assertEqual(url, f"file://{self.cwd.resolve()}/sub/it's.md#L2")

    def test_absolute_and_home_paths(self):
        self.assertEqual(self.run_shell_url("/etc/hosts"), "file:///etc/hosts")
        self.assertEqual(self.run_shell_url("~/x.md"), f"file://{self.tmp}/x.md")

    def test_windows_like_drive_is_not_a_scheme(self):
        # スキームに使えない文字を含むものはパスとして扱う。
        self.assertEqual(self.run_shell_url("a b:c.md"), f"file://{self.cwd.resolve()}/a b:c.md")

    def test_current_file_is_ignored(self):
        # leaf は #見出し のリンクで表示中のファイルを開こうとする。開き直さない。
        self.assertEqual(self.run_opener("/n/a.md", current="/n/a.md"), [])

    def test_without_client_falls_back_to_real_open(self):
        self.assertEqual(self.run_opener("https://example.com", client=None), ["https://example.com"])

    def test_xdg_open_name_works_too(self):
        stub = self.bin / "xdg-open"
        stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "xdg $*" > "{self.log}"\n')
        stub.chmod(0o755)
        self.assertEqual(self.run_opener("https://e.test", client=None, name="xdg-open"), ["xdg https://e.test"])


class ClickRewriterTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.rewriter = load_leaf_click().ClickRewriter(clock=lambda: self.now)

    def test_plain_left_press_becomes_ctrl_press(self):
        self.assertEqual(self.rewriter.feed(b"\x1b[<0;10;5M"), b"\x1b[<16;10;5M")

    def test_release_drag_wheel_and_other_buttons_are_kept(self):
        for seq in [b"\x1b[<0;10;5m", b"\x1b[<32;10;5M", b"\x1b[<64;1;1M", b"\x1b[<2;1;1M", b"\x1b[<8;1;1M"]:
            self.assertEqual(self.rewriter.feed(seq), seq)

    def test_second_press_of_double_click_is_kept(self):
        self.assertEqual(self.rewriter.feed(b"\x1b[<0;3;4M"), b"\x1b[<16;3;4M")
        self.now += 0.2
        self.assertEqual(self.rewriter.feed(b"\x1b[<0;3;4M"), b"\x1b[<0;3;4M")
        self.now += 1.0
        self.assertEqual(self.rewriter.feed(b"\x1b[<0;3;4M"), b"\x1b[<16;3;4M")

    def test_split_sequence_is_joined(self):
        self.assertEqual(self.rewriter.feed(b"ab\x1b[<0;1"), b"ab")
        self.assertEqual(self.rewriter.feed(b"2;7Mcd"), b"\x1b[<16;12;7Mcd")

    def test_lone_escape_is_flushed(self):
        self.assertEqual(self.rewriter.feed(b"\x1b"), b"")
        self.assertEqual(self.rewriter.flush(), b"\x1b")

    def test_keys_pass_through(self):
        self.assertEqual(self.rewriter.feed(b"q\x1b[A\x1bx"), b"q\x1b[A\x1bx")


class LeafClickPtyTest(unittest.TestCase):
    """leaf-click.py を端末の中で動かし、子に届いたバイト列を確かめる。"""

    def test_child_receives_ctrl_click_and_exit_code(self):
        tmp = Path(tempfile.mkdtemp(prefix="leaf-click-"))
        self.addCleanup(shutil.rmtree, tmp)
        out = tmp / "got"
        child = (
            "import os, sys, tty; tty.setraw(0); data = b''\n"
            "while not data.endswith(b'q'): data += os.read(0, 100)\n"
            f"open({str(out)!r}, 'wb').write(data); sys.exit(3)\n"
        )
        pid, fd = pty.fork()
        if pid == 0:
            os.execv(sys.executable, [sys.executable, str(LEAF_CLICK), sys.executable, "-c", child])
        time.sleep(0.5)
        os.write(fd, b"\x1b[<0;10;5M\x1b[<0;10;5mq")
        deadline = time.time() + 5
        while time.time() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.1)
            if ready:
                try:
                    os.read(fd, 1024)
                except OSError:
                    break
        _, status = os.waitpid(pid, 0)
        os.close(fd)
        self.assertEqual(os.waitstatus_to_exitcode(status), 3)
        self.assertEqual(out.read_bytes(), b"\x1b[<16;10;5M\x1b[<0;10;5mq")


if __name__ == "__main__":
    unittest.main()
