"""configs/tmux/scripts/open-link.sh のテスト。

実行: python3 -m unittest tests/test_open_link.py

tmux・open・xdg-open・uname（と leaf）は PATH の先頭に置いた偽物に差し替え、呼ばれたら引数を記録する。
"""

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

OPEN_LINK = Path(__file__).resolve().parents[1] / "configs" / "tmux" / "scripts" / "open-link.sh"


class OpenLinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="open-link-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        for name in ["tmux", "open", "xdg-open"]:
            self.stub(name, f'printf "%s\\n" "{name} $*" >> "{self.log}"')
        self.stub("uname", "echo Darwin")

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run_open_link(self, url, path=None, home=None):
        env = dict(os.environ, PATH=path or f"{self.bin}:{os.environ['PATH']}")
        if home is not None:
            env["HOME"] = str(home)
        subprocess.run(["bash", str(OPEN_LINK), "client0", url], env=env, check=True)

    def calls(self, wait=False):
        # xdg-open はバックグラウンドで呼ばれるので、wait のときは記録されるまで待つ。
        for _ in range(50 if wait else 1):
            if self.log.exists() and self.log.read_text():
                break
            time.sleep(0.1)
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_directory_opens_in_finder(self):
        folder = self.tmp / "my dir"
        folder.mkdir()
        self.run_open_link("file://" + str(folder).replace(" ", "%20"))
        self.assertEqual(self.calls(), [f"open {folder}"])

    def test_directory_on_linux_uses_xdg_open(self):
        self.stub("uname", "echo Linux")
        folder = self.tmp / "d"
        folder.mkdir()
        self.run_open_link(f"file://{folder}")
        self.assertEqual(self.calls(wait=True), [f"xdg-open {folder}"])

    def popup_call(self):
        # popup の中の leaf から開いたときのために、先に今の popup を閉じてから開く。
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], "tmux display-popup -C -c client0")
        self.assertTrue(calls[1].startswith("tmux display-popup "), calls[1])
        self.assertIn(f"-d {self.tmp}", calls[1])
        return calls[1]

    def test_text_file_opens_in_popup_nvim(self):
        text = self.tmp / "note.txt"
        text.write_text("hello\n")
        self.run_open_link(f"file://{text}#L3")
        call = self.popup_call()
        self.assertTrue(call.endswith(f"nvim +3 -- {text}"), call)

    def test_markdown_opens_in_popup_leaf(self):
        self.stub("leaf", "exit 0")
        text = self.tmp / "my note.md"
        text.write_text("# hello\n")
        self.run_open_link("file://" + str(text).replace(" ", "%20") + "#L3")
        call = self.popup_call()
        self.assertTrue(call.endswith(f"leaf --watch -- {text}"), call)
        # leaf の中のリンクを open-link.sh へ回す: 開く先のクライアント、表示中のファイル、open の代わり。
        scripts = OPEN_LINK.parent.resolve()
        self.assertIn("-e OPEN_LINK_CLIENT=client0", call)
        self.assertIn(f"-e OPEN_LINK_CURRENT={text}", call)
        self.assertIn(f"-e PATH={scripts}/link-opener:", call)
        # 普通のクリックを Ctrl+クリックに変える leaf-click.py で包む。
        self.assertIn(f"{scripts}/leaf-click.py ", call)

    def test_markdown_without_leaf_falls_back_to_nvim(self):
        # PATH から leaf を外す。偽物の bin と、tmux などが要る標準のディレクトリだけにする。
        # HOME も空のディレクトリにし、~/.local/bin/mise 経由で leaf が見つからないようにする。
        text = self.tmp / "note.md"
        text.write_text("# hello\n")
        home = self.tmp / "home"
        home.mkdir()
        self.run_open_link(f"file://{text}#L3", path=f"{self.bin}:/usr/bin:/bin", home=home)
        call = self.popup_call()
        self.assertTrue(call.endswith(f"nvim +3 -- {text}"), call)

    def test_binary_file_opens_with_system_opener(self):
        image = self.tmp / "a.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\xff\x00")
        self.run_open_link(f"file://{image}")
        self.assertEqual(self.calls(), [f"open {image}"])


if __name__ == "__main__":
    unittest.main()
