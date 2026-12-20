"""agents-orchestrator スキルの gtd.py（hub v2 の項目を読むだけの口）のテスト。

実行: python3 -m unittest configs/claude/tests/test_gtd.py

一時ディレクトリを GTD_HOME にし、作りものの項目を置いて読む。
"""

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "agents-orchestrator" / "scripts" / "gtd.py"

spec = importlib.util.spec_from_file_location("gtd", SCRIPT)
gtd = importlib.util.module_from_spec(spec)
sys.modules["gtd"] = gtd  # dataclass が自分のモジュールを引くため
spec.loader.exec_module(gtd)

ITEM = """---
id: 20261120-a3f2
title: "サンプル: データを 1 か所にまとめる"
list: next
actor: me
worker: research-sample
due: 2026-11-28
links:
  - https://example.com/x
---
本文
"""

WAITING = """---
id: 20261121-b001
title: 返事を待つ
list: waiting
follow_up: 2026-11-20
---
"""


class GtdReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "gtd"
        items = self.root / "items"
        items.mkdir(parents=True)
        (items / "20261120-a3f2.md").write_text(ITEM, encoding="utf-8")
        (items / "20261121-b001.md").write_text(WAITING, encoding="utf-8")
        (items / "broken.md").write_text("frontmatter なし\n", encoding="utf-8")
        deliverables = items / "20261120-a3f2"
        deliverables.mkdir()
        (deliverables / "notes.md").write_text("x", encoding="utf-8")
        (deliverables / "report.md").write_text("x", encoding="utf-8")
        (deliverables / ".hidden").write_text("x", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"GTD_HOME": str(self.root), "GTD_TODAY": "2026-11-25"})
        env.start()
        self.addCleanup(env.stop)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = gtd.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_json_lists_items_counts_and_broken_files(self):
        code, out, _ = self.run_main("json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["today"], "2026-11-25")
        self.assertEqual(data["counts"]["next"], 1)
        self.assertEqual(data["counts"]["waiting"], 1)
        self.assertEqual(data["counts"]["mine"], 2)
        by_id = {it["id"]: it for it in data["items"]}
        self.assertEqual(by_id["20261120-a3f2"]["title"], "サンプル: データを 1 か所にまとめる")
        self.assertEqual(by_id["20261120-a3f2"]["mine"], "handback")
        self.assertEqual(by_id["20261121-b001"]["mine"], "follow_up")
        self.assertEqual(by_id["20261120-a3f2"]["deliverables"], ["report.md", "notes.md"])
        self.assertEqual(by_id["20261120-a3f2"]["links"], ["https://example.com/x"])
        self.assertEqual(len(data["broken"]), 1)

    def test_show_prints_the_file_as_it_is(self):
        code, out, _ = self.run_main("show", "20261120-a3f2")
        self.assertEqual(code, 0)
        self.assertIn("title: \"サンプル: データを 1 か所にまとめる\"", out)
        self.assertTrue(out.endswith("本文\n"))

    def test_show_json(self):
        code, out, _ = self.run_main("show", "20261121-b001", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["list"], "waiting")

    def test_missing_item(self):
        code, _, err = self.run_main("show", "20261199-0000")
        self.assertEqual(code, gtd.EXIT_NOT_FOUND)
        self.assertIn("項目が無い", err)

    def test_writes_are_gone(self):
        for cmd in ("add", "move", "done", "set", "reply", "say", "lint", "record", "cases"):
            code, _, err = self.run_main(cmd, "x")
            self.assertEqual(code, gtd.EXIT_INVALID, cmd)
            self.assertIn("lazygtd", err)

    def test_reads_do_not_change_the_folder(self):
        before = sorted(p.relative_to(self.root) for p in self.root.rglob("*"))
        self.run_main("json")
        self.run_main("show", "20261120-a3f2")
        self.assertEqual(sorted(p.relative_to(self.root) for p in self.root.rglob("*")), before)


if __name__ == "__main__":
    unittest.main()
