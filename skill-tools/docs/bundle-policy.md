# バンドルコピーの除外/包含ポリシー

[README](../README.md) に戻る。

`skills install` が skill をコピーするときは、[configuration.md](configuration.md) のファイル一覧（`git ls-files` / git 無し時のディレクトリ走査）に加えて、次の順で**一方向に**判定します。適用範囲は全スキル共通で、プラグインやスキル単位の設定はありません。

1. **組み込みの既定除外** — `.git/` / `.venv/` / `venv/` / `node_modules/` / `__pycache__/` / `.mypy_cache/` / `.pytest_cache/` / `.ruff_cache/` / `.tox/` / `.codegraph/` / `.pnpm-store/` / `.turbo/` / `.next/` / `.astro/` と `.env`（大文字小文字を問わない）、スキルのフォルダ直下の `CHANGELOG.md`（`references/` などの下にあるものは配る）
2. **source の `tools/skill-tools/.gitignore`** — gitignore 構文（`**`・`!` 否定・末尾 `/` のディレクトリ指定）をそのまま評価
3. **source の `tools/skill-tools/.skill-tools` の `include:`** — 上書きの最終段。既定除外や `.gitignore` で外れたファイルを復帰させる

GitHub source にも 1〜3 の判定を適用しますが、include による**追加取得**（後述）はローカルだけです。

`.skill-tools` の出荷時の `include:` は `uv.lock` のみです。スキルに同梱した CLI を `uv run --project` で揃えるスキル（`skills/plugins/web-lookup/skills/web-lookup` 等）が、依存を固定するために commit している lockfile を残すためで、`tools/skill-tools/.gitignore` の `uv.lock` 除外を打ち消します。

**`.env` は既定で除外したまま**です。スキルの `.env` をコピーさせたい場合だけ、利用者が `.skill-tools` の `include:` に明示的に追加します（登録例は同ファイルにコメントで記載）。指定すると秘密情報がコピーされる点を理解した上で使ってください。

`include:` に指定したファイルが git 管理外（`.env` など）の場合、ローカル source ではディスクを直接走査して救済します。この走査は既定除外ディレクトリ（`.venv/` 等）を枝刈りするため、その中までは復帰できません。GitHub source は commit 済みファイルしか取得できないため、include はツリー上のファイルにだけ効きます。

スキル直下の `CHANGELOG.md` は、導入先に配らず、`skills update` が source から読んで更新の内容として表示します（形式は「## X.Y.Z - YYYY-MM-DD」の見出しを新しい版から順に並べたもの）。エージェントが読むファイルを増やさないためと、`CHANGELOG.md` だけの変更で更新が起きないようにするためです。0.38.x 以前の skill-tools はこのファイルも配るので、0.39.0 以降で最初に更新したときに 1 度だけ `removed: CHANGELOG.md` と出ます。

スキル直下の `repo-notes/`（リポジトリごとのメモ）は、[`repo_notes`](configuration.md#repo_notes) で選んだリポジトリの分だけを配ります。配るのは `repo-notes/<repo_id>/` の直下の Markdown だけで、ほかのファイルと、`repo-notes/` の下の `SKILL.md` は、スキルのファイルとしても別のスキルとしても扱いません。上の 1・2 の除外はメモにも効き（`.env` など）、3 の `include:` はメモには効きません。

`tools/skill-tools/.gitignore` には `repo-notes/` の行があり、0.44.0 以降はこの 1 行だけをメモに効かせません。**この行は消さず、書き方も変えません。** 0.43.x 以前の skill-tools は、この行が無いと全リポジトリの分をすべての導入先に配り、先頭に `/` を付けた書き方はエラーにします。

ポリシーファイルは source の `tools/skill-tools/` 直下から読みます。別リポジトリなどでこの2ファイルが無い場合は既定除外だけで動作します。一方、ファイルが存在するのに読めない（ネットワーク・レート制限）・YAML が壊れている・未知のキーがある場合はエラーで停止します（不在と取得失敗を区別するため）。
