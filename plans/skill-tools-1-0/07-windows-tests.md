---
type: Plan Step
---

# Step 7: Windows で失敗しているテストを直す

## やること

`skill-tools` のテストのうち、Windows で失敗する次の 2 件を直す（2026-12-23 に見つかった、以前からある問題）。

- `test_index_entries.py::test_tool_entry_uses_the_readme_for_lexical_text_only` — テストが README を CRLF で書き、LF と比べている。
- `test_projects_events.py::test_concurrent_appends_keep_every_line` — 並行して追記すると、`_append_lock` の `lock_file.read(1)` が `PermissionError` になる。

## 読むべきファイル・実行推奨Grep

**並行した追記の失敗を直すため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/projects/events.py` — `_append_lock`・`_try_lock`・`_unlock`。Windows では、ロックを取る前に 1 バイト目を読み書きしている
- Grep: `msvcrt`（`tools/skill-tools/skill_tools/`） — 同じ形のロックがほかに無いか

## 触るファイル

- 変更: `tools/skill-tools/tests/test_index_entries.py` — README を LF で書く
- 変更: `tools/skill-tools/skill_tools/projects/events.py` — Windows のロックの取り方
- 変更: `tools/skill-tools/pyproject.toml`・`CHANGELOG.md` — `events.py` の挙動が変わるので版を上げる

## 決定事項・注意点／落とし穴

| 決定                                            | 理由                                                   |
| ----------------------------------------------- | ------------------------------------------------------ |
| 並行した追記は、テストでなく `events.py` を直す | 実際の利用でも、同時に動いたコマンドの記録が失われうる |

## ルール更新ポイント

- なし。

## 作業単位

- [ ] README を LF で書くようにテストを直す
- [ ] `events.py` のロックの取り方を直す

## 進め方

- **実行主体**: メイン。Windows の端末で行う（mac では失敗を再現できない）。
- 着手する前に、このステップの内容についてプランレビューを 1 回受ける（取り込む前のプランはレビュー前だった）。
- 検証: Windows で `skill-tools` のテストが全件通る。
