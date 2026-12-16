# インデックスと検索

[README](../README.md) に戻る。`index build` / `index search` の基本の挙動は `skill-tools index --help`（[cli-reference.md](cli-reference.md#skill-tools-index)）。

## 鮮度ゲートと埋め込みの再利用

`index build` は既存インデックスが**7日以内に生成され、設定中の source と一致し、登録スキルの本文hashと埋め込みmetadata hashも一致する**場合、再生成せず `Index is up to date: ...` を出して終了コード `0` で終わります。判定のため毎回カタログと登録済み`SKILL.md`本文を読みますが、鮮度skip時に全sourceファイルのfingerprint計算や埋め込みは行いません。生成時刻は index の `builtAt`（ISO 8601 / UTC）に記録されます。`builtAt` が無い（旧版で作った）・壊れている・未来の時刻である場合は「鮮度不明」として必ず再生成します。

- `--force` — 鮮度に関わらず必ず再生成します（`--max-age-days` は無視されます）
- `--max-age-days N` — 鮮度ゲートの日数を変更します。`0` は常に再生成する意味になります

鮮度ゲートはsource全体のfingerprintではなく、登録スキルごとの`SKILL.md`本文hashを使います。無関係なファイルの変更でindexを作り直さず、本文の変更は7日以内でも検出します。

再生成が走った場合も、埋め込みを全件やり直すことはしません。埋め込み入力は各スキルの `name` と `description` だけで、その SHA256（index の `embeddingHash`）が前回と同じ行は前回のベクトルをそのまま使います。本文だけの変更ではベクトルを再利用します。再利用は「canonical path 一致」→「`embeddingHash` 単独一致」の順に探すため、スキルをフォルダ移動・リネームしただけならベクトルも再利用されます。実行結果の `embedded: N, reused: M` で、実際に何件を埋め込み直したか確認できます。

**本文検索は埋め込みAPIへ送信しません。** `SKILL.md`本文はローカルindex内のlexicalデータにだけ保存し、APIへ送るのは従来どおりname/description（build時）と検索query（search時）です。indexは`index.path`で指定したローカルcacheなので、本文を破棄する場合はそのindexファイルを削除してください。本文が1 MiBを超えるスキルは対象外になり、スキルIDと上限をstderrに警告します。旧schema indexは検索できず、`index build`で明示的に再構築してください。

`index search`はpure-Python BM25によるcasefold済みUnicode語彙検索と既存意味検索をReciprocal Rank Fusion（RRF）で統合します。JSONは既存フィールドに`canonicalId`と一致周辺の短い`snippet`を追加します。text出力も`canonical_id`と`snippet`を含み、語彙一致のない意味検索結果ではsnippetを空にします。全文本文はsearch outputやrun logへ出しません。

`--json` の検索結果は `score` / `canonicalId` / `path` / `name` / `description` / `tool` / `plugin` / `status` / `snippet` / `inSourceCatalog` を含みます。`path` は local source なら絶対パス、GitHub source なら blob URL です。`canonicalId`はsource repo相対の`SKILL.md` pathで、snippetは最大240文字です。table mode の列順は `score`、`canonical_id`、`path`、`name`、`snippet` です。
