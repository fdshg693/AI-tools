# tav-cli スキルについて

`tools/web-research/tav-cli/`の`tav` CLI(Tavily SDK をプロジェクト固有のデフォルト引数で固定した
Python ラッパー)を、Claudeが会話の中からすぐ使えるようにするためのスキル。このファイルは
人間のメンテナ向けで、設計意図と前提条件を説明する。Claudeが実行時に読むのは
[SKILL.md](SKILL.md)と、そこから分岐する同階層の目的別ファイルであり、こちらは参照しない。

## ファイル構成

- `SKILL.md` — 薄いエントリ。`tav --help` の埋め込み、コマンド選択の判断フロー、目的別ファイルへの分岐表だけを持つ
- `commands.md` — コマンド一覧・`--detail`プリセット・クエリ/ドメインフィルタ・並列数とレート・シェルの注意
- `output.md` — `--topic`レイアウト・`pages/index.json`・出力エンベロープ・終了コード・監査ログ
- `digest.md` — `pages/`を`aim --parallel`で並列AI抽出する手順(旧`tav-digest`スキルを統合)

`digest.md`がある理由: `--topic`付きで集めた`pages/`は1ページ1ファイルで、素直にやると
Claudeが1件ずつReadすることになる。件数が多い・大きいページが複数あるとコンテキストを
無関係な抜粋で消費するため、この読むフェーズを`aim --parallel`に置き換え、関連する内容だけを
抜き出させる。discovery(`search/`・`map/`)とreport(`research/`)は集約1ファイルなので対象外。

## なぜこのスキルがあるか

- `tav`は`search`/`search-extract`/`research`/`extract`/`map`/`map-extract`/`crawl`の
  7サブコマンドを持つが、「まずURLが分かっているかで分岐する」「詳細度プリセット
  (`quick`/`balanced`/`max`)をどう選ぶか」「`--topic`のトピックフォルダ運用」といった
  **使い分けの判断フロー**は`tools/web-research/tav-cli/README.md`には書かれておらず、それを固定化
  するためにスキル化した
- クエリ言語・ドメインフィルタの実務ルールや、並列実行・レート・コストの扱いも、
  CLI自体の仕様ではなく運用上のノウハウなのでスキル側に持たせている

## 前提条件(重要)

- `tav`コマンドは事前にインストール済みであること
  (`uv tool install --editable tools/web-research/tav-cli`)。このスキルはインストール処理を
  一切行わず、CLI本体も同梱しない(以前は`src/`配下にPythonスクリプト本体を同梱して
  直接叩く運用だったが、`tools/web-research/tav-cli/`へ切り出した上で廃止した)
- 実行前に`TAVILY_API_KEY`を環境変数、またはグローバル設定`~/.config/tav/config.toml`の`api_key`に設定していること
- 上記が満たされていない環境(未インストール・APIキー未設定)でこのスキルが呼ばれた
  場合、Claudeはこのスキルではエラーに対処せず、`tools/web-research/tav-cli/README.md`の
  セットアップ手順をユーザーに案内する

## 情報源と保守

- CLI本体の設計意図・実装メモ・ファイル構成の一次情報は`tools/web-research/tav-cli/README.md`
- サブコマンド・オプション・出力形式・終了コードの一次情報も`tools/web-research/tav-cli/`配下
  (各スクリプト本体・`tav_core/result_contract.py`)だが、スキルはClaudeが実行時に
  リポジトリ外のファイルへジャンプしなくて済むよう、意図的にスキル内で自己完結する形で複製している。
  CLIのオプション名・出力形式・終了コードが変わった場合は`commands.md`・`output.md`も合わせて更新すること
- 判断フロー・クエリの具体化のコツ・並列実行やコストの目安はこのスキル固有の運用方針
  であり、`tools/web-research/tav-cli/README.md`には存在しない

二重化した内容のドリフトを防ぐため、CLI仕様を変更するときは次の順で確認する。

1. `tools/web-research/tav-cli/README.md`および各スクリプト本体を正本として、CLI本体と仕様を更新する
2. `commands.md`の「コマンド一覧」「`--detail`プリセット早見表」と、`output.md`の「出力先と`--topic`
   レイアウト」「出力エンベロープ」「終了コード」を同じ変更内容に更新する
3. オプション名・出力形式・終了条件を両ファイルで突き合わせる

## 実装の背景(なぜPythonラッパーをCLI化したか)

- AI が WEB 調査をするとき、毎回パラメータがブレて品質と費用が読めなくなる問題を
  解決するため、Tavily SDK の細かいオプションを **スクリプト側のプリセットでロック** し、
  AI には「目的」と「詳細度」だけ選ばせる設計にした
- 検索結果を `<TAVILY_OUTPUT_DIR>/<topic>/` 配下(既定 `temp/web/<topic>/`)に
  **トピック単位のレイアウトで** 蓄積し、後段のスクリプトやサブエージェントが拾える
  ようにしている
- 実装の詳細(戻り値契約・共通モジュール構成・型の実測確定など)は
  `tools/web-research/tav-cli/README.md`、`tools/web-research/tav-cli/experiments/README.md`、
  `tools/web-research/tav-cli/tests/README.md` を参照

## 関連スキル

- [web-lookup](../../../../../skills/plugins/web-lookup/skills/web-lookup/README.md): `tools/` の CLI を入れずに動く同梱 CLI。既知の 1 URL を読むだけなら `page`(または `tav extract`)で足りる
- [ms-learn](../ms-learn/README.md): Microsoft/Azure公式ドキュメントが対象ならこちらを優先
- `zenn`(`skills/plugins/others/skills/zenn`): 記事執筆時の外部調査を`tav-cli`経由に
  固定する上位スキル
