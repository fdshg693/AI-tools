@./README.md

## コードを触るとき

README は入口だけで、詳細は `docs/` にある。transaction・journal・manifest schema・終了コードの規約は次に取り込む。

@./docs/safety.md

新しいサブコマンドは「名詞グループ + 動詞」の規則に従う（トップレベルの単独動詞はグループをまたぐ操作だけ）。規則の本文はトップレベル `--help` の description（`skill_tools/cli/__init__.py` の `build_parser`）にある。

挙動を変えるときは、該当する docs/ のページも同じ変更で更新する。

- 設定の層・source・index・targets・`--global` の配置先 → [docs/configuration.md](docs/configuration.md)
- コマンドごとの挙動 → [docs/commands.md](docs/commands.md)
- フックの配置先・登録ファイル・runner・`hooks` サブコマンド → [docs/hooks.md](docs/hooks.md)
- `--mode link` とストア → [docs/link-mode-and-store.md](docs/link-mode-and-store.md)
- バンドルコピーの除外/包含ポリシー → [docs/bundle-policy.md](docs/bundle-policy.md)
- インデックスと検索 → [docs/index-and-search.md](docs/index-and-search.md)
- lockfile（`skill-tools.lock`・`--locked`・`--check-lock`） → [docs/lockfile.md](docs/lockfile.md)

挙動を変えるコミットでは、`pyproject.toml` の `version` を手で上げ（新機能はマイナー、修正はパッチ。`HEAD` の次の版）、同じ版の見出しを [CHANGELOG.md](CHANGELOG.md) に足す。手で上げた版は pre-commit の自動パッチバンプが尊重する。docs・テスト・内部のリファクタリングだけのコミットは CHANGELOG に書かず、版はフック任せでよい。形式は CHANGELOG の冒頭と `tests/test_changelog.py`。
