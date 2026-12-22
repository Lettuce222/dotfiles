function lazygtd --description 'lazygtd を開く'
    set -q LAZYGTD_LEAF_VIEW; or set -lx LAZYGTD_LEAF_VIEW ~/.config/tmux/scripts/leaf-view.py
    command lazygtd $argv
end
