---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  prepare: done # aim2 のまま、入れ替えに足りない所を直す
  swap: done # aim を消し、aim2 を aim にする。使い方スキルも同じコミットで
  wrap-up: paused
---

# aim2 を aim にする 実装プラン

## やること

Python 製の `llm/aim` を消し、Node 製の `llm/aim2` を `llm/aim`・コマンド名 `aim` にする。ほかのリポジトリも含めた順序と、アンブレラの登録の変更は、アンブレラの親プラン `plans/aim-replace-rollout.md` にある。

- **prepare**: `aim2` のまま、次の 2 つを足す。
  - 知らないオプションをエラーにする。今は黙って無視するので、廃止する `--web` を付けた呼び出しが、Web を見ないまま答えを返してしまう。
  - `@path` の展開を止めるオプション `--no-expand` を足す。`recommend_skills` フックが、ユーザーのプロンプトをそのまま送るために使う。
- **swap**: `llm/aim` を消し、`llm/aim2` を `llm/aim` へ `git mv` する。コマンド名・パッケージ名・表示・ログの分類名（`aim2-cli` → `aim-cli`）を `aim` に揃え、版を `0.2.0` にする。使い方スキルも、`_plugin/my-tools/skills/aim-cli` を消し、`aim2-cli` を `aim-cli` へ `git mv` して 1 つにする。

## 読むべきファイル・実行推奨Grep

**引数の扱いを変えるため（優先度: 高）**

- 読む: `llm/aim2/src/cli.ts` の `preprocessArgv`・`parseCliArgs`・`main`、`llm/aim2/tests/cli.test.ts`
- 読む: `llm/aim2/src/at-path.ts` の `tryExpandPrompt`

**名前が残る所を探すため（優先度: 高）**

- Grep: `aim2`（`llm/aim2/`・`_plugin/`・`browser/`・`skill-tools/`・`README.md`）
- Grep: `llm/aim|aim_cli`（`llm/aim/` を除く）

**旧 aim にしか無い説明を拾うため（優先度: 中）**

- 読む: `llm/aim/README.md` の「`@path` によるファイル取り込み」と「入力・出力単価」、`_plugin/my-tools/skills/aim-cli/SKILL.md`

## 触るファイル

### prepare

- `llm/aim2/src/cli.ts`、`llm/aim2/tests/cli.test.ts`、`llm/aim2/README.md`

### swap

- 削除: `llm/aim/` の全ファイル（`docs/library.md`・`tests/` も）
- 移動: `llm/aim2/` → `llm/aim/`
- 変更: 移した後の `package.json`・`src/`・`tests/`・`README.md`・`.env.example`
- 変更: `README.md` — 索引を 1 行にし、導入の例を残る Python ツールに
- 変更: `browser/pwq/`・`browser/pwdo/` — `aim2` を指すコメントと README
- 変更: `web-research/tav-cli/docs/library.md` — 消える `aim_cli` と `aim/docs/library.md` を参照している所
- 変更: `skill-tools/skill_tools/cli/tools_cmd.py`・`skill-tools/docs/` — `tools reinstall aim2` の例、`description` の例（`tools/llm/aim/pyproject.toml#project.description`）。`docs/cli-reference.md` は生成物なら作り直す

### swap（使い方スキル）

- 削除: `_plugin/my-tools/skills/aim-cli/`
- 移動: `_plugin/my-tools/skills/aim2-cli/` → `aim-cli/`
- 変更: 移した後の `SKILL.md`・`README.md`、`skills/skill-tools-cli/SKILL.md` の例
- 確認だけ: `ms-learn/digest.md`・`tav-cli/digest.md` — `--parallel`・`--jobs`・`--prompt` の複数指定・`--list-models` は新しい aim でもそのまま使える

`skills/CATALOG.md` は生成物なので、手で直さない。

## 決定事項・注意点／落とし穴

| 決定                                                         | 理由                                                                                    |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------- |
| `aim2` というコマンドや転送用のファイルは残さない            | 完全に置き換える。この Mac には、どちらも入っていない                                   |
| パッケージ名は `aim`、版は `0.2.0`                           | 旧 aim は `0.1.23`、aim2 は `0.1.8`。`aim --version` が前より小さくならないようにする   |
| `package.json` に `"private": true` を付ける                 | npm に同じ名前の別のパッケージがある。誤って公開しない                                  |
| `--web` は、専用の案内を出さず、知らないオプションとして扱う | 使っている所が無い                                                                      |
| 旧 aim のライブラリの代わりは作らない                        | 使っていたのは `recommend_skills` だけで、CLI を呼ぶ形に変える（agent-compat のプラン） |
| `--thread-id` と、`thread_id` の旧ログを読む処理は残す       | 名前の変更とは別の話                                                                    |

- `parseArgs` の `strict` は使わない。`-` で始まるプロンプト（箇条書きなど）まで拒否し、文言も英語になる。代わりに `cli.ts` の `validateOptionTokens` で、知らないオプションと値の過不足を検査する。
- `tests/` には `aim2-cli` を期待値に持つものがある。実装と一緒に直す。
- `git rm` の後も、`llm/aim/` には管理外の `__pycache__/`・`*.egg-info/` が残る。残したまま `git mv` すると `llm/aim/aim2/` になる。中身がそれだけであることを見て、フォルダごと消してから移す。
- `llm/aim2/` の `node_modules/`・`dist/`・`logs/` は一緒に移る。`dist/` は古い名前のままなので、`pnpm install` と `pnpm build` をやり直す。`logs/` はテストの記録なら消す。
- 使い方スキルを別のコミットに分けない。登録から `aim2` を消すと、`aim2-cli` の `requires_repo_tools` が未登録になり、検査で止まる。
- `swap` を始めると、アンブレラの `uv run` が壊れる。コミットの pre-commit も同じなので、親プランの「swap（アンブレラ）」のファイルをすべて作業ツリーで直し、`uv lock` と `uv sync --all-packages` を済ませてからコミットする（親プランの「落とし穴」）。
- 移したスキルの `meta.version` は、旧 `aim-cli` の `1.0.11` より大きくする。`requires_repo_tools: aim`、`requires_install: cd tools/llm/aim && pnpm add -g .` にする。
- `dist/` は git に無いので、`pnpm add -g .` の前に `pnpm install` と `pnpm build` が要る。README の手順を保つ。

## ルール更新ポイント

- `llm/aim/README.md`: 旧 README の「フラグや `@path` の動きを変えたら、`--ai-help` と `aim-cli` スキルも見る」を移す。
- 規約の文書はアンブレラにあり、親プランで直す。

## 進め方

- **実行主体**: メインエージェント。`prepare` は先に単独でコミットしてよい。`swap` は、アンブレラの変更と続けて行う。

## 計画との差分

- `prepare`: `--prompt=<値>` の形にして `strict` に渡す予定だったが、`parseArgs` の `tokens` を自前で検査する形にした。値を取るすべてのオプションを同じ規則で扱え、`- 項目` のような本文と `--web` のような書き方を区別できるため。
- `swap`: `skill-tools/skill_tools/repo_tools/load.py` の docstring の例と、`config.test.ts` の環境変数名 `AIM2_*` も直した。`aim2` の Grep には掛からない名前だった。

## 報告事項

- [x] `--prompt` と位置引数・標準入力を同時に渡すと、`--prompt` だけを使い、残りを黙って捨てる。前からの動きで、変えていない（prepare） → 別のプランへ: `plans/aim-followups.md`
- [x] `aim2-cli` スキルに `--no-expand` の説明は無い（prepare） → このプランで対応: 使いどころを 1 行、`aim-cli` スキルに足した
- [x] `models.json` が無いときのエラーは、`models.json.example` をコピーすればよいことを案内しない（swap） → 別のプランへ: `plans/aim-followups.md`
- [x] `--cost --format json` は、`0.09999999999999999` のような浮動小数の誤差をそのまま出す。テキストの表示は `0.1`（swap） → 別のプランへ: `plans/aim-followups.md`

## 完了記録

- **完了範囲**: Python 製の `llm/aim` を消し、`llm/aim2` を `llm/aim`・コマンド名 `aim`・版 0.2.0 にした。使い方スキルも `aim-cli` の 1 つにした。
- **検証結果**: `aim` のテスト 133 件が成功（2026-12-28）。実際のモデル呼び出しは、アンブレラの親プランの `install` で確かめた。
- **計画との差分**: 「計画との差分」節のとおり。
