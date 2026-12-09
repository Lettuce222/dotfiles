---
name: gh-fix-ci
description: GitHub Actions の PR check が失敗したときに、gh CLI で失敗した check とログを取り、原因を要約して直す。CI が赤い、PR check が落ちた、GitHub Actions の失敗を直してほしい、という依頼で使う。Buildkite や CircleCI など GitHub Actions 以外の CI は対象外で、details URL を伝えるだけにする。
---

# gh-fix-ci

GitHub Actions で落ちた PR check の原因をログから特定し、直す。思い込みで直すと別の所を壊すので、直す前にログで原因を確かめる。

## 対象

- 対象は GitHub Actions の check だけ。`detailsUrl` が `github.com/<owner>/<repo>/actions/runs/...` でない check は external として URL だけを伝え、手を出さない。gh ではそのログを取れない。
- ローカルのテストの失敗は対象外。テストを読めば足りる。

## 入力

- `repo`: リポジトリのローカルパス（既定: `.`）
- `pr`: PR 番号か URL。省いたら、今のブランチの PR を `gh pr view --json number,url` で引く

gh が認証エラーを返したら、ユーザーに `gh auth login` を頼んで止まる（`repo` と `workflow` のスコープが要ることが多い）。

## 進め方

1. 失敗した check を `gh pr checks <pr> --json name,state,bucket,link,workflow` で探す。フィールド名が gh の版で断られたら、エラーが示すフィールドで取り直す。
2. 失敗した check ごとに、`detailsUrl` の run id からログを取り、原因を特定する。
3. 失敗の要約と修正の計画をユーザーに示す（下の「失敗の要約の形」）。ログが取れなかったときは、そのことを書く。
4. 直す。直したテストや関係するテストをローカルで通してから、差分とテストの結果を要約して示す。
5. push や PR の作成は、ユーザーに確かめてから行う。

ユーザーと対話しているときは、3 で計画を示して承認を待ってから 4 に進む。勝手な修正は PR の履歴を濁すため。依頼が直しまで任せているとき（worker への依頼で「直しとテスト、コミットまで」とあるときなど）は、3 の要約を報告に書き、承認を待たずに 4 に進む。

## ログの取り方

- `gh run view <run_id> --log-failed` で失敗した job だけのログを取る。run 全体の `--log` は大きなワークフローだと巨大になる。エラーは末尾側にあることが多いので、先頭だけを読まずに `grep -E '(Error|FAIL|error:|exit code)' -A 20` などで絞る。
- マトリクスビルドでは job ごとに原因が違うことがある。`gh run view <run_id> --json jobs --jq '.jobs[] | select(.conclusion=="failure") | .databaseId'` で失敗した job の id を取り、job ごとに読む。
- ログが「in progress」と返るときは、job 単位で `gh api "/repos/<owner>/<repo>/actions/jobs/<job_id>/logs" > /tmp/<job_id>.log` で取る。

## 失敗の要約の形

ログを長く貼らず、スニペットと行番号かリンクで示す。

```
## 失敗 check: <名前>

- workflow: <workflow 名>
- run URL: <URL>
- 失敗スニペット:
  ```
  <関連行 (前後 5〜10 行程度)>
  ```

## 原因の当たり

<1〜3 行でエラーの性質を要約>

## 修正案

- 変更対象: <ファイルパス>
- 変更内容: <短く>
- 影響範囲: <他に波及するか>
```

## 関連

- `commit-push`: 直しのコミットと push をまとめて行うとき
