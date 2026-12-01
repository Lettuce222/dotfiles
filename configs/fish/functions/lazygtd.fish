function lazygtd --description 'lazygtd を開く。TUI なら承認を ~/.claude/hooks/lazygtd-approval.py に渡し、background の窓口を起こす'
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
    # 仕事の lazygtd（--db なし）の TUI を開いたら、background の窓口が動いているかを確かめ、
    # 無ければ起こす（Claude のときだけ）。TUI を待たせないよう、裏で動かして出力は捨てる。
    # したことは ~/hub/state/orchestrator-ensure.log に残る。AGENT_ORCHESTRATOR_AUTOSTART=0 で止まる。
    set -l ensure ~/.config/dotfiles-agent/skills/agents-orchestrator/scripts/ensure_orchestrator.py
    if test $tui -eq 1; and test (count $head) -eq 0; and test "$AGENT_ORCHESTRATOR_AUTOSTART" != 0
        and test -f $ensure; and functions -q agent; and test (agent --which 2>/dev/null) = claude
        python3 $ensure >/dev/null 2>&1 &
        disown
    end
    # --on-approval を知らない古い lazygtd では、TUI が開かなくなるので足さない。
    if test $tui -eq 1; and not contains -- --on-approval $rest; and test -x $hook
        and command lazygtd --help 2>/dev/null | string match -q -- '*--on-approval*'
        command lazygtd $head --on-approval $hook $rest
    else
        command lazygtd $argv
    end
end
