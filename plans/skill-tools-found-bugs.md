---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  destination-dot: done # destination が "." のとき ConfigError にする
  empty-meta: done # 値の無い meta: を needs で受け入れる
  mistyped-registrations: done # 型違いの登録ファイルを drifted にし、status のテストを足す
  stable-test-names: done # 流すたびに名前が変わるテストに、固定の ids を付ける
  wrap-up: paused
---

# skill-tools の不具合 3 件の修正 実装プラン

移動元: アンブレラの `plans/auto-refactor-found-bugs/`（`13016b1` まで）の `02-skill-tools.md` を独立させたもの。見つけたときの記録は、同じ commit の `rough/01-initial-idea.md` にある

自動リファクタの試用中（2026-12-25）に見つかり、振る舞いを変えないために残した不具合を直す。

## やること

1. フックの `destination`・`global_destination` が `"."` のとき、`IndexError` ではなく `ConfigError` にする。
2. 値の無い `meta:` を、`needs` でもカタログと同じく「meta なし」と読む。
3. フックの登録ファイルが型違いでも、`status` が `drifted` の行を出して続ける。同じ判定の、テストが薄い所も埋める。
4. `tests/test_github_archive.py` の `test_unusable_archive_falls_back_once_with_one_warning` に、固定の `ids` を付ける。`gzip.compress` の結果に作成時刻が入り、それがテスト名になるので、流すたびに名前が変わる。自動リファクタは変更前後のテストを名前で比べるため、どのパッケージを変えても、取り込みの前の検査で毎回このグループ（1 回約 26 秒）を流し直し、確かめるためのクローンまで作る（2026-12-27 に確認）。不具合の修正ではなく、挙動も変わらないので、版は上げない。

## 読むべきファイル・実行推奨Grep

**直す場所を確かめるため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/locations.py` の `is_reserved_state_path`。Grep: `is_reserved_state_path` — 呼び出しは `config/parse.py` に 2 か所、`install/manifest.py` に 2 か所
- 読む: `tools/skill-tools/skill_tools/needs/__init__.py` の `_metadata` と、`skill_tools/catalog/__init__.py` の `_parse_skill_document` — `meta` が `None` のときの扱い
- 読む: `tools/skill-tools/skill_tools/cli/status_cmd.py` の `_hook_disk`・`_changed_registrations`・`_document`
- 読む: `tools/skill-tools/skill_tools/hooks/registrars.py` の `RegistrationDocument._container`・`_events` — `InstallError` を投げる条件

**テストの形をそろえるため（優先度: 中）**

- 読む: `tools/skill-tools/tests/test_status_cmd.py` の `env` フィクスチャと `test_hook_drift_and_outdated`

## 触るファイル

### 変更

- `tools/skill-tools/skill_tools/locations.py`
- `tools/skill-tools/skill_tools/needs/__init__.py`
- `tools/skill-tools/skill_tools/cli/status_cmd.py`
- `tools/skill-tools/tests/test_config.py` — `test_hooks_destination_without_parts_raises_index_error` を `ConfigError` の確認に変える
- `tools/skill-tools/tests/test_needs.py` — `meta:` だけの例を、拒否の一覧から受け入れる側へ移す
- `tools/skill-tools/tests/test_status_cmd.py`
- `tools/skill-tools/tests/test_github_archive.py`
- `tools/skill-tools/pyproject.toml`・`CHANGELOG.md`

## 決定事項・注意点／落とし穴

| 決定                                                                        | 理由                                                                                                                                                                                  |
| --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `is_reserved_state_path` が、部分を持たないパスに `True` を返すようにする   | `"."` は `.skill-tools` を含むので「メタデータと重なる」が正しい。変わるのは `config/parse.py` の 2 か所だけで、`install/manifest.py` は手前の `_safe_relative` が `"."` を断っている |
| `needs` で許すのは `None` だけ。`meta: []`・`meta: text` は今までどおり拒否 | カタログの扱いと同じ。`or {}` で検査すると `[]` まで通る                                                                                                                              |
| 型違いの登録ファイルは、読めない登録ファイルと同じ文面の `drifted` にする   | `_changed_registrations` は、解析に失敗したファイルをすでにそう扱っている。新しい状態や文面を増やさない                                                                               |
| `hooks update`・`hooks remove` は変えない                                   | 書き換える側は、型違いのファイルを `InstallError` で断るのが正しい                                                                                                                    |

- `InstallError` になる型違いは、`{"hooks": []}` と `{"hooks": {"Stop": {}}}` の 2 種類（2026-12-26 に確認）。配列の中身が型違いのときは「見つからない」になり、すでに `drifted` になる。イベント名は、試すフックが実際に登録しているもの（`nested_rules` なら `CwdChanged` など）を使う。違うイベントでは、直す前でも `drifted` になる。
- 足す `status` のテストは、型違い 2 種類、JSON として壊れた `settings.json`、フックの一部のファイルだけが欠けた場合、`--offline` でのフック。一部のファイルの欠けには、2 ファイルを持つ `nested_rules` の kilo 版を使う。
- 挙動を変えるコミットごとに、パッチ版を手で上げて `CHANGELOG.md` に見出しを足す（`tools/skill-tools/AGENTS.md`）。
- **[skill-tools-1-0](skill-tools-1-0/00-overview.md) の 1.0.0 より前に済ませる。** 1.0.0 には新しい挙動を入れない決まりで、挙動を変えた版からの 2 週間の待ちも数え直しになるため、早いほどよい。互いに相手を待たずに進められるので、`depends_on` は付けない。

## ルール更新ポイント

- なし。

## 進め方

- **実行主体**: メイン。
- 検証: 直す前のコードで新しいテストが落ちることを見てから直す。`uv run --package skill-tools pytest tools/skill-tools/tests`。
- 直した不具合ごとに、直す前のコードで落ちるテストを付ける。1 つの不具合を 1 コミットにする（単独で戻せるように）。
- ほかのエージェントも同じツリーで作業しているので、着手前とコミット前に、このリポジトリで `git status` を見る。自分のものでない変更は、ステージも退避もしない。

## 報告事項

- [x] 入れなかった任意の改善（2026-12-26 ユーザー決定。不具合ではない）: `hooks` の dry-run の表示、`content_hash` の改名と、それに付ける `--global` 直後の `status`、除外した source の登録ルートの重なりの各テスト（プラン作成時） → 報告のみ

## 完了記録

- **完了範囲**: `"."` の配置先（0.46.2、`e022207`）、値の無い `meta:`（0.46.3、`092dc5e`）、型違いの登録ファイル（0.46.4、`9484c60`）を直し、書庫のテストに固定の `ids` を付けた（`2a2ef87`）。
- **検証結果**: 新しいテストのうち不具合に当たる 5 件が、直す前のコードで落ちることを確かめた。直した後は全テストが通り（1701 passed、4 skipped）、2 回の収集でテスト名が一致した。
- **計画との差分**: テストだけのコミットでも、pre-commit の自動バンプで版が 0.46.5 に上がった（`CHANGELOG.md` には載せない決まり）。
