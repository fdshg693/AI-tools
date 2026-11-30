@./README.md

## コードを触るとき

README は入口だけで、詳細は `docs/` にある。transaction・journal・manifest schema・終了コードの規約は次に取り込む。

@./docs/safety.md

挙動を変えるときは、該当する docs/ のページも同じ変更で更新する。

- 設定の層・source・index・targets・`--global` の配置先 → [docs/configuration.md](docs/configuration.md)
- コマンドごとの挙動 → [docs/commands.md](docs/commands.md)
- フックの配置先・登録ファイル・runner・`hooks` サブコマンド → [docs/hooks.md](docs/hooks.md)
- `--mode link` とストア → [docs/link-mode-and-store.md](docs/link-mode-and-store.md)
- バンドルコピーの除外/包含ポリシー → [docs/bundle-policy.md](docs/bundle-policy.md)
- インデックスと検索 → [docs/index-and-search.md](docs/index-and-search.md)
- lockfile（`skill-tools.lock`・`--locked`・`--check-lock`） → [docs/lockfile.md](docs/lockfile.md)
