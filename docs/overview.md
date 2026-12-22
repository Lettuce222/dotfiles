# dotfilesの全体像

dotfilesに何があり、どこへ置かれ、何をしているかを、全体から順に辿るための地図。上から読むと全体像、目次からフォルダへ飛ぶとそのフォルダの全ファイルの役割が分かる。決まりの細部は、各節の終わりのリンクから[`docs/agent-assets.md`](agent-assets.md)と[`docs/configuration.md`](configuration.md)へ進む。

## 目次

1. [全体像](#全体像)
2. [置き場所の対応](#置き場所の対応)
3. [普段の使われ方](#普段の使われ方)
4. フォルダごとの詳細
   - [リポジトリ直下](#リポジトリ直下)
   - [`configs/agent/`](#configsagent): CLIの選択と共通ツール
   - [`configs/claude/`](#configsclaude): Claude Codeの指示・設定・スキル・hook
   - [`configs/codex/`](#configscodex): Codexの指示
   - [`configs/fish/`](#configsfish): シェル
   - [`configs/tmux/`](#configstmux): ターミナルマルチプレクサ
   - [`configs/nvim/`](#configsnvim): エディタ
   - [`configs/ghostty/`](#configsghostty): ターミナル
   - [`configs/git/`](#configsgit)、[`configs/gh/`](#configsgh)、[`configs/lazygit/`](#configslazygit): Git
   - [`configs/mise/`](#configsmise): ツールのインストール
   - [`configs/textlint/`](#configstextlint): AIが書く日本語のlint
   - [`configs/hammerspoon/`](#configshammerspoon): ウィンドウの配置
   - [`configs/karabiner/`](#configskarabiner): キーの割り当て
   - [`configs/wezterm/`](#configswezterm): ターミナル（macOS・Windows）
   - [`configs/windows/`](#configswindows): Windowsのキーとウィンドウ
   - [`configs/orca/`](#configsorca): Orcaの自前plugin
   - [`tools/`](#tools): lazygtdの旧仕様
   - [`docs/`](#docs)、[`tests/`](#tests)、[`hooks/`](#hooks)
5. [変更の追い方](#変更の追い方)
6. [このページを保つ](#このページを保つ)

## 全体像

```text
dotfiles/
├── install.sh            セットアップの起点。configs/ を $HOME へ symlink し、ツールを入れる
├── configs/              設定の本体。アプリごとに 1 フォルダ
│   ├── agent/            CLI の選択と共通ツール
│   ├── claude/           Claude Code の指示・設定・スキル・hook
│   ├── codex/            Codex の指示
│   ├── fish/             シェル。abbr、関数
│   ├── tmux/             tmux.conf と、リンクを開く・PR を開くスクリプト
│   ├── nvim/             AstroNvim v5 の設定
│   ├── ghostty/          ターミナル
│   ├── git/ gh/ lazygit/ Git まわり
│   ├── mise/             CLI ツールの一覧（fzf、rg、gh、tmux、python …）
│   ├── textlint/         agent の hook が使う textlint のルールと依存定義
│   ├── hammerspoon/      ウィンドウ配置（macOS）
│   ├── karabiner/        キー配置（macOS）
│   ├── wezterm/          ターミナル（macOS・Windows）
│   ├── windows/          Kanata と AutoHotkey（Windows）
│   └── orca/             Orca の自前 plugin（タスクの進み具合のパネル）
├── tools/lazygtd/        lazygtd の旧仕様書（実装なし）
├── docs/                 決まりの文書（このページ、agent-assets.md、configuration.md）
├── tests/                install.sh と tmux のリンクのテスト
└── hooks/pre-commit      gitleaks で秘密情報のコミットを止める
```

まとまりで見ると3層に分かれる。

| 層 | フォルダ | 役割 |
| --- | --- | --- |
| 基本 | `mise`、`fish`、`git`、`gh` | ツールを入れ、シェルとGitの動きを決める |
| 画面 | `ghostty`、`tmux`、`nvim`、`lazygit`、`hammerspoon`、`karabiner` | ターミナル、エディタ、ウィンドウ、キー |
| AIエージェント | `agent`、`claude`、`codex`、`textlint`、`orca` | Claude CodeとCodexの指示、Claudeの文面確認、進み具合のパネル |

最近の変更の大半はAIエージェントの層に入っている（2026年10月20日以降のコミットで変わったファイルの数は、`configs/agent`と`configs/tmux`がそれぞれ100前後、`docs/agent-assets.md`が47、ほかは1桁から十数）。`configs/tmux`の多くは、のちに消した前の窓口（hub）の分。

## 置き場所の対応

`install.sh`がどこに何を置くか。`~/.config/`や`~/.claude/`の中はsymlinkなので、直すときは必ず左の列を編集する。

| ソース | 置き場所 | 置き方 |
| --- | --- | --- |
| `configs/<app>/`（agent、claude、codex、hammerspoonを除く） | `~/.config/<app>` | フォルダごとsymlink |
| `configs/hammerspoon/` | `~/.hammerspoon` | フォルダごとsymlink |
| `configs/agent/` | `~/.config/dotfiles-agent` | 共通コマンドから参照するsymlink |
| `configs/agent/cli.local` | `~/.config/dotfiles-agent-cli` | マシンごとのCLI選択ファイルをsymlink |
| `configs/claude/CLAUDE.md` | `~/.claude/CLAUDE.md` | Claudeを選んだときにsymlink |
| `configs/codex/AGENTS.md` | `~/.codex/AGENTS.md`（`CODEX_HOME`で変更可） | Codexを選んだときにsymlink |
| `configs/claude/skills/<name>/` | `~/.claude/skills/<name>` | Claudeを選んだときだけスキルごとにsymlink |
| `configs/claude/hooks/*` | `~/.claude/hooks/` | ファイルごとにsymlinkし、実行ビットを付ける |
| `configs/claude/*.sh` | `~/.claude/` | ファイルごとにsymlink |
| `configs/claude/settings.json`と`settings.local.json` | `~/.claude/settings.json` | 合成して普通のファイルとして書き出す |
| `configs/git/ignore.shared` | `configs/git/ignore`の先頭の区切りの中 | 書き出す（`configs/git/ignore`はgitignore済み） |

`install.sh`の動き方は3つ。

- 引数なし: fish、ログインシェル、symlink、mise、textlint、lazygtd、選んだagentのCLI、macOSではHomebrew・アプリ・キーリピートまで。
- `--links-only`: symlinkと設定の生成だけ。ネットワークに出ず、symlinkでない本物のファイルは置き換えない。エージェントが反映に使う。
- `--dry-run`: `--links-only`の予定だけを出す。

どれもgitのworktreeからは実行を断る（symlinkが消えるworktreeを指さないように）。

追跡しない、そのマシンだけの設定は次のとおり。中身はコミットされない。

- `configs/fish/**/*.local.fish`、`configs/fish/functions/local/`
- `configs/agent/cli.local`（メインのCLIを指定。初回は Claude、Codex、任意のコマンド名から選択）
- `configs/claude/settings.local.json`（マシン固有のpluginなど）
- `configs/mise/config.toml`（マシン固有のmise設定）
- `configs/git/ignore`（ほかのツールが行を書き足す）
- `configs/hammerspoon/layouts.yml`

詳しくは[`docs/configuration.md`](configuration.md)。

## 普段の使われ方

フォルダどうしは次のようにつながっている。

1. Ghostty（`configs/ghostty/`）を開くと、fish（`configs/fish/`）が起動する。`conf.d/00-init.fish`がmise・direnv・zoxideを有効にし、miseが`configs/mise/config.local.toml`のツール（fzf、rg、gh、tmux、lazygitなど）をPATHに載せる。
2. tmux（`configs/tmux/`）はprefixが`Ctrl-Space`。GhosttyかWezTermで押すとKarabiner（`configs/karabiner/`）が英数キーも送り、IMEをオフにする。`prefix g`でlazygit、`prefix e`でnvim、`prefix p`でPRのURLからworktreeを開く。
3. Claude Codeは`configs/claude/settings.json`で動きが決まる。tmuxのウィンドウ名に状態の印（🟡作業中、🔴確認待ち、🟢終わった）を付けるhook、外に出る文面を止めるhook、textlintのhookがここで配線される。hookの本体は`configs/claude/hooks/`にある。
4. lazygtd は本体で依頼・実行・許可・見張りを扱う。dotfiles のスキルや常駐セッションは不要。
5. 画面に出たリンク（OSC 8）をtmuxでクリックすると`configs/tmux/scripts/open-link.sh`が開く。`.md`はpopupのleaf、ほかのテキストはpopupのnvim、フォルダはFinder。leafの中のリンクもクリックで開く（`leaf-view.py`）。
6. ウィンドウの配置はHammerspoon（`configs/hammerspoon/`）が`Alt`系のキーで行う。

## フォルダごとの詳細

CLI の設定は `configs/claude/` と `configs/codex/`、起動関数は `configs/fish/`、両方に共通のテストは `configs/agent/tests/` に置く。

### リポジトリ直下

| ファイル | 役割 |
| --- | --- |
| `install.sh` | セットアップの起点。Phase 1（sh）でHomebrew・fish・symlink・設定の生成、Phase 2（fish）でフォント・mise・textlint・アプリ（Slack、Ghostty、Raycastなど）・macOSのキーリピート |
| `AGENTS.md` | このリポジトリの共通ルール。Claude Code と Codex の両方への対応、編集、Git、反映手順 |
| `CLAUDE.md` | Claude Code に共通ルール（`AGENTS.md`）を読み込ませる |
| `README.md` | 新しいMacでのセットアップ手順と、含まれる設定の一覧 |
| `.gitignore` | local設定、バックアップ（`*.bak.*`）、`node_modules`などを除く |

### `configs/agent/`

CLIの選択と両方で使うツールを置く。配線と決まりは[`docs/agent-assets.md`](agent-assets.md)。

- `configs/agent/select-cli.sh` はマシンのCLI選択を解決する。インストーラーとfishの `agent` が共用する。
- `configs/agent/scripts/md_to_gdocs.py` はfishの `md-gdocs` から呼ぶ。Markdownの箇条書きをGoogle Docsへの貼り付け用に変換し、pbcopyがなければ標準出力に出す。

| テスト | 確かめること |
| --- | --- |
| `configs/agent/tests/test_md_to_gdocs.py` | `md_to_gdocs.py` |
| `configs/agent/tests/test_launchers.py` | CLI の選択と lazygtd の引数の受け渡し |

### `configs/claude/`

Claude Codeのグローバル指示、設定、スキル、hookを置く。

| ファイル | 役割 |
| --- | --- |
| `configs/claude/CLAUDE.md` | Claude Codeのグローバル指示。シェル、MCPでの外部投稿、情報の管理範囲を定める |
| `configs/claude/settings.json` | 共通の設定。`install.sh`が`settings.local.json`と合成して`~/.claude/settings.json`に書き出す。主な中身は次の一覧 |
| `configs/claude/statusline.sh` | ステータスラインにモデル、コンテキストの使用率のバー、トークン数、費用を出す |
| `configs/claude/file-suggestion.sh` | `@`のファイル候補を`fd`と`fzf`で出す |

`configs/claude/settings.json`の主な中身は次のとおり。

- permission: `defaultMode`は`auto`。`git add`・`commit`・`push`、`rg`、`ls`などは確認なしで許し、`printenv`・`env`・`export`など環境変数を読むものは禁止
- hook: 下の[hookの表](#hookconfigsclaudehooks)の配線
- `language: Japanese`、`tui: fullscreen`、`autoMemoryEnabled: false`（覚えさせたいことはmemoryでなくskillや`CLAUDE.md`に書く）
- 環境変数: subagentのモデルを`sonnet`にする

#### hook（`configs/claude/hooks/`）

置くのはここ、いつ動くかは`configs/claude/settings.json`で決める。

| ファイル | いつ動くか | 何をするか |
| --- | --- | --- |
| `configs/claude/hooks/update-tmux-window-title.sh` | 依頼を送ったとき🟡、確認待ち🔴、終わったとき🟢 | tmuxのウィンドウ名の先頭に状態の印を付ける |
| `configs/claude/hooks/clear-tmux-window-title.sh` | セッションの終了 | 同じウィンドウにほかのClaudeがいなければ印を消す |
| `configs/claude/hooks/clear-green-tmux-window-title.sh` | tmuxでウィンドウを移ったとき（`tmux.conf`のhook） | 🟢だけを消す |
| `configs/claude/hooks/textlint-markdown.sh` | `.md`を書いた直後 | textlintにかけ、指摘があれば書き直させる |
| `configs/claude/hooks/textlint-mcp.sh` | MCPのtoolを呼ぶ前 | 送る本文の日本語をtextlintにかけ、指摘があれば止める |
| `configs/claude/hooks/external-post-guard.py` | MCPのtoolと、ghの書き込みの前 | リンクになっていないチケットID・PR番号、曜日のない日付を止める。通れば、承認の記録があれば通し、無ければ送り先と本文を見せて確認を出す |
| `configs/claude/hooks/approvals.py` | Claude の保護用 hook | 名前を指定した background セッションだけが使える承認記録の照合、一覧と計画の検査 |
| `configs/claude/hooks/approval-gate.py` | Claude の実行前後と許可要求 | エージェント自身の承認を防ぐ。lazygtd が許可を扱う場合は二重回答を避ける。その他の background の未承認操作は拒否する |
| `configs/claude/hooks/lazygtd-approval.py` | 任意の `--on-approval` で指定したとき | TUI の呼び出し元と下書きを確かめ、承認・送信の確認に指定した worker 用の記録を書く |
| `configs/claude/hooks/lazygtd_fast_lane.py` | `external-post-guard.py`と`approval-gate.py`が読む | Lettuce222/lazygtdの変更の流れ（`--repo Lettuce222/lazygtd`の`gh pr create`・`merge`、lazygtdのcheckoutからの`git push origin <ref>:main`、mainにある`scripts/install-local.sh`）を、承認の記録なしで通すかを決める |
| `configs/claude/hooks/tmux-socket-guard.py` | Bashの実行前 | いつも使っているtmuxサーバーを止めるコマンドを止める |
| `configs/claude/hooks/agent-ui-guard.py` | Bashの実行前 | 人が押すボタンやほかのセッションへの入力に届くコマンド（読むだけでないOrcaのCLI、osascriptのUI操作と端末の操作、cliclick、いつものtmuxサーバーへのsend-keysとプログラムの起動、読むだけでないWezTermのCLI、openなどでの端末の起動）を確認に回す。承認の記録があれば通す |
| `configs/claude/hooks/ask-preview-guard.py` | AskUserQuestionの前 | 全部は表示されないpreview（2000文字超え、端末に収まらない行数）と、上の返事を参照する問いを止める。`--check <file>`で下書きを確かめ、`--pages <file>`で本文をpreviewのページに分ける |
| `configs/claude/hooks/gh-wrapper-env.py` | セッションの開始（起動・resume・`/clear`・compact） | `AGENT_GH_WRAPPER_DIR`（無ければfishの設定から読む）に`gh`があれば、Bashツールの`PATH`の先頭に置く。`claude --bg`のセッションは環境をdaemonから受け継ぐため、ラッパーより前にmiseの`gh`が来ることがある |

#### テスト（`configs/claude/tests/`）

`configs/claude/tests/`にある。どれも`python3 -m unittest configs/claude/tests/<ファイル>`で動き、本物のtmuxサーバー・gh・claudeには触らない。

| テスト | 確かめるもの |
| --- | --- |
| `configs/claude/tests/test_approvals.py` | `approvals.py`と`approval-gate.py` |
| `configs/claude/tests/test_lazygtd_approval.py` | `lazygtd-approval.py`（作りもののプロセスの親子と問いで、記録の中身と断る場合） |
| `configs/claude/tests/test_external_post_guard.py` | `external-post-guard.py` |
| `configs/claude/tests/test_lazygtd_fast_lane.py` | `lazygtd_fast_lane.py`と、それを使う2つのhookが、lazygtdの流れだけを通し、ほかのリポジトリや操作の守りを変えないこと |
| `configs/claude/tests/test_tmux_socket_guard.py` | `tmux-socket-guard.py` |
| `configs/claude/tests/test_agent_ui_guard.py` | `agent-ui-guard.py`と、`approval-gate.py`がその呼び出しの記録を使わないこと |
| `configs/claude/tests/test_ask_preview_guard.py` | `ask-preview-guard.py` |
| `configs/claude/tests/test_gh_wrapper_env.py` | `gh-wrapper-env.py`（環境変数・fishからの読み取り、ラッパーが無いときに何も書かないこと） |

Claude の既存の承認記録は引き続きローカルで管理する。

### `configs/codex/`

- `configs/codex/AGENTS.md` はCodexのグローバル指示。シェル、MCPでの外部投稿、情報の管理範囲を定める。Claudeの指示とは別々に編集する。

### `configs/fish/`

シェル。`~/.config/fish`へsymlink。

| ファイル | 役割 |
| --- | --- |
| `configs/fish/config.fish` | ほぼ空。設定は`conf.d/`に分ける |
| `configs/fish/conf.d/00-init.fish` | 対話のときmise、direnv、zoxide、Homebrewを有効にする。`functions/local/`を関数の探し先に足す |
| `configs/fish/conf.d/env.fish` | `XDG_CONFIG_HOME`、`EDITOR=nvim`、fzfの既定 |
| `configs/fish/conf.d/abbreviations.fish` | abbr。`g`→git、`lg`→lazygit、`cl`→claude、`n`→nvim、`gps`→git push、Rails系など |
| `configs/fish/conf.d/fish_frozen_key_bindings.fish`、`configs/fish/conf.d/fish_frozen_theme.fish` | fish 4.3への移行でfishが作ったファイル。色のテーマ |
| `configs/fish/conf.d/local.fish.example` | local設定の雛形 |

関数（`configs/fish/functions/`）は次のとおり。

| 関数 | 何をするか |
| --- | --- |
| `configs/fish/functions/agent.fish` | 選択中のCLIを起動する。`agent --which`で選択を表示 |
| `configs/fish/functions/lazygtd.fish` | リンク表示に使う `LAZYGTD_LEAF_VIEW` を渡す。エージェントの設定は本体に任せる |
| `configs/fish/functions/cd.fish`、`configs/fish/functions/code.fish` | 引数なしなら`ghq list`をfzfで選んで移る、VS Codeで開く |
| `configs/fish/functions/cw.fish` | ghqのリポジトリを`--add-dir`で足して Claude または Codex を起動 |
| `configs/fish/functions/td.fish` | 今のフォルダ名でtmux sessionを作って移る |
| `configs/fish/functions/review-pr.fish` | 自分宛てのレビュー依頼をfzfで選んでcheckout |
| `configs/fish/functions/create-pr.fish`、`configs/fish/functions/plan-issue.fish` | gooseのrecipe（`~/.goose/recipes/`、dotfilesの外）でPRや計画を作る。古い仕組み |
| `configs/fish/functions/md-gdocs.fish` | `md_to_gdocs.py`を呼ぶ |
| `configs/fish/functions/fzf-preview.fish`、`configs/fish/functions/rgopen.fish` | ファイルや行をfzfで探して開く（`rgopen`はemacsで開く） |
| `configs/fish/functions/ls.fish` | `eza`で表示 |
| `configs/fish/functions/killport.fish` | ポートを使うプロセスを止める |
| `configs/fish/functions/fish_prompt.fish`、`configs/fish/functions/fish_user_key_bindings.fish` | プロンプト（パスとgitの状態）、fzfのキーと`Ctrl-G`でコマンドをエディタで直す |
| `configs/fish/functions/b.fish`、`configs/fish/functions/g.fish`、`configs/fish/functions/mux.fish` | bundle、git、tmuxinatorの別名 |

### `configs/tmux/`

`~/.config/tmux`へsymlink。READMEでは「明示的に起動する予備」の扱い。

| ファイル | 役割 |
| --- | --- |
| `configs/tmux/tmux.conf` | prefixは`Ctrl-Space`、`-`と`\|`で分割、`hjkl`で移動、vi風のコピー。TokyoNightに合わせた色。OSC 8のリンクのクリックを`open-link.sh`へ渡す。ウィンドウを移ると🟢を消す |
| `configs/tmux/scripts/open-link.sh` | クリックしたリンクを開く。`.md`はpopupのleaf（無ければnvim）、テキストはpopupのnvim、フォルダはFinder、それ以外は既定のアプリ |
| `configs/tmux/scripts/link-opener/open`、`configs/tmux/scripts/link-opener/xdg-open` | leafがリンクを開くときに呼ぶ`open`の代わり。宛先を`leaf-view.py`へ送る |
| `configs/tmux/scripts/leaf-view.py` | leafを起動し、中のリンクを普通のクリックで開けるようにする。tmuxの外でも動く |
| `configs/tmux/scripts/tm-pr.fish` | `prefix p`。PRのURLを貼ると、ghqでリポジトリを探し、`<repo>.worktrees/<branch>`にworktreeを作ってwindowを開く |

テストは`tests/test_open_link.py`と`tests/test_leaf_links.py`。

### `configs/nvim/`

AstroNvim v5のテンプレートから作った設定。`~/.config/nvim`へsymlink。

| ファイル | 役割 |
| --- | --- |
| `configs/nvim/init.lua` | lazy.nvimを入れて`lazy_setup`と`polish`を読む |
| `configs/nvim/lua/lazy_setup.lua` | AstroNvim本体、leaderは`Space` |
| `configs/nvim/lua/community.lua` | AstroCommunityから取り込むもの。tokyonight、言語pack（lua、json、bash、fish、toml、yaml）、auto-save、octo、diffview、render-markdown |
| `configs/nvim/lua/plugins/astrocore.lua` | 相対行番号、折り返しなし、バッファ移動のキー |
| `configs/nvim/lua/plugins/astroui.lua` | 背景を透過にする色の上書き |
| `configs/nvim/lua/plugins/astrolsp.lua` | Gemfile と .rubocop.yml があるプロジェクトで、mise と Bundler を使って RuboCop LSP を起動する |
| `configs/nvim/rubocop.yml` | プロジェクトの設定を継承し、エディタ用に字下げと演算子の空白の規則を追加する |
| `configs/nvim/lua/plugins/conform.lua` | 保存時に stylua、shfmt、fish_indent、taplo、prettier、htmlbeautifier（.html.erb）を使い、専用ツールがない場合は LSP で整形する |
| `configs/nvim/lua/plugins/mason.lua` | Mason で htmlbeautifier をインストールする |
| `configs/nvim/lua/plugins/lint.lua` | shellcheckとfishのlint |
| `configs/nvim/lua/plugins/neo-tree.lua`、`configs/nvim/lua/plugins/snacks.lua` | 隠しファイルとgitignore済みのファイルも出す |
| `configs/nvim/lua/plugins/none-ls.lua`、`configs/nvim/lua/plugins/treesitter.lua`、`configs/nvim/lua/plugins/user.lua`、`configs/nvim/lua/polish.lua` | テンプレートのまま。先頭の`if true then return`で無効 |
| `configs/nvim/lazy-lock.json` | pluginの版の固定 |
| `configs/nvim/README.md`、`configs/nvim/.luarc.json`、`configs/nvim/.neoconf.json`、`configs/nvim/.stylua.toml`、`configs/nvim/selene.toml`、`configs/nvim/neovim.yml` | テンプレートに付いてきた説明とLuaの開発ツールの設定 |

### `configs/ghostty/`

| ファイル | 役割 |
| --- | --- |
| `configs/ghostty/config` | フォントはUDEV Gothic NF、テーマはTokyoNight Storm、`Ctrl-\`と`Ctrl--`で分割。OSC 8のリンクはtmuxのクリックで開くので、Ghosttyでは無効にする |

### `configs/git/`

`~/.config/git`へフォルダごとsymlink。

| ファイル | 役割 |
| --- | --- |
| `configs/git/config` | 名前とnoreplyのメール、コミットとtagにSSH署名、pagerは`delta`、`merge.conflictStyle=zdiff3` |
| `configs/git/ignore.shared` | 全リポジトリで無視するもの（`.claude/settings.local.json`、`.claude/worktrees/`）。`install.sh`が`configs/git/ignore`に書き出す |

署名の鍵のパスなどマシン固有のgitの設定は、追跡しない`~/.gitconfig`に書く。

### `configs/gh/`

| ファイル | 役割 |
| --- | --- |
| `configs/gh/config.yml` | ghの設定。別名`co`→`pr checkout` |
| `configs/gh/hosts.yml` | github.comのユーザー名（トークンは入れない） |

### `configs/lazygit/`

| ファイル | 役割 |
| --- | --- |
| `configs/lazygit/config.yml` | アイコンを出し、差分を`delta`で描く |

### `configs/mise/`

`~/.config/mise`へフォルダごとsymlink。

| ファイル | 役割 |
| --- | --- |
| `configs/mise/config.local.toml` | dotfilesが入れるCLIツールの一覧（fd、fzf、rg、gh、ghq、tmux、lazygit、delta、eza、zoxide、leaf、node、python、go、各種のlinter）。`minimum_release_age = "7d"`で出たばかりの版は入れない |
| `configs/mise/default-python-packages` | pythonを入れたときにpipで入れるライブラリ（PyYAML） |

`config.toml` はマシン固有の設定として Git 管理外。`mise use -g` は `config.toml` に書く。

### `configs/textlint/`

`~/.config/textlint`へsymlink。agentのhook（`textlint-markdown.sh`、`textlint-mcp.sh`）が使う。

| ファイル | 役割 |
| --- | --- |
| `configs/textlint/.textlintrc.json` | AIの書く日本語向けのルール2つ（`preset-ai-writing`、`preset-ai-words-ja`） |
| `configs/textlint/package.json`、`configs/textlint/package-lock.json` | 依存バージョンを固定する。`install.sh` がこの2ファイルを `~/.local/share/textlint/` にコピーし、そこで `npm ci` を実行する |

### `configs/hammerspoon/`

macOSのウィンドウ配置。`~/.hammerspoon`へsymlink。

| ファイル | 役割 |
| --- | --- |
| `configs/hammerspoon/init.lua` | `layouts.yml`を読んでhotkeyを登録。`Alt+H/L`で左右のウィンドウ、`Alt+J/K`で隣のモニタ、`Alt+U/I/O`で左半分・右半分・全画面（`Shift`付きで隣のモニタへ移して）、`Cmd+Alt+Ctrl+R`で読み直し |
| `configs/hammerspoon/modules/yaml_loader.lua`、`configs/hammerspoon/lib/tinyyaml.lua` | YAMLを読む |
| `configs/hammerspoon/modules/keybinder.lua` | layoutごとのhotkeyの登録 |
| `configs/hammerspoon/modules/layout_manager.lua` | layoutの適用と、押すたびの切り替え |
| `configs/hammerspoon/modules/window_utils.lua` | ウィンドウの配置、アプリの起動、画面の扱い |
| `configs/hammerspoon/layouts.yml.example` | 共有してよいlayoutの例。実際の`layouts.yml`は追跡しない |
| `configs/hammerspoon/CLAUDE.md`、`configs/hammerspoon/references/layouts.md` | 変更するときの決まりと、YAMLの書き方 |

### `configs/karabiner/`

macOSのキー配置。`~/.config/karabiner`へsymlink。

| ファイル | 役割 |
| --- | --- |
| `configs/karabiner/karabiner.json` | 有効な設定。Caps LockをControlに、OptionとCommandの単体押しで英数・かな、GhosttyとWezTermでCtrl-Space（tmuxのprefix）を押すとIMEをオフ、Emacs風のキー、ChromeのCtrl-Tabを拡張機能へ |
| `configs/karabiner/assets/complex_modifications/` | Karabinerの画面から読み込むルールの元（Emacs風のキー、日本語環境向け、ChromeのCtrl-Tab、全角スペースを半角に） |

### `configs/wezterm/`

macOSとWindowsで使うターミナル。`~/.config/wezterm`へsymlink。

| ファイル | 役割 |
| --- | --- |
| `configs/wezterm/wezterm.lua` | 配色、フォント、`Ctrl+\`と`Ctrl+-`での分割。WindowsではWSLのUbuntuでfishを開く。URLは修飾キー付きのクリックで、`http`と`https`だけを開く。macOSでは、キーをGhosttyの既定に合わせ、ウィンドウにフォーカスを当てるクリックを中のプログラムにも渡す |

### `configs/windows/`

Windowsネイティブで使うキーとウィンドウの設定。`install.sh`は`~/.config/windows`へsymlinkするだけで、Windowsでは手で読み込ませる。

| ファイル | 役割 |
| --- | --- |
| `configs/windows/kanata.kbd` | Kanataの設定。Ctrlなどの単体押しでIMEのオン・オフ、F13をCmd（左Ctrl）に、F14でEmacs風のキー |
| `configs/windows/mac-window-keys.ahk` | AutoHotkey v2。Hammerspoonと同じ`Alt+U/I/O`と`Alt+H/J/K/L`で、ウィンドウの配置とフォーカスを動かす |

### `configs/orca/`

Orca（エージェントを並べて動かすアプリ）の自前plugin。`~/.config/orca`へsymlinkするが、Orcaはこのフォルダを読まない。Milestone (local)は`orca plugin dev load ~/.config/orca/plugins/milestone`で開発フォルダーとして読み込む。カタログを使わないので自動更新は無い。前にあったHub (local)（hub v2のデスクと窓口への知らせ）は、仕事の項目をlazygtdに移したので消した（2026年11月30日）。

| ファイル | 役割 |
| --- | --- |
| `configs/orca/plugins/milestone/` | Milestone (local)。Orcaのターミナルで起動したClaude Codeにゴール付きのタスクを書かせ、フォーカス中のワークスペースのゴールとマイルストーンを右サイドバーに出す。見るだけで、セッションへの送信も許可の返答もしない。[andoshin11/orca-milestone](https://github.com/andoshin11/orca-milestone)（MIT）から表示の部分だけを持ってきた。出典と除いた部分は`NOTICE.md`、テストは`node --test test/` |

### `tools/`

[lazygtd の旧 Hub 版仕様](../tools/lazygtd/SPEC.md) を参照資料として置く。実装は別リポジトリ。`tools/install-lazygtd.sh` は通常セットアップで `~/.local/bin/lazygtd` が未導入のときだけ公式の配布バイナリを取得する。リリースは GitHub API でなく `releases.atom` から探し、タグの版がいちばん高いものを選ぶ。
Windowsネイティブは `tools/install-lazygtd.ps1` を個別に実行する。シェル版と同じく `releases.atom` から公開済みの最新版（プレビュー版も対象）を選び、
ZIPのSHA-256をチェックサム一覧と比べる。

### `docs/`

| ファイル | 役割 |
| --- | --- |
| `docs/overview.md` | このページ |
| `docs/agent-assets.md` | `configs/agent/`、`configs/claude/`、`configs/codex/`の決まりの全文。hookの細かい判定、承認の記録 |
| `docs/configuration.md` | per-machine設定、`settings.json`の合成、gitのglobalのignore、mise、`--links-only`、tmuxのリンク、新しいアプリの足し方 |

### `tests/`

リポジトリ直下のテスト。`python3 -m unittest tests/<ファイル>`で動く。

| ファイル | 確かめるもの |
| --- | --- |
| `tests/test_install_links_only.py` | `install.sh --links-only`と`--dry-run`。一時ディレクトリを`HOME`にし、brewなどは偽物に差し替える |
| `tests/test_lazygtd_install.py` | 配布バイナリの取得、検証、atom からのリリースの選び方、失敗時に既存のインストールが残ること（Unix） |
| `tests/test_lazygtd_install_windows.ps1` | Windows PowerShell 5.1で同じインストールの検証（通信なし） |
| `tests/test_open_link.py` | `open-link.sh`がリンクの種類ごとに正しいもので開くこと |
| `tests/test_leaf_links.py` | leafの中のリンクが、クリックで種類ごとに正しいもので開くこと |
| `tests/test_overview.py` | 追跡しているファイルがすべてこのページに載っていること、このページに載っているパスが実在すること |

### `hooks/`

| ファイル | 役割 |
| --- | --- |
| `hooks/pre-commit` | gitleaksで、ステージした変更に秘密情報が無いか確かめる。`install.sh`は有効にしないので、使うにはgitのhookとして手で配線する |

## 変更の追い方

変更の履歴は git で確認できる。

```fish
# 最近入ったコミットを、変わったファイルと一緒に見る
git log --since='1 week ago' --stat --pretty='%n%ad %s' --date=short

# フォルダごとに絞る
git log --oneline -- configs/agent/ configs/claude/ configs/codex/
git log --oneline -- configs/tmux/ configs/fish/

# 前回見たところから今までの差分（見た位置はtagで残しておく）
git diff --stat reviewed..origin/main
git tag -f reviewed origin/main
```

コミットのscopeでも絞れる。`feat(agent)`・`fix(agent)`は窓口・worker・hook、`feat(tmux)`はtmuxのリンクや表示、`feat(install)`は`install.sh`、`fix(mise)`はツールの一覧。

ここ3週間ほどの大きな流れは次のとおり。

- 2026年10月29日〜11月4日: tmuxのwindowでworkerを動かす窓口（hub）を作り、外に出る文面のhook（`external-post-guard.py`）、`install.sh --links-only`、`report-writing`を足した。Codexの管理はやめた。
- 2026年11月4日〜11月6日: hubを消し、`claude --bg`と`claude agents`だけで組む`orchestrator`に置き換えた。案件の一覧（`cases.py`）、見張りのworker（`agents-watch`）、承認の記録（`approvals.py`、`approval-gate.py`）を足した。
- 2026年11月9日〜11月10日: 案件の一覧にworkerの状態とTODOの急ぐ順を出し、tmuxのリンクで`.md`をleafで開くようにした。miseの設定を`config.local.toml`へ、gitのglobalのignoreを`ignore.shared`からの生成へ移した。SlackやPRのスレッドと紛らわしいので、backgroundのエージェントの呼び方を「スレッド」から「worker」に改め、skillを`agents-worker`（`agents-thread`は互換の別名）、`approvals.py`の`--thread`を`--worker`、作業場所を`~/hub/workers/`にした。
- 2026年11月11日: workerにゴール単位で任せて数時間続けさせるようにした。workerは取り消せる判断を推奨で決めて「決めたこと」にまとめ、窓口は急ぎでない知らせを案件にためて「どうなった？」で案件ごとに渡す。見張りは知らせに急ぎかどうかを付ける。
- 2026年11月30日: 仕事の項目をlazygtdに移し、窓口・worker・見張りはlazygtdのCLIで項目と問いを扱うようにした。窓口への知らせは`lazygtd_events.py`に替え、OrcaのHub (local)（デスク、知らせ、カード）、`cases.py`、`asks.py`、`gtd-lint.py`と`gtd.py`の書き込みを消した。
- 2026年12月1日: 窓口をbackgroundのセッションとして常駐させた。lazygtdのTUIを開いたときと見張りが`ensure_orchestrator.py`で窓口を起こし、`orchestrator`はattachする。`lazygtd_events.py wait`は同時に1つだけ読むようにした。
- 2026年12月21日: backgroundのClaudeのログイン切れと、窓口の`wait`の止まりを`ensure_orchestrator.py`が知らせるようにした。窓口は`wait --timeout 3000`でアイドルの60分の停止を避け、使われていない承認の記録は10分ごとに知らせ直す。workerを`--resume`するときは`-n`で名前を保つ。

## このページを保つ

フォルダやファイルを足す・消す・役割を変えるときは、このページの該当の節も直す。`tests/test_overview.py`が、追跡しているファイルの載せ忘れと、消したファイルの載せっぱなしを見つける。

```fish
python3 -m unittest tests/test_overview.py
```

フォルダとして載せたもの（末尾が`/`のパス）は、その下のファイルをまとめて載せたものとみなす。
