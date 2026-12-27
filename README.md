# tools/

`tools/` は 1 ツール 1 ディレクトリ。性質がはっきりしたツールは 1 段のカテゴリフォルダ（`tools/<category>/<name>`）にまとめ、それ以外は `tools/<name>` に置く。このファイルは役割で引く索引であり、使い方は書かない。リンク先の README（無いディレクトリは AGENTS.md）を読む。

公開する CLI のインストールパス（`uv tool install --editable tools/llm/imagegen` など）と [`repo-tools.yaml`](../registry/repo-tools.yaml) の `path` は、この配置が契約である。カテゴリの決め方と新しいツールの振り分けは [tools-directory-layout](../maintenance/docs/tools-directory-layout.md)。

## 付属スキル

- [_plugin/my-tools](_plugin/my-tools/README.md) — このディレクトリの CLI を前提にした使い方スキルの Claude Code プラグイン（`my-tools`）。ツールではないので `_` 始まりにしている

## カテゴリ

### llm/ — AI モデル・エージェントを呼び出す

- [aim](llm/aim/README.md) — 単発のモデル呼び出しと会話の継続（OpenRouter・OpenAI・Anthropic・Google・Ollama）
- [my-agents](llm/my-agents/AGENTS.md) — YAML 定義の LangChain エージェント
- [imagegen](llm/imagegen/README.md) — 画像生成（OpenAI / Gemini）。スライド・資料の挿絵と、Claude が読むときの推定トークン

### coding-agent/ — AI コーディングエージェントの運用

- [agents-rules](coding-agent/agents-rules/README.md)
- [ai-usage](coding-agent/ai-usage/README.md) — AI コーディングツールの使用量表示（個人用 CLI、`repo-tools.yaml` 未登録）

### web-research/ — Web 調査

- [awsdocs](web-research/awsdocs/README.md)
- [ctx7](web-research/ctx7/README.md)
- [gdevdocs](web-research/gdevdocs/README.md)
- [grepapp](web-research/grepapp/README.md)
- [mslearn](web-research/mslearn/README.md)
- [tav-cli](web-research/tav-cli/README.md)（`repo-tools.yaml` のキーは `tav`）

### openrouter/ — OpenRouter のモデル一覧・選定の補助

- [openrouter](openrouter/README.md) — `openrouter-models` CLI（一覧・Pareto 比較）と、サイト [openrouter-site](../site/openrouter-site/README.md)（bucket 分け・散布図などの詳しい比較）と共有するロジック（`repo-tools.yaml` のキーは `openrouter-models`）

### browser/ — playwright-cli によるブラウザ操作の補助

- [pwq](browser/pwq/README.md) — `playwright-cli` の出力を縮めるコンテキスト節約ラッパー
- [pwdo](browser/pwdo/README.md) — ブラウザ操作の一区間を安いモデルへ委譲する
- [test-sites](browser/test-sites/README.md) — 実測・練習用のローカル静的サイト集（CLI ではない。`repo-tools.yaml` 未登録）

## カテゴリに入れていないツール

- [agent-mailbox](agent-mailbox/README.md) — 別の端末・worktree・リポジトリのセッションと、作業依頼と返信をやり取りする
- [azspeech](azspeech/README.md) — Azure AI Speech の音声合成（将来は音声認識も）
- [interactive-cli-wrapper](interactive-cli-wrapper/README.md) — `repo-tools.yaml` のキーは `icw`
- [linear-cli](linear-cli/README.md)
- [npminspect](npminspect/README.md) — npm パッケージの取得と索引（PyPI 版が `pyinspect`）
- [pyinspect](pyinspect/README.md)
- [skill-tools](skill-tools/README.md)
- [textgraph](textgraph/README.md)
- [vscode-profiles](vscode-profiles/README.md)

`ai-usage`・`browser/test-sites` 以外は [`repo-tools.yaml`](../registry/repo-tools.yaml) に登録済み。

## 他の置き場所

- カタログ生成・スキル meta・pre-commit などリポジトリ保守用のスクリプトは [maintenance/scripts](../maintenance/scripts/AGENTS.md) にある（tools/ ではない）。
- AI コーディングツールの CLI ラッパー（`agentflow` など）と、sandbox・schedule のようなエージェントの自動実行は、カスタマイズして使うワークフローとして [workflow/](../workflow/README.md) サブモジュールに置く。
