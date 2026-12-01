#!/usr/bin/env python3
"""Claude Code SessionStart hook: put the local gh wrapper first on the Bash tool's PATH.

The Bash tool builds its PATH from the Claude process, not from the user's fish
config. Sessions started with `claude --bg` run under the background daemon,
whose environment comes from whichever shell first started it, so
AGENT_GH_WRAPPER_DIR may be missing and mise's gh can come before the wrapper.

The wrapper directory is taken from AGENT_GH_WRAPPER_DIR in the hook's
environment, or else from a non-interactive fish (conf.d/*.local.fish, where
the machine-specific value lives). When that directory has an executable gh,
the hook appends to CLAUDE_ENV_FILE, which Claude Code sources before every
Bash command:

    export AGENT_GH_WRAPPER_DIR=<dir>
    export PATH=<dir>:"$PATH"

Nothing is written when the value is unset, the wrapper is missing, or
CLAUDE_ENV_FILE is not given. The hook never fails the session start.
"""

import os
import shlex
import shutil
import subprocess
import sys

FISH_TIMEOUT = 10


def wrapper_dir_from_fish():
    fish = shutil.which("fish")
    if not fish:
        return ""
    try:
        res = subprocess.run(
            [fish, "-c", 'printf "%s" "$AGENT_GH_WRAPPER_DIR"'],
            capture_output=True,
            text=True,
            timeout=FISH_TIMEOUT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""


def wrapper_dir():
    value = os.environ.get("AGENT_GH_WRAPPER_DIR", "").strip() or wrapper_dir_from_fish()
    if not value:
        return ""
    value = os.path.expanduser(value)
    gh = os.path.join(value, "gh")
    return value if os.path.isfile(gh) and os.access(gh, os.X_OK) else ""


def env_lines(directory):
    quoted = shlex.quote(directory)
    return f'export AGENT_GH_WRAPPER_DIR={quoted}\nexport PATH={quoted}:"$PATH"\n'


def main():
    sys.stdin.read()  # the SessionStart payload is not needed
    env_file = os.environ.get("CLAUDE_ENV_FILE", "")
    if not env_file:
        return 0
    directory = wrapper_dir()
    if not directory:
        return 0
    try:
        with open(env_file, "a", encoding="utf-8") as f:
            f.write(env_lines(directory))
    except OSError as e:
        print(f"gh-wrapper-env: cannot write {env_file}: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
