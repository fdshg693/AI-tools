---
type: Plan Step
---

# Step 1: FB の送信元を記録し、絞り込む

## やること

- リポジトリの識別子 `repo_id` を決める処理を作る。Step 3・4 でも使う。
- `feedback add` が送信元（`from`）を FB ファイルに記録する。
- `feedback list --from <repo_id>` で絞り込む。`--from .` は今いるリポジトリを指す。
- 対応済みの FB の行に、直った版（`fixed_in`）も出す。送った側が、更新すれば直るかを一覧だけで分かるようにする。

## 読むべきファイル・実行推奨Grep

**FB の形式と一覧の流れ（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/feedback/records.py` — `FRONTMATTER_KEYS`・`REQUIRED_KEYS`・`to_json`。知らないキーがあっても読めること
- 読む: `tools/skill-tools/skill_tools/cli/feedback_cmd.py` — `_command_feedback_add`・`_command_feedback_list`・`_row`
- 読む: `tools/skill-tools/skill_tools/telemetry/records.py` の `feedback_record` — 送る項目を 1 つずつ選んでいるので、足したキーは自動では送られない

**設定のキーの足し方（優先度: 中）**

- 読む: `tools/skill-tools/skill_tools/config/parse.py`・`load.py` — 層ごとの読み込みと、グローバル設定だけで読むキーの扱い
- Grep: `"git"`（`tools/skill-tools/skill_tools/`） — 既存の git の呼び出し方と、git が無いときの扱い

## 触るファイル

- 新規: `skill_tools/repo_identity.py`、`tests/test_repo_identity.py`
- 変更: `skill_tools/config/`（`model.py`・`parse.py`・`load.py`）、`skill_tools/cli/config_cmd.py` — `repo_id` の読み込みと表示
- 変更: `skill_tools/feedback/__init__.py`・`feedback/records.py`、`skill_tools/cli/feedback_cmd.py`
- 変更: `tests/test_fb.py`・`tests/test_fb_records.py`・`tests/test_fb_cloud.py`・`tests/test_telemetry.py`・`tests/test_config.py`・`tests/test_cli_config.py`
- 変更: `docs/configuration.md`・`docs/telemetry.md`・`skill-tools.yaml.example`・`CHANGELOG.md`・`pyproject.toml`、`tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md`

（`tools/_plugin/` 以外は `tools/skill-tools/` からの相対パス）

## 決定事項・注意点／落とし穴

| 決定                                                                                                        | 理由                                                                                                         |
| ----------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `repo_id` は、github.com なら `owner/repo`、ほかのホストなら `host/owner/repo`。すべて小文字にする          | 読んで分かり、Step 4 でそのままフォルダ名にできる                                                            |
| URL のユーザー名・トークン・`.git`・プロトコルは落とす。https と ssh の書き方で同じ値にする                 | `https://<token>@github.com/...` の形の `origin` から、秘密を FB に残さないため                              |
| 設定 `repo_id` はプロジェクトの `skill-tools.yaml` と `--config` でだけ読み、グローバル設定に書いたらエラー | 全プロジェクトが同じ識別子になるのを防ぐ                                                                     |
| `origin` も設定も無ければ `from: null` で保存する。FB の保存は止めない                                      | 送信元が分からないことより、FB を失うことのほうが困る                                                        |
| `--from` を付けないときは、今までどおり全件を出す                                                           | 元のリポジトリで FB を処理する人には全件が要る。スクリプトの互換性も保てる                                   |
| 使い方スキルでは、導入先で状況を見るときの例を `feedback list --from . --all` にする                        | 既定を変えずに、導入先のエージェントが自分の分だけを見られる                                                 |
| 送信元は収集 API へ送らない                                                                                 | `docs/telemetry.md` で、プロジェクトはハッシュだけを送ると約束している。非公開のリポジトリ名が漏れるのも防ぐ |

- `--from` で絞ると、送信元の無い FB（この版より前のファイルと、クラウドから取った FB）は出ない。隠した件数を stderr に出し、「自分の FB が消えた」と誤解されないようにする。過去のファイルの送信元は推測で埋めない。
- `--from .` で `repo_id` が決まらないときは終了コード `2`。黙って全件や 0 件を出さない。
- サブモジュールの中では、サブモジュールのほうの `origin` になる（`tools/` で送れば `fdshg693/ai-tools`）。
- `repo_id` は Step 4 でパスになる。`..`・空の要素・ファイル名に使えない文字を、ここで拒否する。
- `repo_id` を書いた設定では、古い skill-tools の全コマンドが終了コード `2` になる。CHANGELOG に書く。

## ルール更新ポイント

- なし（使い方スキルの更新は「触るファイル」を参照）。

## 作業単位

- [x] `repo_id` の決定と設定、`config show` での表示
- [x] FB への記録、`--from`、一覧の `from` の列と `fixed_in`、docs と使い方スキル

## 進め方

- **実行主体**: メイン。
- 検証: https・ssh・トークン入り・`origin` 無し・サブモジュール・worktree のそれぞれで値を確かめる。2 つの一時リポジトリから FB を送り、`--from .` で自分の分だけが出ることを見る。送信レコードに `from` が入らないことをテストで固定する。

## 計画との差分

- `repo_id` は 2 つ以上の要素（`owner/repo` の形）だけを受け付ける。1 要素を許すと、Step 4 のフォルダで `a` と `a/b` が入れ子になりうる。別名も `example/alias` の形で書く。
- ローカルのパスを指す `origin` と、使えない文字を含む URL は「無し」にする。
- 終了コードの説明があるので、`docs/safety.md` も直した。
- サブフォルダで実行すると、プロジェクトの `skill-tools.yaml` を読まない（以前からの規則）ので、設定した `repo_id` ではなく `origin` の値になる。
