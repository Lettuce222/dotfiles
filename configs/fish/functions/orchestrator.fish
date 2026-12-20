function orchestrator --description '窓口を開く。Claude なら background の窓口を起こしてこのターミナルに attach する'
    # orchestrator             Claude: background の窓口（claude --bg -n orchestrator）が無ければ起こし、attach する
    #                          Codex・ほか: 窓口として今のターミナルで開く
    # orchestrator --terminal  Claude の窓口を、前のように今のターミナルで開く（background の窓口が無いときだけ）
    set -l provider (agent --which)
    or return
    set -l name orchestrator
    set -l dir "$AGENT_ORCHESTRATOR_HOME"
    test -n "$dir"; or set dir "$HOME/hub"
    if not test -d "$dir"
        mkdir -p "$dir"; and chmod 700 "$dir"
        or return
    end

    set -l terminal 0
    if contains -- --terminal $argv
        set terminal 1
    end

    set -l launch
    switch $provider
        case claude
            set -l ensure ~/.claude/skills/agents-orchestrator/scripts/ensure_orchestrator.py
            if test $terminal -eq 0
                # background の窓口は、閉じても lazygtd の知らせ・worker の報告を受けて動き続ける。
                # attach は ← で agent view へ、Ctrl+Z でシェルへ戻る（窓口は動いたまま）。
                set -l id (python3 $ensure --print-id)
                or return
                command claude attach $id
                return
            end
            # 同じ名前の窓口が 2 つあると、worker や見張りの知らせがどちらに届くか決まらない。
            if set -l id (python3 $ensure --print-id --dry-run 2>/dev/null)
                printf 'orchestrator: background の窓口（%s）が動いています。orchestrator で attach してください。\n' $id >&2
                return 1
            end
            # worker とメッセージを送り合うので permission mode を auto で揃える。
            set launch claude -n $name --permission-mode auto /agents-orchestrator
        case codex
            set -l configs (dirname (realpath ~/.config/dotfiles-agent))
            or return
            set -l prompt (string collect < "$configs/codex/orchestrator.md")
            or return
            set launch codex $prompt
        case '*'
            set launch command $provider
    end

    # 呼んだシェルの環境とディレクトリを変えないよう、子の fish で起動する。環境は親から受け継ぎ、
    # 窓口のディレクトリの mise・direnv は agent-env.fish で取り込む（非対話の fish では conf.d が動かない）。
    set -l script cd (string escape -- "$dir")\;
    set -l env_file ~/.config/fish/agent-env.fish
    test -f "$env_file"; and set -a script source (string escape -- "$env_file")\;
    fish --no-config -c (string join ' ' -- $script (string escape -- $launch))
end
