#!/usr/bin/env python3
"""hub v2 の項目（GTD の 1 件 1 ファイル）を読むだけのスクリプト。

hub の項目は lazygtd に移した（2026-11-30）。窓口と worker は lazygtd の CLI で項目を扱い、
ここは移さなかった項目（済んだものなど）を読むための保存の口だけを残す。書き込みのコマンドは無い。

項目は ${GTD_HOME:-${AGENT_ORCHESTRATOR_HOME:-~/hub}/gtd}/items/<id>.md に、frontmatter 付きの
Markdown で置いてある。成果物は items/<id>/ にある。

Usage:
  gtd.py show <id> [--json]      1 件を出す（--json なら JSON）
  gtd.py json                    全項目と件数を JSON で出す（lazygtd に足すときの移行の手順が読む）

見つからないなどは終了コード 1、形の誤りは 2。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

KEYS = ("id", "title", "list", "project", "actor", "worker", "due", "since", "done", "who",
        "follow_up", "then", "watch", "outcome", "short", "steps", "links", "from", "source",
        "asked", "answered", "read")
LIST_KEYS = ("watch", "steps", "links")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):(?:[ \t]+(.*?))?[ \t]*$")

EXIT_NOT_FOUND = 1
EXIT_INVALID = 2


class GtdError(Exception):
    code = EXIT_NOT_FOUND


class Invalid(GtdError):
    code = EXIT_INVALID


def root() -> Path:
    env = os.environ.get("GTD_HOME")
    if env:
        return Path(env)
    hub = os.environ.get("AGENT_ORCHESTRATOR_HOME")
    return (Path(hub) if hub else Path.home() / "hub") / "gtd"


def items_dir(r: Path | None = None) -> Path:
    return (r or root()) / "items"


def today() -> dt.date:
    env = os.environ.get("GTD_TODAY")
    return dt.date.fromisoformat(env) if env else dt.date.today()


# ---------------------------------------------------------------- frontmatter


def _scalar(raw: str) -> str | None:
    raw = raw.strip()
    if not raw:
        return None
    if raw.startswith('"'):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise Invalid(f"引用符が閉じていない: {raw}")
    if raw.startswith("'"):
        if not raw.endswith("'") or len(raw) < 2:
            raise Invalid(f"引用符が閉じていない: {raw}")
        return raw[1:-1].replace("''", "'")
    # 値のあとの「 # …」は注釈。
    raw = re.sub(r"[ \t]+#.*$", "", raw).strip()
    return raw or None


def _inline_list(raw: str) -> list[str]:
    inner = raw.strip()[1:-1]
    return [v for v in (_scalar(p) for p in inner.split(",")) if v]


def parse_frontmatter(lines: list[str]) -> dict:
    fm: dict = {}
    cur: str | None = None
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^\s+-\s+(.*)$", line) or re.match(r"^\s*-\s*$", line)
        if m and line.startswith((" ", "\t", "-")):
            if cur is None:
                raise Invalid(f"frontmatter の {n} 行目: キーの無いリストの行")
            value = _scalar(m.group(1)) if m.groups() else None
            if not isinstance(fm.get(cur), list):
                fm[cur] = []
            if value:
                fm[cur].append(value)
            continue
        m = KEY_RE.match(line)
        if not m:
            raise Invalid(f"frontmatter の {n} 行目を読めない: {line}")
        key, raw = m.group(1), m.group(2) or ""
        if key in fm:
            raise Invalid(f"frontmatter のキー {key} が 2 つある")
        cur = key
        if raw.startswith("[") and raw.rstrip().endswith("]"):
            fm[key] = _inline_list(raw)
        else:
            fm[key] = _scalar(raw)
    for key in LIST_KEYS:
        if key in fm and not isinstance(fm[key], list):
            fm[key] = [fm[key]] if fm[key] else []
    return fm


def _quote(value: str) -> str:
    if (not value or value != value.strip() or value[0] in "[]{}\"'#&*!|>%@`-?:,"
            or ": " in value or re.search(r"\s#", value) or value.endswith(":")
            or any(c.isspace() and c != " " for c in value)
            or value.lower() in ("null", "true", "false", "yes", "no", "~")):
        return json.dumps(value, ensure_ascii=False)
    return value


def dump_frontmatter(fm: dict) -> str:
    order = [k for k in KEYS if k in fm] + [k for k in fm if k not in KEYS]
    out = ["---"]
    for key in order:
        value = fm[key]
        if value is None or value == [] or value == "":
            continue
        if isinstance(value, list):
            out.append(f"{key}:")
            out.extend(f"  - {_quote(str(v))}" for v in value)
        else:
            out.append(f"{key}: {_quote(str(value))}")
    out.append("---")
    return "\n".join(out) + "\n"


def split_doc(text: str) -> tuple[list[str] | None, str]:
    """(frontmatter の行, 本文)。frontmatter が無ければ (None, text)。"""
    if not text.startswith("---\n") and text.rstrip("\n") != "---":
        return None, text
    lines = text.split("\n")
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            return lines[1:i], "\n".join(lines[i + 1:])
    raise Invalid("frontmatter の終わりの --- が無い")


# ---------------------------------------------------------------- 項目


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


@dataclass
class Item:
    path: Path
    fm: dict
    body: str
    hash: str = ""

    @property
    def id(self) -> str:
        return self.fm.get("id") or self.path.stem

    def get(self, key: str):
        value = self.fm.get(key)
        if key in LIST_KEYS:
            return list(value or [])
        return value

    def dump(self) -> str:
        return dump_frontmatter(self.fm) + self.body

    def to_json(self) -> dict:
        out = {k: self.get(k) for k in KEYS}
        out["id"] = self.id
        for k, v in self.fm.items():
            if k not in out:
                out[k] = v
        out.update(body=self.body, hash=self.hash, path=str(self.path), deliverables=deliverables(self))
        return out


def read_item(path: Path) -> Item:
    data = path.read_bytes()
    lines, body = split_doc(data.decode("utf-8"))
    if lines is None:
        raise Invalid(f"{path.name}: frontmatter が無い")
    return Item(path, parse_frontmatter(lines), body, file_hash(data))


def item_path(item_id: str, r: Path | None = None) -> Path:
    if not ID_RE.match(item_id or ""):
        raise Invalid(f"id の形が違う: {item_id}")
    return items_dir(r) / f"{item_id}.md"


def load(item_id: str, r: Path | None = None) -> Item:
    path = item_path(item_id, r)
    if not path.exists():
        raise GtdError(f"項目が無い: {item_id}")
    return read_item(path)


def load_all(r: Path | None = None) -> tuple[list[Item], list[tuple[Path, str]]]:
    d = items_dir(r)
    items, broken = [], []
    if not d.is_dir():
        return items, broken
    for p in sorted(d.glob("*.md")):
        try:
            items.append(read_item(p))
        except (GtdError, UnicodeDecodeError, OSError) as e:
            broken.append((p, str(e)))
    return items, broken


def deliverables(item: Item) -> list[str]:
    d = item.path.with_suffix("")
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.rglob("*")):
        rel = p.relative_to(d)
        if p.is_file() and not p.is_symlink() and not any(part.startswith(".") for part in rel.parts):
            out.append(str(rel))
    # report.md を先に。
    return sorted(out, key=lambda s: (s != "report.md", s))


def mine_reason(it: Item, t: dt.date) -> str | None:
    lst = it.get("list")
    if lst == "next" and it.get("actor") == "me" and it.get("worker"):
        return "handback"
    if lst == "waiting" and it.get("follow_up") and it.get("follow_up") <= t.isoformat():
        return "follow_up"
    if lst in ("next", "waiting") and it.get("due") and it.get("due") <= t.isoformat():
        return "due"
    return None


def state_json(r: Path) -> dict:
    t = today()
    items, broken = load_all(r)
    out = []
    for it in items:
        j = it.to_json()
        j["mine"] = mine_reason(it, t)
        out.append(j)
    counts = {"mine": sum(1 for j in out if j["mine"])}
    for name in ("inbox", "next", "project", "waiting", "someday", "reference", "planned", "done"):
        counts[name] = sum(1 for j in out if j["list"] == name)
    return {"today": t.isoformat(), "root": str(r), "items": out, "counts": counts,
            "broken": [{"path": str(p), "error": e} for p, e in broken]}


def main(argv: list[str]) -> int:
    args = list(argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd = args.pop(0)
    r = root()
    try:
        if cmd == "show":
            as_json = "--json" in args
            args = [a for a in args if a != "--json"]
            item = load(args[0], r)
            if as_json:
                print(json.dumps(item.to_json(), ensure_ascii=False))
            else:
                sys.stdout.write(item.dump())
        elif cmd == "json":
            print(json.dumps(state_json(r), ensure_ascii=False))
        else:
            raise Invalid(f"知らないコマンド: {cmd}。項目は lazygtd に移した。書き込みは lazygtd の CLI で行う（gtd.py --help）")
    except IndexError:
        print(f"gtd.py {cmd}: 引数が足りない（gtd.py --help）", file=sys.stderr)
        return EXIT_INVALID
    except GtdError as e:
        print(f"gtd.py {cmd}: {e}", file=sys.stderr)
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
