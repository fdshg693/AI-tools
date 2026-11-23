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

imagegen inspect shot.png slides/img/*.png        # 既存の画像の寸法・推定トークン（キー不要）
imagegen inspect shot.png --preview               # 縮小版 shot.preview.jpg も作る

imagegen models            # 使えるモデル・指定できる値・概算単価
imagegen models --json
imagegen config
imagegen --ai-help         # エージェント向けに全サブコマンドの使い方と注意点
imagegen --version
```

| サブコマンド | 内容                                                                                         |
| ------------ | -------------------------------------------------------------------------------------------- |
| `generate`   | プロンプト（引数、省略か `-` で標準入力、`--prompt-file`）から画像を作る                     |
| `inspect`    | 既存の画像の寸法・バイト数・推定トークン・`read_warnings`。`--preview` で縮小版も作る        |
| `models`     | モデルごとの品質・アスペクト比・段階・形式・透過・最大枚数と概算単価。`--provider`・`--json` |
| `config`     | cwd・git ルート・読み込んだ設定ファイル（優先順）・各設定値とその出どころ                    |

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

サイドカー `<name>.json` には、上の内容に加えて `prompt`・`options`（品質・寸法・背景・圧縮率・`--fit`・余白の色・枚数・`--param`）・`request`（API に送った本文。プロンプトを除く）・`revised_prompt`・`model_text`（Gemini が返したテキスト）・`usage`（API の使用量そのまま）・`cost_basis`・`created_at`・`imagegen_version` が入る。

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

### `--fit`（寸法の合わせ込み）

主に Gemini の固定寸法（16:9 の 2K は 2752x1536 など）を `--size` に揃えるのに使う。OpenAI は `--size` どおりに作るので、普通は何もしない。

- `crop`: 覆うように拡縮して中央で切る（Pillow の `ImageOps.fit`）
- `pad`: 収まるように拡縮し、余白を `--pad-color` で埋める（`ImageOps.pad`）。透明の余白は png / webp だけ
- `none`（既定）: モデルの出力のまま。Gemini で寸法が違うと、`--fit` の付け方を標準エラーで案内する

### `inspect`

既存の画像（スクリーンショット・手元の素材・前に作った画像）を Read する前に、寸法・バイト数・形式・推定トークン・`read_warnings` を 1 ファイル 1 行の JSON で出す。`--preview` で `generate` と同じ縮小版を書く（`--preview-size`、既存なら `--force`）。生成しないのでキーも設定も読まない（`--token-tier` と `--preview-size` は設定ではなく既定値 `high`・768 を使う）。読めないファイルは `error` を入れた行を出して続け、終了コードを 1 にする。

### 費用

- 呼ぶ前の見込み: OpenAI は 1024x1024 の品質ごとの出力トークン数（下の表）を画素数で比例させ、$30/1M を掛ける。`auto` は `high` として見込む。Gemini は段階ごとの出力トークン数 × モデルの単価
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

0 成功・1 設定 / API / ファイルのエラー（既存ファイル、費用の上限超え、`inspect` で読めないファイルを含む）・2 引数の誤り（プロバイダが対応しない指定を含む）。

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
