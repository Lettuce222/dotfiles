#!/usr/bin/env python3
"""leaf を pty の中で動かし、普通の左クリックを Ctrl+左クリックに変えて渡す。

leaf はリンクを Ctrl+クリックでしか開かず、クリックの動きを変える設定が無い。
open-link.sh が popup の leaf をこれで包み、普通のクリックでリンクを開けるようにする。

- 変えるのは、修飾キーの無い左ボタンを押したとき（SGR の `ESC [ < 0 ; x ; y M`）だけ。
  離したとき、ドラッグ、ホイール、ほかのボタンはそのまま渡す。
- 同じ場所を 0.4 秒以内にもう一度押したとき（ダブルクリックの 2 回目）は変えない。
  leaf のダブルクリックで単語やリンクをコピーする動きを残すため。

usage: leaf-click.py <command> [args...]
"""

import errno
import fcntl
import os
import pty
import re
import select
import signal
import sys
import termios
import time
import tty

CTRL = 16
DOUBLE_CLICK_SECONDS = 0.4
# 読み終わっていない SGR のマウスの列を、続きが来るまで待つ時間。単独の Esc を遅らせすぎないように短くする。
PENDING_SECONDS = 0.05

SGR_MOUSE = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
# 末尾が SGR のマウスの列の途中かもしれないとき、その部分に一致する。
SGR_PREFIX = re.compile(rb"\x1b(\[(<(\d+(;(\d+(;\d*)?)?)?)?)?)?\Z")


class ClickRewriter:
    """入力のバイト列から SGR のマウスの列を探し、普通の左ボタンの押下を Ctrl 付きに変える。"""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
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


def main(argv):
    if not argv:
        sys.stderr.write("usage: leaf-click.py <command> [args...]\n")
        return 2

    pid, master = pty.fork()
    if pid == 0:
        try:
            os.execvp(argv[0], argv)
        except OSError as e:
            sys.stderr.write(f"leaf-click.py: {argv[0]}: {e.strerror}\n")
            os._exit(127)

    stdin, stdout = sys.stdin.fileno(), sys.stdout.fileno()
    is_tty = os.isatty(stdin)
    saved = termios.tcgetattr(stdin) if is_tty else None
    if is_tty:
        copy_winsize(stdin, master)
        # 大きさが変わったら pty にも伝える。pty の大きさを変えると leaf に SIGWINCH が届く。
        signal.signal(signal.SIGWINCH, lambda *_: copy_winsize(stdin, master))
        tty.setraw(stdin)

    rewriter = ClickRewriter()
    inputs = [stdin, master]
    try:
        while True:
            try:
                timeout = PENDING_SECONDS if rewriter.pending else None
                ready, _, _ = select.select(inputs, [], [], timeout)
            except InterruptedError:
                continue
            if not ready:
                write_all(master, rewriter.flush())
                continue
            if master in ready:
                try:
                    data = os.read(master, 65536)
                except OSError as e:
                    if e.errno != errno.EIO:
                        raise
                    data = b""
                if not data:
                    break
                write_all(stdout, data)
            if stdin in ready:
                data = os.read(stdin, 65536)
                if not data:
                    inputs.remove(stdin)
                    continue
                write_all(master, rewriter.feed(data))
    finally:
        if saved is not None:
            termios.tcsetattr(stdin, termios.TCSAFLUSH, saved)

    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else status >> 8


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
