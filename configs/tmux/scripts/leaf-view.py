#!/usr/bin/env python3
"""Markdown を leaf で開き、中のリンクを普通のクリックで開けるようにする。tmux の中でも外でも動く。

usage: leaf-view.py [--editor <program>] [--] <leaf> <file>

leaf はリンクを Ctrl+クリックで open（Linux は xdg-open）に渡すだけで、動きを変える設定が無い。
- leaf を pty の中で動かし、普通の左クリックを Ctrl+左クリックに変えて渡す。
  ダブルクリックの 2 回目は変えない（leaf の単語のコピーを残す）。
- PATH の先頭に link-opener/ を置く。leaf が呼んだ open は、宛先を FIFO でここへ送る。

開き方は lazygtd の src/links.rs にそろえる。
- http(s): ブラウザ
- Markdown: 同じ画面の leaf。ほかのテキスト: 同じ画面のエディタ（既定は nvim）。閉じると元の文書に戻る
- フォルダ: Finder。.app のように拡張子のあるフォルダは、起動せずに Finder で見せる
- テキストでないファイル: 既定のアプリ。実行できるものは開かない
- 開けないリンクではベルを鳴らす。表示中のファイルへのリンク（#見出し）では何もしない
"""

import argparse
import errno
import fcntl
import os
import pty
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import termios
import time
import tty
from urllib.parse import unquote

OPENER_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "link-opener")
# leaf を途中で止めたとき、leaf が端末に設定したもの（マウス、alt screen、カーソル）を戻す。
RESET = b"\x1b[?1006l\x1b[?1015l\x1b[?1003l\x1b[?1002l\x1b[?1000l\x1b[?1049l\x1b[?25h"

CTRL = 16
DOUBLE_CLICK_SECONDS = 0.4
# 読み終わっていない SGR のマウスの列を、続きが来るまで待つ時間。単独の Esc を遅らせすぎないように短くする。
PENDING_SECONDS = 0.05

SGR_MOUSE = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
# 末尾が SGR のマウスの列の途中かもしれないとき、その部分に一致する。
SGR_PREFIX = re.compile(rb"\x1b(\[(<(\d+(;(\d+(;\d*)?)?)?)?)?)?\Z")


class ClickRewriter:
    """入力のバイト列から SGR のマウスの列を探し、普通の左ボタンの押下を Ctrl 付きに変える。"""

    def __init__(self, clock=time.monotonic, enabled=lambda: True):
        self.clock = clock
        self.enabled = enabled  # 偽を返す間は変えない（leaf がエディタを起動している間）
        self.pending = b""
        self.last_press = None  # (x, y, 時刻)

    def feed(self, data):
        """変えたバイト列を返す。途中で切れた列は次の feed か flush まで持つ。"""
        data = self.pending + data
        self.pending = b""
        tail = SGR_PREFIX.search(data)
        if tail and not SGR_MOUSE.match(data, tail.start()):
            self.pending = data[tail.start():]
            data = data[: tail.start()]
        return SGR_MOUSE.sub(self._rewrite, data)

    def flush(self):
        data, self.pending = self.pending, b""
        return data

    def _rewrite(self, match):
        button, x, y, final = match.groups()
        if button != b"0" or final != b"M":
            return match.group(0)
        now = self.clock()
        last, self.last_press = self.last_press, (x, y, now)
        if last and last[:2] == (x, y) and now - last[2] < DOUBLE_CLICK_SECONDS:
            return match.group(0)
        if not self.enabled():
            return match.group(0)
        return b"\x1b[<%d;%s;%sM" % (CTRL, x, y)


def copy_winsize(src_fd, dst_fd):
    try:
        size = fcntl.ioctl(src_fd, termios.TIOCGWINSZ, b"\0" * 8)
        fcntl.ioctl(dst_fd, termios.TIOCSWINSZ, size)
    except OSError:
        pass


def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]


def is_text(path):
    """先頭 8 KiB が NUL の無い UTF-8 なら真。空のファイルもテキスト。"""
    try:
        with open(path, "rb") as f:
            data = f.read(8192)
    except OSError:
        return False
    if b"\0" in data:
        return False
    try:
        data.decode()
    except UnicodeDecodeError as e:
        # 8 KiB の境目で切れた文字はテキストとみなす。
        return e.reason == "unexpected end of data"
    return True


def resolve(target, base):
    """リンクの宛先を (パス, 行) にする。ファイルのリンクでないか、ファイルが無ければ None。"""
    if target.lower().startswith("file://"):
        host, slash, rest = target[len("file://"):].partition("/")
        name = socket.gethostname()
        if not slash or host.lower() not in ("", "localhost", name.lower(), name.split(".")[0].lower()):
            return None
        target = "/" + rest
    elif os.path.exists(os.path.join(base, os.path.expanduser(target))):
        # 名前に % や # を含むファイルは、書かれたとおりのパスを先に見る。
        return os.path.join(base, os.path.expanduser(target)), None
    path, _, fragment = target.partition("#")
    path = os.path.join(base, os.path.expanduser(unquote(path.partition("?")[0])))
    line = re.match(r"L(\d+)", fragment)
    if "\0" in path or not os.path.exists(path):
        return None
    return path, line and line.group(1)


def plan(target, current, darwin=sys.platform == "darwin"):
    """(種類, 値) を返す。種類は system（opener の引数）、leaf、edit（パスと行）、ignore、error。"""
    if re.match(r"https?://", target, re.I):
        return "system", [target]
    found = resolve(target, os.path.dirname(current))
    if not found:
        return "error", None
    path, line = os.path.normpath(found[0]), found[1]
    if os.path.isdir(path):
        if os.path.splitext(path)[1]:
            return "system", ["-R", path] if darwin else [os.path.dirname(path)]
        return "system", [path]
    if os.path.samefile(path, current):
        return "ignore", None
    if not os.path.isfile(path):
        return "error", None
    if not is_text(path):
        return ("error", None) if os.access(path, os.X_OK) else ("system", [path])
    if path.lower().endswith((".md", ".markdown")):
        return "leaf", path
    return "edit", (path, line)


def has_running_child(pid):
    """pid に動いている子（leaf が起動したエディタ）があれば真。終わった子は数えない。"""
    out = subprocess.run(["ps", "-axo", "ppid=,stat="], stdout=subprocess.PIPE, universal_newlines=True).stdout
    rows = (line.split() for line in out.splitlines())
    return any(len(r) == 2 and r[0] == str(pid) and not r[1].startswith("Z") for r in rows)


class Viewer:
    def __init__(self, leaf, editor, fifo_path):
        self.leaf = leaf
        self.editor = editor
        self.fifo_path = fifo_path
        # 読み書きで開くと、書き手がいなくても EOF にならない。
        self.fifo = os.open(fifo_path, os.O_RDWR | os.O_NONBLOCK)
        self.stdin, self.stdout = sys.stdin.fileno(), sys.stdout.fileno()

    def request(self, current):
        """leaf の open が送った宛先を開く。同じ画面で開くものがあれば、その計画を返す。"""
        for target in os.read(self.fifo, 65536).decode(errors="replace").splitlines():
            kind, value = plan(target, current)
            if kind in ("leaf", "edit"):
                return kind, value
            if kind == "error":
                write_all(self.stdout, b"\a")
            elif kind == "system":
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                try:
                    subprocess.Popen([opener] + value, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    write_all(self.stdout, b"\a")
        return None

    def run_leaf(self, path):
        """leaf で path を開く。(終了コード, 次に開く計画) を返す。"""
        pid, master = pty.fork()
        if pid == 0:
            try:
                os.chdir(os.path.dirname(path))
                os.environ["PATH"] = OPENER_DIR + os.pathsep + os.environ.get("PATH", os.defpath)
                os.environ["LEAF_VIEW_FIFO"] = self.fifo_path
                os.environ["LEAF_VIEW_PID"] = str(os.getpid())
                os.execvp(self.leaf, [self.leaf, "--watch", "--", path])
            except OSError as e:
                os.write(2, "leaf-view.py: {}: {}\r\n".format(self.leaf, e.strerror).encode())
            finally:
                os._exit(127)

        saved = termios.tcgetattr(self.stdin) if os.isatty(self.stdin) else None
        if saved:
            copy_winsize(self.stdin, master)
            # pty の大きさを変えると leaf に SIGWINCH が届く。
            signal.signal(signal.SIGWINCH, lambda *_: copy_winsize(self.stdin, master))
            tty.setraw(self.stdin)
        following = None
        try:
            following = self.relay(pid, master, path)
        finally:
            signal.signal(signal.SIGWINCH, signal.SIG_DFL)
            if following:
                os.kill(pid, signal.SIGKILL)
                write_all(self.stdout, RESET)
            if saved:
                termios.tcsetattr(self.stdin, termios.TCSAFLUSH, saved)
            os.close(master)
        status = os.waitpid(pid, 0)[1]
        return os.WEXITSTATUS(status) if os.WIFEXITED(status) else 1, following

    def relay(self, pid, master, path):
        rewriter = ClickRewriter(enabled=lambda: not has_running_child(pid))
        inputs = [self.stdin, master, self.fifo]
        while True:
            ready = select.select(inputs, [], [], PENDING_SECONDS if rewriter.pending else None)[0]
            if not ready:
                write_all(master, rewriter.flush())
            if master in ready:
                try:
                    data = os.read(master, 65536)
                except OSError as e:
                    if e.errno != errno.EIO:
                        raise
                    data = b""
                if not data:
                    return None
                write_all(self.stdout, data)
            if self.fifo in ready:
                following = self.request(path)
                if following:
                    return following
            if self.stdin in ready:
                data = os.read(self.stdin, 65536)
                if data:
                    write_all(master, rewriter.feed(data))
                else:
                    inputs.remove(self.stdin)

    def run_editor(self, path, line):
        command = [self.editor]
        if line and os.path.basename(self.editor) in ("vi", "vim", "nvim"):
            command.append("+" + line)
        try:
            subprocess.call(command + ["--", path], cwd=os.path.dirname(path))
        except OSError:
            write_all(self.stdout, b"\a")

    def run(self, path):
        history = [path]
        while True:
            code, following = self.run_leaf(history[-1])
            if not following:
                history.pop()
                if code or not history:
                    return code
            elif following[0] == "leaf":
                history.append(following[1])
            else:
                self.run_editor(*following[1])


def main():
    parser = argparse.ArgumentParser(description="leaf のリンクをクリックで開けるようにする")
    parser.add_argument("--editor", default="nvim")
    parser.add_argument("leaf")
    parser.add_argument("file")
    args = parser.parse_args()
    # popup や端末が閉じたときも、下の finally で一時フォルダを消す。
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, lambda *_: sys.exit(1))
    tmp = tempfile.mkdtemp(prefix="leaf-view-")
    try:
        fifo = os.path.join(tmp, "open")
        os.mkfifo(fifo, 0o600)
        return Viewer(args.leaf, args.editor, fifo).run(os.path.abspath(args.file))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
