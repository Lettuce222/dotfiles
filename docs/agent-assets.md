# AI agent assets

グローバル指示は Claude Code 用の `configs/claude/CLAUDE.md` と Codex 用の `configs/codex/AGENTS.md` で別々に管理する。
リポジトリ直下の `AGENTS.md` と `CLAUDE.md` は、このリポジトリだけに適用する。
`install.sh` はマシンで選んだ CLI に合わせて配置する。選択方法は [設定ガイド](configuration.md#メインの-coding-agent-cli) を参照。

## 配置

| 資産 | Claude Code | Codex |
| --- | --- | --- |
| グローバル指示 | `~/.claude/CLAUDE.md` | `${CODEX_HOME:-~/.codex}/AGENTS.md` |
| スキル | `~/.claude/skills/<name>` | dotfiles からは配置しない |
| Claude の hooks | `~/.claude/hooks/` | Claude 専用 |

共通ツールは `~/.config/dotfiles-agent` 経由でどちらからも使える。
`configs/claude/skills/` は Claude Code 専用。新しいスキルを追加しても Codex には配らない。
「その他」を選んだ CLI は、専用の引数や hooks を付けずに今のターミナルで開く。

`settings.json`などClaude Code本体の設定ファイルは`configs/claude/`に置く。`settings.json`だけはsymlinkせず、`install.sh`が`settings.local.json`と合成して書き出す（[`configuration.md`](configuration.md)を参照）。

Claude Code から hook の移動を含む更新を取り込むときは、dotfiles のルートで
`git pull --ff-only && ./install.sh --links-only` を一度に実行する。
更新とリンクの反映を分けると、次のコマンドを実行する前に古い hook の参照が切れることがある。

## lazygtd

実装用 worktree、エージェント起動、追加指示、実行の許可、見張りは lazygtd 本体の機能。
fish はリンク表示用の設定だけを渡す。Claude の既存 hook は独立して維持する。
Claude の実行許可は起動ごとの hook で扱う。任意の承認記録を使う場合は、宛先を明示した Claude の worker に限定する。Codex はこれらの hook を使用しない。

## Skill

skillは、作業の種類ごとに必要なときだけ読み込まれる。グローバル指示には、特定の作業でしか使わない知識を置かず、skillに移す。

Claude Codeのauto memoryは`settings.json`の`autoMemoryEnabled: false`で止めている。覚えさせたい振る舞いは、memoryではなくskillや`CLAUDE.md`に書く。memoryは決まりと食い違っても気づきにくいため。


スキルに付けるスクリプトはスキルのディレクトリに置く。
fish の `md-gdocs` は独立した `configs/agent/scripts/md_to_gdocs.py` を使う。
Claude 専用のテストは `configs/claude/tests/`、両 CLI の起動と共通ツールのテストは `configs/agent/tests/` に置く。

## スキルのリンク

以前の共通指示・スキル・hooks のリンクは、選択した CLI にかかわらず、この checkout の旧配置を指すものだけを新しい原本へ付け替える。
未選択の CLI に新しい設定は追加しない。

`~/.claude/skills/` にはほかの方法で導入したスキルもあるため、個別にリンクする。
どの CLI を選んでも、この checkout の同名の原本を指すリンクのうち、
`~/.agents/skills/` に配置していたものと、`~/.claude/skills/` で原本がなくなったものを外す。
`~/.agents/skills` 自体がこの checkout のスキル一覧へのリンクなら、そのリンクだけを外す。
ほかの場所を指すリンクや個別に導入したディレクトリは残す。

`~/.claude/`のhistory、sessions、cacheなどの動的ファイルは管理しない。

## Claude Code の hook の配線

hook scriptの配置（`configs/claude/hooks/`）と発火設定（`configs/claude/settings.json`）は分ける。

### textlint

`textlint-markdown.sh`はClaude Codeの`PostToolUse`（`Write|Edit`）で、書き込まれた`*.md`をtextlintにかける。指摘があればexit 2でagentへ返し、書き直させる。

- ルールと依存バージョンは `configs/textlint/` に置き、`~/.config/textlint` からリンクする。
- `install.sh` が `package.json` と `package-lock.json` を `~/.local/share/textlint/` にコピーし、そこで `npm ci` を実行する。`--links-only` ではインストールしない。
- Claude の hook は新しい場所を優先し、未移行の環境では以前の `~/.config/textlint/node_modules/` も探す。どちらにもなければ検査をスキップする。
- Codex などから直接検査するときは `~/.local/share/textlint/node_modules/.bin/textlint --config ~/.config/textlint/.textlintrc.json FILE.md` を使う。

`textlint-mcp.sh`はClaude Codeの`PreToolUse`（全MCP tool）で、tool inputのうち本文らしいkey（`body`、`description`、`comment`、`text`など）の日本語をtextlintにかける。指摘があればexit 2で送信を止める。特定のserviceやtool名には依存させない。コードが入る`content`は対象外にする。`CLAUDE.md`の「まず.mdに下書きする」ルールを機械的に担保するためのhook。

### 外部送信の確認

`external-post-guard.py`はClaude Codeの`PreToolUse`で、外に出る文面や操作を実行する前に確かめる。対象は全MCP toolのうち本文らしいkeyを持つ入力と、ghの書き込み（`gh pr`の`create`・`comment`・`review`・`merge`・`ready`・`edit`・`close`・`reopen`、`gh issue`の`create`・`comment`・`edit`・`close`・`reopen`、読むだけでない`gh api`）。

- リンクになっていないチケットID（`ABC-123`）とPR番号（`#123`）があればexit 2で止める。リンクの表示名はIDそのものにする
- 曜日のない日付（`11/4`、`11月4日`、`2026-11-04`）があればexit 2で止める。`11/4(水)`のように日付の直後に曜日を書く
- 通った場合、TUI の承認の記録と一致すれば`permissionDecision: "allow"`を返して記録を消す（下の「承認の記録」を参照）。一致しなければ`"ask"`を返し、利用者に確認させる
- `"ask"`の理由の文には、送り先（ghのコマンド。`--body`で直接渡した本文は`<本文>`に置き換える。MCPはツール名と本文以外の引数）と送る本文（`--body-file`・`-F key=@file`のファイルは中身を読む）を載せ、ダイアログで何が送られるかを見られるようにする。本文は先頭1500文字で切り、切ったことと全体の文字数を書く
- 読むだけの`gh api`（GETで本文を持たない呼び出し）は対象にしない
- コマンドは`&&`・`;`・`|`・改行で分け、`bash -c`・`eval`・`$(…)`の中も見る。`env`や`X=y`を前に付けても同じに扱う。引数の文字列の中に書いたghの文字（`printf '%s' 'gh …'`など）は実行ではないので対象にしない
- `gh` は絶対パスで呼んでも同じに扱う。`settings.json` の `if` は `Bash(*gh *)` にして、パスで呼んだときも発火させる
- 送る前の下書きは`external-post-guard.py --check <file>...`で同じ決まりに当てられる。指摘をファイルごとに標準出力へ出し、指摘があればexit 1、無ければ0、ファイルが無いときは2で終わる。決まりは送り先で変わらない（MarkdownのリンクもSlackのリンクも通す）ので、送り先は渡さない
- ghの書き込みを`settings.json`の`permissions.ask`には書かない。PreToolUse hookの`allow`ではaskのルールを飛ばせず、承認の記録があってもダイアログが出てしまうため。確認はこのhookの`ask`で出す

テストは`python3 -m unittest configs/claude/tests/test_external_post_guard.py configs/claude/tests/test_approvals.py`で実行する。

`textlint-mcp.sh`と同じく、特定のserviceやtool名には依存させない。

### Claude の実行許可と承認記録

`approval-gate.py` は端末の対話セッションでは通常の確認を残す。セッション名には管理権限を与えない。

- lazygtd が実行ごとに許可 hook を入れた場合、`LAZYGTD_WORKER_HOOKS=1` と DB の絶対パス、項目 ID、実行 ID が渡る。`PermissionRequest` ではこの設定の hook は回答を控え、lazygtd の hook が実行を照合して TUI に許可を求める。環境変数は許可の根拠にしない。
- それ以外の background セッションは、既存の例外か対応する承認記録がなければ許可要求を拒否する。必要な判断を作業報告に残して停止する。対話セッションや、セッションを特定できない場合には Claude の確認画面に委ねる。
- `PreToolUse` では全セッションで承認記録の書き込み、`lazygtd-approval.py` の直接実行、lazygtd の問いへの代理回答を止める。`approval` と `send` の登録には本人の background セッションの名前を `action.worker` に指定する。下書きと計画の検査も行う。
- `PreToolUse` で記録を使った場合は、同じセッションと同じ入力の確認に限って一度だけ再利用できる。実行後または失敗時に印を消す。外部送信と端末操作の確認はそれぞれの専用 hook が扱う。

テストは `python3 -m unittest configs/claude/tests/test_approvals.py` で実行する。

### lazygtdの変更の流れは承認なしで通す

持ち主は、lazygtd（Lettuce222/lazygtd）の体験の変更を、承認を待たずにmainへ入れて手元のlazygtdにすぐ反映させると決めた。`lazygtd_fast_lane.py`が、その流れの呼び出しだけを見分け、`external-post-guard.py`と`approval-gate.py`が承認の記録なしで`allow`を返す。流れそのものはlazygtdの`CLAUDE.md`に書いてある。

- `gh pr create`・`gh pr merge`で、`--repo`（`-R`）がちょうど1つで`Lettuce222/lazygtd`のもの。`--admin`は通さない。`external-post-guard.py`は文面の決まり（リンク、曜日）を先に確かめ、違反すれば今までどおりexit 2で止める。承認の記録は使わない（消さない）
- `git push [-u] origin <ref>:main`（`main`、`<ref>:refs/heads/main`も）で、hookに渡る`cwd`のcheckoutの`origin`がLettuce222/lazygtdのもの。force（`--force`・`-f`・`+`）や削除、ほかのremoteは通さない
- `[sh|bash] <lazygtdのcheckout>/scripts/install-local.sh [--force]`で、そのファイルの中身がcheckoutの`origin/main`にあるものと同じもの。worktreeで書き換えたスクリプトは通さない
- どれも、1つの素のコマンドのときだけ通す。演算子（`;`・`&&`・`|`）、リダイレクト、`$`・バッククォート、バックスラッシュ、改行、`X=y`や`env`の前置きがあれば通さず、今までどおりの扱いに戻る
- ghの書き込みは`approval-gate.py pre`では触らず`external-post-guard.py`に任せる。`approval-gate.py permission`（ダイアログの直前）は3つとも`allow`を返す
- `lazygtd_fast_lane.py`はhookの本体（symlinkの先）と同じディレクトリから読む。読めないとき（古いcheckout）は、どのhookも今までどおり承認を求める
- PreToolUseの`allow`がauto modeの分類器を飛ばすかは、決まっていない。分類器に止められたら、workerは「要判断」を報告する

テストは`python3 -m unittest configs/claude/tests/test_lazygtd_fast_lane.py`。

### lazygtd の TUI で承認記録を作る場合

任意の `--on-approval` で `lazygtd-approval.py` を指定すると、ユーザーが TUI で承認・送信の確認を読んで承認したときだけ、指定した worker に 1 回分の記録を書く。実行中の許可要求を TUI に表示するためにこの設定を足す必要はない。

- 記録は `~/hub/state/approvals/` または `AGENT_APPROVALS_DIR` に置く。`approvals.py` は `list`、`show --question ID`、`plan FILE` に対応する。CLI の `add` は廃止した。
- Bash のコマンド全文と本文ファイル、MCP のツール名・引数・本文を照合する。計画は呼び出しごとに 1 件ずつ承認する。記録は通常 30 分、計画は最大 3 時間で失効する。
- `lazygtd-approval.py`は、次のすべてを確かめてから、問いの中身から記録を1件書く（`question`に問いのID、`source: "lazygtd"`）
  - tokenのファイル（`LAZYGTD_APPROVAL_TOKEN_FILE`）の中身が、JSONの`token`と同じ
  - 親が`~/.local/bin/lazygtd`の実体で、その親がシェル（fish・zsh・bash・sh）。`script`やpythonなどのptyの中で動かしたlazygtdは断る
  - 祖先にClaude Code（`claude`、`…/claude/versions/…`、npmの`claude-code`）が無く、`/usr/bin/login`（OrcaとGhosttyの端末。WezTermは`wezterm.lua`の`default_prog`で通す）か、いつものtmuxのサーバー（`-L`・`-S`なし）がある
  - 下書きがあれば、今の中身のsha256が問いのものと同じ。Bashのコマンドが読む本文のファイル（`--body-file`など）は、問いの下書きだけ。MCPの本文は下書きの中身
  - `action.worker` は英数字で始まる英数字・ピリオド・アンダースコア・ハイフンの 64 文字以内。起動前の名前も使える。宛先を省略した記録や別名の記録は使えない。
- lazygtdのCLIからは承認できない（`questions ID 1`は承認・送信の確認の問いには断られる）。答えを書けても、記録はTUIのhookでしか書かれない
- 守れる範囲は`approvals.py`と同じ。CLIで答える、hookを直接呼ぶ、TUIをptyの中で動かす、端末に文字を打つ（`agent-ui-guard.py`が止める）といった、うっかりと素直な試みは止める。同じユーザーのプロセスは記録のファイルを直接書けるので、悪意のあるプロセスは防げない
- テストは`python3 -m unittest configs/claude/tests/test_lazygtd_approval.py`

### tmuxのサーバーを守る

`tmux-socket-guard.py`はClaude Codeの`PreToolUse`（`Bash`）で、いつも使っているtmuxサーバーを止めるコマンドをexit 2で止める。tmuxの中では環境変数`TMUX`が`TMUX_TMPDIR`より優先されるので、テストで`TMUX_TMPDIR`を変えても本物のサーバーに届く。別のサーバーを確実に選べるのは`-L`と`-S`だけ。

- `-L`も`-S`も付けない`tmux kill-server`は、どのセッションでも止める
- `TMUX_TMPDIR`や`unset TMUX`でサーバーを分けようとしているのに、`-L`も`-S`も付けないtmuxを実行するコマンドも止める
- 見るのはコマンドラインだけで、実行するスクリプトの中のtmuxは見えない

実行ビットに頼らないよう、`settings.json`からは`python3`で呼ぶ。テストは`python3 -m unittest configs/claude/tests/test_tmux_socket_guard.py`で実行する。

### エージェントに承認のボタンを押させない

`agent-ui-guard.py`はClaude Codeの`PreToolUse`（`Bash`）で、人が押すボタン（Claude の確認ダイアログ、lazygtdのTUIの問い）や、ほかのセッションへの入力に届くコマンドを、どのセッションでも確認に回す。エージェントが自分の操作を承認できないようにするため。

- OrcaのCLIは、読むだけのサブコマンド（`status`、`worktree ps/list/show/current`、`terminal list/read/show`、`agent list/show/read`、`plugin list/logs/validate/inspect/test/check/types/release-entry/shot`、`repo list/show`、`project list`、`agent-context`、`--help`）だけを通す。`orca computer`、`orca terminal send`、`orca plugin dev request`・`dev load`・`install`・`update`・`enable`・`catalog add`などは止める。`orca plugin shot`も`--act`・`--scenario`を付けたものはパネルを押すので止める。CLIはパスで呼ばれても、`sh -c`・`eval`・`$(...)`の中でも見る
- `osascript`は、System Eventsや`click`・`keystroke`・`key code`を含むスクリプト、端末のアプリ（Ghostty、Terminal、iTerm2、WezTermなど）を操作するスクリプト（`do script`、`input text`、`send key`など）、`.command`のファイルを開くスクリプトを止める。通知や、アプリのIDと版の問い合わせは通す。`-e`の文と、渡されたファイルの中身を読む。読めないファイルや標準入力から読むものも止める。`cliclick`はいつも止める
- tmuxは、ペインに打ち込むコマンド（`send-keys`、`send-prefix`、`paste-buffer`）、ファイルや標準入力からコマンドを読むもの（`source-file`、`tmux -C`）を止める。サーバーにプログラムを起動させるものも止める（コマンドを付けた`new-window`・`split-window`・`new-session`・`display-popup`・`respawn-pane`・`pipe-pane`、`run-shell`、`if-shell`、`bind-key`、`set-hook`、`#(...)`など）。コマンドを付けずに窓を開くものと、読むだけのものは通す。`\;`で続けたものも見る。`-L`・`-S`で別のサーバーを選んだものは通す（`default`を指すものは止める）。TUIを試すときは`tmux -L <名前> new-session -d '<コマンド>'`を使う
- 端末の起動は、`open`で端末のアプリ、`.command`・`.tool`・`.terminal`のファイル、実行できるスクリプトを開くもの、アプリの中のバイナリ、読むだけでない`ghostty`を止める。`open -R`と、`open -a <エディター>`でファイルを開くものは通す。端末やtmuxのサーバーが起動したプログラムはClaude Codeの子にならず、`lazygtd-approval.py`が人の端末と見分けられないため
- WezTermは、読むだけのもの（`cli list/list-clients/get-text/get-pane-direction`、`show-keys`、`ls-fonts`、`--help`）だけを通す。`cli send-text`・`spawn`・`split-pane`、`start`、`wezterm-gui`、`wezterm-mux-server`、`nc`と`socat`でのsocketへの接続は止める
- `wezterm.lua`の書き換えは止めない。中のLuaは画面に文字を打てるので、自動の読み直しを切ってある。それでも、開き直したとき、Cmd+Rを押したとき、macOSの外観（ライト・ダーク）が変わったときに読まれる
- 止めたものは、そのセッション向けの承認の記録（`approvals.py`）と一致すれば1回だけ通す。無ければ`ask`を返し、対話のセッションでは人がダイアログで決め、worker では上記の実行許可の手順を使う。`approval-gate.py pre`はこれらの呼び出しの記録を使わない（2つのhookで同じ記録を取り合わないように）
- 見るのはコマンドラインだけで、実行するスクリプトの中（端末やtmuxの操作、socketへの直接の接続を含む）や、nodeから動かしたOrcaのCLIは見えない。同じユーザーで動くので、間違いと素直な試みを止めるもので、サンドボックスではない

`settings.json`からは`python3`で呼ぶ。テストは`python3 -m unittest configs/claude/tests/test_agent_ui_guard.py`。

### AskUserQuestionのpreview

Claude Code（2.1.322で確認）は、AskUserQuestionの選択肢のpreviewを、全部出せるときだけ出す。

- 2000文字（UTF-16の単位。絵文字は2）を超えるpreviewや、結合文字・ゼロ幅の文字が9個以上続くpreviewは、丸ごと伏せられ、「preview cannot be shown in full — compare the option labels and descriptions instead」と出る
- 出せるpreviewも、幅は「端末の列 − 38」で折り返され、「端末の行 − 26」行を超えた分は「N lines hidden」で切られる。Markdownの表は枠の行が増え、幅が足りないと崩れる
- 問いの文は2000文字で切られる

ユーザーは本文を問いのダイアログだけで読む。上のチャットは動き続けていて遡りにくいので、本文を前の返事に載せて参照させない。

`ask-preview-guard.py`はClaude Codeの`PreToolUse`（`AskUserQuestion`）で、全部出ないpreviewと切られる問いの文、問いの文・header・選択肢のlabelと説明がダイアログの外（「上の返事」「上記」「前に載せた」など）を参照している問いをexit 2で止め、`--pages`でページに分けてpreviewに載せるよう返す。previewの中（送る本文そのもの）は参照の言葉では止めない。端末の大きさは、セッションのtmuxのペイン（`$TMUX_PANE`）、制御端末、既定の100x40の順に取る。見える行は2行の余裕を引いて数える。

- 下書きは`ask-preview-guard.py --check <file>...`で同じ基準に当てられる。ファイルごとに1行出し、全部出ないものがあればexit 1、無ければ0、ファイルが無いときは2で終わる
- `ask-preview-guard.py --pages <file>...`は、下書きをpreviewに収まるページに分け、JSONで出す。`pages`はページ（labelは下書きのファイル名と「1/2」などのページ）、`calls`はページを読む問い（1問に2〜4ページの選択肢）をAskUserQuestionの1回の呼び出し（4問まで）ごとにまとめたもの。最後の呼び出しは、承認の問いを足せるよう3問までにする。1ページに収まったときは`calls`が空になる
- ページは下書きの行をそのまま分ける。表は1ページに収まれば切らない。1ページに収まらない長い行は途中で分け、幅か高さの足りない表は`|`を`\|`にして行のまま見せる
- Claude Codeの上げ方で上限が変わりうる。previewが伏せられたのにhookが通したときは、本体の`preview cannot be shown in full`の周りの判定を見直す

`settings.json`からは`python3`で呼ぶ。テストは`python3 -m unittest configs/claude/tests/test_ask_preview_guard.py`で実行する。
