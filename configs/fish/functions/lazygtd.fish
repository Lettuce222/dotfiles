function lazygtd --description 'lazygtd を開く。TUI なら承認を ~/.claude/hooks/lazygtd-approval.py に渡す'
    # TUI で承認したときに承認の記録を書く hook（configs/agent/hooks/lazygtd-approval.py）を、
    # TUI で開くときだけ --on-approval で渡す。CLI のコマンドと --demo には足さない。
    set -l hook ~/.claude/hooks/lazygtd-approval.py
    set -l rest $argv
    set -l head
    if test (count $rest) -ge 2; and test "$rest[1]" = --db
        set head $rest[1..2]
        set -e rest[1..2]
    end
    set -l tui_flags --agent-config --watch-github --watch-github-curl --watch-private \
        --codex-review --claude-review --approved-note
    set -l tui 0
    if test (count $rest) -eq 0
        set tui 1
    else if contains -- $rest[1] $tui_flags
        set tui 1
    end
    # --on-approval を知らない古い lazygtd では、TUI が開かなくなるので足さない。
    if test $tui -eq 1; and not contains -- --on-approval $rest; and test -x $hook
        and command lazygtd --help 2>/dev/null | string match -q -- '*--on-approval*'
        command lazygtd $head --on-approval $hook $rest
    else
        command lazygtd $argv
    end
end
