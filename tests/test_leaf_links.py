"""leaf の中のリンクをクリックで開く仕組み（leaf-view.py と link-opener/open）のテスト。

実行: python3 -m unittest tests/test_leaf_links.py
"""

import importlib.util
import os
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "configs" / "tmux" / "scripts"
OPENER = SCRIPTS / "link-opener" / "open"
LEAF_VIEW = SCRIPTS / "leaf-view.py"

spec = importlib.util.spec_from_file_location("leaf_view", LEAF_VIEW)
leaf_view = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode, saved = True, sys.dont_write_bytecode
spec.loader.exec_module(leaf_view)
sys.dont_write_bytecode = saved


class TempDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="leaf-links-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def stub(self, name, body):
        path = self.tmp / name
        path.write_text(body)
        path.chmod(0o755)
        return path

    def file(self, name, data=b"x\n"):
        path = self.tmp / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        return str(path)


class PlanTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.current = self.file("note.md")

    def plan(self, target, **kwargs):
        return leaf_view.plan(target, self.current, **kwargs)

    def test_web_url_goes_to_browser(self):
        self.assertEqual(self.plan("https://e.test/a?b#c"), ("system", ["https://e.test/a?b#c"]))

    def test_markdown_opens_in_leaf(self):
        other = self.file("sub/a b.md")
        for target in ["sub/a%20b.md#x", "sub/a b.md", other, f"file://{other}".replace(" ", "%20"),
                       f"file://localhost{other}"]:
            self.assertEqual(self.plan(target), ("leaf", other), target)

    def test_text_opens_in_editor_at_line(self):
        text = self.file("a.rs")
        self.assertEqual(self.plan("a.rs#L12-L20"), ("edit", (text, "12")))
        self.assertEqual(self.plan("./a.rs"), ("edit", (text, None)))

    def test_literal_special_characters_in_name(self):
        text = self.file("a%20#b.txt")
        self.assertEqual(self.plan("a%20#b.txt"), ("edit", (text, None)))

    def test_folder_and_bundle(self):
        (self.tmp / "dir").mkdir()
        (self.tmp / "X.app").mkdir()
        self.assertEqual(self.plan("dir/"), ("system", [f"{self.tmp}/dir"]))
        self.assertEqual(self.plan("X.app", darwin=True), ("system", ["-R", f"{self.tmp}/X.app"]))
        self.assertEqual(self.plan("X.app", darwin=False), ("system", [str(self.tmp)]))

    def test_binary_opens_with_default_app_unless_executable(self):
        image = self.file("a.png", b"\x89PNG\0")
        self.assertEqual(self.plan("a.png"), ("system", [image]))
        os.chmod(image, 0o755)
        self.assertEqual(self.plan("a.png"), ("error", None))

    def test_current_file_is_ignored(self):
        self.assertEqual(self.plan(self.current), ("ignore", None))

    def test_others_are_errors(self):
        for target in ["none.md", "file://other.test/etc/hosts", "javascript:x", "slack://open"]:
            self.assertEqual(self.plan(target), ("error", None), target)


class OpenerTest(TempDirTest):
    def test_opener_is_executable(self):
        # leaf は PATH から open を探して起動するので、実行権が要る。
        for name in ["open", "xdg-open"]:
            self.assertTrue(os.access(OPENER.parent / name, os.X_OK), name)

    def test_call_from_another_process_uses_real_opener(self):
        # leaf から起動したエディタが open を呼んだときなど。LEAF_VIEW_PID が親と違う。
        os.mkfifo(self.tmp / "fifo")
        for name in ["open", "xdg-open"]:
            self.stub(name, f'#!/bin/sh\necho "real {name} $*"\n')
            env = dict(os.environ, PATH=f"{OPENER.parent}:{self.tmp}:/usr/bin:/bin",
                       LEAF_VIEW_PID="1", LEAF_VIEW_FIFO=str(self.tmp / "fifo"))
            out = subprocess.run(["sh", str(OPENER.parent / name), "a b"], env=env, stdout=subprocess.PIPE,
                                 universal_newlines=True, check=True, timeout=10).stdout
            self.assertEqual(out, f"real {name} a b\n")


class ClickRewriterTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.rewriter = leaf_view.ClickRewriter(clock=lambda: self.now)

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

    def test_clicks_are_kept_while_leaf_runs_an_editor(self):
        rewriter = leaf_view.ClickRewriter(enabled=lambda: False)
        self.assertEqual(rewriter.feed(b"\x1b[<0;10;5M"), b"\x1b[<0;10;5M")


class LeafViewPtyTest(TempDirTest):
    """端末の中で leaf-view.py を動かす。偽の leaf は、Ctrl+クリックが届くと文書に書いた宛先を open に渡す。"""

    def test_click_opens_links_and_returns_to_previous_document(self):
        log = self.tmp / "log"
        log.touch()
        leaf = self.stub("leaf", f"""#!{sys.executable}
import os, subprocess, sys, tty
def log(s): open({str(log)!r}, "a").write(s + "\\n")
tty.setraw(0)
path = sys.argv[-1]
log("leaf " + os.path.basename(path))
data = b""
while True:
    data += os.read(0, 100)
    if b"\\x1b[<16;10;5M" in data:
        data = b""
        subprocess.run(["sh", {str(OPENER)!r}, open(path).read().strip()])
    if b"q" in data:
        log("quit " + os.path.basename(path))
        sys.exit(0)
""")
        editor = self.stub("nvim", f'#!/bin/sh\necho "nvim $*" >> "{log}"\n')
        for name in ["open", "xdg-open"]:
            self.stub(name, f'#!/bin/sh\necho "browser $*" >> "{log}"\n')
        self.file("a.md", b"sub/b.md\n")
        self.file("sub/b.md", b"../c.txt#L3\n")
        text = self.file("c.txt")
        web = self.file("web.md", b"https://e.test/\n")
        click = b"\x1b[<0;10;5M"

        self.assertEqual(self.drive(log, leaf, editor, web, [
            (click, ["leaf web.md"]), (b"q", ["browser https://e.test/"])]), 0)
        log.write_text("")
        self.assertEqual(self.drive(log, leaf, editor, self.tmp / "a.md", [
            (click, ["leaf a.md"]),
            (click, ["leaf b.md"]),
            (b"q", [f"nvim +3 -- {text}", "leaf b.md"]),
            (b"q", ["quit b.md", "leaf a.md"]),
        ]), 0)
        self.assertEqual(log.read_text().splitlines()[-1], "quit a.md")

    def drive(self, log, leaf, editor, path, steps):
        """steps は (送る入力, 送る前に log に増えるのを待つ行)。終了コードを返す。"""
        pid, fd = pty.fork()
        if pid == 0:
            os.environ["PATH"] = f"{self.tmp}:{os.environ['PATH']}"
            os.execv(sys.executable, [sys.executable, str(LEAF_VIEW), "--editor", str(editor), "--",
                                      str(leaf), str(path)])
        self.addCleanup(os.close, fd)
        seen = 0
        for data, expected in steps:
            self.pump(fd, lambda: len(log.read_text().splitlines()) >= seen + len(expected))
            self.assertEqual(log.read_text().splitlines()[seen:], expected)
            seen += len(expected)
            # 同じ場所のダブルクリックとみなされないように間を空ける。
            time.sleep(0.5)
            os.write(fd, data)
        self.pump(fd, lambda: False)
        return os.WEXITSTATUS(os.waitpid(pid, 0)[1])

    def pump(self, fd, done):
        deadline = time.time() + 10
        while not done():
            self.assertLess(time.time(), deadline, "時間切れ")
            if select.select([fd], [], [], 0.05)[0]:
                try:
                    if not os.read(fd, 4096):
                        return
                except OSError:
                    return


if __name__ == "__main__":
    unittest.main()
