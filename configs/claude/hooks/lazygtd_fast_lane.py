"""Operations on Lettuce222/lazygtd that need no approval.

The owner lets agents ship lazygtd changes on their own, so the lazygtd on
this machine follows feedback at once: create and merge pull requests, push
to main, and replace the local lazygtd with a build of main. This module
recognises exactly those calls. Every other call, and every other
repository, keeps its approval.

  gh_allowed(command)         `gh pr create|merge ... --repo Lettuce222/lazygtd`
                              (not `--admin`). external-post-guard.py still
                              checks the prose first.
  bash_allowed(command, cwd)  `git push [-u] origin <ref>:main` in a checkout
                              whose origin is Lettuce222/lazygtd (no force),
                              and `[sh] <checkout>/scripts/install-local.sh
                              [--force]` when the script is the one on that
                              checkout's origin/main.

Only a single plain command qualifies: no operators, redirects, command
substitutions, variables, env assignments or wrappers, so an allowed call
cannot carry another command with it.
"""

import os
import re
import shlex
import subprocess
from pathlib import Path

REPO = "Lettuce222/lazygtd"
REMOTE_URL = re.compile(
    r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)Lettuce222/lazygtd(?:\.git)?/?$",
    re.I,
)
UNSAFE = re.compile(r"[$`\\\n\r]")
PUNCTUATION = "();<>|&"
GH_SUBCOMMANDS = {"create", "merge"}
GH_FORBIDDEN = {"--admin"}
MAIN_REFSPEC = re.compile(r"^(?:[A-Za-z0-9._/@-]+:)?(?:refs/heads/)?main$")
INSTALL_SCRIPT = "scripts/install-local.sh"
REASON = "Lettuce222/lazygtd の変更の流れ（PR の作成・マージ、main への push、install-local）は承認なしで通します"


def single_command(command):
    """argv of a command line that is one plain command, else None."""
    if not command or UNSAFE.search(command):
        return None
    lex = shlex.shlex(command, posix=True, punctuation_chars=PUNCTUATION)
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        argv = list(lex)
    except ValueError:
        return None
    if not argv or any(tok and set(tok) <= set(PUNCTUATION) for tok in argv):
        return None
    return argv


def repo_option(args):
    """Values given with -R / --repo."""
    out = []
    for i, a in enumerate(args):
        if a in ("-R", "--repo"):
            out.append(args[i + 1] if i + 1 < len(args) else "")
        elif a.startswith("--repo="):
            out.append(a.split("=", 1)[1])
        elif a.startswith("-R") and len(a) > 2:
            out.append(a[2:])
    return out


def gh_allowed(command):
    argv = single_command(command)
    if not argv or len(argv) < 3 or argv[0] != "gh" or argv[1] != "pr" or argv[2] not in GH_SUBCOMMANDS:
        return False
    rest = argv[3:]
    if any(a in GH_FORBIDDEN or a.split("=", 1)[0] in GH_FORBIDDEN for a in rest):
        return False
    repos = repo_option(rest)
    return len(repos) == 1 and repos[0].lower() == REPO.lower()


def git_output(cwd, *args):
    try:
        r = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def is_lazygtd_checkout(path):
    url = git_output(path, "remote", "get-url", "origin")
    return url is not None and bool(REMOTE_URL.match(url.decode(errors="replace").strip()))


def push_allowed(argv, cwd):
    args = argv[2:]
    if args[:1] in (["-u"], ["--set-upstream"]):
        args = args[1:]
    if len(args) != 2 or args[0] != "origin" or not MAIN_REFSPEC.match(args[1]):
        return False
    return cwd is not None and is_lazygtd_checkout(cwd)


def install_allowed(argv, cwd):
    if argv[0] in ("sh", "bash"):
        argv = argv[1:]
    if not argv or argv[1:] not in ([], ["--force"]):
        return False
    script = Path(argv[0])
    if not script.is_absolute():
        if cwd is None:
            return False
        script = Path(cwd) / script
    script = Path(os.path.normpath(script))
    if script.parts[-2:] != tuple(INSTALL_SCRIPT.split("/")) or not script.is_file():
        return False
    root = script.parent.parent
    if not is_lazygtd_checkout(root):
        return False
    # Run only the script that is on main, not one edited in a worktree.
    reviewed = git_output(root, "show", f"refs/remotes/origin/main:{INSTALL_SCRIPT}")
    return reviewed is not None and reviewed == script.read_bytes()


def bash_allowed(command, cwd):
    argv = single_command(command)
    if not argv:
        return False
    if argv[:2] == ["git", "push"]:
        return push_allowed(argv, cwd)
    if argv[0] in ("sh", "bash") or argv[0].endswith(INSTALL_SCRIPT.rsplit("/", 1)[1]):
        return install_allowed(argv, cwd)
    return False


def allowed(command, cwd):
    return gh_allowed(command) or bash_allowed(command, cwd)
