# インデックスと検索

[README](../README.md) に戻る。`index build` / `index search` の基本の挙動は `skill-tools index --help`（[cli-reference.md](cli-reference.md#skill-tools-index)）。

## 検索の対象

インデックスには 4 種類の項目が入り、`index search` は全種類をまとめて順位付けします。`--kind skill|hook|tool|template` で絞れます（繰り返し指定可。例: `--kind hook --kind tool`）。絞り込みは順位付けの前に行うので、`--kind skill` の順位とスコアはほかの種類の影響を受けません。

| `kind`     | 入るもの                                                        | `canonicalId`                        | 語彙検索に使う本文                                   | 導入                                          |
| ---------- | --------------------------------------------------------------- | ------------------------------------ | ---------------------------------------------------- | --------------------------------------------- |
| `skill`    | `ai-tools.yaml` に登録されたスキル                              | source repo 相対の `SKILL.md` のパス | `SKILL.md` の本文                                    | `skills install <canonicalId>`                |
| `hook`     | フックカタログのうち配布するもの（`distributable: false` 以外） | フック ID                            | ID・説明・対応エージェント・必要なツール             | `hooks install --agent <agent> <canonicalId>` |
| `tool`     | `repo-tools.yaml` の全ツール                                    | 登録名                               | 登録名・説明・登録パス直下の `README.md`（あれば）   | `tools install <canonicalId>`                 |
| `template` | `repo-templates.yaml` が指すフォルダの全テンプレート            | テンプレート名                       | 名前・説明・テンプレート直下の `README.md`（あれば） | `templates install <canonicalId>`             |

- 検索は local source と GitHub source の両方で動きます。ただし `tools install` は local source だけなので、GitHub source で見つけたツールを入れるには clone が要ります。
- GitHub source の `index build` は、必要なリポジトリの書庫から本文を読みます（7 リポジトリ・190 件で API 8 回、埋め込みの生成を含めて約 15 秒）。未認証の上限（60 回/時）でも 1 時間に 7 回まで実行できます。続けて使うときは、環境変数 `GITHUB_TOKEN` を設定してください。`index search` は GitHub に接続しません。
- フック・ツール・テンプレートのカタログが読めないとき（local source のサブモジュールが未初期化など）、`index build` は stderr に警告してその種類だけを飛ばし、残りでインデックスを作ります。スキルの不備は終了コード `2` で止まります。GitHub source でサブモジュールのツリーを取れないときは、飛ばさずに終了コード `3` で止まり、インデックスを書きません。
- 配布しないフックは対象外です。`hooks list --all` で見ます。

## 鮮度ゲートと埋め込みの再利用

`index build` は既存インデックスが**7日以内に生成され、設定中の source と一致し、登録項目（スキル・フック・ツール・テンプレート）の本文hash・埋め込みmetadata hash・表示用の情報（パス・`install`・テンプレートの版など）も一致する**場合、再生成せず `Index is up to date: ...` を出して終了コード `0` で終わります。判定のため毎回カタログと各項目の本文（`SKILL.md`・ツールとテンプレートの`README.md`）を読みますが、鮮度skip時に全sourceファイルのfingerprint計算や埋め込みは行いません。生成時刻は index の `builtAt`（ISO 8601 / UTC）に記録されます。`builtAt` が無い（旧版で作った）・壊れている・未来の時刻である場合は「鮮度不明」として必ず再生成します。

- `--force` — 鮮度に関わらず必ず再生成します（`--max-age-days` は無視されます）
- `--max-age-days N` — 鮮度ゲートの日数を変更します。`0` は常に再生成する意味になります

鮮度ゲートはsource全体のfingerprintではなく、登録項目ごとの本文hashを使います。無関係なファイルの変更でindexを作り直さず、本文の変更は7日以内でも検出します。

再生成が走った場合も、埋め込みを全件やり直すことはしません。埋め込み入力は各項目の `name` と `description` だけで、その SHA256（index の `embeddingHash`）が前回と同じ行は前回のベクトルをそのまま使います。本文だけの変更ではベクトルを再利用します。再利用は「`kind` と `canonicalId` の一致」→「`embeddingHash` 単独一致」の順に探すため、スキルをフォルダ移動・リネームしただけならベクトルも再利用されます。実行結果の `embedded: N, reused: M` で、実際に何件を埋め込み直したか確認できます。

**`OPENROUTER_API_KEY` は任意です。** 無いときの `index build` は、前回のベクトルが使える項目は引き継ぎ、残りは埋め込み無しで書きます。その件数を stderr に警告し、終了コード `0` で終わります。後からキーを設定して `index build` を実行すると、鮮度ゲートの期間内でも足りない埋め込みを足します（`--force` は要りません）。キーがあるのに API が失敗したときは終了コード `1` で止まり、今あるインデックスは変えません。

**本文検索は埋め込みAPIへ送信しません。** `SKILL.md`本文と、ツール・テンプレートの`README.md`はローカルindex内のlexicalデータにだけ保存し、APIへ送るのは各項目のname/description（build時）と検索query（search時）です。indexは`index.path`で指定したローカルcacheなので、本文を破棄する場合はそのindexファイルを削除してください。本文が1 MiBを超える項目は語彙検索の対象外になり、IDと上限をstderrに警告します。インデックスの形式は 4 です。形式 3 も読めますが、それより古いものは検索できないので、`index build` で作り直してください。形式 4 は 0.31.x 以前の skill-tools では読めません。

`index search`はpure-Python BM25によるcasefold済みUnicode語彙検索と既存意味検索をReciprocal Rank Fusion（RRF）で統合します。語彙検索は本文・名前・説明をそれぞれ採点して足し合わせます。日本語は 2 文字ずつに区切り、質問のうちひらがなだけの区切り（「から」「する」など）は、ほかに語があれば使いません。語彙一致のない意味検索結果ではsnippetを空にします。スコアはRRFの値で、最大でも約0.033（`2 / 61`）です。類似度ではないので、値の大きさで足切りせず、順位と内容で判断してください。全文本文はsearch outputやrun logへ出しません。

次のときは**語彙検索だけ**で順位を付け、その理由を stderr に 1 行で知らせて、終了コード `0` で終わります。`OPENROUTER_API_KEY` が無いとき、API につながらない・失敗したとき（待つ上限は 10 秒）、対象の項目に埋め込みが 1 つも無いときです。語彙だけでは、質問と違う言語で書かれた項目や、言い換えた質問には弱くなります。埋め込みのある項目と無い項目が混ざっているときは、無い項目が不利になるので警告します。

`--json` の検索結果は `kind` / `score` / `canonicalId` / `path` / `name` / `description` / `tool` / `plugin` / `status` / `snippet` / `method` / `inSourceCatalog` を含みます。`method` は使った方式で、`hybrid`（語彙と意味）か `lexical`（語彙だけ）です。1 回の検索では全件が同じ値になります。`tool`（対応 AI ツール。CLI ツールの名前ではありません）・`plugin`・`status` はスキル以外では `null` です。フックには `agents`（対応エージェント）、ツールには `install`（導入コマンド）、テンプレートには `version`・`installTo`（既定の導入先）・`bundle`（一緒に入る部品。0.30.0 より前に作ったインデックスには無いので、`index build` をし直すと出ます）が付きます。`path` は local source なら絶対パス、GitHub source なら blob URL です。`canonicalId`の形は上の表のとおりで、snippetは最大240文字です。table mode の列順は `score`、`kind`、`canonical_id`、`path`、`name`、`snippet` です。
