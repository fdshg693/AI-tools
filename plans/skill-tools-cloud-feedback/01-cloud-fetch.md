---
type: Plan Step
---

# Step 1: クラウドの FB を取得して手元に保存する部品

## やること

1. 送る記録の `id` を、FB ファイルの `id` と同じにする。
2. AWS CLI でテーブルの FB を読み、`feedback-cloud/` に FB ファイルとして保存する部品を作る。まだ CLI からは呼ばない。

## 読むべきファイル・実行推奨Grep

**受け取るデータの形を確かめるため（優先度: 高）**

- 読む: `infra/skill-tools-telemetry/lambda/handler.py` の `_TYPE_TEXT`・`build_item` — 保存される項目とキー
- 読む: `infra/skill-tools-telemetry/scripts/manage.py` の `export`・`plain` — 今の読み取り方。`plain` は真偽値もそのまま返す
- 読む: `skill-tools/skill_tools/telemetry/records.py` の `_common`・`feedback_record` — `id` の作り方と、本文を切る条件

**保存の形をそろえるため（優先度: 高）**

- 読む: `skill-tools/skill_tools/feedback/__init__.py` の `save_feedback`・`_ensure_safe_name`
- 読む: `skill-tools/skill_tools/feedback/records.py` の `KIND_DIRS`・`FB_FILE_RE`・`iter_records`・`read_record`
- 読む: `skill-tools/skill_tools/config/paths.py` の `_state_home`・`telemetry_dir`

**テストの作り方を確かめるため（優先度: 中）**

- 読む: `skill-tools/tests/conftest.py` の `isolated_state_home`・`no_network`

## 触るファイル

### 新規

- `skill-tools/skill_tools/feedback/cloud.py` — 取得、検査、保存、重複の判定
- `skill-tools/tests/test_fb_cloud.py`

### 変更

- `skill-tools/skill_tools/telemetry/records.py` — FB の記録に FB ファイルの `id` を使う
- `skill-tools/skill_tools/feedback/__init__.py` — ファイルを書く部分を、`cloud.py` からも使えるように分ける
- `skill-tools/skill_tools/config/paths.py`・`config/__init__.py` — `feedback-cloud/` の場所
- `skill-tools/tests/test_telemetry.py`
- `skill-tools/tests/conftest.py` — `aws` の実行を既定で拒否する。`no_network` は子プロセスを止めない
- `skill-tools/pyproject.toml`・`CHANGELOG.md`

## 決定事項・注意点／落とし穴

| 決定                                                                               | 理由                                                                                              |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| `aws dynamodb scan` を、`pk` が `fb#` で始まる条件で呼ぶ                           | キーの先頭が対象名なので、全対象の FB は `query` では取れない。テーブルは小さく、費用は無視できる |
| リージョンとテーブル名は定数で持つ。認証は `AWS_PROFILE` など AWS CLI の標準に従う | どちらも公開済みの infra に書いてある固定値。独自の設定を増やさない                               |
| ログイン済みかを先に調べず、読み取りの失敗で判断する                               | 事前に調べても、権限不足や期限切れは読むまで分からない                                            |
| 一度保存した FB は、`id` が同じなら上書きしない                                    | `resolve` の結果を消さないため                                                                    |

**保存**

- 取得した FB は、手元の分と重複していても必ず保存する。重複を除くのは一覧のたびに行う。FB ルートは設定や環境変数で変わるので、保存のときに除くと、別のルートで実行した結果が残り続ける。
- 取得から保存までをファイルロック（`file_lock.py`）で囲む。同時に実行すると、同じ `id` が `-2` 付きの別ファイルになり、片方だけが対応済みになるため。
- 一覧に渡すのは、今回の取得結果に `id` があるものだけ。テーブルから消えた分や、別のアカウントで取得した分を出し続けないため。ファイルは消さない。

**重複の判定**

- 比べる相手は、`--kind` や `--all` で絞る前の、手元の全件。
- 今の版は送るたびに新しい `id` を作るので、クラウドの `id` と手元の `id` は一致しない。やること 1 の後に送る分だけが `id` で一致する。`id` が無いか UUID でない FB を送るときは、今までどおり新しく作る（API が UUID しか受け付けないため）。
- 送信済みの分は、`install_id` がこの端末のもので、種別・対象・本文が手元の FB と一致したら同じものとみなす。`body_truncated` が真なら、本文は前方一致で比べる。送った後に手元の本文を編集した分は一致せず、二重に出る（許容する）。
- `install_id` は読むだけにする。`outbox.install_id()` は無いと作ってしまうので使わない。
- 手元の FB が対応済みでも重複として扱う。`open` だけと比べると、対応済みの FB が未対応として戻ってくる。

**届いた内容を信用しない**

収集 API のキーは公開されていて、誰でも任意の内容を送れる。

- フォルダ名は `_ensure_safe_name` と同じ検査を通し、`.` だけの名前も拒否する（今の検査は通してしまう）。通らない記録と、名前が長すぎるなどで書き込めない記録（`OSError`）は飛ばす。警告には件数だけを出し、中身は載せない。1 件の不正で全体を止めない。
- 手元に無い種別（API が受け付ける `workflow` など）も、同じく飛ばして件数を警告する。
- すべての文字列から制御文字を取り除く。本文だけは改行とタブを残す。端末のエスケープ列で表示を書き換えられるため。
- ファイルには、クラウドから来たこと（`origin: cloud`）、`user`、`install_id` も残す。

**AWS CLI の呼び出し**

- `aws` が無い、未ログイン、期限切れ、権限不足、テーブルが無い（別のアカウント）、時間切れを、すべて同じ種類の例外にまとめ、`aws` の stderr を添える。未ログインは終了コード 253 で `NoCredentials` になる（2026-12-27、aws-cli 2.35.11 で確認）が、文面や番号では分岐しない。
- 標準入力は閉じ、全体で 20 秒を上限にする。入力待ちで止まらないようにするため。使い方スキルは FB を書く前に毎回 `feedback list` を実行させるので、長く待たせない。
- 実行ログは stderr を伏せない。`aws` の権限エラーは ARN やアカウント ID を含むので、エラー文には 12 桁の数字を伏せた要約だけを入れる。
- 環境変数 `AWS_CLI_OUTPUT_ENCODING=UTF-8` を付けて呼ぶ。Windows では既定の出力が UTF-8 にならず、日本語が壊れるため（AWS CLI v2 の `awscli/compat.py` で確認）。
- ページ送りは AWS CLI の自動処理に任せる。

## ルール更新ポイント

- なし（文書は Step 2 でまとめて書く）。

## 作業単位

- [ ] 送る FB の `id` を FB ファイルの `id` にそろえる（版と CHANGELOG を含む）
- [ ] 取得・検査・保存・重複の判定の部品とテスト

## 進め方

- **実行主体**: メイン。
- 検証: `uv run --package skill-tools pytest skill-tools/tests`。テストは `aws` の呼び出しを差し替え、実際の AWS につながない。
- テストする場合: 複数件の保存、2 回目の取得で増えないこと、対応済みが上書きされないこと、`id` での重複、本文での重複、切られた本文、危険なフォルダ名、`.` のフォルダ名、書き込めない名前、知らない種別、制御文字、`aws` が無い・失敗・時間切れ・JSON でない出力。
