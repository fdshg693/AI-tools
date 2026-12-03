# imagegen

AI（Claude Code など）が HTML のスライドや資料を作るときに、画像生成モデルを呼んで指定のパスに画像を書き出す CLI。OpenAI（Image API）と Gemini（Interactions API）を、SDK を使わず REST を `httpx` で呼ぶ。書き出した画像ごとに、標準出力に 1 行の JSON を出し、隣にサイドカー JSON と目視用の縮小版を書く。JSON には Claude がその画像を読んだときの推定トークン量が入る。これで AI は元画像を読まずに結果を判断でき、見た目は小さな縮小版で確かめられる。

CLI のフラグを変えたら、同じ変更で `imagegen --ai-help` の注意書き（`imagegen_cli.py` の `AI_HELP_NOTES`）を見直す。

## 前提

- Python 3.11+ / uv
- 使うプロバイダの API キー（片方だけでよい）
  - OpenAI: <https://platform.openai.com/api-keys>。GPT Image モデルでは API Organization Verification が要る場合がある
  - Gemini: <https://aistudio.google.com/apikey>。画像生成には課金を有効にしたプロジェクトのキーが要る

## インストール

```bash
uv tool install --editable tools/llm/imagegen
```

リポジトリ共通のテスト用 venv に入れるだけなら、リポジトリルートで `uv sync`（`uv run imagegen ...` で動く）。

## セットアップ（キー）

グローバル設定 `~/.config/imagegen/config.toml` にキーを書く（見本は [config.example.toml](config.example.toml)）。環境変数 `OPENAI_API_KEY`・`GEMINI_API_KEY` でもよい。

```toml
openai_api_key = "sk-..."
gemini_api_key = "..."
```

```bash
imagegen config   # 読み込んだファイルと各設定値の出どころ（キーは有無だけ）
```

## 使い方

```bash
imagegen generate "A minimalist illustration of a lighthouse, no text" -o slides/img/hero.png
imagegen generate "..." --aspect 16:9 --resolution 2K --quality high -o hero.webp
imagegen generate "..." --background transparent -o icon.png          # 透過（OpenAI のみ）
imagegen generate "..." --model gemini-nano-banana-2.1 --aspect 16:9  # Gemini
imagegen generate "..." -n 3 --quality low                             # 3 枚（name-1.png ...）
imagegen generate "..." --dry-run                                      # 呼ばずに出力先と見込み費用
imagegen generate --prompt-file prompt.txt -o out.jpg --compression 80
imagegen generate "..." --model gemini-nano-banana-2.1 --size 1920x1080 --fit crop -o hero.jpg  # 寸法を揃える
imagegen generate "Same scene at night" --ref hero.png -o hero-night.png        # 参照画像から編集
imagegen generate "Replace the sky with stars" --ref hero.png --mask sky.png -o hero2.png  # マスク（OpenAI）

imagegen batch deck/images.yaml --dry-run         # 1 デッキ分の枚数・見込み費用・推定トークン
imagegen batch deck/images.yaml                   # 生成（最新の画像はスキップ）
imagegen batch deck/images.yaml --only team       # 1 枚だけ作り直す

imagegen inspect shot.png slides/img/*.png        # 既存の画像の寸法・推定トークン（キー不要）
imagegen inspect shot.png --preview               # 縮小版 shot.preview.jpg も作る

imagegen models            # 使えるモデル・指定できる値・概算単価
imagegen models --json
imagegen config
imagegen --ai-help         # エージェント向けに全サブコマンドの使い方と注意点
imagegen --version
```

| サブコマンド | 内容                                                                                               |
| ------------ | -------------------------------------------------------------------------------------------------- |
| `generate`   | プロンプト（引数、省略か `-` で標準入力、`--prompt-file`）から画像を作る。`--ref`・`--mask` で編集 |
| `batch`      | YAML の仕様から複数枚をスタイルを揃えて作る。最新の画像はスキップ、`--dry-run` で見積もり          |
| `inspect`    | 既存の画像の寸法・バイト数・推定トークン・`read_warnings`。`--preview` で縮小版も作る              |
| `models`     | モデルごとの品質・アスペクト比・段階・形式・透過・最大枚数と概算単価。`--provider`・`--json`       |
| `config`     | cwd・git ルート・読み込んだ設定ファイル（優先順）・各設定値とその出どころ                          |

### `generate` のオプション

| オプション                                 | 意味                                                                                                                                                                   |
| ------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-o/--out`                                 | 出力ファイル。拡張子（`.png`・`.jpg`・`.webp`）から形式を決める。省略時は `output_dir`（既定は git ルート基準の `temp/imagegen/`）に `<プロンプトの英数字>-<日時>.png` |
| `--provider` / `--model`                   | 既定は `openai` の `gpt-image-2.5-flare`。`--model` を指定するとプロバイダも決まる                                                                                     |
| `--size WxH`                               | 寸法。`--aspect`・`--resolution` とは同時に使えない                                                                                                                    |
| `--aspect W:H` / `--resolution 1K\|2K\|4K` | アスペクト比と段階（Gemini は `512` も）                                                                                                                               |
| `--quality`                                | OpenAI の品質 `low`〜`max`・`auto`（既定 `medium`）。Gemini は `auto` だけ                                                                                             |
| `--format`                                 | `png`・`jpeg`・`webp`。`-o` の拡張子と食い違うとエラー                                                                                                                 |
| `--compression 0-100`                      | jpeg / webp の圧縮率                                                                                                                                                   |
| `--background transparent\|opaque\|auto`   | 透過は OpenAI の png / webp だけ                                                                                                                                       |
| `-n`                                       | 枚数。2 枚以上は `name-1.png`・`name-2.png`                                                                                                                            |
| `--ref IMAGE`                              | 参照画像（複数可）。編集元や、画風・人物の見本として渡す（下の「参照画像とマスク」）                                                                                   |
| `--mask PNG`                               | 編集する場所を透明にしたアルファ付き PNG。OpenAI だけ。1 枚目の `--ref` にかかる                                                                                       |
| `--param KEY=VALUE`                        | プロバイダ固有の値を素通しする（値は JSON として読めれば JSON）。ドット区切りで入れ子にできる                                                                          |
| `--max-cost USD`                           | 見込み費用が超えたら呼ばずに止める（設定 `max_cost` でも可）                                                                                                           |
| `--timeout`                                | 1 リクエストの秒数（既定 180）                                                                                                                                         |
| `--force`                                  | 既存ファイルを上書きする（無ければ止める）                                                                                                                             |
| `--fit crop\|pad\|none`                    | `--size` に合わせる後処理。`crop` は覆うように拡縮して中央で切る、`pad` は収まるように拡縮して余白、`none`（既定）はモデルの出力のまま。`--size` が要る                |
| `--pad-color COLOR`                        | `--fit pad` の余白の色（CSS 色名・`#hex`・`transparent`）。既定は png / webp なら透明、jpeg なら白                                                                     |
| `--preview-size PX` / `--no-preview`       | 縮小版の長辺（既定 768、設定 `preview_size`）/ 縮小版を書かない                                                                                                        |
| `--token-tier high\|standard`              | 推定に使う Claude の解像度の段階（既定 `high`、設定 `token_tier`）                                                                                                     |
| `--no-sidecar` / `--human` / `--dry-run`   | サイドカーを書かない / 人向けの行で出す / API を呼ばない（出力先・見込み費用・推定トークンだけ）                                                                       |

`--param` の例: OpenAI の `moderation=low`、2.6 系の `complexity=low`、Gemini の `thinking_level=high`（`generation_config.thinking_level` に入る）。

### プロバイダの差の吸収

| 指定 | OpenAI                                                                                                                                                                                     | Gemini                                                                                                                                                         |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 寸法 | `WxH` をそのまま送る（16 の倍数・長辺 3840 以下・比 1:3〜3:1・総画素 655,360〜8,294,400）。`--aspect`/`--resolution` は 16 の倍数の `WxH` に変換（1K は約 1024² 画素、16:9 なら 1360x768） | アスペクト比 × 段階の固定寸法（16:9 の 1K は 1376x768）。`--size` は最も近い比と、それを覆う最小の段階に変換し、標準エラーに出す。指定寸法に揃えるのは `--fit` |
| 品質 | `--quality`                                                                                                                                                                                | 段階が無いので `auto` 以外はエラー                                                                                                                             |
| 透過 | png / webp で可                                                                                                                                                                            | エラー（OpenAI を案内）                                                                                                                                        |
| 形式 | png / jpeg / webp を直接                                                                                                                                                                   | API は JPEG 指定だけ。png / webp は受け取った画像を Pillow で変換                                                                                              |
| 枚数 | `n` を 1 回で                                                                                                                                                                              | 1 枚ずつ並列に呼ぶ                                                                                                                                             |

黙って指定を無視・変更しない。変換したことは標準エラーに出る。

### 出力

標準出力は画像ごとに 1 行の JSON。

```json
{
  "path": "/abs/slides/img/hero.png",
  "width": 1536,
  "height": 1024,
  "bytes": 1834221,
  "format": "png",
  "provider": "openai",
  "model": "gpt-image-2.5-flare",
  "cost_usd": 0.0198,
  "tokens_estimate": 2035,
  "token_tier": "high",
  "preview": "/abs/slides/img/hero.preview.jpg",
  "preview_size": "768x512",
  "preview_tokens_estimate": 532,
  "sidecar": "/abs/slides/img/hero.json"
}
```

- Gemini で `--size` が作れる寸法と違ったときは `requested_size` も付く
- Claude 側で自動縮小される大きさなら `read_size`（縮小後の寸法）が付く
- 読む前に知っておくべきことがあれば `read_warnings`（文字列の配列）が付く（下の「トークン推定」）

サイドカー `<name>.json` には、上の内容に加えて `prompt`・`options`（品質・寸法・背景・圧縮率・`--fit`・余白の色・枚数・`--param`・`--ref`・`--mask`）・`request`（API に送った本文。プロンプトを除く）・`revised_prompt`・`model_text`（Gemini が返したテキスト）・`usage`（API の使用量そのまま）・`cost_basis`・`created_at`・`imagegen_version` が入る。`batch` で作った画像には `batch`（仕様ファイル・`id`・指紋）も入る。

### 縮小版

`generate` は元画像の隣に `<name>.preview.jpg`（透過のある画像は `<name>.preview.webp`）を書く。長辺は既定 768 px（拡大はしない）、RGB / RGBA で保存し CMYK にはしない（Claude Code の Read が CMYK の JPEG を decode できないことがあるため）。エージェントは見た目の確認にこちらを Read する。元画像は HTML に載せる用、縮小版は目視用で、`--format`・`--compression` は元画像だけにかかる。

| 長辺（16:9） | 寸法     | 推定トークン |
| ------------ | -------- | ------------ |
| 512          | 512x288  | 209          |
| 768（既定）  | 768x432  | 448          |
| 1024         | 1024x576 | 777          |

既に縮小版があるときは、元画像と同じく `--force` が無ければ止める。

### トークン推定

`tokens_estimate` は、Claude がその画像を読んだときの視覚トークン数の推定。API は呼ばず、寸法だけから計算する（`imagegen_core/tokens.py`）。

- 式: `ceil(w/28) × ceil(h/28)`（28×28 px のパッチ 1 つで 1 トークン）
- 自動縮小: 段階ごとの上限を超える画像は、アスペクト比を保って「28 の倍数に切り上げた長辺が上限以下」かつ「トークンが上限以下」の最大寸法へ縮小されてから数えられる。公式の参照実装（長辺の二分探索・短辺は `round()`）を移植している

| 段階（`--token-tier`） | モデル                     | 長辺の上限 | トークンの上限 |
| ---------------------- | -------------------------- | ---------- | -------------- |
| `high`（既定）         | Claude 4.7 以降            | 2,576 px   | 4,784          |
| `standard`             | それ以前（Haiku 4.5 など） | 1,568 px   | 1,568          |

例: 1000x1000 → 1,296、1920x1080 → `high` で 2,691・`standard` で 1456x819 に縮小され 1,560、3840x2160 → `high` で 2576x1449 に縮小され 4,784。

Claude Code の Read も大きな画像をモデルの上限に合わせて縮小してから送る（閾値は未公開なので API と同じとみなしている）。つまり元画像を読んでも失敗はせず、上限近いトークンを黙って使う。`read_warnings` に出るのは次のとき。

- 自動縮小される（上限近いトークンを使い、細部は縮小後の解像度でしか見えない）
- 長辺が 3,000 px を超える（会話内の画像が 20 枚を超えると API に拒否されうる）、8,000 px を超える
- Claude が読めない形式（SVG・TIFF・BMP など）、CMYK、アニメーション（Read が decode に失敗しうる。GIF は先頭のフレームだけ）
- 10MB 超（API の上限）・128MB 超（Read が読めない）

出典: <https://platform.claude.com/docs/en/build-with-claude/vision> と <https://platform.claude.com/docs/en/build-with-claude/vision-coordinates>（2026-11-24 確認）。規則が変わったら `tokens.py` の `TIERS` と冒頭の定数、`tests/test_tokens.py` の期待値（公式の表の値）、この節を直す。推定値を確かめたいときは Token counting API（`messages.count_tokens`）に画像を渡して比べる（CLI からは呼ばない）。

### 参照画像とマスク（`--ref`・`--mask`）

`--ref` を付けると、OpenAI は `/v1/images/edits`（multipart。各画像を `image[]`、マスクを `mask`）、Gemini は Interactions API の `input` をテキストと画像のブロックの配列にして送る。編集（「同じ構図で夜に」）にも、画風・人物の見本（「この人物で別の場面を」）にも使う。

| 項目       | OpenAI                                                                                               | Gemini                                                             |
| ---------- | ---------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| 枚数       | 16 枚まで                                                                                            | 14 枚まで（モデルによって物体・人物の内訳が違う）                  |
| 大きさ     | 1 枚 50MB 未満                                                                                       | インラインの合計を 20MB 未満に収める                               |
| マスク     | `--mask`: 編集する場所を透明にしたアルファ付き PNG。1 枚目の `--ref` と同じ寸法。1 枚目は PNG で送る | 受けない（エラー）。「左の人物だけ消して」のようにプロンプトで指定 |
| 入力の費用 | 画像入力 $8/1M。1360x768 で約 1,000 トークン（概算）                                                 | 1 枚約 1,120 トークン × モデルの入力単価（概算）                   |

- PNG・JPEG・WebP 以外（BMP など）は変換して送る。上限を超える画像は長辺 2048 px（足りなければ半分ずつ）に縮小して送る。マスクも同じ寸法に縮小する。どれも標準エラーに出す
- 見込み費用（`--max-cost`・`--dry-run`）に参照画像の入力費用を足す。OpenAI は GPT-4o のタイル計算による概算（実測で 1360x768 が 1,032 トークン、式では 1,105）、Gemini は 1 枚 1,120 トークンと表の入力単価による概算（`models.py` の冒頭）。呼んだ後の費用は OpenAI なら `usage` の画像入力トークン、Gemini なら `usage.input_tokens_by_modality` の画像があればそれを使う
- サイドカーの `options.refs`・`options.mask` に参照画像の絶対パス、`request` に送った画像の名前とバイト数が入る（画像そのものは入れない）

### `batch`（複数枚をスタイルを揃えて作る）

YAML の仕様から、スライド 1 デッキ分などの複数枚を作る。見本は [examples/batch.example.yaml](examples/batch.example.yaml)。

```yaml
style: "Flat vector illustration, navy and coral palette, no text" # 全プロンプトの先頭に付く
style_ref: cover # この画像を先に作り、ほかの画像の --ref に渡す
defaults: # 全画像の既定
  aspect: "16:9"
  quality: medium
images:
  - id: cover
    prompt: A lighthouse on a cliff at dawn
    out: img/cover.png # 仕様ファイルからの相対パス
  - id: icon
    prompt: A lighthouse icon
    out: img/icon.png
    size: 1024x1024
    aspect: null # 既定を打ち消す
    background: transparent
    style_ref: false # 参照しない
```

| キー                                                                                                                                                      | 意味                                                                                                  |
| --------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `style`                                                                                                                                                   | 全画像のプロンプトの先頭に空行を挟んで付ける共通の指示                                                |
| `style_ref`                                                                                                                                               | この `id` の画像を先に作り、ほかの画像の 1 枚目の参照画像にする。画像側で `style_ref: false` なら外す |
| `defaults`                                                                                                                                                | 下の画像ごとのオプションの既定。`null` で打ち消せる                                                   |
| `images[].id`・`prompt`・`out`                                                                                                                            | 必須。`id` は英数字と `_ . -`。`out` の拡張子から形式を決める                                         |
| `provider`・`model`・`size`・`aspect`・`resolution`・`quality`・`format`・`compression`・`background`・`fit`・`pad_color`・`params`（マッピング）・`refs` | `generate` の同名オプション。`refs` は上書き、`params` はキーごとに合成                               |
| `images[].mask`                                                                                                                                           | `--mask` と同じ（OpenAI のみ）                                                                        |

- 再生成の規則: `out` があり、そのサイドカーの `batch.fingerprint`（送るプロンプト・プロバイダ・モデル・オプション・参照画像とマスクの中身のハッシュ。`style_ref` の画像はその指紋）が同じ画像はスキップする。仕様のプロンプトや参照画像を変えると、その画像（`style_ref` なら参照しているすべて）だけを作り直す
- `--only ID`（複数可）はその画像だけを作り直し、ほかはスキップする。`--force` は全部作り直す
- `out` に、この仕様が作ったのではないファイル（`batch` のサイドカーが無い）があれば、`--force` が無ければ 1 枚も呼ばずに止める
- `style_ref` の画像を先に 1 枚作り、残りを `--concurrency`（既定 3、最大 8）並列で作る。1 枚の失敗では止めず、`style_ref` が失敗したら参照する画像は作らない。失敗があれば終了コード 1
- OpenAI では `style_ref` も `/v1/images/edits` で送るので、画風だけでなく構図もほぼそのまま引き継ぐ（実測: 表紙の灯台・崖がそのまま残り、船と港が足された）。構図を変えたい画像は `style_ref: false` にして `style` の文で揃えるか、プロンプトで「構図は変える」と明示する
- `--max-cost` は生成する画像の見込みの合計に効く。超えたら 1 枚も呼ばない
- `--dry-run` は API もキーも使わずに、画像ごとの予定（`status: planned`・`reason`・`estimate_usd`・`refs`・推定トークン）と合計を出す
- `-n` は無い（1 項目 1 枚）。`--no-sidecar` にすると次回のスキップ判定ができない

標準出力は画像ごとに 1 行の JSON（`id`・`status`（`generated`・`skipped`・`failed`・`planned`）・`reason`・`error` と、`generate` と同じ項目。スキップした画像はサイドカーから寸法・推定トークン・縮小版を写す）を、終わった順に出す。最後に合計の 1 行を出す。

```json
{
  "summary": true,
  "images": 5,
  "generated": 2,
  "skipped": 3,
  "failed": 0,
  "cost_usd": 0.1052,
  "tokens_estimate_total": 6857,
  "preview_tokens_estimate_total": 2576
}
```

`preview_tokens_estimate_total` は、縮小版を全部 Read したときのトークン量の目安。

### `--fit`（寸法の合わせ込み）

主に Gemini の固定寸法（16:9 の 2K は 2752x1536 など）を `--size` に揃えるのに使う。OpenAI は `--size` どおりに作るので、普通は何もしない。

- `crop`: 覆うように拡縮して中央で切る（Pillow の `ImageOps.fit`）
- `pad`: 収まるように拡縮し、余白を `--pad-color` で埋める（`ImageOps.pad`）。透明の余白は png / webp だけ
- `none`（既定）: モデルの出力のまま。Gemini で寸法が違うと、`--fit` の付け方を標準エラーで案内する

### `inspect`

既存の画像（スクリーンショット・手元の素材・前に作った画像）を Read する前に、寸法・バイト数・形式・推定トークン・`read_warnings` を 1 ファイル 1 行の JSON で出す。`--preview` で `generate` と同じ縮小版を書く（`--preview-size`、既存なら `--force`）。生成しないのでキーも設定も読まない（`--token-tier` と `--preview-size` は設定ではなく既定値 `high`・768 を使う）。読めないファイルは `error` を入れた行を出して続け、終了コードを 1 にする。

### 費用

- 呼ぶ前の見込み: OpenAI は 1024x1024 の品質ごとの出力トークン数（下の表）を画素数で比例させ、$30/1M を掛ける（実測では 2.5 flare の low・1360x768 が 110 トークンで、比例の見込み 196 より少ない。見込みは多めに出る）。`auto` は `high` として見込む。Gemini は段階ごとの出力トークン数 × モデルの単価
- 呼んだ後の費用: OpenAI は応答の `usage`（テキスト入力 $5/1M・画像入力 $8/1M・画像出力 $30/1M）。Gemini は `usage.output_tokens_by_modality` の画像トークン × 単価。思考のトークン（`total_thought_tokens`。実測で 1K 1 枚あたり約 700）とテキストのトークンは単価を確認できていないので含めない。実際の請求はこれより多くなりうる。使用量が無ければ見込みと同じ表で出し、`cost_basis` を `table` にする
- 2.6 系は low / medium の出力トークンが 2.5 の 3〜4 倍。安い下書きは 2.5 の low

## 設定

上ほど優先。キー単位で判定する（`maintenance/docs/tool-conventions.md` のレイヤー設定）。

1. 環境変数
2. プロジェクト設定 `.imagegen.toml`（cwd から git ルートまで遡り、近いものが勝つ）
3. グローバル設定 `~/.config/imagegen/config.toml`（`$IMAGEGEN_CONFIG_HOME`、`$XDG_CONFIG_HOME/imagegen` で変えられる）
4. 既定値

| キー             | 環境変数                | 既定                      |
| ---------------- | ----------------------- | ------------------------- |
| `openai_api_key` | `OPENAI_API_KEY`        | （OpenAI を使うとき必須） |
| `gemini_api_key` | `GEMINI_API_KEY`        | （Gemini を使うとき必須） |
| `provider`       | `IMAGEGEN_PROVIDER`     | `openai`                  |
| `openai_model`   | `IMAGEGEN_OPENAI_MODEL` | `gpt-image-2.5-flare`     |
| `gemini_model`   | `IMAGEGEN_GEMINI_MODEL` | `gemini-nano-banana-2.1`  |
| `quality`        | `IMAGEGEN_QUALITY`      | `medium`                  |
| `output_dir`     | `IMAGEGEN_OUTPUT_DIR`   | `temp/imagegen`           |
| `max_cost`       | `IMAGEGEN_MAX_COST`     | （上限なし）              |
| `preview_size`   | `IMAGEGEN_PREVIEW_SIZE` | `768`                     |
| `token_tier`     | `IMAGEGEN_TOKEN_TIER`   | `high`                    |

- キーは環境変数かグローバル設定からだけ読む。プロジェクト設定にキーがあればエラーで止める
- `output_dir` の相対パスは、プロジェクト設定に書いたならそのファイルのディレクトリ基準、それ以外は git ルート基準
- 値はすべて TOML の文字列。未知のキーはエラー

## 終了コード

0 成功・1 設定 / API / ファイルのエラー（既存ファイル、費用の上限超え、`inspect` で読めないファイル、`batch` で 1 枚でも失敗を含む）・2 引数の誤り（プロバイダが対応しない指定、`batch` の仕様の誤りを含む）。

## モデル表の更新

モデル・寸法・単価は `imagegen_core/models.py` の表にまとめてあり、冒頭に出典 URL と確認日がある。プロバイダがモデルや料金を変えたら、アダプターではなくこの表を直す。

- OpenAI の品質ごとのトークン数は、公式ガイドの計算機の値を第三者の記事で確認したもの。`gpt-image-2` は 2.5 の値で代用した概算
- Nano Banana 2.1 の 4K のトークン数は、生成ガイド（2520）と料金ページ（3780）で食い違うので、料金ページの値を使っている
- `gemini-3.1-flash-lite-image` は料金を確認できなかったので表に入れていない

## テスト

```bash
uv run pytest tools/llm/imagegen
```

HTTP は `httpx.MockTransport` でモックしている。実際の API は呼ばない。

## 既知の課題

- `batch` で `skipped` になった画像の `preview` はサイドカーから写すので、画像のフォルダを移すと古い場所の縮小版を指す。`path` から求め直すのがよい
- `style` を画像ごとに外す指定（`style: false` など）が無い
