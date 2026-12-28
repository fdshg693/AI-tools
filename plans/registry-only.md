---
type: Plan
status: implementing-in-progress
steps:
  skill-tools: done
  agents-rules: done
  wrap-up: paused
---

# SSOT yaml を `registry/` からだけ読む 実装プラン

## やること

`skill-tools` と `agents-rules` は、`registry/<name>` が無いときにリポジトリのルートの `<name>` を読む。この旧配置への対応を消し、`registry/` だけを読むようにする。

アンブレラのルートにある生成コピーの削除は、アンブレラの `plans/registry-only.md` で行う。**このプランを先に終える**（理由は決定事項）。

## 読むべきファイル・実行推奨Grep

**旧配置を読む箇所を確認するため（優先度: 高）**

- 読む: `skill-tools/skill_tools/registry.py` — 探索はここだけ。全コマンドが `registry_file()` を通る
- 読む: `coding-agent/agents-rules/agents_rules/generate.py` — `CONFIG_CANDIDATES` を、ルートの探索と設定の読み込みの両方で使う

**旧配置で書かれたテストを洗い出すため（優先度: 高）**

- Grep: `"(ai-tools|repo-tools|repo-hooks)\.yaml"`（`skill-tools/tests/`・`coding-agent/agents-rules/tests/`）
- 読む: `skill-tools/tests/conftest.py` — 共通の source をルート配置で作っている。ここを変えると多くのテストに効く

**版と記録の付け方を確認するため（優先度: 中）**

- 読む: `skill-tools/CHANGELOG.md` の冒頭、`plans/skill-tools-1-0/06-release-1-0.md`

## 触るファイル

`skill-tools`:

- 変更: `skill-tools/skill_tools/registry.py` — ルートへの切り替えと、その説明を消す
- 変更: `skill-tools/skill_tools/hooks/catalog.py` — 冒頭の「at the source root」の説明
- 変更: `skill-tools/tests/` — `conftest.py`・`test_registry.py`・`test_cli_index.py`・`test_cli_tools.py`・`test_fb.py`・`test_hooks_catalog.py`・`test_index_entries.py`・`test_index_search.py`・`test_needs.py`・`test_doctor_cmd.py`・`test_repo_tools.py`・`test_source_catalog.py` の置き場所を `registry/` にする
- 変更: `skill-tools/README.md`、`_plugin/my-tools/skills/skill-tools-cli/SKILL.md` — 「無ければルート」の記述
- 変更: `skill-tools/pyproject.toml`・`skill-tools/CHANGELOG.md` — マイナーを上げ、`Removed` に書く
- 変更: `plans/skill-tools-1-0/06-release-1-0.md` — 2 週間を数え始める版と日付

`agents-rules`:

- 変更: `coding-agent/agents-rules/agents_rules/generate.py`・`cli.py`、`tests/test_cli.py`、`README.md`、`pyproject.toml`

## 決定事項・注意点／落とし穴

| 決定                                                 | 理由                                                                                                                         |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| 読む側の旧配置対応も消す                             | 残すと、ルートに置いたファイルが黙って読まれうるままになり、「`registry/` に統一」にならない                                 |
| `skill-tools` 1.0.0 の前に行う                       | 互換性を壊す変更で、1.0.0 の後では入れにくい。1.0.0 を出せる最短の日は、この版を出した日から数えて 2 週間後に延びる          |
| ルートのファイルを見つけたときの専用の案内は作らない | 旧配置を使う source は、このリポジトリの古いコミット以外に確認できていない。通常の「ファイルが無い」エラーで足りる           |
| ルートの生成コピーの削除より先に終える               | `test_hooks_catalog.py` の実物のカタログのテストは、ルートの `repo-hooks.yaml` が無いと**失敗せずに skip される**ため        |
| テストの置き換えは既存の `todo_runner` で行う        | 11 ファイルの同じ種類の置き換えで、`todo_runner` の「向く」に当たる。`--verify` で検査もできるので、新しいワークフローは不要 |

- `test_registry.py` の「ルートに切り替わる」テストは消さず、「ルートにだけあるファイルは読まない」に変える。
- `test_hooks_catalog.py` の `skipif` の条件も `registry/repo-hooks.yaml` にし、実行されたこと（skip でないこと）を確かめる。
- `test_source_catalog.py` には、GitHub の blob の辞書のキーや `git add` の引数として名前を書いた箇所がある。ファイルの書き込みだけを直すと漏れる。
- 古いコミットを source に固定している場合（`registry/` を作った 2026-11-10 より前）は読めなくなる。CHANGELOG に書く。
- Windows では変更前から `test_notes_cmd.py` の 2 件と `test_skills_diff.py` の 4 件が失敗する（2026-12-29 に確認。`skill-tools-1-0` の Step 7 が扱う）。これ以外の失敗が無いことを合格とする。

## ルール更新ポイント

- `_plugin/my-tools/skills/skill-tools-cli/SKILL.md` の探索の説明と `meta.version`。
- アンブレラの `maintenance/docs/skill-tools-contract.md` は、アンブレラ側のプランで直す。

## 進め方

- **実行主体**: コード・テスト・文書の編集は `todo_runner`、版上げ・CHANGELOG・差分の確認・全体のテスト・コミットはメイン。
- 起動: アンブレラのルートで、`uv sync --package agentflow-workflows --extra claude` の後に次を実行する。`<目標>` には、上の「触るファイル」と注意点に加えて、1 タスクは 2〜3 ファイルまで（1 回 15 ターンの上限があるため）、版・CHANGELOG・`plans/` は触らない、と書く。

  ```sh
  uv run agentflow-workflows todo_runner "<目標>" --workdir tools --max-iterations 8 --max-total-cost-usd 10 \
    --verify "uv run --frozen --package skill-tools --with pytest pytest -q skill-tools/tests/test_registry.py skill-tools/tests/test_repo_tools.py skill-tools/tests/test_hooks_catalog.py skill-tools/tests/test_index_entries.py skill-tools/tests/test_source_catalog.py" \
    --verify "uv run --frozen --package agents-rules --with pytest pytest -q coding-agent/agents-rules/tests"
  ```

- 終わったら `tools/todo.json` と `tools/NEXT.md` を消す。コミットに入れない。
- 全体のテストは `skill-tools` で 1 回 4 分強かかる。ファイルを分けて並列に実行する。
- 最後に、手元の source で `skill-tools skills list`・`hooks list`・`tools list` が動くことを確かめる。
- コミットは `skill-tools`・`agents-rules` の順に 1 つずつ。`steps` もこの単位で更新する。

## 計画との差分

- `test_doctor_cmd.py` も直した。共通の source に `registry/` ができ、このテストの `mkdir` が重複して失敗したため。

## 報告事項

- なし。

## 完了記録

- 2026-12-29 完了。`skill-tools` 0.49.0（`e84fae1`）、`agents-rules` 0.2.0（`642ae72`）。
- テスト: 失敗は、変更前からある `test_notes_cmd.py` の 2 件と `test_skills_diff.py` の 4 件だけ。実物のカタログのテストは skip されずに通った。
- 手元の source で `skills list`・`hooks list`・`tools list` が動いた。
- `skill-tools` 1.0.0 を出せる最短の日は 2027-01-12 になった（`skill-tools-1-0` の Step 6 に反映済み）。
