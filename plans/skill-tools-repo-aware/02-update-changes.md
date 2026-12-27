---
type: Plan Step
---

# Step 2: 更新で変わった内容を表示する

## やること

- `skills update`（`--dry-run` も）が、スキルごとに、変わったファイルの一覧と、間の版の CHANGELOG を出す。`skills sync --update` と `store update` も同じ。
- 入っているスキルと元のスキルの差分を出す `skills diff <skill>` を足す。
- 更新した後に使う側が何を確かめるかを、使い方スキルに書く。

## 読むべきファイル・実行推奨Grep

**テンプレートの表示を再利用するため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/templates/changelog.py` — `releases_between`・`migration_only`
- 読む: `tools/skill-tools/skill_tools/cli/templates_cmd.py` の `_print_changes`・`_print_difference`・`_command_diff_template`・`_tolerate_any_text`
- 読む: `templates/core/VERSIONING.md` — CHANGELOG の書き方と「導入先の作業」

**表示を差し込む場所（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/cli/skills_update.py` の `_plan_update` — copy と link で別々に行を出している
- 読む: `tools/skill-tools/skill_tools/cli/skills_sync.py`・`cli/store_cmd.py` の `_command_store_update`
- 読む: `tools/skill-tools/skill_tools/install/manifest_entries.py` の `bundle_file_hashes`

**配布から外すため（優先度: 中）**

- 読む: `tools/skill-tools/skill_tools/install/policy.py`、`catalog/__init__.py` の `_bundle_files`

## 触るファイル

- 新規: `skill_tools/install/changes.py` — 変わったファイルと CHANGELOG の抜き出し、`skill_tools/cli/skills_diff.py`、`tests/test_skill_changes.py`・`tests/test_skills_diff.py`
- 変更: `skill_tools/cli/skills_update.py`・`skills_sync.py`・`store_cmd.py`・`skills_cmd.py`、`skill_tools/projects/fleet.py`（`--all-projects` で表示済みの範囲を共有する）、`skill_tools/install/policy.py`、`skill_tools/templates/changelog.py`（共有する形に移すなら）
- 変更: `tests/test_skill_versions.py`・`tests/test_policy.py`・`tests/test_skills_sync.py`・`tests/test_store.py`・`tests/test_all_projects.py`・`tests/test_cli_skills.py`
- 変更: `skill_tools/install/upstream.py`、`tests/test_upstream.py`、`docs/upstream.md`・`docs/bundle-policy.md`・`README.md`・`CHANGELOG.md`・`pyproject.toml`
- 新規: `tools/_plugin/my-tools/skills/skill-tools-cli/CHANGELOG.md`
- 変更: `tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md`

（`tools/_plugin/` 以外は `tools/skill-tools/` からの相対パス）

## 決定事項・注意点／落とし穴

| 決定                                                                           | 理由                                                                                                                   |
| ------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------- |
| 変わったファイルの一覧は必ず出し、CHANGELOG はあるときだけ足す                 | 登録中のスキルに CHANGELOG を持つものは、まだ無い（2026-12-28 に確認）。すべてに書かせなくても、何が変わったかは分かる |
| CHANGELOG は、スキルのフォルダ直下の `CHANGELOG.md`。形式はテンプレートと同じ  | 抜き出す処理を共有でき、「導入先の作業」の節も使える                                                                   |
| `CHANGELOG.md` は導入先に配らず、元から読む                                    | エージェントが読むファイルを増やさない。CHANGELOG だけの変更で更新が起きるのも防ぐ                                     |
| 書くのは、使う側の対応や判断が変わるときだけ。誤字や言い回しの修正には書かない | すべてに書くと、大事な変更が埋もれる                                                                                   |
| git の履歴からは作らない                                                       | GitHub の source では履歴を取るのに API の呼び出しが増える。コミットの件名は、使う側に向けて書かれていない             |
| 本文の差分は `skills diff` に分ける                                            | 公式文書の写しを持つスキルでは、差分が数千行になる                                                                     |

- `CHANGELOG.md` を除外する指定は、`policy.py` の組み込みの規則としてスキルの直下だけに効かせる。`tools/skill-tools/.gitignore` には書かない。このファイルは実際の `.gitignore` でもあり、skill-tools 自身の `CHANGELOG.md` に当たるため。
- 古い skill-tools は、使い方スキルに足す `CHANGELOG.md` をそのまま配る。新しい版で更新すると 1 度だけ「消えたファイル」と出て、新旧の版が混ざると lockfile のハッシュも合わない。CHANGELOG に書く。
- 導入先で書いた `CHANGELOG.md` は、`skills upstream` の対象から外れる。何も出さずに無視せず、飛ばしたことを表示する。
- 表示するのは、記録した版より後、今の版まで。版が無い・上がっていない・読めない形のときは、CHANGELOG を出さず、その理由を 1 行で出す。
- 手元に変更があって `--force` で更新するときは、記録したハッシュと元を比べる。手元の変更を「更新で変わった」と見せない。
- `skills diff` は、手元の変更も含めて「入っているファイル → 元のファイル」を出す。何も書き換えず、差分があっても終了コードは `0`。UTF-8 でないファイルは名前だけを出す。
- `--all-projects` では、同じスキルの同じ版の間の CHANGELOG を 1 回だけ出す。
- CHANGELOG を必須にする検査はアンブレラの仕組みなので、ここでは足さない（Step 5 で別のプランに書く）。

## ルール更新ポイント

- 使い方スキルの `skills update` の節に、次の手順を足す。先に `--dry-run` で変更点を読む。そのリポジトリの `CLAUDE.md`・スクリプト・設定に、変わった内容に頼る箇所があるかを探す。対応が要れば、更新と一緒に直す。

## 作業単位

- [x] 変わったファイルと CHANGELOG の抜き出し、`skills update`・`sync --update`・`store update` での表示
- [x] `skills diff`
- [ ] 使い方スキルの手順と、その `CHANGELOG.md`

## 進め方

- **実行主体**: メイン。
- 検証: copy・link・`--global`・GitHub の source（模擬）で、更新と `--dry-run` の表示が同じになることを見る。使い方スキル自身の更新で、書いた CHANGELOG が出ることを確かめる。

## 計画との差分

- 足した行はすべて字下げして出す。`update` などの行の形を変えず、行頭で読むスクリプトを壊さないため。
- link では、ファイルの一覧はストアの記録と比べ、CHANGELOG は表示している版の列と同じく、プロジェクトの記録した版から出す。
- 手元の変更だけを `--force` で戻すとき、`version not bumped` と出ていたので直した。
- sync・store・`--all-projects` の表示のテストは、`tests/test_skill_changes.py` にまとめた。
- `skills diff` の出力は git 形式で、パスは導入先のもの。版の列と source は stderr に出し、stdout は差分だけにした。同じスキルが複数の場所に入っていれば、すべて比べる。
