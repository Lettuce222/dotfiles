# orchestrator が窓口を起動する前に source する。
# 非対話の fish では conf.d/00-init.fish の mise / direnv が動かないので、
# 起動ディレクトリ（worktree など）の環境を明示的に取り込む。

fish_add_path --path "$HOME/.local/bin"

# 端末で打つ claude と同じものを使う。マシン固有の関数（conf.d/00-init.fish が足す functions/local）を
# 名前で呼べるようにする。窓口・worker は daemon の環境で動き、daemon は最初に起こした claude の環境を受け継ぐ。
contains -- ~/.config/fish/functions/local $fish_function_path
or set -p fish_function_path ~/.config/fish/functions/local

set -l mise_bin (command -s mise; or echo ~/.local/bin/mise)
if test -x $mise_bin
    $mise_bin env -s fish 2>/dev/null | source
end

# direnv は allow 済みの .envrc だけを読み込む
if command -q direnv
    direnv export fish 2>/dev/null | source
end

# 明示されたローカルの gh ラッパーは、mise の gh より先に探す。
if test -n "$AGENT_GH_WRAPPER_DIR"; and test -x "$AGENT_GH_WRAPPER_DIR/gh"
    fish_add_path -gpm "$AGENT_GH_WRAPPER_DIR"
end
