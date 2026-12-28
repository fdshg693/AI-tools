---
type: Plan Step
---

# Step 4: Windows でテストを流す CI ジョブを足す

## やること

`umbrella-check.yml` に、skill-tools のテストを Windows で流すジョブを足す。

## 読むべきファイル・実行推奨Grep

**着手できるかを確かめるため（優先度: 高）**

- 読む: [00-overview.md](00-overview.md) の `steps` — `07-windows-tests` が `done` か

**ジョブの足し方をそろえるため（優先度: 高）**

- 読む: `.github/workflows/umbrella-check.yml` — `workspace-tests` ジョブ
- 読む: `maintenance/docs/ci-policy.md` — 「メンバーやジョブを足すとき」「必須チェック」
- 読む: `maintenance/scripts/check/ci_budget.py`・`run_workspace_tests.py`、`maintenance/scripts/tests/test_run_workspace_tests.py`

**Windows でだけ動くテストが実際に動くかを見るため（優先度: 中）**

- Grep: `skipif|pytest.skip`（`tools/skill-tools/tests/`）

## 触るファイル

- 変更: `.github/workflows/umbrella-check.yml`
- 変更: `maintenance/docs/ci-policy.md`、`maintenance/docs/tool-conventions.md` — 「CI は Ubuntu だけ」という説明
- 変更: `maintenance/plugin/skills/configuring-github/SKILL.md` — 必須チェックの一覧と JSON の例（必須に加えるとき）

## 決定事項・注意点／落とし穴

| 決定                                                        | 理由                                                                                                    |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| 対象は skill-tools だけにする                               | Junction など Windows 専用の処理があり、配る対象でもある。全メンバーに広げると直す範囲が読めない        |
| Ubuntu のテストは残し、Windows は別ジョブで並列に流す       | 両方の OS で動くことを確かめるため。`SEPARATE_JOB_MEMBERS` に入れると Ubuntu で流れなくなるので入れない |
| `MEMBER_TEST_JOBS` にも足さず、理由を `ci-policy.md` に書く | 月次レポートはメンバー名だけで集計するので、足すと Ubuntu と Windows の時間が混ざる                     |
| macOS のジョブは足さない                                    | 普段の開発端末が Mac で、手元で流れている                                                               |
| 必須チェックには、`main` で 1 回以上通った後に加える        | 先に加えると、すべての PR がマージできなくなる（`ci-policy.md`）                                        |

- PR の全チェックは 5 分以内が目標。Mac では 1365 件で約 45 秒だった。Windows の時間は測っていない。長ければ、まず `pytest-xdist` で並列にする。
- Windows のランナーでは、サブモジュールを含むパスの長さで失敗することがある（改行コードは、アンブレラと `tools` では `.gitattributes` で LF に固定済み）。テストの失敗か環境の失敗かを分けて見る。
- Step 7 で直す 2 件のほかにも、失敗が見つかりうる。3 件以上なら、中断してステップを分けるか決める。

## ルール更新ポイント

- `ci-policy.md` の「どこで動かすか」と「必須チェック」、`tool-conventions.md` の「テストの OS 依存」に、skill-tools だけは Windows でも流すことと、その理由を書く。

## 作業単位

- [ ] ジョブと文書を足し、PR で通す（見つかった失敗の修正も含む）
- [ ] `main` で通った後、ユーザーの了承を得て必須チェックに加える

## 進め方

- **実行主体**: メイン。Windows の端末は要らない（CI で確かめる）。Step 7 を待つ間は、中断せず Step 5 を先に進める。
- 検証: Windows 専用のテスト（Junction など）がスキップされずに通る。PR の全チェックが 5 分以内に終わる。
