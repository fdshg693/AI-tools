---
type: Plan
status: implementing-in-progress
order: 2/2
depends_on:
  - ../skill-tools-repo-aware/00-overview.md # Step 6 の着手前に完了していること。ほかのステップは待たない
steps: # 上から実行順
  01-lexical-search: done
  02-telemetry-opt-in: done
  03-github-live-check: paused
  07-windows-tests: todo # 組み替えで足した。04 の前に行う
  04-windows-ci: todo
  05-compatibility-and-onboarding: todo
  06-release-1-0: todo
  99-wrap-up: todo
---

# skill-tools を 1.0 にする 実装プラン - 概要

移動元: アンブレラの `plans/skill-tools-1-0/`（`f50bae5` まで。それより前の履歴はアンブレラにある）

## 要件

2026-12-26 の完成度の評価で挙げた、次の 6 つの弱点を解消し、作者以外にも配れる 1.0 にする。

| 弱点                                                   | 対応するステップ                     |
| ------------------------------------------------------ | ------------------------------------ |
| 検索が外部 API に依存し、API キーが無いと何もできない  | 01                                   |
| 利用記録の送信が既定で有効                             | 02                                   |
| GitHub source を実際の GitHub で試すテストが無い       | 03                                   |
| Windows の自動テストが無い                             | 07（今の失敗を直す）、04             |
| 機能が多く、初めての人が何から使えばよいか分かりにくい | 05                                   |
| 仕様が動き続け、互換性の約束が無い                     | 05（方針を決める）、06（1.0 にする） |

- 対象外: コマンドや機能の削除、新しい機能の追加（例外は「主要な決定事項」の 2 件）、PyPI での公開。

## 実装ステップ

1. [01-lexical-search.md](01-lexical-search.md) — API キー無し・オフラインでも `index build` と `index search` を動かす
2. [02-telemetry-opt-in.md](02-telemetry-opt-in.md) — 利用記録の送信を、同意したときだけにする
3. [03-github-live-check.md](03-github-live-check.md) — 実際の GitHub から導入する確認を定期実行する
4. [07-windows-tests.md](07-windows-tests.md) — Windows で失敗しているテストを直す
5. [04-windows-ci.md](04-windows-ci.md) — Windows でテストを流す CI ジョブを足す
6. [05-compatibility-and-onboarding.md](05-compatibility-and-onboarding.md) — 互換性の方針、それを守るテスト、最初に読む手順
7. [06-release-1-0.md](06-release-1-0.md) — 条件を確かめて 1.0.0 にする
8. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                                                                                                                                       | 理由                                                                                                      |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| 既定の動作を変えるもの（01・02）を先に済ませる                                                                                                                                                             | 1.0 の後では互換性を壊す変更になる                                                                        |
| 1.0.0 までは機能を足さず、01・02 はそれぞれ 0.x のマイナーで出す                                                                                                                                           | 変更ごとに使って確かめ、問題があれば 1.0 の前に直せる                                                     |
| 例外として、クラウドの FB の取得（`feedback list --cloud`）だけは 1.0.0 の前に足す（2026-12-27 ユーザー決定。0.35.0 で完了）                                                                               | 既定では無効で今の動作を変えず、06 の条件にある、ほかの端末から届いた FB の確認にも使える                 |
| もう 1 つの例外として、[skill-tools-repo-aware](../skill-tools-repo-aware/00-overview.md)（FB の送信元、更新内容の表示、スキルの申請、リポジトリごとのメモ）を 1.0.0 の前に行う（2026-12-28 ユーザー決定） | 1.0.0 を待つと着手が大きく遅れる。1.0.0 は、最後に挙動を変えた版から 2 週間待つ条件（06）の分だけ遅れうる |
| 機能は削らず、安定している範囲と試験的な範囲を分けて示す                                                                                                                                                   | 今ある使い方を壊さずに、初めての人が覚えることと、互換性を約束する範囲を減らせる                          |
| Windows のテスト失敗は、CI のジョブを足す前に 07 で直す                                                                                                                                                    | 失敗が残ったままジョブを足すと、最初から通らないため                                                      |

## 変更/新規ファイル一覧

### 新規

- `.github/workflows/skill-tools-live.yml`
- `tools/skill-tools/scripts/live_check.py`・`tests/test_live_check.py`
- `tools/skill-tools/docs/compatibility.md`・`docs/getting-started.md`
- `tools/skill-tools/tests/test_compatibility.py`・`tests/fixtures/compat/`

### 変更

- `tools/skill-tools/skill_tools/index/`（`build.py`・`embedding.py`・`search.py`）、`skill_tools/cli/index_cmd.py`、`skill_tools/models.py`
- `tools/skill-tools/skill_tools/config/`（`model.py`・`parse.py`・`load.py`）、`skill_tools/telemetry/`
- `tools/skill-tools/` の `README.md`・`AGENTS.md`・`CHANGELOG.md`・`pyproject.toml`・`docs/`・`tests/`
- `tools/_plugin/my-tools/skills/skill-tools-cli/`（`SKILL.md`・`README.md`）
- `.github/workflows/umbrella-check.yml`、`registry/device-setup.yaml`、`docs/integrations/cli-tools.md`、`maintenance/`（各ステップを参照）

## ルール更新ポイント

- `maintenance/docs/gh-actions-lifecycle.md`（Step 3）、`maintenance/docs/ci-policy.md`・`tool-conventions.md`・configuring-github スキル（Step 4）、`tools/skill-tools/AGENTS.md`（Step 3・5）、`maintenance/docs/skill-tools-contract.md`（Step 5）。内容は各ステップを参照。

## 進め方

- **実行主体**: メインのエージェントが `steps` の順に進める。07 は Windows の端末で行う。04 は 07 を待つ間、05 を先に進めてよい。06 は 01〜05 と 07 がすべて終わってから始めるので、**1.0 の時期は 07（Windows の端末での作業）にも左右される**。
- `tools/` はサブモジュールなので、1 つの作業単位を「`tools/` でコミット → アンブレラでポインタを更新」の 2 段階でコミットする。
- 挙動を変える作業単位では、同じコミットで `pyproject.toml` の版を上げ、`CHANGELOG.md` に見出しを足す（`tools/skill-tools/AGENTS.md`）。
- `cli-reference.md`・`docs/integrations/device-setup.md`・`CATALOG.md` は生成物で、フックが作り直す。手で直さない。
- push・PR・マージ・リリース・必須チェックの変更は、その都度ユーザーの了承を得てから行う。

## 組み替えの記録

- 2026-12-27 別のプラン `plans/windows-tests-and-vault-sample.md` の `skill-tools-windows-tests` を、`07-windows-tests` として取り込んだ（プランをモジュール単位に分けるため）。組み替え前: アンブレラの `6a9a128`
