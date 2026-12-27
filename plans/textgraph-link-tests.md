---
type: Plan
status: ready
steps: # 上から実行順
  add-tests: todo
  wrap-up: todo
---

# textgraph のリンク解決のテストの追加 実装プラン

自動リファクタの監査（2026-12-27）で、壊しても既存のテストが気づかない所が見つかった。今の振る舞いは正しく、不具合は無い。次に変えるときに壊れても気づけるよう、テストだけを足す。

## やること

次の 5 つの場面を、`textgraph check`（最後の 1 つは `fix`）の結果で確かめるテストを足す。

| 場面                                                                                                     | 壊しても気づかなかった所                                                                                                                      |
| -------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| サブモジュールの下位フォルダの文書から、親リポジトリの文書へのリンク                                     | `check.py` の `_climb` の `base` の組み立て（条件の反転、リンク元フォルダを落とす）                                                           |
| 2 段の入れ子のサブモジュールから、2 段上のリポジトリの文書へのリンク                                     | `_climb` が 1 段しか上らない                                                                                                                  |
| 入れ子のサブモジュールから、いちばん外の外へ出るリンク                                                   | `_outside_reason` が `disk_outside`・`has_superproject` を `top` でなく `tree` から読む。`_exists_on_disk` に渡すルートを `top.root` に変える |
| サブモジュールの中のページへの、`.md` を省いたリンク（`sub/guide` と、末尾に `/` の付いた `sub/guide/`） | `_places` が補う拡張子と、`rstrip('/')`                                                                                                       |
| 移動した文書から、動いていないページへの、`.md` を省いたリンク                                           | `moves.py` の `_new_path` の `page if page in after`                                                                                          |

## 読むべきファイル・実行推奨Grep

**確かめる処理を読むため（優先度: 高）**

- 読む: `tools/textgraph/textgraph/check.py` の `_places`・`_climb`・`_outside_reason`・`_descend`
- 読む: `tools/textgraph/textgraph/moves.py` の `_new_path`

**テストの形をそろえるため（優先度: 高）**

- 読む: `tools/textgraph/tests/test_scope.py` の `family` フィクスチャと、`--recurse-submodules` を使うテスト
- 読む: `tools/textgraph/tests/test_moves.py` の `test_folder_moved_one_level_deeper`
- 読む: `tools/textgraph/tests/test_check.py` の `test_link_out_of_a_submodule_is_checked_against_the_parent`

## 触るファイル

### 変更

- `tools/textgraph/tests/test_scope.py`
- `tools/textgraph/tests/test_check.py`
- `tools/textgraph/tests/test_moves.py`

## 決定事項・注意点／落とし穴

| 決定                                                                            | 理由                                                               |
| ------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| 本体のコードは変えない                                                          | 監査で、今の振る舞いは正しいと確かめてある                         |
| 内部の関数を直接呼ばず、コマンドの結果で確かめる                                | 関数の分け方を変えても、テストを書き直さずに済む                   |
| 足したテストは、表の「気づかなかった所」を 1 つずつ壊して、落ちることを確かめる | 通るだけでは、穴がふさがったと言えない。壊すのは写しの中だけにする |

- `disk_outside`・`has_superproject` の 2 つは、`top` と `tree` で値が違う状況を作らないと差が出ない。作れなければ、実際には届かない状況なので、テストを足さずに `報告事項` へ理由を書く。
- 本体を変えないので、版は手で上げない。コミットのフックが上げたら、そのままにする。

## ルール更新ポイント

- なし。

## 進め方

- **実行主体**: メインエージェント単独。課金は無い。
- `uv run --directory tools/textgraph pytest` を通す（2026-12-27 は 320 件で約 20 秒）。

## 報告事項

## 完了記録
