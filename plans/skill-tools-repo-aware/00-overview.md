---
type: Plan
status: implementing-in-progress
order: 1/2
blocks:
  - ../skill-tools-1-0/00-overview.md # Step 6（1.0.0 にする）は、本プランの完了後に着手する
steps: # 上から実行順
  01-feedback-sender: done
  02-update-changes: done
  03-skill-proposals: done
  04-repo-notes-delivery: done
  05-repo-notes-usage: in-progress
  99-wrap-up: todo
---

# skill-tools を導入先のリポジトリから使いやすくする 実装プラン - 概要

## 要件

スキルを導入して使う側のリポジトリ（以下「導入先」）から見た、次の 4 つの不満を解消する（2026-12-28 のユーザーの依頼）。

| 不満                                                                                                                 | 対応するステップ |
| -------------------------------------------------------------------------------------------------------------------- | ---------------- |
| FB の一覧に全リポジトリの分が出る。知りたいのは、多くの場合、自分のリポジトリから送った FB の状況だけ                | 01               |
| 更新で何が変わったかが分からず、使う側で対応が要るかを判断できない                                                   | 02               |
| 既存スキルの更新はできるが、新しいスキルの登録を申請できない。自動では取り込まず、内容を確かめて手動で登録したい     | 03               |
| スキルが FB で最大公約数に近づき、リポジトリごとの細かい内容が抜け落ちる。共通の内容とリポジトリごとのメモに分けたい | 04、05           |

リポジトリごとのメモについて、ユーザーが決めたこと:

- メモは、元のスキルのフォルダに集める。定期的に棚卸しして統廃合するため。
- 導入先には、既定では自分のリポジトリの分だけが入る。設定すれば、ほかのリポジトリの分も入る。同じライブラリで似たことをするリポジトリどうしが、互いに参照できるようにするため。
- 乱用しない。claude-cli や claude-agent-sdk のような、ツールやライブラリを使うスキルで、一般論ではない詳細を残すことが非常に役立つときだけ使う。

対象外:

- フックと CLI ツールの変更履歴の表示。フックには版が無く、配布ファイルはビルドの結果なので、差分を見ても意図が読めない。テンプレートの更新は、すでに CHANGELOG を表示している。
- 申請されたスキルの自動登録と、別の端末からの申請。
- 収集 API（`infra/skill-tools-telemetry`）の変更。

## 実装ステップ

1. [01-feedback-sender.md](01-feedback-sender.md) — リポジトリを識別する値を決め、FB に送信元を記録して絞り込む
2. [02-update-changes.md](02-update-changes.md) — 更新時に、変わったファイルと CHANGELOG を表示する。`skills diff` を足す
3. [03-skill-proposals.md](03-skill-proposals.md) — 新しいスキルの登録を申請する `proposals` を足す
4. [04-repo-notes-delivery.md](04-repo-notes-delivery.md) — 元のスキルにあるメモから、必要なリポジトリの分だけを配り、書き戻せるようにする
5. [05-repo-notes-usage.md](05-repo-notes-usage.md) — メモを探して読む `notes` と、使ってよい場面・棚卸しの基準を書く
6. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                                  | 理由                                                                                                                                     |
| ----------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| [skill-tools-1-0](../skill-tools-1-0/00-overview.md) の 1.0.0 より前に行う（2026-12-28 ユーザー決定） | 1.0.0 を待つと、Windows の作業と 2 週間の待ちが終わるまで始められない。1.0.0 は、最後に挙動を変えた版から 2 週間待つ条件の分だけ遅れうる |
| リポジトリの識別子（以下 `repo_id`）は `origin` の URL から作り、設定で上書きできる                   | clone や worktree の場所、端末が違っても同じ値になる。FB の送信元・申請元・メモのフォルダ名に同じ値を使う                                |
| 機能を足すコミットごとにマイナー版を上げ、ステップの途中でも出せる形にする                            | 使って確かめながら進められ、途中で止めても出した分は使える                                                                               |
| 新しい機能は、互換性の約束では「試験的」に分類する                                                    | 1.0.0 の後でも、使い方が固まるまで直せる                                                                                                 |
| `skills/` とアンブレラ側の変更は、このプランに入れない。Step 5 で、それぞれの `plans/` に小さく分ける | 1 つの作業単位が複数のリポジトリのコミットに分かれるのを防ぐ。`tools/` の分だけでも単独で動く                                            |

**メモは公開される。** 元のスキルを置く `AI-skills` は公開リポジトリである（2026-12-28 に確認）。push すると、メモの本文だけでなく、フォルダ名になるリポジトリ名も公開される。非公開のリポジトリでは、`repo_id` に別名を付けるか、メモを使わない。Step 4・5 で、書き戻すときの表示と手引きに入れる。

## 変更/新規ファイル一覧

### 新規

- `tools/skill-tools/skill_tools/repo_identity.py`
- `tools/skill-tools/skill_tools/proposals/`・`skill_tools/cli/proposals_cmd.py`
- `tools/skill-tools/skill_tools/repo_notes.py`・`skill_tools/install/note_guard.py`・`skill_tools/cli/notes_cmd.py`
- `tools/skill-tools/skill_tools/install/changes.py`・`skill_tools/cli/skills_diff.py`
- `tools/skill-tools/docs/proposals.md`・`docs/repo-notes.md`、対応するテスト
- `tools/_plugin/my-tools/skills/skill-tools-cli/CHANGELOG.md`

### 変更

- `tools/skill-tools/skill_tools/` の `feedback/`・`config/`・`catalog/`・`install/`・`cli/`・`models.py`
- `tools/skill-tools/` の `docs/`・`README.md`・`AGENTS.md`・`CHANGELOG.md`・`pyproject.toml`・`.gitignore`・`skill-tools.yaml.example`
- `tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md`
- `tools/plans/skill-tools-1-0/` — このプランを 1.0.0 の前に行うこと（プラン作成時に反映済み）

## ルール更新ポイント

- `tools/skill-tools/AGENTS.md` の概念の一覧に `docs/proposals.md`（Step 3）と `docs/repo-notes.md`（Step 5）を足す。
- `tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md` を各ステップで更新する。
- アンブレラの `maintenance/docs/` に足す内容は、Step 5 で別のプランに書く。

## 進め方

- **実行主体**: メインのエージェントが順に進める。必須の前後関係は、01 が 03・04 より先、02 が 03 より先（使い方スキルの `CHANGELOG.md` を配らない規則が要る）、04 が 05 より先であること。
- 挙動を変える作業単位では、同じコミットで `pyproject.toml` の版を上げ、`CHANGELOG.md`・`--help`・該当する `docs/` を直す（`tools/skill-tools/AGENTS.md`）。`cli-reference.md` は生成物なので手で直さない。
- 検証は、各ステップのテストに加えて `uv run --package skill-tools pytest tools/skill-tools/tests` と `uv run ruff check tools/skill-tools`。
- [skill-tools-found-bugs](../skill-tools-found-bugs.md) とは互いに待たない。同じファイル（`status_cmd.py`・`config/`）に触るので、着手前に `git status` と両方の状態を見る。
