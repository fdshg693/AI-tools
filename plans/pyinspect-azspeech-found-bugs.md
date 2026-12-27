---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  pyinspect-staging: done # pyinspect の後始末
  azspeech-decoding: done # azspeech の 3 か所の読み込み
  wrap-up: paused # ユーザーの確認待ち（プランを削除してよいか）
---

# pyinspect と azspeech の不具合の修正 実装プラン

移動元: アンブレラの `plans/auto-refactor-found-bugs/`（`13016b1` まで）の `03-pyinspect-azspeech.md` を独立させたもの。見つけたときの記録は、同じ commit の `rough/01-initial-idea.md` にある

自動リファクタの試用中（2026-12-25）に見つかり、振る舞いを変えないために残した不具合を直す。

## やること

1. pyinspect: 取得や展開の途中で Ctrl-C を押しても、作りかけの `<版>.tmp-<pid>` を残さない。
2. azspeech: UTF-8 でないファイルを渡したとき、トレースバックではなく、ほかの読めないファイルと同じ扱い（ふつうはファイル名の入ったエラーと終了コード 1）にする。

## 読むべきファイル・実行推奨Grep

**直す場所を確かめるため（優先度: 高）**

- 読む: `tools/pyinspect/pyinspect_core/inspect.py` の `_fill_cache`
- 読む: `tools/azspeech/azspeech_cli.py` の `_document_from_file`・`_read_script`・`main` の例外処理
- 読む: `tools/azspeech/azspeech_core/config.py` の `_read_config`

**テストの形をそろえるため（優先度: 中）**

- 読む: `tools/pyinspect/tests/test_inspect.py` の `test_runner_error_propagates_and_removes_staging` — `KeyboardInterrupt` 版の土台になる
- Grep: `ConfigError|--ssml`（`tools/azspeech/tests/`）

## 触るファイル

### 変更

- `tools/pyinspect/pyinspect_core/inspect.py`・`tests/test_inspect.py`
- `tools/azspeech/azspeech_cli.py`・`azspeech_core/config.py`・`tests/test_cli.py`・`tests/test_config.py`

## 決定事項・注意点／落とし穴

| 決定                                                                 | 理由                                                                                                              |
| -------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| pyinspect は `except BaseException` で片付けてから投げ直す           | 例外を握りつぶさないので、Ctrl-C の終わり方は変わらない。`finally` にすると、成功して置き換えた後にも片付けが走る |
| 強制終了（SIGKILL）で残る分と、以前の実行の残りは掃除しない          | 別のプロセスが使っている最中のものと見分けられない                                                                |
| azspeech は、`--ssml` に加えて台本と設定ファイルの読み込みも直す     | 同じ `except` の漏れが `_read_script` と `_read_config` にもある。`--ssml` だけ直すと、同じ不具合が残る           |
| `UnicodeDecodeError` は読み込みの場所で捕まえ、`main` では捕まえない | どのファイルが読めなかったかを出すため                                                                            |

- `dialogue --dry-run` は、設定ファイルのエラーを受けて続行する。UTF-8 でない設定ファイルも、壊れた TOML と同じくこの扱いでよい。
- `atomic_replace` の入れ替えの最中に Ctrl-C を押すと、`<版>.old-<pid>` が残り、本体が消えることがある。一瞬の間で、次の実行で取り直せるので直さない。
- 標準入力の台本は、端末の文字コードに従うので対象にしない。

## ルール更新ポイント

- なし。

## 進め方

- **実行主体**: メイン。
- 検証: `uv run --package pyinspect-cli pytest tools/pyinspect/tests` と `uv run --package azspeech pytest tools/azspeech/tests`（パッケージ名は各 `pyproject.toml` で確かめる）。版は pre-commit が上げる。
- 直した不具合ごとに、直す前のコードで落ちるテストを付ける。1 つの不具合を 1 コミットにする（単独で戻せるように）。
- ほかのエージェントも同じツリーで作業しているので、着手前とコミット前に、このリポジトリで `git status` を見る。自分のものでない変更は、ステージも退避もしない。

## 報告事項

- [x] 入れなかった任意の改善（2026-12-26 ユーザー決定。不具合ではない）: `pyinspect` の `_decide` が `_Plan` を返す形（プラン作成時） → 報告のみ
- [x] `npminspect` も、取得中の Ctrl-C で作りかけのディレクトリを残すはず（`src/inspect.ts` の片付けは `catch` だけで、Node は SIGINT の既定動作では `catch` を通らない。コードを読んだだけで未再現）（wrap-up） → 報告のみ。別セッションの作業としてユーザーに提案

## 完了記録

- **完了範囲**: pyinspect は Ctrl-C でも作りかけのディレクトリを消す（`4ebdb75`）。azspeech は UTF-8 でない `--ssml`・台本・設定ファイルを、ファイル名の入ったエラーと終了コード 1 にする（`3253f05`）。
- **検証結果**: 足したテスト 5 件が直す前のコードで落ち、直した後は両ツールの全テストが通った（pyinspect 299 件成功・2 件スキップ、azspeech 97 件成功）。
- **計画との差分**: 差分なし。
