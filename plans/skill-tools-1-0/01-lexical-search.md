---
type: Plan Step
---

# Step 1: API キー無しでも検索できるようにする

## やること

- `OPENROUTER_API_KEY` が無いとき、`index build` は埋め込みの無いインデックスを作り、`index search` は語彙検索だけで結果を返す。どちらも終了コード 0 で、意味検索を使っていないことを stderr に 1 行で知らせる。
- `index search` は、キーがあっても API につながらない・失敗したときに、理由を警告して語彙検索だけで返す。
- 語彙検索だけでも日本語の質問で使えるように、順位付けを直す。

## 読むべきファイル・実行推奨Grep

**埋め込みを必須としている箇所をすべて見つけるため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/index/embedding.py` — `attach_embeddings` のベクトルの再利用
- 読む: `tools/skill-tools/skill_tools/index/build.py` — `_validate_row`・`validate_index`・`index_entries_match`・`make_index`
- 読む: `tools/skill-tools/skill_tools/cli/index_cmd.py` — `_resolve_api_key_or_raise`・`_skip_for_freshness`
- Grep: `EmbeddingError|embedding`（`tools/skill-tools/skill_tools/`）

**順位付けを直すため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/index/search.py` — `_tokens`（日本語は 2 文字ずつに区切る）・`_bm25_scores`・`search_index`

**終了コードや出力に頼る利用側を確かめるため（優先度: 中）**

- 読む: `maintenance/docs/skill-tools-contract.md`、`maintenance/plugin/agents/skill-search.md`、`maintenance/plugin/skills/discovering-skills/SKILL.md`
- 読む: `tools/skill-tools/tests/test_cli_index.py` — `test_search_reports_missing_index_and_api_key` は今の終了コード 1 を固定している

## 触るファイル

- 変更: `tools/skill-tools/skill_tools/index/embedding.py`・`build.py`・`search.py`、`skill_tools/cli/index_cmd.py`、`skill_tools/models.py`
- 変更: `tools/skill-tools/tests/test_cli_index.py`・`test_index_search.py`・`test_embedding.py`
- 変更: `tools/skill-tools/docs/index-and-search.md`、`README.md`、`CHANGELOG.md`、`pyproject.toml`
- 変更: `tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md`・`README.md` — キーを任意にする
- 変更: `registry/device-setup.yaml` — `skill-tools index` が「エラーになる」という説明
- 変更: `docs/integrations/cli-tools.md`（「APIキー未設定は従来どおり非ゼロ終了」）、`tools/skill-tools/docs/safety.md`（終了コード 1 の例）
- 変更: 上の「利用側」のうち、キーを必須と書いているもの

## 決定事項・注意点／落とし穴

| 決定                                                                              | 理由                                                                                                         |
| --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| インデックスの形式を 4 に上げ、埋め込みの無い行を許す。形式 3 も読めるままにする  | 形式 3 を拒否すると、更新した全員がキーで作り直すことになり、今のベクトルも再利用できない                    |
| キー無しの build でも、前回のベクトルが使える行は引き継ぐ                         | 一時的にキーが無いだけで意味検索を失わないため                                                               |
| キーがあるのに埋め込みの無い行が残っていれば、「最新」とみなさず作り直す          | `index_entries_match` はハッシュだけを比べるので、今のままでは後からキーを設定しても意味検索が有効にならない |
| build で、キーはあるのに API が失敗したときは、今までどおりエラーで止める         | 今あるインデックスを、黙って質の低いものに置き換えないため                                                   |
| `--json` の各結果に、使った方式（`hybrid` / `lexical`）を足す。配列の形は変えない | stderr を読まない利用側にも伝えるため                                                                        |
| 検索のときだけ、API の待ち時間の上限を 10 秒に縮める                              | 今は 60 秒で、応答の無い環境では語彙検索に切り替わるまで 1 分ほど待つことになる                              |
| 新しい依存（形態素解析など）は足さない                                            | 依存を 2 つに抑えた、軽く入る CLI のままにする                                                               |

- **日本語の語彙検索は、今のままでは使えない。** 2026-12-26 に手元のインデックス（175 件）で測ると、「スキルの作り方」は 137 件に当たり、上位 3 件は `ai-chat-apps`・`imagegen-cli`・`use-context` だった。「コミットの手順」「プランの書き方」も同じ傾向。「の作」「り方」のように、ひらがなを含む区切りが広く当たるのが原因とみられる。
- 直し方は、ひらがなだけの区切りを質問から外す、名前と説明を本文と同じ重みで足す、英数字と日本語の境目と `_` で区切る、の 3 つにした。
- 語彙の順位は、キーがあるときの統合順位（RRF）にも効く。変更の前後で、キーありの結果も比べる。
- 埋め込みのある行と無い行が混ざると、無い行は統合順位で不利になる。混ざったときは警告し、`index build` を案内する。

## ルール更新ポイント

- なし（利用者向けの説明は上の docs とスキルに書く）。

## 作業単位

- [x] 評価用の質問（日本語・英語で計 15 問以上と、上位 5 件に入るべき項目）を決め、今の結果を `progress/01-search-eval.md` に残す
- [x] 語彙検索の順位付けを直す。評価用の質問のうち代表的なものを、固定データのテストにする
- [x] 読む側を先に直す: 形式 3 と 4、埋め込みの無い行を読めるようにし、`index search` を語彙検索だけでも動かす
- [x] `index build` をキー無しで動かす（形式 4 の書き込み・鮮度の判定）
- [x] スキル・`device-setup.yaml`・利用側の説明を合わせる

読む側より先に build を変えると、埋め込みの無い行を検索が読めずに落ちるので、順番を入れ替えない。

## 進め方

- **実行主体**: メイン。
- 検証: 評価用の質問の 8 割以上で、語彙検索だけの上位 5 件に正解が入る。キーありの正解数が今より減らない。キーを外した状態と、API の宛先につながらない状態で、`index build`（前者のみ）と `index search` が終了コード 0 になる。届かなければ数値をユーザーに報告して決める。

## 実行中に判明した変更

- スキルの語彙データに名前と説明が入っていなかったので、検索側で足した。評価は語彙だけで 28→34/39、キーありで 34→35/39。「スキルの作り方」型の質問は下がった。詳細は [progress/01-search-eval.md](progress/01-search-eval.md)。
- 版は 3 回に分けて上げた: 0.31.11（順位付け）、0.32.0（検索のキー無し対応）、0.33.0（build のキー無し対応・形式 4）。
- 形式 4 のインデックスは 0.31.x 以前の skill-tools では読めない。
