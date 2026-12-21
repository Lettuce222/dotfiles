function lazygtd --description 'lazygtd を開く。TUI なら承認を ~/.claude/hooks/lazygtd-approval.py に渡し、エージェントの欄に claude を見せ、background の窓口を起こす'
    # TUI で承認したときに承認の記録を書く hook（configs/claude/hooks/lazygtd-approval.py）を、
    # TUI で開くときだけ --on-approval で渡す。エージェントの欄に busy とステップを出すため、
    # claude の絶対パスも --watch-agents で渡す。CLI のコマンドと --demo には足さない。
    set -l hook ~/.claude/hooks/lazygtd-approval.py
    set -l rest $argv
    set -l head
    if test (count $rest) -ge 2; and test "$rest[1]" = --db
        set head $rest[1..2]
        set -e rest[1..2]
    end
    set -l tui_flags --agent-config --watch-github --watch-github-curl --watch-private \
        --codex-review --claude-review --approved-note --watch-agents
    set -l tui 0
    if test (count $rest) -eq 0
        set tui 1
    else if contains -- $rest[1] $tui_flags
        set tui 1
    end
    # 仕事の lazygtd（--db なし）の TUI を開いたら、background の窓口が動いているかを確かめ、
    # 無ければ起こす（Claude のときだけ）。TUI を待たせないよう、裏で動かして出力は捨てる。
    # したことは ~/hub/state/orchestrator-ensure.log に残る。AGENT_ORCHESTRATOR_AUTOSTART=0 で止まる。
    set -l ensure ~/.claude/skills/agents-orchestrator/scripts/ensure_orchestrator.py
    if test $tui -eq 1; and test (count $head) -eq 0; and test "$AGENT_ORCHESTRATOR_AUTOSTART" != 0
        and test -f $ensure; and functions -q agent; and test (agent --which 2>/dev/null) = claude
        python3 $ensure >/dev/null 2>&1 &
        disown
        # background の Claude のログインが切れていると、窓口も見張りも何もできないまま止まる。
        # TUI を開く前に見せ、Enter を待つ（TUI が画面を覆うと見えないため）。
        set -l warning (python3 $ensure --check-auth 2>/dev/null)
        if test -n "$warning"; and isatty stdin
            printf '%s\n' $warning >&2
            read -l -P 'Enter で lazygtd を開く: ' _
        end
    end
    # 知らないフラグを渡すと TUI が開かなくなるので、lazygtd の --help にあるものだけ足す。
    if test $tui -eq 1
        set -l help (command lazygtd --help 2>/dev/null | string collect)
        set -l claude (command -s claude)
        if not contains -- --watch-agents $rest; and test -n "$claude"
            and string match -q -- '*--watch-agents*' "$help"
            set rest --watch-agents $claude $rest
        end
        if not contains -- --on-approval $rest; and test -x $hook
            and string match -q -- '*--on-approval*' "$help"
            set rest --on-approval $hook $rest
        end
    end
    # Markdown のリンクを、leaf の中のリンクもクリックで開ける leaf-view.py で開く。
    set -q LAZYGTD_LEAF_VIEW; or set -lx LAZYGTD_LEAF_VIEW ~/.config/tmux/scripts/leaf-view.py
    command lazygtd $head $rest
end
