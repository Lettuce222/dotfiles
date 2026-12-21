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
Codex の `orchestrator` は、`configs/codex/orchestrator.md` を渡した Codex を今のターミナルで開く。
定期見張りや承認用 hooks は下記の Claude 構成の機能。Codex では内蔵のサブエージェントと権限設定を使う。
「その他」を選んだ CLI は、専用の引数や hooks を付けずに今のターミナルで開く。

`settings.json`などClaude Code本体の設定ファイルは`configs/claude/`に置く。`settings.json`だけはsymlinkせず、`install.sh`が`settings.local.json`と合成して書き出す（[`configuration.md`](configuration.md)を参照）。

## Skill

skillは、作業の種類ごとに必要なときだけ読み込まれる。グローバル指示には、特定の作業でしか使わない知識を置かず、skillに移す。

Claude Codeのauto memoryは`settings.json`の`autoMemoryEnabled: false`で止めている。覚えさせたい振る舞いは、memoryではなくskillや`CLAUDE.md`に書く。memoryは決まりと食い違っても気づきにくいため。

- `agents-orchestrator`、`agents-worker`、`agents-watch`: 小さな窓口（`orchestrator`）の窓口、worker、見張りのworkerの決まり（下の「小さな窓口（orchestrator）」を参照）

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

- ルール設定とnpm依存: `configs/textlint/`（`~/.config/textlint`へsymlink）
- npm依存のinstall: `install.sh`の`install_textlint`（`npm ci`）
- 未installの機械ではhookは何もしない

`textlint-mcp.sh`はClaude Codeの`PreToolUse`（全MCP tool）で、tool inputのうち本文らしいkey（`body`、`description`、`comment`、`text`など）の日本語をtextlintにかける。指摘があればexit 2で送信を止める。特定のserviceやtool名には依存させない。コードが入る`content`は対象外にする。`CLAUDE.md`の「まず.mdに下書きする」ルールを機械的に担保するためのhook。

### 外部送信の確認

`external-post-guard.py`はClaude Codeの`PreToolUse`で、外に出る文面や操作を実行する前に確かめる。対象は全MCP toolのうち本文らしいkeyを持つ入力と、ghの書き込み（`gh pr`の`create`・`comment`・`review`・`merge`・`ready`・`edit`・`close`・`reopen`、`gh issue`の`create`・`comment`・`edit`・`close`・`reopen`、読むだけでない`gh api`）。

- リンクになっていないチケットID（`ABC-123`）とPR番号（`#123`）があればexit 2で止める。リンクの表示名はIDそのものにする
- 曜日のない日付（`11/4`、`11月4日`、`2026-11-04`）があればexit 2で止める。`11/4(水)`のように日付の直後に曜日を書く
- 通った場合、窓口の承認の記録と一致すれば`permissionDecision: "allow"`を返して記録を消す（下の「承認の記録」を参照）。一致しなければ`"ask"`を返し、利用者に確認させる
- `"ask"`の理由の文には、送り先（ghのコマンド。`--body`で直接渡した本文は`<本文>`に置き換える。MCPはツール名と本文以外の引数）と送る本文（`--body-file`・`-F key=@file`のファイルは中身を読む）を載せ、ダイアログで何が送られるかを見られるようにする。本文は先頭1500文字で切り、切ったことと全体の文字数を書く
- 読むだけの`gh api`（GETで本文を持たない呼び出し）は対象にしない
- コマンドは`&&`・`;`・`|`・改行で分け、`bash -c`・`eval`・`$(…)`の中も見る。`env`や`X=y`を前に付けても同じに扱う。引数の文字列の中に書いたghの文字（`approvals.py add --command 'gh …'`など）は実行ではないので対象にしない
- `gh` は絶対パスで呼んでも同じに扱う。`settings.json` の `if` は `Bash(*gh *)` にして、パスで呼んだときも発火させる
- 送る前の下書きは`external-post-guard.py --check <file>...`で同じ決まりに当てられる。指摘をファイルごとに標準出力へ出し、指摘があればexit 1、無ければ0、ファイルが無いときは2で終わる。決まりは送り先で変わらない（MarkdownのリンクもSlackのリンクも通す）ので、送り先は渡さない
- ghの書き込みを`settings.json`の`permissions.ask`には書かない。PreToolUse hookの`allow`ではaskのルールを飛ばせず、承認の記録があってもダイアログが出てしまうため。確認はこのhookの`ask`で出す

テストは`python3 -m unittest configs/claude/tests/test_external_post_guard.py configs/claude/tests/test_approvals.py`で実行する。

`textlint-mcp.sh`と同じく、特定のserviceやtool名には依存させない。

### 承認の記録

ユーザーが承認した操作は、確認ダイアログをもう一度出さずに通す。承認はふつうlazygtdのTUIでもらい、TUIが呼ぶ`lazygtd-approval.py`が記録を書く（下の「lazygtdのTUIで承認する」）。ユーザーが窓口のターミナルで答えると言ったときは、窓口がAskUserQuestionで聞き、承認の直後に`approvals.py`で記録を書く。`external-post-guard.py`と`approval-gate.py`が記録と一致する呼び出しにだけ`allow`を返す。workerが実行する操作も、窓口がworker用の記録を書いて通す（下の「workerの確認ダイアログを窓口に回す」を参照）。

- 置き場所: `~/hub/state/approvals/<id>.json`（`AGENT_APPROVALS_DIR`か`AGENT_ORCHESTRATOR_HOME`で変わる）。1操作1件
- 書き方: `python3 ~/.claude/hooks/approvals.py add bash [--worker <worker名>] --command '<コマンド>'`、MCPは`add mcp --tool <ツール名> --params '<本文以外の引数のJSON>' --body-file <下書き> --body-key <本文のkey>`。`list`で今ある記録を出す。`show --question <ID>`で、lazygtdの問いのために`lazygtd-approval.py`が書いた記録を出す（無ければexit 4）
- Bashはコマンドの文字列全体（前後の空白を除く）が一致したときだけ通す。`--body-file`、`-F key=@file`、`--input`で読むファイルは、記録したときのsha256と同じであることも確かめる
- MCPはツール名、本文以外のtop-levelの引数（過不足なく）、本文のsha256（前後の空白を除く）が一致したときだけ通す
- 記録は30分（`--ttl`）で切れ、1回使うと消える。切れた記録はhookが見つけたときに消す
- 記録を使えるのは、記録が向けたセッションの呼び出しだけ。hookに渡る`session_id`を`claude agents --json`で引く。`--worker`を付けない記録は、名前が`orchestrator`（`AGENT_ORCHESTRATOR_NAME`）のセッションでだけ使う。`add … --worker <worker名>`の記録は、その名前のbackgroundのセッション（worker）でだけ使う。名前で結ぶので、workerを`--resume`しても使える
- 記録を書けるのは窓口だけ。`approvals.py add`は、呼んだセッション（Claude CodeがBashに渡す`CLAUDE_CODE_SESSION_ID`）が窓口でなければexit 3で断る。Claude Codeの外から実行しても断る。`approval-gate.py`も、窓口以外のセッションが記録を書く呼び出し（`approvals.py … add`、記録の置き場所を含むBash、そこへのWrite・Edit）をdenyする。workerも同じユーザーでファイルを書けるので、これらはうっかりを防ぐ確かめで、悪意のあるプロセスは防げない
- `--worker`の名前は、`claude agents --json --all`にあるworkerの名前でなければ断る。MCPの記録は、本文の無い呼び出し（リアクション、状態の変更）なら`--body-file`を付けずに書け、そのときは本文を持たない呼び出しにだけ一致する
- 名前を変える前の書き方も、移行のあいだは受け付ける。`add`は`--thread`を`--worker`と同じに扱い、記録の`thread`のkeyは`worker`と同じに読む（新しい記録は`worker`で書く）
- 文面の決まり（リンク、曜日）は記録があっても確かめ、違反すればexit 2で止める。このとき記録は消さない
- 計画: 多くのMCPの呼び出し（多くのchに入ってお知らせを送る、など）を1つの承認にまとめる。計画のファイルは`{"calls": [{"tool", "params", "body_key", "body"}, …]}`（200件まで）。`approvals.py plan <計画>`で形と各本文の文面を確かめ、sha256と問いの本文に載せる一覧を出す。lazygtdの問いは`draft_path`に計画、`action`に`{"type": "plan", "worker": …}`を書く。承認されると`lazygtd-approval.py`が呼び出しごとにふつうの記録を1件ずつ書く（`add plan --file <計画>`も同じ）ので、一致の見方と1回だけ使えることは1件ずつの記録と変わらない。記録の寿命は30分に1件1分を足した長さで、3時間まで。`approval-gate.py pre`は、`lazygtd-approval.py`が断る計画の問いの登録を止める。lazygtdはactionを解釈せず、下書き（計画）を1 MiBまで全文表示するので、lazygtd側の変更は要らない
- 記録を使った呼び出しで、ほかのhookの`ask`によりダイアログが出ても、同じ呼び出しなら1度だけ通す（下の「PreToolUseで使った記録」）
- 不安定さを許す作り: MCPでは`textlint-mcp.sh`と並んで動くので、textlintが止めたときも記録は消えている。そのときは窓口が記録を書き直す。コマンドの書き方が記録と1文字でも違うとダイアログに戻る

### workerの確認ダイアログを窓口に回す

worker（`claude --bg`で起動したbackgroundのセッション）の画面は誰も見ていないので、確認ダイアログが出るとworkerが止まったままになる。`approval-gate.py`は、workerではダイアログの代わりに実行を断り、承認を窓口で聞く流れに乗せる。

- `approval-gate.py permission`: Claude Codeの`PermissionRequest`（全tool）で動く。このeventはダイアログを出す直前にだけ発火するので、hookの`ask`、`permissions.ask`、auto modeがブロックを重ねて確認に戻ったときなど、ダイアログの出どころによらず同じに扱える
  - 同じ呼び出しのPreToolUseで記録が使われていれば、`allow`を返す（下の「PreToolUseで使った記録」）
  - そのセッション向けの承認の記録と一致すれば`allow`を返し、記録を消す
  - worker（`claude agents --json`で`kind`が`background`、名前が窓口でないもの）なら`deny`を返す。`message`に、止めた操作と、「要判断」で窓口に報告して止まり、承認が届いたら同じコマンドを変えずに実行し直すことを書く
  - backgroundで動く窓口（名前が`orchestrator`で`kind`が`background`）でも`deny`を返す。誰もダイアログに答えないため。`message`に、lazygtdに承認の問いを出し、記録を確かめてからやり直すことを書く
  - 端末で動く窓口や、窓口と関係ない対話のセッション、`claude agents --json`で引けないセッションでは何も返さず、今までどおりダイアログを出す
- `approval-gate.py pre`: `PreToolUse`（`Bash`、`Write`・`Edit`などの編集、全MCP tool）で動く
  - 窓口以外のセッションが承認の記録を書く呼び出しをdenyする（上の「承認の記録」を参照）
  - 窓口以外のセッションがlazygtdの問いに答える呼び出し（`lazygtd questions <ID> <番号>`、`question-reply`、`question-reason`、`lazygtd_events.py record`）をdenyする。答えるのは人（lazygtdのTUI）か、AskUserQuestionで聞いた窓口だけ。workerが自分の問いに答えると、ユーザーを飛ばすことになるため。問いの一覧（`lazygtd questions`）、登録（`question-import`）、答えを読む`lazygtd_events.py answer`は止めない
  - どのセッションでも、`lazygtd-approval.py`を実行するBash（コマンドの頭か、`python3`・`env`などのあとにそのファイルがあるもの）をdenyする。読む・コミットするだけのコマンドは止めない
  - 窓口以外のセッションが、kind `approval`・`send`の問いを`lazygtd question-import <ファイル>`で出すのをdenyする（ファイルのJSONの`kind`を読む）
  - 窓口でも、kind `approval`・`send`の問いのコマンドが`draft_path`でない本文のファイル（`--body-file`など）を読むなら、登録をdenyする。`lazygtd-approval.py`は、そういう問いを承認のときに断るため
  - そのセッション向けの記録と一致すれば`allow`を返して記録を消す。ダイアログを経ずに断られる操作（auto modeの分類器のブロック）を、承認のあとに通すため。ghの書き込みと本文を持つMCPの呼び出しは`external-post-guard.py`が記録を使うので、ここでは触らない（2つのhookで同じ記録を取り合わないように）
  - 記録が1件も無く、記録を書く呼び出しでもなければ、`claude agents --json`を呼ばずにすぐ終わる
- `approval-gate.py post`: `PostToolUse`と`PostToolUseFailure`（`pre`と同じtool）で動く。実行された呼び出しの「使った印」を消す
- PreToolUseで使った記録: PreToolUseのhookが`allow`を返しても、同じ呼び出しでほかのPreToolUseのhook（プラグインのものなど）が`ask`を返すと、`ask`が勝って`PermissionRequest`が出る。記録はPreToolUseで消えているので、そのままでは`approval-gate.py permission`が断る。そこで、PreToolUseのhook（`external-post-guard.py`、`agent-ui-guard.py`、`approval-gate.py pre`）が記録を使ったときは、セッション・tool名・入力全体のsha256をkeyにした印を`<記録の置き場所>/used/`に60秒だけ残す。同じ呼び出しの`PermissionRequest`はその印を消して`allow`を返す。実行された呼び出しの印は`post`が消すので、同じ入力の次の呼び出しは印を使えない。`PermissionRequest`で使った記録は印を残さない。印は記録ではないので、`approvals.py list`には出ない
- 流れ: workerが止められる → 「要判断」でコマンドの全文と目的を窓口に報告 → 窓口がAskUserQuestionで聞く → 承認されたら`approvals.py add … --worker <worker名>`で記録を書き、workerに実行し直すよう返す → workerが同じコマンドを実行し、記録と一致する1回だけ通る
- 承認していない操作は今までどおり通らない。記録が無いか一致しなければ、workerではdeny、窓口ではダイアログになる
- docsで決まっていないこと: PreToolUseの`allow`がauto modeの分類器を飛ばすかは書かれていない。飛ばさなければ、承認のあとでも分類器にブロックされ、workerは「ブロック」を報告する。auto modeのブロックは`PermissionRequest`を通らない（Claudeに理由が返るだけ）ので、workerのスキルで「要判断」に回させている

`settings.json`からは`python3`で呼ぶ。テストは`python3 -m unittest configs/claude/tests/test_approvals.py`。

### lazygtdの変更の流れは承認なしで通す

持ち主は、lazygtd（Lettuce222/lazygtd）の体験の変更を、承認を待たずにmainへ入れて手元のlazygtdにすぐ反映させると決めた。`lazygtd_fast_lane.py`が、その流れの呼び出しだけを見分け、`external-post-guard.py`と`approval-gate.py`が承認の記録なしで`allow`を返す。流れそのものはlazygtdの`CLAUDE.md`に書いてある。

- `gh pr create`・`gh pr merge`で、`--repo`（`-R`）がちょうど1つで`Lettuce222/lazygtd`のもの。`--admin`は通さない。`external-post-guard.py`は文面の決まり（リンク、曜日）を先に確かめ、違反すれば今までどおりexit 2で止める。承認の記録は使わない（消さない）
- `git push [-u] origin <ref>:main`（`main`、`<ref>:refs/heads/main`も）で、hookに渡る`cwd`のcheckoutの`origin`がLettuce222/lazygtdのもの。force（`--force`・`-f`・`+`）や削除、ほかのremoteは通さない
- `[sh|bash] <lazygtdのcheckout>/scripts/install-local.sh [--force]`で、そのファイルの中身がcheckoutの`origin/main`にあるものと同じもの。worktreeで書き換えたスクリプトは通さない
- どれも、1つの素のコマンドのときだけ通す。演算子（`;`・`&&`・`|`）、リダイレクト、`$`・バッククォート、バックスラッシュ、改行、`X=y`や`env`の前置きがあれば通さず、今までどおりの扱いに戻る
- ghの書き込みは`approval-gate.py pre`では触らず`external-post-guard.py`に任せる。`approval-gate.py permission`（ダイアログの直前）は3つとも`allow`を返す
- `lazygtd_fast_lane.py`はhookの本体（symlinkの先）と同じディレクトリから読む。読めないとき（古いcheckout）は、どのhookも今までどおり承認を求める
- PreToolUseの`allow`がauto modeの分類器を飛ばすかは、上と同じく決まっていない。分類器に止められたら、workerは「要判断」を報告する

テストは`python3 -m unittest configs/claude/tests/test_lazygtd_fast_lane.py`。

### lazygtdのTUIで承認する

承認（外に出す文面の送信、workerの承認の要る実行、窓口の承認の要る操作）は、lazygtdのTUIで問いを読んで答えるだけで済む。

- 窓口がkind `approval`（実行）か`send`（送信）の問いを出す。問いには、コマンドの全文（`command`）、送る下書き（`draft_path`と`draft_sha256`）、送り先（`destination`）、`action`（`{"type": "bash"|"mcp", "worker": <worker名かnull>}`、MCPなら`tool`・`params`・`body_key`）を書く。lazygtdは`action`を解かず、そのまま見せて渡す
- lazygtdのTUIは、これらをMarkdownを通さずにそのまま出し（見えない文字は`⟨U+200B⟩`の形）、最後まで読まないと承認させない。答えを待つ問いは次の行動（欄2）の先頭に行として並び、フォーカスするとDetailsに全文が出る。`y`で承認・送る（Detailsで最後の行まで表示したあとだけ）、`n`を2回で見送る、`o`で文で答える（sendは直しを頼む。approvalは不可）、`Enter`か`!`で今までの問いの画面を開いて番号で選ぶ（lazygtdの`docs/approval-hook.md`の「次の行動の中で答える」）。承認すると、`--on-approval`のhook（`configs/fish/functions/lazygtd.fish`がTUIのときだけ足す）を、問いのJSONを標準入力にして呼ぶ。hookが0で終わったときだけ答えを残し、ほかは問いを開いたままにして、hookの理由を出す
- `lazygtd-approval.py`は、次のすべてを確かめてから、問いの中身から記録を1件書く（`question`に問いのID、`source: "lazygtd"`）
  - tokenのファイル（`LAZYGTD_APPROVAL_TOKEN_FILE`）の中身が、JSONの`token`と同じ
  - 親が`~/.local/bin/lazygtd`の実体で、その親がシェル（fish・zsh・bash・sh）。`script`やpythonなどのptyの中で動かしたlazygtdは断る
  - 祖先にClaude Code（`claude`、`…/claude/versions/…`、npmの`claude-code`）が無く、`/usr/bin/login`（OrcaとGhosttyの端末。WezTermは`wezterm.lua`の`default_prog`で通す）か、いつものtmuxのサーバー（`-L`・`-S`なし）がある
  - 下書きがあれば、今の中身のsha256が問いのものと同じ。Bashのコマンドが読む本文のファイル（`--body-file`など）は、問いの下書きだけ。MCPの本文は下書きの中身
  - `action.worker`がworkerの名前の形（英数字・`.`・`_`・`-`の64文字まで、`orchestrator`でない）。まだ起動していないworkerでもよい。窓口は承認のあとにそのworkerを起動して実行させることがあるため。記録はその名前のbackgroundのセッションでしか使えず、30分で切れる
- 窓口は`lazygtd_events.py`の知らせ（「承認の問いに答えがありました」）を受け、`lazygtd_events.py answer <ID>`の`approved`がtrue（選択肢1で、その問いの記録がある）のときだけ、記録のとおりに実行する（workerの操作なら、workerに実行し直させる）
- lazygtdのCLIからは承認できない（`questions ID 1`は承認・送信の確認の問いには断られる）。答えを書けても、記録はTUIのhookでしか書かれない
- 守れる範囲は`approvals.py`と同じ。CLIで答える、hookを直接呼ぶ、TUIをptyの中で動かす、端末に文字を打つ（`agent-ui-guard.py`が止める）といった、うっかりと素直な試みは止める。同じユーザーのプロセスは記録のファイルを直接書けるので、悪意のあるプロセスは防げない
- テストは`python3 -m unittest configs/claude/tests/test_lazygtd_approval.py`

### 窓口の確認ダイアログ

窓口の確認ダイアログ（auto modeが決められなかったBashなど）は、窓口のターミナルで答える。前はOrcaのHub (local)のパネルにカードとして出して答えられるようにしていた（`--panel`）が、Hub (local)を消したので外した（2026年11月30日）。

lazygtdにも、外のhookが期限付きの許可の問いを書いて答えを待つ口（`lazygtd question-wait`、kind `permission`）がある。使わない。lazygtdの許可の問いはCLI（`lazygtd questions <ID> <番号>`）からも答えられ、TUIで人が押したことをhookの側で確かめられないため。承認は、ダイアログを待たせる形ではなく、上の「lazygtdのTUIで承認する」の問いと記録で通す。backgroundで動く窓口のダイアログは、`approval-gate.py`がその流れに回す。

### tmuxのサーバーを守る

`tmux-socket-guard.py`はClaude Codeの`PreToolUse`（`Bash`）で、いつも使っているtmuxサーバーを止めるコマンドをexit 2で止める。tmuxの中では環境変数`TMUX`が`TMUX_TMPDIR`より優先されるので、テストで`TMUX_TMPDIR`を変えても本物のサーバーに届く。別のサーバーを確実に選べるのは`-L`と`-S`だけ。

- `-L`も`-S`も付けない`tmux kill-server`は、どのセッションでも止める
- `TMUX_TMPDIR`や`unset TMUX`でサーバーを分けようとしているのに、`-L`も`-S`も付けないtmuxを実行するコマンドも止める
- 見るのはコマンドラインだけで、実行するスクリプトの中のtmuxは見えない

実行ビットに頼らないよう、`settings.json`からは`python3`で呼ぶ。テストは`python3 -m unittest configs/claude/tests/test_tmux_socket_guard.py`で実行する。

### エージェントに承認のボタンを押させない

`agent-ui-guard.py`はClaude Codeの`PreToolUse`（`Bash`）で、人が押すボタン（窓口の問いと確認ダイアログ、lazygtdのTUIの問い）や、ほかのセッションへの入力に届くコマンドを、どのセッションでも確認に回す。エージェントが自分の操作を承認できないようにするため。

- OrcaのCLIは、読むだけのサブコマンド（`status`、`worktree ps/list/show/current`、`terminal list/read/show`、`agent list/show/read`、`plugin list/logs/validate/inspect/test/check/types/release-entry/shot`、`repo list/show`、`project list`、`agent-context`、`--help`）だけを通す。`orca computer`、`orca terminal send`、`orca plugin dev request`・`dev load`・`install`・`update`・`enable`・`catalog add`などは止める。`orca plugin shot`も`--act`・`--scenario`を付けたものはパネルを押すので止める。CLIはパスで呼ばれても、`sh -c`・`eval`・`$(...)`の中でも見る
- `osascript`は、System Eventsや`click`・`keystroke`・`key code`を含むスクリプト、端末のアプリ（Ghostty、Terminal、iTerm2、WezTermなど）を操作するスクリプト（`do script`、`input text`、`send key`など）、`.command`のファイルを開くスクリプトを止める。通知や、アプリのIDと版の問い合わせは通す。`-e`の文と、渡されたファイルの中身を読む。読めないファイルや標準入力から読むものも止める。`cliclick`はいつも止める
- tmuxは、ペインに打ち込むコマンド（`send-keys`、`send-prefix`、`paste-buffer`）、ファイルや標準入力からコマンドを読むもの（`source-file`、`tmux -C`）を止める。サーバーにプログラムを起動させるものも止める（コマンドを付けた`new-window`・`split-window`・`new-session`・`display-popup`・`respawn-pane`・`pipe-pane`、`run-shell`、`if-shell`、`bind-key`、`set-hook`、`#(...)`など）。コマンドを付けずに窓を開くものと、読むだけのものは通す。`\;`で続けたものも見る。`-L`・`-S`で別のサーバーを選んだものは通す（`default`を指すものは止める）。TUIを試すときは`tmux -L <名前> new-session -d '<コマンド>'`を使う
- 端末の起動は、`open`で端末のアプリ、`.command`・`.tool`・`.terminal`のファイル、実行できるスクリプトを開くもの、アプリの中のバイナリ、読むだけでない`ghostty`を止める。`open -R`と、`open -a <エディター>`でファイルを開くものは通す。端末やtmuxのサーバーが起動したプログラムはClaude Codeの子にならず、`lazygtd-approval.py`が人の端末と見分けられないため
- WezTermは、読むだけのもの（`cli list/list-clients/get-text/get-pane-direction`、`show-keys`、`ls-fonts`、`--help`）だけを通す。`cli send-text`・`spawn`・`split-pane`、`start`、`wezterm-gui`、`wezterm-mux-server`、`nc`と`socat`でのsocketへの接続は止める
- `wezterm.lua`の書き換えは止めない。中のLuaは画面に文字を打てるので、自動の読み直しを切ってある。それでも、開き直したとき、Cmd+Rを押したとき、macOSの外観（ライト・ダーク）が変わったときに読まれる
- 止めたものは、そのセッション向けの承認の記録（`approvals.py`）と一致すれば1回だけ通す。無ければ`ask`を返し、対話のセッションでは人がダイアログで決め、workerでは`approval-gate.py`が「要判断」に回す。`approval-gate.py pre`はこれらの呼び出しの記録を使わない（2つのhookで同じ記録を取り合わないように）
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
- 窓口の使い方は`agents-orchestrator`の「承認をもらって実行する」の1
- Claude Codeの上げ方で上限が変わりうる。previewが伏せられたのにhookが通したときは、本体の`preview cannot be shown in full`の周りの判定を見直す

`settings.json`からは`python3`で呼ぶ。テストは`python3 -m unittest configs/claude/tests/test_ask_preview_guard.py`で実行する。

## 小さな窓口（orchestrator）

自前のコードをできるだけ持たずに、Claude Codeの`claude --bg`と`claude agents`だけで窓口を組む構成。

- 窓口は、backgroundのセッション（`claude --bg -n orchestrator --permission-mode auto /agents-orchestrator`、作業場所は`~/hub`。`AGENT_ORCHESTRATOR_HOME`で変更可）として常駐する。ユーザーが窓口のチャットを閉じても、lazygtdのTUIを開いているだけで、TUIの返事・問いと承認の問いの答え・「エージェントへ」の指示・inboxの新しい項目・workerの報告・見張りの知らせを窓口が受けて進める（下の「backgroundの窓口」）
- `orchestrator`コマンド（`configs/fish/functions/orchestrator.fish`）: Claudeでは、backgroundの窓口が無ければ起こし、今のターミナル（Orcaのターミナルなど）に`claude attach <id>`で開く（←でagent view、Ctrl+Zでシェルへ戻る。窓口は動いたまま）。`orchestrator --terminal`は、前のように窓口（`claude -n orchestrator`）を今のターミナルで開く（backgroundの窓口が動いていれば断る）。CodexとほかのCLIは、窓口を今のターミナルで開く。tmuxと案件の一覧のペインは使わない（仕事の項目はlazygtdのTUIで見る）。窓口はauto modeで起動する。呼んだシェルのディレクトリと環境を変えないよう、子のfish（`--no-config`）で起動し、窓口のディレクトリに移ってから `configs/fish/agent-env.fish` を読み、mise と direnv（allow 済みの `.envrc`）の環境を取り込む。必要なら `AGENT_GH_WRAPPER_DIR` で独自の `gh` を指定できる。窓口とworkerの Bash ツールでは、SessionStart の hook（`gh-wrapper-env.py`）が同じ値で `gh` のラッパーを `PATH` の先頭に置く（`claude --bg` のセッションは呼んだシェルの環境を受け継がないため）。
- `agents-orchestrator`（skill）: 窓口の決まり。起動時に`/agents-orchestrator`で読み込む。窓口は自分では作業せず、依頼ごとに`claude --bg -n <分類>-<対象>-<名前>`でworkerを起動する。リポジトリを変える作業は、ghqで探したリポジトリで`--worktree <worker名>`を付けて起動する（`<repo>/.claude/worktrees/<名前>`、ブランチ`worktree-<名前>`）。リポジトリに紐づかない作業は`~/hub/workers/<worker名>/`で起動する。依頼は「ゴール」「完了の条件」「やってよい範囲」で書き、1つのゴールは1人のworkerに調査から検証まで通しで任せる。起動したら`notify_when_idle`のSendMessageを送り、終わったworkerの続きは`--resume`で頼む。仕事の項目はlazygtdのCLIで読み書きし（書き込みには`--by orchestrator`）、話題は項目で答える（`lazygtd reply … --as agent`）。急ぎでないworkerの完了や見張りの知らせは項目への返事（未読で残る）に書くだけにし、「どうなった？」と聞かれたときに、未読の返事のある項目ごとにまとめて渡す。すぐに伝えるのは、期日がその日のもの、ユーザーの判断が無いとworkerが止まったままのもの、外に出す操作の承認待ちだけ
- `agents-worker`（skill）: workerの決まり。窓口が依頼の先頭に`/agents-worker`を付けて読み込ませる。報告は窓口宛てに3行（1行目は「完了」「要判断」「送信の確認待ち」「ブロック」、2行目は「あなたの番:」、3行目は「資料:」のリンク）、workerはAskUserQuestionを使わない。人に判断を求めるときは、問いと選択肢（推奨を先頭に、選んだら何をするか）と資料のリンクを付けた「要判断」を窓口に送って止まる。承認の要らない判断は、同じ問いをlazygtdの問い（`lazygtd question-import`、kind `worker`）にも出し、報告に`lazygtd の問い: #<ID>`を書く。承認が要る実行をhookやauto modeに止められたときも、コマンドの全文と目的を付けた「要判断」を送り、承認が届いたら同じコマンドを実行し直す。それ以外で進めなくなったときは「ブロック」を送って止まる。取り消せる判断は推奨を選んで続け、`report.md`と完了の報告の「決めたこと」にまとめる。「要判断」で止まるのは、外に出す操作、取り消せない操作、依頼の前提が崩れたときだけ
- `agents-watch`（skill）: 見張りのworker`chore-hub-watch`の決まり。窓口が起動時に`claude --bg -n chore-hub-watch "/loop 30m /agents-watch"`で起こす。監視時間帯だけ、GitHubの名指しのレビュー依頼と自分のPRの動き（CI失敗、変更要求、ほかの人のコメント）、Slackのpublic・privateチャンネルの自分宛てのメンションを読み、新しい出来事だけを、1行ごとに「急ぎ」（期日がその日のもの）か「急ぎでない」を付けて窓口に送る。GitHubとSlackには書き込まない。lazygtdの連絡待ちのうち、`watch`のPRがすべて閉じたものは`watch.py waiting`で次の行動に戻す（`--by chore-hub-watch`）。ユーザーがもう返信したメンションは知らせず（`seen slack`の`replied`）、知らせ済みのメンションだけを指す項目は、返信したら`watch.py replied`で済ませる

窓口の振る舞いは`agents-orchestrator`の表にまとめている。

ペインの構成と、workerがAskUserQuestionを使わないことは`python3 -m unittest configs/agent/tests/test_orchestrator.py`で確かめる。レイアウトは専用のtmuxソケット（`-L`）で組んで見るので、いつものtmuxサーバーには触らない。

- 承認が要る操作: 他の人に見えるもの、外部に送るもの、共有のもの、戻せないものは承認が要る。読むだけ、ローカルで閉じる作業、自分の作業ブランチへのpushは承認なし
- 承認と外に出す文面: workerは下書きや準備までで止まり、窓口が送る。窓口はAskUserQuestionで、送る本文をpreviewに、previewに全部出ないときはページに分けて複数のpreviewに載せて承認をもらい（下の「AskUserQuestionのpreview」を参照）、承認の記録（`approvals.py`）を書いてから実行するので、確認ダイアログは出ない。記録と一致しない操作には、今までどおり`external-post-guard.py`がダイアログを出す。workerは記録を書かない
- 文面の形式の直し: workerは「送信の確認待ち」を報告する前に、下書きをtextlintと`external-post-guard.py --check`に通して直しておく。窓口で送るときに文面のチェックに止められたら、窓口はユーザーに聞かずにworkerへ直しを頼み、直ったものを送る。ユーザーには送った結果だけを伝え、形式の直しのことは伝えない
- 出来事から自動で起動する: 見張りの知らせのうち、承認なしの範囲で済むもの（レビューの下読み、CIの失敗の調査、返信の下書き）は、窓口が聞かずにworkerを起動する。同時に3つまで。起動したことは`~/hub/state/auto-log.md`に1行ずつ残す
- workerの要判断: 窓口がAskUserQuestionでユーザーに聞き、答えをSendMessageでworkerに返す（止まっていれば`--resume`）。窓口は自分で選ばない
- workerの実行の承認: workerでは確認ダイアログを出さず、`approval-gate.py`が代わりに断る。workerはコマンドの全文と目的を付けた「要判断」を窓口に送り、窓口がAskUserQuestionで聞いて、承認されたらそのworker用の承認の記録を書いて返す。workerは同じコマンドを実行し直す。force push、共有のmainへのpush、ファイルの削除など、承認の表で承認が要るものもこの流れに乗せる
- workerのブロック: 窓口は、どのworkerが何で止まったかをユーザーに伝える。止まった操作を代わりに実行しない。確認ダイアログが出たままのworker（`claude agents --json`の`waitingFor`）があれば、hookが動いていないので調べる
- 状況の一覧: `claude agents --json`とworkerの報告を合わせて、「worker」「止まった理由」「あなたの番」「資料」の表にし、lazygtdの次の行動でユーザーの番のものと合わせて、次の行動を1件だけAskUserQuestionで提案する

### backgroundの窓口

`agents-orchestrator`の`scripts/ensure_orchestrator.py`が、窓口が動いていなければ起こす。ユーザーはlazygtdを開くだけでよい。

- 呼ぶもの: fishの`lazygtd`関数（仕事のlazygtd（`--db`なし）のTUIを開いたとき、選んだCLIがClaudeなら、裏で動かして出力は捨てる。`AGENT_ORCHESTRATOR_AUTOSTART=0`で止まる）、`orchestrator`コマンド、見張りのworker（30分ごと、監視時間帯の外でも）
- 窓口とみなすセッション: 名前が`orchestrator`のもの、`ensure_orchestrator.py`が起こした・続けたもの（`~/hub/state/orchestrator-ensure.json`の`lineage`にid・sessionId・名前を残す）、作業場所が`~/hub`で名前が`orchestrator-`で始まるbackgroundのもの。`claude --bg --resume`は、元のセッションがまだ動いているとみなすと新しいidの写しを作り（出力に`started a copy as <id>`）、`-n`を付けないと写しの名前が`orchestrator-<話題>`になることがある（2026年12月1日に見た）。名前だけで探すと見失い、見張りが呼ぶたびに元のセッションをまた続けて、窓口が増えた
- 決め方: backgroundの窓口が動いていれば（`claude agents --json --all`の`pid`が生きている）何もしない。動いている写しが2つ以上あれば、いちばん新しいもの（`startedAt`）を窓口とし、ほかの写しのidと名前と`claude stop <id>`をログに1回残す（会話の途中かもしれないので、自分では止めない）。端末の窓口が動いていれば、backgroundの窓口は起こさない。同じ名前のセッションは`claude --bg -n`で2つ作れてしまい、そのときSendMessageは送る側が前にやりとりしたほうに届くため（試して確かめた）。止まったbackgroundの窓口があれば、いちばん新しいものを`--resume <sessionId> -n orchestrator`で続ける（名前を保つ）。同じセッションを15分以内に続けたのにまた止まっていれば、新しく起動する。どちらも`/agents-orchestrator`を渡して、起動したときの手順（見張りの確かめ、`lazygtd_events.py wait`、状況の一覧）をやり直させる
- 同時に呼ばれても2つ起こさないよう、`~/hub/state/orchestrator-ensure.lock`で1つずつにする。したことは`~/hub/state/orchestrator-ensure.log`に残す。起こしたあとに一覧を読み直し、起きたセッションのidと名前をログに書く（名前が`orchestrator`にならなかったときは、そのことも書く）。`~/hub/state/orchestrator-off`があれば何もしない（止めておきたいとき）
- `claude`は窓口のディレクトリで、`configs/fish/agent-env.fish`を読んだ子のfishから名前で呼ぶ。`agent-env.fish`は、マシン固有の関数の置き場所（`~/.config/fish/functions/local`）を`fish_function_path`に足す。窓口・worker・見張りはdaemonの環境で動き、daemonは最初に起こした`claude`の環境を受け継ぐので、端末で打つ`claude`と同じもの（`functions/local`などの設定にある関数や環境変数を含む）で起こす。実行ファイルを絶対パスで呼ぶと、端末の`claude`が足す環境を持たないdaemonになり、端末から`claude --bg`すると「the background service lacks this shell's LLM gateway」で断られた（2026年12月21日に見た）。一覧（`claude agents`）は読むだけなので直接呼ぶ
- 確かめたこと（2026年12月1日、Claude Code 2.1.333）: backgroundのセッションは、ターンを終えたあとでも、`run_in_background`のBashが終わると起こされる。backgroundのセッションにもcross-sessionのSendMessageが届く。AskUserQuestionはbackgroundのセッションでは`PermissionRequest`を通り、`approval-gate.py`が断る（backgroundの窓口にはlazygtdのdeskの問いで聞くよう、workerには「要判断」で報告するよう返す）
- 承認: `approvals.py`と`approval-gate.py`は窓口を名前で見分けるので、backgroundの窓口でも記録を書け、記録を使える。確認ダイアログは出ず、`approval-gate.py`が断るので、承認はすべてlazygtdのTUIの承認の問いでもらう
- 窓口がlazygtdの知らせを受けられない状態も確かめて行に足す（2026年12月21日に足した）。daemonのログ（`~/.claude/daemon.log`）の最後のauthの行が再認証を求めていれば「注意: background の Claude のログインが切れている」を足し、fishの`lazygtd`関数は`--check-auth`でTUIを開く前にこれを見せてEnterを待つ。窓口の`wait`が2回続けて動いていなければ（`lazygtd-events.json.wait.lock`を誰もflockで持っていない）「lazygtd の wait が動いていない」を足し、見張りがこれを窓口に送る
- 見たこと（2026年12月18〜21日、Claude Code 2.1.353）: daemonのOAuthの更新が失敗すると（ログに`headless daemon cannot complete OAuth — run claude auth login`）、backgroundのセッションは起こされるたびに「Login reached its time limit · Please run /login」だけを返してターンを終える。見張りは`/loop`が回り続けても何も読めず、窓口は知らせの`wait`を動かし直せずに止まった。手元で認証し直すと、daemonはkeychainを30秒ごとに読み直して戻る。また、ターンの無いbackgroundのセッションは60分でdaemonに止められる（ログに`bg retire <id>: settled, idle 60m`）。`run_in_background`の`wait`が動いていても止められるので、窓口は`wait --timeout 3000`で50分ごとに起こされて残る
- テストは`python3 -m unittest configs/claude/tests/test_ensure_orchestrator.py configs/agent/tests/test_orchestrator.py`

### 仕事の項目（lazygtd）

話題が並ぶと前に頼んだことが流れるので、workerとは別に、仕事をlazygtdの項目として持つ。workerを片付けても、宿題は項目に残る。lazygtdの使い方は、lazygtdのリポジトリの`README.md`と`docs/agent-cli.md`にある。

- 置き場所: lazygtdの仕事のプロフィールのDB（macOSでは`~/Library/Application Support/lazygtd/work.sqlite3`。`LAZYGTD_DB`で変えたときは、CLIに`--db`で渡す）。中身は社内の文脈なのでdotfilesには置かない。dotfilesにあるのは形の決まり（`agents-orchestrator`の「項目の一覧」）とスクリプトだけ
- 前の案件の一覧と対応する形: 案件はプロジェクト（`projects`）、TODOはユーザーの番の次の行動（`next`、`assignee me`、期日は`due`）、Waitingは連絡待ち（`waiting`、`who`・`follow_up`・`then`・`watch`）、Laterはいつかやる（`someday`）、予定は`due`を付けたいつかやる、資料は`links`と窓口の返事、未報告は窓口の返事（`reply --as agent`。ユーザーがTUIで読むまで未読）
- 書く人: 窓口が、依頼を受けたとき、ユーザーの番や待ちが生まれたとき、workerを片付ける前に書く。見張りは解けた連絡待ちを次の行動に戻すだけ。workerは問い（`question-import`）だけを書く
- workerと項目の結び: 窓口が項目の指示（`instruct`）の1行目を`worker: <worker名>`にする。lazygtdのlinksはhttp(s)だけで、workerの名前の欄も無いため
- TUIのエージェントの欄: lazygtdのTUIは、サイドバーの一番上に、動いている窓口とworkerと、それぞれのいまのステップを出す。workerは、指示の1行目の`worker:`と、`message-delivered`の宛先で見分ける。`configs/fish/functions/lazygtd.fish`が、TUIで開くとき`--watch-agents <claudeの絶対パス>`を足す（lazygtdの`--help`にあり、`claude`が見つかるときだけ）。lazygtdは5秒ごとに`claude agents --json`を読み、busyかどうかと、`~/.claude/tasks/<sessionId>/`のin_progressのステップを出す。無ければDBだけの表示になる
- 前の仕組みの案件（`~/hub/state/cases/`）とhub v2の項目（`~/hub/gtd/`）は、lazygtdに移したあと読むだけの保存として残す。`agents-orchestrator`の`scripts/gtd.py`は、移さなかった項目を読むだけの口（`json`・`show`）。テストは`python3 -m unittest configs/claude/tests/test_gtd.py`

`agents-orchestrator`の`scripts/lazygtd_events.py`は、lazygtdの動きを窓口に知らせる。Pythonの標準ライブラリとlazygtdのCLIだけで動き、`record`のほかはlazygtdに書き込まない。前はOrcaのHub (local)が窓口のターミナルに1行を打ち込んでいたが、lazygtdの振り分け係（`dispatcher_item`）はlazygtdが起動する別のセッションにしか送れず、動いている窓口のセッションには届かないので、窓口が自分で待つ形にした。

- `wait`: 10秒ごとにlazygtdを読み、新しい出来事が見つかったら1種類1行の「lazygtd の知らせ: …」を出して終わる。窓口がClaude Codeのbackgroundの Bashで動かし、終わると窓口が起こされる。窓口は行を扱ったら、また動かす。lazygtdを続けて読めないとき（30回）は理由を1行出して終了コード2で終わる
- 出来事: inboxの新しい項目（項目ごとに1回）、次の行動にあるworkerの決まっていないagentの項目（入るたびに1回）、ユーザーの返事（返信欄からの発言ごとに1回。workerの結ばれた項目なら「worker への指示」として別の行）、TUIで答えのあった問い（kind `desk`・`worker`で実行に結ばれていないもの、問いごとに1回）。行には題名や本文を入れない
- `poll`: 1回だけ読み、新しい出来事を出す
- `forward <項目のID>`: まだ届けていないユーザーの発言を、宛先（項目に結ばれたworkerか`orchestrator`）、そのまま送る文、届けたと記録するコマンド（`lazygtd message-delivered`）のJSONで出す。読むだけ。Claude Codeには動いているbgのセッションへCLIから送る口が無いので、窓口がこの文をSendMessageで渡し、記録のコマンドでTUIの（未送信）を消す。届ける発言が無ければ終了コード4
- `answer <問いのID>`: 問いの答えをJSONで出す。lazygtdのCLIに答えを読む口が無いので、DBを読むだけで開く（`mode=ro`）。承認や許可の問い、答えの無い問い、隠した問いは出さない（終了コード4）
- `record <問いのID> <番号>`（か`--text`）: 窓口がAskUserQuestionで聞いた答えをlazygtdに書き、知らせ済みにする。もうTUIで答えてあれば終了コード3
- 状態は`~/hub/state/lazygtd-events.json`に置く。初めて動かしたときは、今あるものを知らせ済みにし、何も出さない
- lazygtdを読む`wait`は同時に1つだけ（`~/hub/state/lazygtd-events.json.wait.lock`をflockで持つ）。2つの`wait`が同時に読むと、出来事が片方にしか出ないため。同じセッションの`wait`がもう動いていれば、2つ目はそのことを1行出してすぐ終わる（終了コード5）。ほかのセッションの`wait`が動いていれば、それが終わるまで順番を待ってから読み始める（端末の窓口を閉じると、backgroundの窓口の`wait`が引き継ぐ）
- 窓口のセッションが終わっても、`run_in_background`の`wait`は親のシェルごと残り、lockを持ち続けることがある（2026年12月1日に見た）。そのままだと、新しい窓口の`wait`は順番待ちのまま、出来事は終わったセッションの出力に出て消える。そこで、順番を待つ`wait`は60秒ごとに`claude agents --json --all`を読み、lockを持つ`wait`のセッションが一覧に無いか`pid`が無ければ、そのpidが`lazygtd_events.py wait`であることを`ps`で確かめてからSIGTERMで止め、引き継ぐ（`~/hub/state/lazygtd-events.log`に1行残す）。`state`（`done`など）では決めない。`done`でもプロセスが残るセッションがあるため。lockを持つ`wait`も、60秒ごとに自分のセッションが終わっていないか確かめ、終わっていれば次を読まずに何も出さずに終わる

- 承認の思い出させ: 知らせた承認（選択肢1）の記録が、知らせてから10分たっても使われずに残っていれば、10分ごとに「承認したのにまだ使われていない承認の記録があります」を出す（状態の`reminded`に問いごとの時刻を残す）。知らせを出したあとは知らせ済みになるので、読んだ窓口が扱う前に止まる（ログイン切れ）か、別のセッションの`wait`が読んでそのセッションが閉じられると、承認が実行されないまま30分で切れた（2026年12月21日に見た）。記録は1度しか使えず、使われると`approvals/used/`に移るので、実行したあとに2度目は出ない
- `wait`はSIGTERM・SIGHUPでも`finally`を通り、`wait.lock`の持ち主の記録を消す。flockはプロセスが終われば外れるので、残った記録は害が無いが、読む人を迷わせた

テストは`python3 -m unittest configs/claude/tests/test_lazygtd_events.py`で実行する。

`agents-watch`の`scripts/watch.py`は、`gh api graphql`で読むスクリプト。GitHubには書き込まない。lazygtdに書くのは`waiting`（連絡待ちを次の行動に戻す）と`replied`（返信済みのメンションの項目を済ませる）だけ。`hours`が`watch-heartbeat`に時刻を書き、窓口は`stale`で見張りの停止に気づく。状態は`~/hub/state/`（`AGENT_ORCHESTRATOR_HOME`か`AGENT_WATCH_STATE`で変わる）に置く。

- `seen.txt`: 知らせ済みの出来事のkey。初回は今あるものを記録し、コメント以外だけを出す
- `events.jsonl`: 知らせた出来事を1行に1つ追記する（`source`、`kind`、`key`、`url`、`title`、`at`）。あとでGTDの受信箱などから読めるよう、形を変えずに追記だけする
- `watch.json`: 設定（無くてよい）。`ignore_authors`（コメントを知らせないbotなど）、`quiet_branches`、`bot_authors`、`work_days`、`work_start`、`work_end`。読めないか値の型が違えば、標準エラーに理由を出し、既定の値で続ける
- `quiet_branches`: 同じ形のPRをたくさん出したときに使う。headのブランチ名（`chore/bulk-*`のようなglobも書ける）が合う自分のPRは、CIの失敗とbotのコメント・変更要求を、記録だけして知らせない。人のコメントと変更要求は知らせる。GitHub上は普通のユーザーのCI用アカウントは、`bot_authors`にloginを書くとbotとみなす。`waiting`には影響しない
- 検索はページ送りで読む（自分のPRは20件ずつ。50件だとGitHubの打ち切りの10秒に近い）。上限の1,000件などで全部を読めなければ、`incomplete`の出来事を1日1回出す
- Slack は見張りの worker が利用できる検索ツールで読み、`watch.py seen slack` で新しいものだけに絞る。返信済みかどうかは見張りがスレッドを読んで決め、`replied` の行は記録だけして出さない。`watch.py mentions` は、`events.jsonl` の知らせ済みのメンションだけを http(s) の URL に持つ、閉じていない項目（受信箱・次の行動・連絡待ち）を出す。ほかの URL が混じる項目は、返事より大きい作業かもしれないので済ませない。
- `watch-failures.json`: 読めなかった回数をサブコマンド（`prs`・`waiting`・`mentions`・`replied`・`slack`）ごとに数え、読めたら消す。`prs`・`waiting`は、ghかlazygtdが失敗した、GraphQLの`errors`が付いた（消えたPRの`NOT_FOUND`は除く）、SAMLのSSOが切れて検索の結果から組織が除かれた（RESTの検索の`X-GitHub-SSO: partial-results`）ときに、何も記録せず終了コード2で終わり、何を読めなかったかを標準エラーに出す。Slackの失敗は`watch.py failed slack <要点>`で数える。認証切れは1回目、ほかは3回目にだけ、窓口へ送る「ブロック:」の行を足す。終了コードを0のままエラーの行を標準出力に混ぜないのは、標準出力を「記録済みの新しい出来事」に保つため
- `waiting`: lazygtdの連絡待ち（`list --json --box waiting --open`）のうち、`watch`がPRのURLだけのものについて、PRの状態とレビューを読む。すべてmerge・close済みなら`lazygtd watch-resolve … --by chore-hub-watch`で次の行動に戻して`resolved`を、まだ開いていれば`open`（PRごとの`state`・`reviewDecision`・`reviews`）を1行ずつ出す。レビューで待ちが解けたかの判断は見張りがする。`--dry-run`では戻さない。lazygtdを開いているあいだもPRを確かめさせるときは、TUIを`--watch-github <ghの絶対パス> --watch-private`で開いてもよい（lazygtdの`docs/pr-watch.md`）

テストは`python3 -m unittest configs/claude/tests/test_agents_watch.py`で実行する。

`--worktree`の作るworktreeは、どのリポジトリでも`git status`に出ないよう、`configs/git/ignore`で無視する。片付けは`claude rm <id>`で、worktreeも安全なら一緒に消える。

外への送信の確認（`external-post-guard.py`）とtextlintは、`settings.json`の設定なので、窓口でもworkerでもそのまま動く。承認の記録で通るのは窓口のセッションだけ。

以前の窓口（tmuxのwindowでworkerを動かす`hub`、ダッシュボードの`hub-dash`、`configs/tmux/scripts/agent-hub/`、承認済みの提案を通す`outbox-guard.py`など）は消した。hub v2のOrcaのHub (local)（デスク、窓口への知らせ、カード）、`cases.py`、`asks.py`、`gtd-lint.py`と`gtd.py`の書き込みも、仕事の項目をlazygtdに移したときに消した（2026年11月30日）。中身はtag `hub-v1-20261104`で見られる（`git show hub-v1-20261104:<path>`か、そのtagからブランチを作る）。
