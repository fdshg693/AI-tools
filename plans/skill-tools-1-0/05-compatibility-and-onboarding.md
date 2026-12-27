---
type: Plan Step
---

# Step 5: 互換性の方針と、最初に読む手順

## やること

- 1.0 から約束する互換性の範囲を決めて文書にし、破ったら落ちるテストを足す。
- 初めての人が、3〜4 個のコマンドだけで使い始められる手順を書き、README の入口にする。

## 読むべきファイル・実行推奨Grep

**約束する対象をすべて挙げるため（優先度: 高）**

- Grep: `SCHEMA_VERSION`（`tools/skill-tools/skill_tools/`） — manifest・journal・lockfile・インデックス・台帳・イベントなどの形式
- Grep: `unknown keys`（`tools/skill-tools/skill_tools/config/parse.py`） — 知らない設定キーで全コマンドが止まる箇所
- 読む: `tools/skill-tools/skill_tools/repo_tools/load.py`・`hooks/catalog.py`・`templates/catalog.py` — source 側のファイルの、知らないキーと形式の番号の扱い
- 読む: `tools/skill-tools/docs/safety.md` の「終了コード」、`maintenance/docs/skill-tools-contract.md`
- 読む: `tools/skill-tools/CHANGELOG.md` — これまでに互換性を壊した変更

**手順を短くするため（優先度: 中）**

- 読む: `tools/skill-tools/README.md`、`tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md`

## 触るファイル

- 新規: `tools/skill-tools/docs/compatibility.md`・`docs/getting-started.md`
- 新規: `tools/skill-tools/tests/test_compatibility.py`、`tests/fixtures/compat/` — 今の版と過去の版が書いたファイルの見本
- 変更: `tools/skill-tools/skill_tools/config/parse.py` とそのテスト（下の未決定の結果による）
- 変更: `tools/skill-tools/skill_tools/repo_tools/load.py`・`hooks/catalog.py` とそのテスト — 知らないキーの扱い
- 変更（直すと決めた場合）: `tools/skill-tools/skill_tools/cli/feedback_cmd.py`・`cli/proposals_cmd.py`・`repo_identity.py`、`install/changes.py` と更新の処理、そのテスト
- 変更: `maintenance/docs/skill-tools-contract.md` — source 側のファイルを変えるときの規則
- 変更: `tools/skill-tools/README.md`・`AGENTS.md`・`CHANGELOG.md`・`pyproject.toml`、トップレベルと試験的なグループの `--help`（`skill_tools/cli/`）

## 決定事項・注意点／落とし穴

| 決定                                                                                                        | 理由                                                                                                                          |
| ----------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| 約束するのは、コマンド名と引数、終了コード、`--json` の既存の項目、設定のキー、保存ファイルの読み込み       | 利用者やスクリプトが直接頼るもの。表の見た目・警告の文面・Python の内部 API は約束しない                                      |
| 新しい版は、1.x の間、1.0 以降が書いたファイルをすべて読める                                                | 更新しただけで既存のプロジェクトが動かなくなるのを防ぐ                                                                        |
| 古い版が新しい版のファイルを読めることは約束しない。形式を上げるのはマイナー以上に限る                      | 両方向を約束すると形式を変えられなくなる。端末ごとに版をそろえる必要があることは手順に書く                                    |
| source 側のファイル（`registry/` の yaml、フックの `catalog.json`）の知らないキーは、エラーでなく警告にする | GitHub source の CLI はいつも `main` を読むので、今のままではアンブレラにキーを 1 つ足すだけで、配った 1.x のコマンドが止まる |
| source 側の形式の番号は、1.x の間は上げない。上げるときは、古い形式も並べて配る                             | 同じ理由。番号の違いは警告で済ませられない                                                                                    |
| 機能ごとに「安定」「試験的」を付け、約束は「安定」だけにする                                                | 新しい機能を直す余地を残す                                                                                                    |
| 壊す変更は、少なくとも 1 つ前のマイナーで警告してから、メジャーで行う                                       | 利用者が直す時間を取れる                                                                                                      |

- 「試験的」の候補は、導入から日が浅い `upstream`・`templates` の `bundle`・`needs`・`projects report`・`feedback list --cloud`（0.35.0。設定 `telemetry.fetch_feedback` と `--json` の `origin`、0.47.0 で足した設定 `telemetry.my_installs`・`--by`・`--json` の `mine` を含む）と、0.37.0〜0.46.0 で足した導入先のリポジトリ向けの機能（設定 `repo_id`・`repo_notes`、`feedback list --from` と FB の `from`、更新時の変更点の表示と `skills diff`、`proposals`、`repo-notes/` の配布と書き戻し、`notes`）。分類の案を作り、ユーザーに確認してから文書にする。
- 未決定: 知らない設定キーの扱い。（利用者の `skill-tools.yaml`）今は、新しいキーを足した設定を古い版で読むと全コマンドが止まる。警告にすると、`enabled` などの打ち間違いに気づきにくくなる。`telemetry` のように止める意図を含むキーはエラーのままにし、ほかを警告にする案を軸に決める。
- 未決定: サブフォルダで実行したときの FB と申請の送信元（`from`）。`skill-tools.yaml` を読まないので、設定した `repo_id` ではなく `origin` の値になり、別名で隠した本当の名前が手元のファイルに残る（収集 API には送らない）。メモでは、読まれない設定に `repo_id` があれば「無し」として扱う（`repo_notes.py`）。FB と申請も同じにするかを、分類と一緒にユーザーに確認する。
- 未決定: link で入れたスキルの変更点の表示。ほかのプロジェクトの更新や `store update` でストアが先に新しくなると、自分のプロジェクトの `skills update` は `unchanged` になり、変更点を出さずに版の記録だけを進める。記録した版から今の版までの CHANGELOG を出すかを、同じときに確認する。
- 上の 2 件を直すなら挙動が変わるので、Step 6 の 2 週間の待ちより前に済ませる。
- 見本のファイルは、今の版のコードで作ったものを固定する。テストの中で毎回作ると、形式を変えても気づけない。過去の版の見本は git の履歴の版で作る。
- `getting-started.md` は GitHub source で始める（clone もキーも要らない）。`tools install` と `upstream` には local source が要ることを最後に書く。

## ルール更新ポイント

- `tools/skill-tools/AGENTS.md` の「コードを触るとき」に、`compatibility.md` への導線と、形式・終了コード・`--json`・設定キーを変えるときに確かめることを足す。

## 作業単位

- [ ] 安定・試験的の分類と、利用者の設定の知らないキーの扱いをユーザーに確認し、`compatibility.md` を書く
- [ ] FB と申請の送信元、link の変更点の表示をどうするかをユーザーに確認し、直すと決めたものを直す
- [ ] source 側のファイルの知らないキーを警告にし、`skill-tools-contract.md` に変更の規則を書く
- [ ] 利用者の設定の知らないキーの扱いを、決めたとおりに直す
- [ ] 見本のファイルと、それを読む互換性のテストを足す
- [ ] `getting-started.md` を書き、README と `--help` を合わせる

## 進め方

- **実行主体**: メイン。`getting-started.md` は、この会話の文脈を持たないサブエージェントに、一時フォルダで書いてあるとおりに進めさせ、詰まった箇所を直す。
- 検証: 形式の番号をわざと上げると互換性のテストが落ちる。サブエージェントが手順だけでスキルを 1 つ導入・更新・削除できる。
