#!/bin/sh

# =============================================================================
# Phase 1: sh で実行（Homebrew, fish, symlinks）
# =============================================================================

# Symlinks point at this checkout, so running from a git worktree would rewire
# $HOME to a directory that disappears when the worktree is removed.
refuse_worktree_checkout() {
    script_dir=$(cd "$(dirname "$0")" && pwd)
    command -v git >/dev/null 2>&1 || return 0
    git_dir=$(git -C "$script_dir" rev-parse --path-format=absolute --git-dir 2>/dev/null) || return 0
    common_dir=$(git -C "$script_dir" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 0
    if [ "$git_dir" != "$common_dir" ]; then
        echo "install.sh must be run from the main checkout, not a git worktree: $script_dir" >&2
        exit 1
    fi
}

# -----------------------------------------------------------------------------
# --links-only: place symlinks and generate settings without installing
# anything. It is safe to run unattended: it never touches the network, never
# asks for a password. Existing files are preserved; the legacy agent choice
# file is moved into the checkout or backed up before linking.
# Without --links-only these helpers behave exactly as the full install did.
# -----------------------------------------------------------------------------
LINKS_ONLY=0
DRY_RUN=0
LINK_CHANGES=""
LINK_SKIPS=""

record_change() {
    if [ "$DRY_RUN" -eq 1 ]; then
        LINK_CHANGES="${LINK_CHANGES}(dry-run) $1
"
    else
        LINK_CHANGES="${LINK_CHANGES}$1
"
    fi
}

record_skip() {
    LINK_SKIPS="${LINK_SKIPS}skip: $1
"
}

# Run a command that changes $HOME, unless this is a dry run.
run_change() {
    [ "$DRY_RUN" -eq 1 ] || "$@"
}

ensure_dir() {
    if [ "$LINKS_ONLY" -eq 0 ]; then
        mkdir -p "$1"
        return
    fi
    [ -d "$1" ] && return 0
    if [ -e "$1" ] || [ -L "$1" ]; then
        record_skip "$1 exists and is not a directory; left it in place"
        return 1
    fi
    record_change "mkdir $1"
    run_change mkdir -p "$1"
}

# Point $2 at $1.
place_link() {
    if [ "$LINKS_ONLY" -eq 0 ]; then
        ln -snfv "$1" "$2"
        return
    fi
    if [ -L "$2" ]; then
        link_current=$(readlink "$2")
        [ "$link_current" = "$1" ] && return 0
        record_change "relink $2 -> $1 (was $link_current)"
        run_change ln -snf "$1" "$2"
    elif [ -e "$2" ]; then
        record_skip "$2 is not a symlink; left it in place instead of linking $1"
    else
        record_change "link $2 -> $1"
        run_change ln -sn "$1" "$2"
    fi
}

# chmod +x the linked script. $1 = link, $2 = its source.
make_executable() {
    if [ "$LINKS_ONLY" -eq 0 ]; then
        chmod +x "$1"
        return
    fi
    [ -x "$2" ] && return 0
    record_change "chmod +x $2"
    run_change chmod +x "$2"
}

print_link_summary() {
    if [ -n "$LINK_CHANGES" ]; then
        printf '%s' "$LINK_CHANGES"
    elif [ "$DRY_RUN" -eq 1 ]; then
        echo "(dry-run) 変更なし"
    else
        echo "変更なし"
    fi
    printf '%s' "$LINK_SKIPS"
}

usage() {
    cat <<'USAGE'
Usage: ./install.sh [--links-only] [--dry-run]

  (no options)  Full setup: Homebrew, fish, login shell, symlinks, mise, apps,
                macOS defaults and the latest lazygtd release if missing.
  --links-only  Place symlinks for the selected agent and generate settings.
                Never installs anything or asks for a password.
                Prints one line per change.
  --dry-run     Like --links-only, but changes nothing and prints the plan.

Agent: DOTFILES_AGENT or configs/agent/cli.local (claude, codex, or a
       single command name). Links ~/.config/dotfiles-agent-cli to the local file.
       If nothing is saved, asks on a terminal (except --dry-run);
       otherwise defaults to claude.
USAGE
}

install_homebrew() {
    if ! command -v brew >/dev/null 2>&1; then
        echo "Homebrew is not installed. Installing Homebrew..."
        /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
        eval "$(/opt/homebrew/bin/brew shellenv)"
    else
        echo "Homebrew is already installed."
    fi
}

install_fish() {
    if ! command -v fish >/dev/null 2>&1; then
        echo "Installing fish..."
        case "$platform" in
            Darwin) brew install fish ;;
            Linux) sudo apt-get install -y fish ;;
        esac
    else
        echo "fish is already installed."
    fi
}

set_fish_as_default_shell() {
    fish_path=$(command -v fish)

    if [ -z "$fish_path" ]; then
        echo "fish is not installed. Skipping default shell setup."
        return 1
    fi

    # Check if fish is already in /etc/shells
    if ! grep -q "^$fish_path$" /etc/shells; then
        echo "Adding fish to /etc/shells (requires sudo)..."
        echo "$fish_path" | sudo tee -a /etc/shells
    fi

    # Check if fish is already the default shell
    if [ "$SHELL" != "$fish_path" ]; then
        echo "Setting fish as default shell..."
        chsh -s "$fish_path"
    else
        echo "fish is already the default shell."
    fi
}

create_symlinks() {
    script_dir=$(cd "$(dirname "$0")" && pwd)

    if [ ! -d "$script_dir/configs" ]; then
        return 1
    fi

    ensure_dir "$HOME/.config"

    # Only retire dangling directory links installed from this checkout.
    for retired in orca ghostty tmux; do
        old_link="$HOME/.config/$retired"
        [ -L "$old_link" ] && [ ! -e "$old_link" ] || continue
        [ "$(readlink "$old_link")" = "$script_dir/configs/$retired" ] || continue
        record_change "remove $old_link"
        run_change rm -f "$old_link"
    done

    for dir in "$script_dir/configs"/*; do
        if [ -d "$dir" ]; then
            dirname=$(basename "$dir")
            # Skip dirs handled separately:
            #   claude/codex/agent -> selected agent, hammerspoon -> ~/.hammerspoon
            case "$dirname" in
                agent|claude|codex|hammerspoon) continue ;;
            esac
            source_path="$script_dir/configs/$dirname"
            target_path="$HOME/.config/$dirname"

            place_link "$source_path" "$target_path"
        fi
    done
}

create_claude_symlinks() {
    script_dir=$(cd "$(dirname "$0")" && pwd)
    claude_config_dir="$script_dir/configs/claude"

    if [ ! -d "$claude_config_dir" ]; then
        return 0
    fi

    ensure_dir "$HOME/.claude"

    # Includes CLAUDE.md. link_claude_assets handles skills and hooks.
    # settings*.json are merged into a real file by generate_claude_settings.
    for file in "$claude_config_dir"/*; do
        if [ -f "$file" ]; then
            filename=$(basename "$file")
            # Backups (*.bak, *.bak.<timestamp>) stay in the checkout.
            case "$filename" in
                settings.json|settings.local.json|*.bak|*.bak.*) continue ;;
            esac
            place_link "$file" "$HOME/.claude/$filename"
            # Make shell scripts executable
            if [ "${filename##*.}" = "sh" ]; then
                make_executable "$HOME/.claude/$filename" "$file"
            fi
        fi
    done
}

# Write ~/.claude/settings.json as a real file merged from the tracked
# configs/claude/settings.json and the gitignored settings.local.json.
# Claude Code reads user settings only from ~/.claude/settings.json and also
# writes to it (`claude plugin enable`, /config, /model). A symlink would send
# those writes, including work-only plugins, into the tracked file.
# Merge rules follow Claude Code's own: objects merge by key, arrays
# concatenate without duplicates, and local scalars win.
# A snapshot of the last generated file detects writes made since then; the
# changed file is backed up before it is overwritten.
generate_claude_settings() {
    script_dir=$(cd "$(dirname "$0")" && pwd)
    base="$script_dir/configs/claude/settings.json"
    local_file="$script_dir/configs/claude/settings.local.json"
    dest="$HOME/.claude/settings.json"
    snapshot="$HOME/.claude/settings.json.generated"

    [ -f "$base" ] || return 0
    if ! command -v python3 >/dev/null 2>&1; then
        echo "python3 is not installed; skipping $dest" >&2
        return 1
    fi

    tmp=$(mktemp "${TMPDIR:-/tmp}/claude-settings.XXXXXX") || return 1
    if ! python3 -I - "$base" "$local_file" >"$tmp" <<'EOF'
import json
import os
import sys


def merge(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for key, value in b.items():
            out[key] = merge(a[key], value) if key in a else value
        return out
    if isinstance(a, list) and isinstance(b, list):
        return a + [item for item in b if item not in a]
    return b


base_path, local_path = sys.argv[1], sys.argv[2]
with open(base_path) as f:
    settings = json.load(f)
if os.path.isfile(local_path):
    with open(local_path) as f:
        settings = merge(settings, json.load(f))
json.dump(settings, sys.stdout, indent=2, ensure_ascii=False)
sys.stdout.write("\n")
EOF
    then
        echo "Failed to merge Claude settings; leaving $dest unchanged" >&2
        rm -f "$tmp"
        return 1
    fi

    if [ "$LINKS_ONLY" -eq 1 ]; then
        update_claude_settings_safely "$tmp" "$dest" "$snapshot" "$local_file"
        rm -f "$tmp"
        return 0
    fi

    if [ -L "$dest" ]; then
        # Migrate from the old symlink layout.
        rm -f "$dest"
    elif [ -f "$dest" ] && ! cmp -s "$dest" "$tmp"; then
        if [ ! -f "$snapshot" ] || ! cmp -s "$dest" "$snapshot"; then
            backup="$dest.bak.$(date +%Y%m%d%H%M%S)"
            cp "$dest" "$backup"
            echo "WARNING: $dest was changed outside install.sh (e.g. by claude plugin enable)." >&2
            echo "  Backed up to $backup. Move what you need into configs/claude/settings.local.json." >&2
        fi
    fi

    mv "$tmp" "$dest"
    cp "$dest" "$snapshot"
    echo "Generated $dest"

    # ~/.claude/settings.local.json is not a user settings file; drop the old link.
    old_local="$HOME/.claude/settings.local.json"
    if [ -L "$old_local" ] && [ "$(readlink "$old_local")" = "$local_file" ]; then
        rm -f "$old_local"
    fi
}

# Write the global gitignore configs/git/ignore (git reads it as
# ~/.config/git/ignore through the configs/git symlink) from the tracked
# configs/git/ignore.shared. Tools append their own rules to that file:
# Claude Code adds `**/.claude/.cc-writes/` to the file that
# `git config --global core.excludesfile` names, or ~/.config/git/ignore.
# So the file itself is gitignored and machine-specific; the tracked rules go
# into a marked block at its top, and lines outside the block are kept as is.
GIT_IGNORE_BEGIN="# >>> dotfiles: configs/git/ignore.shared から install.sh が書く。ここから下の区切りまでは直さない"
GIT_IGNORE_END="# <<< dotfiles"
generate_git_ignore() {
    script_dir=$(cd "$(dirname "$0")" && pwd)
    shared="$script_dir/configs/git/ignore.shared"
    dest="$script_dir/configs/git/ignore"

    [ -f "$shared" ] || return 0
    if [ -e "$dest" ] && [ ! -f "$dest" ]; then
        record_skip "$dest is not a regular file; left it in place"
        return 0
    fi

    tmp=$(mktemp "${TMPDIR:-/tmp}/git-ignore.XXXXXX") || return 1
    {
        printf '%s\n' "$GIT_IGNORE_BEGIN"
        awk 1 "$shared"
        printf '%s\n' "$GIT_IGNORE_END"
        if [ -f "$dest" ]; then
            awk -v begin="$GIT_IGNORE_BEGIN" -v end="$GIT_IGNORE_END" '
                $0 == begin { inside = 1; next }
                inside && $0 == end { inside = 0; next }
                !inside
            ' "$dest"
        fi
    } >"$tmp"

    if [ -f "$dest" ] && cmp -s "$dest" "$tmp"; then
        rm -f "$tmp"
        return 0
    fi
    chmod 644 "$tmp"
    if [ "$LINKS_ONLY" -eq 1 ]; then
        if [ -f "$dest" ]; then
            record_change "update $dest from $shared"
        else
            record_change "write $dest from $shared"
        fi
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
        rm -f "$tmp"
        return 0
    fi
    mv "$tmp" "$dest"
    [ "$LINKS_ONLY" -eq 1 ] || echo "Generated $dest"
}

# Print what changes from settings file $1 to $2, one line per JSON path.
summarize_settings_diff() {
    python3 -I - "$1" "$2" <<'EOF'
import json
import sys

LIMIT = 20


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def short(value):
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 80 else text[:77] + "..."


def walk(old, new, path, out):
    if isinstance(old, dict) and isinstance(new, dict):
        for key in new:
            sub = f"{path}.{key}" if path else key
            if key not in old:
                out.append(f"+ {sub}: {short(new[key])}")
            else:
                walk(old[key], new[key], sub, out)
        for key in old:
            if key not in new:
                out.append(f"- {path}.{key}" if path else f"- {key}")
    elif isinstance(old, list) and isinstance(new, list):
        out.extend(f"+ {path}[]: {short(item)}" for item in new if item not in old)
        out.extend(f"- {path}[]: {short(item)}" for item in old if item not in new)
        if not out and old != new:
            out.append(f"~ {path}: reordered")
    elif old != new:
        out.append(f"~ {path}: {short(old)} -> {short(new)}")


old, new = load(sys.argv[1]), load(sys.argv[2])
lines = []
if old is None:
    lines.append("~ (current file is not valid JSON)")
else:
    walk(old, new, "", lines)
for line in lines[:LIMIT]:
    print(f"    {line}")
if len(lines) > LIMIT:
    print(f"    ... and {len(lines) - LIMIT} more")
EOF
}

# --links-only part of generate_claude_settings.
#   $1 = merged settings, $2 = ~/.claude/settings.json, $3 = snapshot,
#   $4 = configs/claude/settings.local.json
# Rewrites $2 only when it still holds what install.sh last generated, so
# changes made by `claude plugin enable` or /config are never overwritten.
update_claude_settings_safely() {
    new="$1"
    dest="$2"
    snapshot="$3"
    local_file="$4"

    if [ -L "$dest" ]; then
        record_change "replace symlink $dest with generated settings"
        run_change rm -f "$dest"
        run_change cp -p "$new" "$dest"
        run_change cp -p "$new" "$snapshot"
    elif [ -e "$dest" ] && [ ! -f "$dest" ]; then
        record_skip "$dest is not a regular file; left it in place"
    elif [ ! -e "$dest" ]; then
        record_change "write $dest"
        run_change cp -p "$new" "$dest"
        run_change cp -p "$new" "$snapshot"
    elif cmp -s "$dest" "$new"; then
        if [ ! -f "$snapshot" ] || ! cmp -s "$dest" "$snapshot"; then
            record_change "update snapshot $snapshot"
            run_change cp -p "$new" "$snapshot"
        fi
    elif [ -f "$snapshot" ] && cmp -s "$dest" "$snapshot"; then
        record_change "rewrite $dest:
$(summarize_settings_diff "$dest" "$new")"
        run_change cp -p "$new" "$dest"
        run_change cp -p "$new" "$snapshot"
    else
        record_skip "$dest was changed outside install.sh (e.g. by claude plugin enable); not overwriting it. Move the change into configs/claude/settings.local.json, or run ./install.sh to back it up and regenerate. Regenerating would change:
$(summarize_settings_diff "$dest" "$new")"
    fi

    old_local="$HOME/.claude/settings.local.json"
    if [ -L "$old_local" ] && [ "$(readlink "$old_local")" = "$local_file" ]; then
        record_change "remove $old_local"
        run_change rm -f "$old_local"
    fi
}

link_codex_instructions() {
    # Codex may already have user instructions.
    if [ -L "$2" ] && [ "$(readlink "$2")" = "$agent_dir/AGENTS.md" ]; then
        place_link "$1" "$2"
        return
    fi
    if [ "$agent_provider" != codex ]; then
        return 0
    fi
    ensure_dir "$codex_home" || return 1
    if [ -e "$2" ] || [ -L "$2" ]; then
        [ -L "$2" ] && [ "$(readlink "$2")" = "$1" ] && return 0
        if [ "$LINKS_ONLY" -eq 1 ]; then
            record_skip "$2 already exists; left it in place"
        else
            printf 'skip: %s already exists; left it in place\n' "$2" >&2
        fi
        return 0
    fi
    place_link "$1" "$2"
}

# Preserve both CLIs across the split, even if only one is selected today.
# Migrate only exact links into this checkout, never follow a directory link.
migrate_agent_links() {
    codex_skills="$HOME/.agents/skills"
    if [ -L "$codex_skills" ]; then
        if [ "$(readlink "$codex_skills")" = "$agent_dir/skills" ]; then
            record_change "remove $codex_skills"
            run_change rm -f "$codex_skills"
        fi
    else
        for old_link in "$codex_skills"/*; do
            [ -L "$old_link" ] || continue
            [ "$(readlink "$old_link")" = "$agent_dir/skills/${old_link##*/}" ] || continue
            record_change "remove $old_link"
            run_change rm -f "$old_link"
        done
    fi

    old_link="$HOME/.claude/CLAUDE.md"
    if [ "$agent_provider" != claude ] && [ -L "$old_link" ] && [ "$(readlink "$old_link")" = "$agent_dir/AGENTS.md" ]; then
        place_link "$claude_dir/CLAUDE.md" "$old_link"
    fi
    for kind in skills hooks; do
        destination="$HOME/.claude/$kind"
        if [ -L "$destination" ]; then
            if [ "$(readlink "$destination")" = "$agent_dir/$kind" ]; then
                place_link "$claude_dir/$kind" "$destination"
            fi
            continue
        fi
        for old_link in "$destination"/*; do
            [ -L "$old_link" ] || continue
            relative="$kind/${old_link##*/}"
            target=$(readlink "$old_link")
            case "$target" in
                "$agent_dir/$relative"|"$claude_dir/$relative") ;;
                *) continue ;;
            esac
            if [ ! -e "$claude_dir/$relative" ]; then
                case "$relative" in
                    skills/*|hooks/*-tmux-window-title.sh) ;;
                    *) continue ;;
                esac
                record_change "remove $old_link"
                run_change rm -f "$old_link"
            elif [ "$agent_provider" != claude ] && [ "$target" = "$agent_dir/$relative" ] && [ -e "$claude_dir/$relative" ]; then
                # The regular Claude install already places these links.
                place_link "$claude_dir/$relative" "$old_link"
            fi
        done
    done
}

link_claude_skills() {
    skills_dest=$1
    [ -d "$claude_dir/skills" ] || return 0
    ensure_dir "$skills_dest" || return 1
    resolved_target=$(cd "$skills_dest" 2>/dev/null && pwd -P)
    resolved_source=$(cd "$claude_dir/skills" && pwd -P)
    [ "$resolved_target" = "$resolved_source" ] && return 0

    for skill_dir in "$claude_dir/skills"/*; do
        [ -d "$skill_dir" ] || continue
        skill_name=$(basename "$skill_dir")
        place_link "$skill_dir" "$skills_dest/$skill_name"
    done
}

prepare_claude_hooks() {
    hooks_dest=$1
    if [ -L "$hooks_dest" ] && [ ! -e "$hooks_dest" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            record_change "back up dangling link $hooks_dest and replace it with a directory"
            return 0
        fi
        hooks_backup=$(mktemp -d "$hooks_dest.bak.XXXXXX") || return 1
        mv "$hooks_dest" "$hooks_backup/link" || return 1
        if [ "$LINKS_ONLY" -eq 1 ]; then
            record_change "back up dangling link $hooks_dest to $hooks_backup/link"
        else
            printf 'Backed up dangling link %s to %s/link\n' "$hooks_dest" "$hooks_backup"
        fi
    fi
    ensure_dir "$hooks_dest"
}

link_claude_assets() {
    home_dir="$HOME/.claude"
    ensure_dir "$home_dir" || return 1
    link_claude_skills "$home_dir/skills"
    # Link individual Claude hooks.
    # NOTE: this only places the scripts. Wiring them up is done in
    # configs/claude/settings.json.
    if [ -d "$claude_dir/hooks" ]; then
        prepare_claude_hooks "$home_dir/hooks" || return 1
        resolved_target=$(cd "$home_dir/hooks" 2>/dev/null && pwd -P)
        resolved_source=$(cd "$claude_dir/hooks" 2>/dev/null && pwd -P)
        if [ "$resolved_target" != "$resolved_source" ]; then
            for hook in "$claude_dir/hooks"/*; do
                if [ -f "$hook" ]; then
                    filename=$(basename "$hook")
                    place_link "$hook" "$home_dir/hooks/$filename"
                    make_executable "$home_dir/hooks/$filename" "$hook"
                fi
            done
        else
            [ "$LINKS_ONLY" -eq 1 ] || echo "$home_dir/hooks already points to source directory, skipping symlinks."
        fi
    fi
}

configure_agent_cli() {
    ensure_dir "$HOME/.config" || return 1
    if [ ! -L "$agent_cli_link" ] && [ -f "$agent_cli_link" ]; then
        if [ -f "$agent_cli_file" ]; then
            if [ "$DRY_RUN" -eq 1 ]; then
                record_change "back up $agent_cli_link before linking it to $agent_cli_file"
            else
                choice_backup=$(mktemp -d "$agent_cli_link.bak.XXXXXX") || return 1
                mv "$agent_cli_link" "$choice_backup/choice" || return 1
                printf 'Backed up %s to %s/choice\n' "$agent_cli_link" "$choice_backup"
            fi
        else
            record_change "move $agent_cli_link to $agent_cli_file"
            run_change mv -n "$agent_cli_link" "$agent_cli_file" || return 1
        fi
        if [ "$DRY_RUN" -eq 1 ]; then
            record_change "link $agent_cli_link -> $agent_cli_file"
            return 0
        fi
        # mv -n can leave the original in place if another install won the race.
        [ ! -e "$agent_cli_link" ] || return 1
    elif [ ! -f "$agent_cli_file" ]; then
        record_change "write $agent_cli_file ($agent_default)"
        if [ "$DRY_RUN" -eq 0 ]; then
            (set -C; printf '%s\n' "$agent_default" > "$agent_cli_file") || return 1
        fi
    elif [ "$agent_unsaved" -eq 1 ]; then
        record_change "write $agent_cli_file ($agent_default)"
        run_change sh -c 'printf "%s\n" "$1" > "$2"' sh "$agent_default" "$agent_cli_file" || return 1
    fi

    if [ -L "$agent_cli_link" ]; then
        return 0
    fi
    place_link "$agent_cli_file" "$agent_cli_link"
}

# Ask for the main coding agent CLI on the terminal. Prompts go to stderr and
# the choice to stdout. Fails without writing anything when input ends.
choose_agent() {
    while :; do
        printf '%s\n' 'メインの coding agent CLI を選んでください。' \
            '  1) Claude Code (default)' '  2) Codex' '  3) その他（PATH 上のコマンド名）' >&2
        printf '選択 [1]: ' >&2
        IFS= read -r answer || { printf '\ndotfiles: 選択を中止しました。\n' >&2; return 1; }
        case "$answer" in
            ''|1) echo claude; return 0 ;;
            2) echo codex; return 0 ;;
            3)
                while :; do
                    printf 'コマンド名（例: aider、空欄で戻る）: ' >&2
                    IFS= read -r answer || { printf '\ndotfiles: 選択を中止しました。\n' >&2; return 1; }
                    [ -n "$answer" ] || continue 2
                    # select-cli.sh validates the name and prints the reason.
                    if DOTFILES_AGENT="$answer" sh "$agent_selector" /dev/null >/dev/null; then
                        printf '%s\n' "$answer"
                        return 0
                    fi
                done
                ;;
            *) printf '1、2、3 のいずれかを入力してください。\n' >&2 ;;
        esac
    done
}

setup_agent() {
    agent_dir="$script_dir/configs/agent"
    place_link "$agent_dir" "$HOME/.config/dotfiles-agent"
    claude_dir="$script_dir/configs/claude"
    codex_home=${CODEX_HOME:-"$HOME/.codex"}
    migrate_agent_links
    link_codex_instructions "$script_dir/configs/codex/AGENTS.md" "$codex_home/AGENTS.md"
    if [ "$agent_provider" = claude ]; then
        create_claude_symlinks
        if ! generate_claude_settings && [ "$LINKS_ONLY" -eq 1 ]; then
            record_skip "could not generate ~/.claude/settings.json (see the message above)"
        fi
        link_claude_assets
    fi
}

create_hammerspoon_symlinks() {
    script_dir=$(cd "$(dirname "$0")" && pwd)
    hammerspoon_config_dir="$script_dir/configs/hammerspoon"

    if [ ! -d "$hammerspoon_config_dir" ]; then
        return 0
    fi

    # Symlink the entire hammerspoon directory to ~/.hammerspoon
    place_link "$hammerspoon_config_dir" "$HOME/.hammerspoon"
}

for arg in "$@"; do
    case "$arg" in
        --links-only) LINKS_ONLY=1 ;;
        --dry-run) LINKS_ONLY=1; DRY_RUN=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

refuse_worktree_checkout
agent_cli_file="$script_dir/configs/agent/cli.local"
agent_cli_link="$HOME/.config/dotfiles-agent-cli"
if [ -L "$agent_cli_file" ] || { [ -e "$agent_cli_file" ] && [ ! -f "$agent_cli_file" ]; }; then
    printf 'dotfiles: expected a regular file at %s\n' "$agent_cli_file" >&2
    exit 1
fi
if [ -L "$agent_cli_link" ]; then
    if [ "$(readlink "$agent_cli_link")" != "$agent_cli_file" ]; then
        printf 'dotfiles: %s points outside this checkout. Move it aside before creating the dotfiles link.\n' "$agent_cli_link" >&2
        exit 1
    fi
elif [ -e "$agent_cli_link" ] && [ ! -f "$agent_cli_link" ]; then
    printf 'dotfiles: expected a file or symlink at %s\n' "$agent_cli_link" >&2
    exit 1
fi

agent_cli_source="$agent_cli_file"
[ -f "$agent_cli_file" ] || agent_cli_source="$agent_cli_link"
agent_selector="$script_dir/configs/agent/select-cli.sh"
agent_saved=
if [ -f "$agent_cli_source" ]; then
    agent_saved=$(cat "$agent_cli_source") || exit 1
fi
agent_unsaved=0
[ -n "$agent_saved" ] || agent_unsaved=1
if [ "$agent_unsaved" -eq 1 ] && [ -z "${DOTFILES_AGENT:-}" ] && [ "$DRY_RUN" -eq 0 ] && [ -t 0 ] && [ -t 2 ]; then
    agent_default=$(choose_agent) || exit 1
else
    agent_default=$(DOTFILES_AGENT='' sh "$agent_selector" "$agent_cli_source") || exit "$?"
fi
agent_provider=$(DOTFILES_AGENT="${DOTFILES_AGENT:-$agent_default}" sh "$agent_selector" "$agent_cli_source") || exit "$?"
platform=$(uname -s)
export DOTFILES_AGENT="$agent_provider"
configure_agent_cli || exit 1

if [ "$LINKS_ONLY" -eq 1 ]; then
    create_symlinks
    generate_git_ignore || record_skip "could not generate configs/git/ignore"
    setup_agent
    create_hammerspoon_symlinks
    print_link_summary
    exit 0
fi

# Phase 1 実行
echo "=== Phase 1: Setting up fish and symlinks ($agent_provider) ==="
if [ "$platform" = Darwin ]; then
    install_homebrew || exit 1
fi
install_fish || exit 1
set_fish_as_default_shell
create_symlinks
generate_git_ignore
setup_agent
create_hammerspoon_symlinks

# =============================================================================
# Phase 2: fish で実行（mise, apps, macOS設定）
# =============================================================================

echo ""
echo "=== Phase 2: Running remaining setup in fish ==="

fish -c '
    function install_udev_gothic_nf
        if brew list --cask font-udev-gothic-nf >/dev/null 2>&1
            echo "UDEV Gothic NF is already installed."
        else
            echo "Installing UDEV Gothic NF..."
            brew install --cask font-udev-gothic-nf
        end
    end

    function install_mise
        if not type -q mise
            echo "Installing mise..."
            curl -fsSL https://mise.run | sh
            fish_add_path --path "$HOME/.local/bin"
        else
            echo "mise is already installed."
        end

        # Install tools managed by mise
        echo "Installing tools via mise..."
        mise install
    end

    function install_textlint
        # Packages for the agent textlint hook (configs/claude/hooks/textlint-markdown.sh)
        echo "Installing textlint packages..."
        # ~/.config/textlint points into the checkout. Keep npm output outside it.
        set -l data "$HOME/.local/share/textlint"
        mkdir -p "$data"; or return 1
        cp "$HOME/.config/textlint/package.json" "$HOME/.config/textlint/package-lock.json" "$data/"; or return 1
        # Skip the audit and funding notices: the remaining advisories wait on
        # textlint upstream, and `npm audit` in that directory still shows them.
        # Resolve Node at home so mise does not load the copied package.json as config.
        mise exec -C "$HOME" -- env -C "$data" npm ci --no-audit --no-fund
    end

    function install_lazygtd
        # Leave existing installations alone, including local main builds.
        if test -x "$HOME/.local/bin/lazygtd"; or command -q lazygtd
            return 0
        end
        # Pin the installer. It selects the latest normal release.
        set -l url "https://raw.githubusercontent.com/Lettuce222/lazygtd/8a3f2ae5248c62fd109a30e17799e47da943cf8d/install.sh"
        set -l installer (mktemp); or return 1
        curl -q -fsSL --proto "=https" --connect-timeout 8 --max-time 30 --output "$installer" "$url"
        and sh "$installer"
        set -l result $status
        rm -f "$installer"
        return $result
    end

    function install_agent_cli
        fish_add_path --path "$HOME/.local/bin"
        if command -q $DOTFILES_AGENT
            echo "$DOTFILES_AGENT is already installed."
            return 0
        end

        switch $DOTFILES_AGENT
            case codex
                curl -fsSL https://chatgpt.com/codex/install.sh | sh
            case claude
                if test (uname -s) = Darwin
                    brew install --cask claude-code
                else
                    curl -fsSL https://claude.ai/install.sh | bash
                end
            case "*"
                echo "$DOTFILES_AGENT is not installed automatically. Install it and add it to PATH."
                return 0
        end
        fish_add_path --path "$HOME/.local/bin"
        command -q $DOTFILES_AGENT
        or begin
            echo "Could not find $DOTFILES_AGENT after installation." >&2
            return 1
        end
    end

    function configure_macos
        echo "Configuring macOS keyboard settings..."
        defaults write -g KeyRepeat -int 1
        defaults write -g InitialKeyRepeat -int 11
        echo "macOS keyboard settings configured. (Restart may be required)"
    end

    function is_app_installed
        set -l cask_name $argv[1]
        set -l app_name $argv[2]

        # Check if installed via brew cask
        if brew list --cask "$cask_name" >/dev/null 2>&1
            return 0
        end

        # Check if app exists in /Applications
        if test -d "/Applications/$app_name.app"
            return 0
        end

        return 1
    end

    function install_apps
        if not type -q brew
            echo "Homebrew is not installed. Please install Homebrew first."
            return 1
        end

        # CLI tools
        if not type -q nvim
            echo "Installing neovim..."
            brew install neovim
        else
            echo "neovim is already installed."
        end

        if not type -q op
            echo "Installing 1password-cli..."
            brew install 1password-cli
        else
            echo "1password-cli is already installed."
        end

        if not type -q gh
            echo "Installing gh..."
            brew install gh
        else
            echo "gh is already installed."
        end

        if not type -q lazygit
            echo "Installing lazygit..."
            brew install lazygit
        else
            echo "lazygit is already installed."
        end

        # Cask apps
        set -l cask_apps "slack:Slack" "wezterm:WezTerm" "raycast:Raycast" "figma:Figma" "karabiner-elements:Karabiner-Elements" "meetingbar:MeetingBar" "obsidian:Obsidian" "1password:1Password" "hammerspoon:Hammerspoon"

        for entry in $cask_apps
            set -l parts (string split ":" $entry)
            set -l cask_name $parts[1]
            set -l app_name $parts[2]

            if not is_app_installed "$cask_name" "$app_name"
                echo "Installing $cask_name..."
                brew install --cask "$cask_name"
            else
                echo "$cask_name is already installed."
            end
        end
    end

    # Phase 2 実行
    set -l platform (uname -s)
    if test "$platform" = Darwin
        install_udev_gothic_nf
    end
    install_mise
    install_lazygtd; or echo "lazygtd installation skipped; other setup continues." >&2
    install_agent_cli; or exit 1
    install_textlint; or exit 1
    if test "$platform" = Darwin
        install_apps
        configure_macos
    end

    echo ""
    echo "=== Setup complete! ==="
'
