---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-cloud-fetch: done
  02-list-and-resolve: in-progress
  99-wrap-up: todo
---

# クラウドの FB も `feedback list` で見られるようにする 実装プラン - 概要

## 要件

収集先（AWS の DynamoDB テーブル `skill-tools-telemetry`）に届いた FB を、手元の FB と合わせて `skill-tools feedback list` で見られるようにする。

- 取得するのは、`--cloud` を付けたとき、またはグローバル設定で有効にしたときだけ。既定では今までどおり手元の FB だけを出し、通信しない。
- AWS にログインしていて、テーブルを読む権限がある人だけが使える。認証は手元の AWS CLI に任せる。
- 取得した FB は、題名だけでなく本文も読め、`feedback resolve` で対応済みにできる。
- この端末から送った FB を、手元の分とクラウドの分で二重に出さない。
- 対象外: AWS の権限が無い利用者への公開、収集 API への読み取り口の追加、対応済みの状態をほかの端末と共有すること、インストール履歴（`event`）の取得、`skills upstream` が案内する未対応の件数にクラウドの分を含めること。

## 実装ステップ

1. [01-cloud-fetch.md](01-cloud-fetch.md) — AWS CLI で FB を取得し、手元の専用フォルダに保存する部品を作る
2. [02-list-and-resolve.md](02-list-and-resolve.md) — 設定とオプションを足し、`feedback list`・`feedback resolve` につなぐ
3. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                         | 理由                                                                                                                                                                           |
| -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `aws` コマンドを呼んでテーブルを直接読む。収集 API と Terraform は変えない                   | 「ログインしている人だけ」を AWS の権限がそのまま満たす。API に読み取り口を足すと、公開キーとは別の認証が要る。`boto3` を足すと、使わない利用者の依存も増える                  |
| オプションは `--cloud`／`--no-cloud`、設定は `telemetry.fetch_feedback: true`（既定 false）  | `telemetry` はグローバル設定でしか読まないので、コミットされたプロジェクトの設定が、開いた人の AWS 認証を勝手に使うことが無い。送信の同意（`telemetry.enabled`）とは独立に効く |
| `--cloud` で取得に失敗したらエラーで終わる。設定で有効なだけなら、警告を出して手元の分を出す | 明示した要求が黙って欠けると「FB は無い」と読み違える。設定の場合は、ログインが切れただけで `feedback list` が使えなくなると困る                                               |
| 取得した FB は、FB ルートではなく状態ディレクトリの `feedback-cloud/` に、同じ形で保存する   | 本文の閲覧と `resolve` に今の仕組みを使える。他人が書いた文章と自分の FB が混ざらず、FB ルートを数える `skill-risk` の結果も変わらない                                         |
| 対応済みの状態は、その端末にだけ残る                                                         | 共有するには、テーブルへの書き込みと状態の衝突の扱いが要る。必要になったら別のプランにする                                                                                     |

## ユーザーへの確認事項と回答

- [x] **着手の時期**: 1.0.0 の前に、例外として入れる（2026-12-27 ユーザー決定）。[skill-tools-1-0](../skill-tools-1-0/00-overview.md) の「1.0.0 までは機能を足さない」の例外にし、1.0.0 の条件（同プランの Step 6）に本プランの完了を加えた。既定では無効で既存の動作を変えず、1.0.0 の条件にある「ほかの端末から届いた FB の確認」にも使える。最後に挙動を変えた版からの 2 週間は、本プランの最後の版から数え直す。1.0 のプランの Step 5（互換性の方針）より先に終え、足したオプション・設定・`origin` の分類は Step 5 で決める。1.0 のプランは着手済みなので `depends_on` は付けず、条件は両方の本文に書く。

## 変更/新規ファイル一覧

### 新規

- `skill-tools/skill_tools/feedback/cloud.py`
- `skill-tools/tests/test_fb_cloud.py`

### 変更

- `skill-tools/skill_tools/` の `telemetry/records.py`、`feedback/__init__.py`、`feedback/records.py`、`config/`（`model.py`・`parse.py`・`load.py`・`paths.py`・`__init__.py`）、`cli/feedback_cmd.py`、`cli/config_cmd.py`
- `skill-tools/tests/` の `conftest.py`、`test_telemetry.py`、`test_fb_records.py`、`test_config.py`、`test_cli_config.py`
- `skill-tools/` の `pyproject.toml`、`CHANGELOG.md`、`skill-tools.yaml.example`、`README.md`、`AGENTS.md`、`docs/`（`telemetry.md`・`configuration.md`・`safety.md`）
- `_plugin/my-tools/skills/skill-tools-cli/SKILL.md`
- アンブレラ: `registry/device-setup.yaml`、`maintenance/docs/skill-tools-contract.md`

`docs/cli-reference.md` は生成物なので手で直さない。

## ルール更新ポイント

- `skill-tools/docs/telemetry.md` を、クラウドの FB の取得の正本にする（Step 2）。ほかの文書はそこへリンクする。新しいルールファイルは作らない。

## 進め方

- **実行主体**: メインのエージェントが `steps` の順に進める。
- 挙動を変える作業単位では、同じコミットで `pyproject.toml` の版を上げ、`CHANGELOG.md` に見出しを足す。
- 作業単位は `tools/` の中でコミットし、アンブレラのポインタはステップの完了時に更新する。
