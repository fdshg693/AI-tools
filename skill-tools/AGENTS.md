@./README.md

## コードを触るとき

README は入口だけで、詳細は `docs/` にある。transaction・journal・manifest schema・終了コードの規約は次に取り込む。

@./docs/safety.md

新しいサブコマンドは「名詞グループ + 動詞」の規則に従う（トップレベルの単独動詞はグループをまたぐ操作だけ）。規則の本文はトップレベル `--help` の description（`skill_tools/cli/__init__.py` の `build_parser`）にある。

コマンドごとの挙動・例の正本は `--help`（各パーサーの `help`/`description`/`epilog`）。挙動を変えたら同じ変更でそれを直す。[docs/cli-reference.md](docs/cli-reference.md) は全コマンドの `--help` を並べた生成物で、手編集しない（`python -m skill_tools.cli.help_doc --write docs/cli-reference.md` で作る。版が上がるコミットではアンブレラの pre-commit が作り直す）。

概念の説明は docs/ にあり、挙動を変えるときは該当するページも同じ変更で更新する。

- 設定の層・source・index・targets・`--global` の配置先 → [docs/configuration.md](docs/configuration.md)
- フックの配置先・登録ファイル・runner・`hooks` サブコマンド → [docs/hooks.md](docs/hooks.md)
- `--mode link` とストア → [docs/link-mode-and-store.md](docs/link-mode-and-store.md)
- 配置先から source への書き戻し（`skills upstream`・`hooks upstream`）と `tools reinstall` → [docs/upstream.md](docs/upstream.md)
- 新しいスキルの登録の申請（`proposals`）と、登録する側の手順 → [docs/proposals.md](docs/proposals.md)
- リポジトリごとのメモ（`repo-notes/`・`notes`）を使ってよい場面・書き方・棚卸し → [docs/repo-notes.md](docs/repo-notes.md)
- バンドルコピーの除外/包含ポリシー → [docs/bundle-policy.md](docs/bundle-policy.md)
- インデックスと検索 → [docs/index-and-search.md](docs/index-and-search.md)
- lockfile（`skill-tools.lock`・`--locked`・`--check-lock`） → [docs/lockfile.md](docs/lockfile.md)
- テンプレートの導入・更新（取り込みの判定・衝突の解決・`skill-tools.templates.lock`） → [docs/templates.md](docs/templates.md)
- スキルが必要とするスキル・フック（`needs_skills`・`needs_hooks`・`needs.skip`）と、操作ごとの扱い → [docs/needs.md](docs/needs.md)
- 端末の設定のチェック（`doctor`）と導入時の警告 → [docs/doctor.md](docs/doctor.md)。`device-setup.yaml` の形式の正本はアンブレラの `maintenance/docs/device-setup.md`
- 利用記録の送信（送るもの・止め方・outbox）と、届いたフィードバックの読み取り（`feedback list --cloud`） → [docs/telemetry.md](docs/telemetry.md)。レコードの形と上限の正本は受け側の `infra/skill-tools-telemetry/lambda/handler.py`（AI-infra）

`skill_tools/source/` を変えたら、コミットしてから、実際の GitHub に対する確認を手元で動かす（約 1 分。ホームと設定は一時フォルダに向くので、手元の環境は変わらない）。テストの GitHub は模擬なので、書庫の取得先やレート制限の実際の応答は確かめられない。レート制限に当たったときにやり直せるよう、`GITHUB_TOKEN` を渡す。毎週の定期実行はアンブレラの `skill-tools-live.yml`。

```sh
GITHUB_TOKEN="$(gh auth token)" uv run --no-project scripts/live_check.py \
  --cli-repository "file://$(git rev-parse --show-toplevel)" --cli-ref "$(git branch --show-current)"
```

挙動を変えるコミットでは、`pyproject.toml` の `version` を手で上げ（新機能はマイナー、修正はパッチ。`HEAD` の次の版）、同じ版の見出しを [CHANGELOG.md](CHANGELOG.md) に足す。手で上げた版は pre-commit の自動パッチバンプが尊重する。docs・テスト・内部のリファクタリングだけのコミットは CHANGELOG に書かず、版はフック任せでよい。形式は CHANGELOG の冒頭と `tests/test_changelog.py`。
