---
type: Plan Step
---

# Step 3: 実際の GitHub から導入する確認を定期実行する

## やること

GitHub から入れた skill-tools で、GitHub source のスキル・フック・テンプレートを導入できることを、毎週 1 回と手動で確かめる。失敗したら issue を立てる。

## 読むべきファイル・実行推奨Grep

**定期実行と issue の作り方をそろえるため（優先度: 高）**

- 読む: `.github/workflows/model-refresh.yml` — cron、権限、open の issue の更新
- 読む: `maintenance/docs/gh-actions-lifecycle.md` の「3. 定期レポート」、`maintenance/docs/ci-policy.md` の「制限時間」

**確認する範囲を決めるため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/source/__init__.py`・`github_archive.py` — 書庫が使えないときの切り替えと、その警告
- 読む: `tools/skill-tools/tests/conftest.py` — 模擬の GitHub が確かめている範囲

## 触るファイル

- 新規: `.github/workflows/skill-tools-live.yml`
- 新規: `tools/skill-tools/scripts/live_check.py` — 手元でも動かせる確認のスクリプト
- 新規: `tools/skill-tools/tests/test_live_check.py` — 実際の GitHub では起こしにくい分岐（レート制限、書庫の失敗）のテスト
- 変更: `maintenance/docs/gh-actions-lifecycle.md`、`tools/skill-tools/AGENTS.md`

## 決定事項・注意点／落とし穴

| 決定                                                                                                           | 理由                                                                                                                           |
| -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| PR の必須チェックにはせず、定期実行と手動実行だけにする                                                        | GitHub の障害やレート制限で、関係のない PR が止まるため                                                                        |
| CLI は `--editable` でなく、`git+https://github.com/...` から入れる                                            | `--version` が落ちる不具合（0.31.4 で修正）は、この入れ方でだけ起きた                                                          |
| 名前を固定したスキルに頼らず、`list` の結果から選ぶ                                                            | スキルの改名や削除で、CLI と関係なく失敗するのを防ぐ                                                                           |
| 書庫が使えないという警告が出たら、導入できても失敗とする                                                       | 1 件ずつ読む方式へ切り替わって動き続けるため、終了コードだけでは気づけない                                                     |
| まず `GITHUB_TOKEN` 無しで試し、レート制限に当たったときだけトークン付きでやり直して、そのことをサマリーに書く | トークンの有無で書庫の取得先が変わり、初めての利用者が通るのは無しの経路。ランナーは IP を共有するので、上限に当たることがある |
| ワークフローの権限は `contents: read` と `issues: write` だけにする                                            | 既存の定期レポートと同じ                                                                                                       |

- 確認する操作: `--version`、`skills list`・`install`・`update`、`hooks list`・`install`、`templates list`・`install`、`tools list`、キー無しの `index build`・`index search`（Step 1 が前提）、`status --exit-code`。
- ホーム・設定・状態の場所を一時フォルダに向け、手元で動かしても利用者の環境を変えない。
- **CLI と source は別のリポジトリにある。** CLI は `fdshg693/AI-tools`、source はアンブレラの `fdshg693/ai`。確かめる ref は、この 2 つを別々に指定できるようにする（既定はどちらも `main`）。
- **着手の前提: Step 1・2 が push 済みであること。** 手元で `done` なだけでは、GitHub から入れた CLI にキー無しの検索が無く、確認が失敗する。`main` に入る前は、push 済みの作業ブランチを CLI の ref に指定する。push にはユーザーの了承が要る。
- 定期実行と手動実行は、ワークフローが `main` に入ってから動く。それまでは、スクリプトを手元で動かして確かめる。
- 外部を待つので、マージ待ちになったら中断メモを書いて `paused` にし、次のステップへ進む。

## ルール更新ポイント

- `maintenance/docs/gh-actions-lifecycle.md` の「3. 定期レポート」に、起動条件・ラベル・失敗したときに見る場所を足す。
- `tools/skill-tools/AGENTS.md` に、`source/` を変えたら `live_check.py` を手元で動かすことを足す。

## 作業単位

- [x] `live_check.py` を作り、手元で実際の GitHub に対して通す
- [x] ワークフローと文書を足す
- [ ] `main` に入った後、手動実行で成功を確かめる。存在しない ref を渡し、失敗と issue の作成も確かめて、その issue を閉じる

## 実行中に判明した変更

- push 前のコミットも試せるよう、`live_check.py` に `--cli-repository`（`file://` の手元の clone）を足した。`source/` を変えたときに手元で動かす運用には、これが要る。
- 1 周で API を 59 回使う（CLI の呼び出しを直接数えた値）。未認証の上限は 60 回/時なので、source を読むコマンドを足すと、毎回トークン付きのやり直しになる。同じ理由で `status` は、スキルとフックも一緒に入るテンプレートの導入後に 1 回だけ流す。
- 互いに依存しない操作は、別々のホームで並列に流す（手元で約 40 秒）。

## 中断メモ

- **済んだこと**: `live_check.py` とテスト（tools `541bb3e`）、ワークフローと文書。手元の `mac`（0.34.2、`file://` から導入）と source の `main` で、13 コマンドすべてがトークン無しで成功した。枠を使い切った状態でも、トークン付きのやり直しで成功した。存在しない ref では終了コード 1 になった
- **残り**: 最後の作業単位（GitHub Actions での成功と、失敗時の issue の作成・更新）
- **次にやること**: `tools` → アンブレラの順に push し、`main` にマージする。その後に手動実行する
- **再開条件**: ワークフローと、CLI の 0.33.0 以降が `main` に入ること（`main` の CLI は 0.31.4 で、キー無しの `index build` が失敗する）。push・マージ・手動実行にはユーザーの了承が要る

## 進め方

- **実行主体**: メイン。マージと手動実行の前にユーザーの了承を得る。
- 検証: 手元と GitHub Actions の両方で成功し、失敗時に issue が 1 件だけ作られる（2 回目は更新）。
