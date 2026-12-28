---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-usecases: done
  02-targets-and-hiding: todo
  03-verify-headless: todo
  04-dispatch: todo
  05-dispatch-resume: todo
  06-found-gaps: todo
  99-wrap-up: todo
---

# agent-mailbox の使い勝手の改善 実装プラン - 概要

## 要件

- 自分の端末宛の依頼を集め、対応するリポジトリで `claude -p` を起動して実行させる `agent-mailbox dispatch` を作る。スケジュール機能は持たない。人間の作業や確認が要る依頼は、途中で止めて人間に渡せば成功とする。
- 宛先を、ブランチに加えてフォルダ名・作業フォルダ（CWD）でも絞れるようにする。
- 「読んだが、自分の環境には関係ない」依頼の通知を、リポジトリや端末などの単位で止められるようにする（`dismiss`）。その環境宛の新しいメッセージが来たら、また知らせる。
- 着手した依頼の通知を、着手者を変えずに指定した時期まで止められるようにする（`snooze`）。
- 場面ごとの対処を `agent-mailbox/usecases/` にまとめ、見つかった漏れを直す。

サーバー・Web UI・受信フックの変更は、別のリポジトリのプランにある。順序は、アンブレラの親プラン [agent-mailbox-usability-rollout](../../../plans/agent-mailbox-usability-rollout.md) が決める。

## 実装ステップ

1. [01-usecases.md](01-usecases.md) — ユースケース集を書き、下の決定事項に漏れが無いかを確かめる
2. [02-targets-and-hiding.md](02-targets-and-hiding.md) — CLI の新しい宛先（`--folder`・`--cwd`）と、`dismiss`・`snooze`
3. [03-verify-headless.md](03-verify-headless.md) — `claude -p` の挙動を実機で確かめる調査
4. [04-dispatch.md](04-dispatch.md) — `dispatch` の一覧と起動
5. [05-dispatch-resume.md](05-dispatch-resume.md) — 人間の返事が来たら、同じ会話の続きを起動する
6. [06-found-gaps.md](06-found-gaps.md) — ユースケースで見つかった、ほかの不便の改善
7. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                                         | 理由                                                                                                                                                                                                                                                                                                         |
| ------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `dispatch` は `agent-mailbox` のサブコマンドにする                                                           | 設定・認証・場所の判定をそのまま使え、`claude` をプロセスとして起動するだけなので依存も増えない。エージェントの自動実行は `workflow/` に置く基準の例外になるので、[repo-layout](../../../maintenance/docs/repo-layout.md#置き場所の判定基準) に書く（親プラン）。定期実行は `workflow/automation` などが包む |
| `dispatch` は一覧だけを出し、`--run` を付けたときだけ起動する                                                | 何が動くかを先に見られる。打ち間違いで AI が動かない                                                                                                                                                                                                                                                         |
| 起動先は、端末のグローバル設定 `dispatch.toml` で許したフォルダだけ。worktree は、許すと書いたときだけ含める | `claude -p` は、信頼の確認を出さずにそのフォルダの設定やフックを読む。リポジトリの中の設定は、今と同じく読まない                                                                                                                                                                                             |
| 端末を指定していない依頼も起動の対象にする                                                                   | 着手はサーバーが排他にしていて、先に着手した 1 台だけが成功する。負けた端末は起動せずに次へ進む                                                                                                                                                                                                              |
| 未コミットの変更があるフォルダでも起動する                                                                   | ユーザーの決定。アンブレラのように、常に変更があるリポジトリでも動かすため。元からある変更には触れないよう、指示文で守らせる                                                                                                                                                                                 |
| AI が自分の環境に送ったリマインドは、既定では起動しない                                                      | リマインドだけは、ユーザーの確認なしに送ってよい決まりになっている。自動で起動すると、誰も了承していない作業が無人で動く                                                                                                                                                                                     |
| この端末で `dismiss`・`snooze`・`release --at` した依頼は、この端末では無人で起動しない                      | 「後で」「関係ない」と言った作業が、別のフォルダで勝手に始まるのを防ぐ                                                                                                                                                                                                                                       |
| 着手（`claim`）は `dispatch` が起動の直前に行う                                                              | 子の AI に任せると、着手に失敗したときに次の回でまた起動する                                                                                                                                                                                                                                                 |
| 通知を止める仕組みは 1 つ。`dismiss` は期限なし、`snooze` は期限つき                                         | どちらも「この環境では、今出ているものを隠す」。新しいメッセージは隠さない                                                                                                                                                                                                                                   |
| 宛先に合うかと、隠すかの判定はサーバーだけが持つ                                                             | 今の決まり（リポジトリ名の正規化もサーバーだけ）に合わせ、CLI とフックを食い違わせない                                                                                                                                                                                                                       |

## 変更/新規ファイル一覧

### 新規

- `agent-mailbox/usecases/`（`README.md` と場面ごとのファイル）
- `agent-mailbox/agent_mailbox/dispatch.py`・`dispatch_config.py`・`launch.py`
- `agent-mailbox/dispatch.example.toml`
- `agent-mailbox/tests/test_dispatch.py`・`test_launch.py`

### 変更

- `agent-mailbox/agent_mailbox/cli.py`・`place.py`・`render.py`・`pyproject.toml`、`tests/`
- `agent-mailbox/README.md`
- `_plugin/my-tools/skills/agent-mailbox-cli/SKILL.md`・`README.md`

## ルール更新ポイント

- `agent-mailbox/README.md`: `dispatch` の設定と安全のための決まり（Step 4）、「フックとそろえている規則」にフォルダの判定（Step 2）、挙動を変えたら `usecases/` も直すこと（Step 1）。
- `agent-mailbox-cli` スキル: 無人で起動されたときの振る舞い（Step 4）、`dismiss`・`snooze` を使う場面（Step 2）。

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。Step 2 以降の着手条件は各ステップに書く。
