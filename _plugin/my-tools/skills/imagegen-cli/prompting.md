# 資料・スライド向けのプロンプトと寸法

SKILL.md の「作り方の手順」の詳細。

## 寸法の選び方

HTML 上の表示サイズの 1〜2 倍の画素で作る。大きすぎると費用もファイルも重くなる。

| 置き方                     | 指定                                               | 寸法（OpenAI）             |
| -------------------------- | -------------------------------------------------- | -------------------------- |
| スライド全面の背景・表紙   | `--aspect 16:9 --resolution 1K`（大画面なら `2K`） | 1360x768 / 2K は 2720x1536 |
| スライドの半分（2 カラム） | `--aspect 4:3` か `--aspect 1:1`                   | 1168x880 / 1024x1024       |
| 横長の帯（章の区切り）     | `--size 1536x512`（比は 3:1 まで）                 | 1536x512                   |
| アイコン・図の部品         | `--size 1024x1024 --background transparent`        | 1024x1024                  |
| 縦長の資料（A4 の挿絵）    | `--aspect 3:4` か `--aspect 2:3`                   | 880x1168 / 832x1248        |

- OpenAI は `WxH` をそのまま作る（16 の倍数・比 1:3〜3:1）。Gemini はアスペクト比 × 段階の固定寸法なので、決まった寸法が要るなら `--size` と `--fit crop` を付ける。
- 小さく表示するアイコンを大きく作る必要は無い。1024x1024 で足りる。
- 形式: 写真調・背景は `.jpg` か `.webp`（`--compression 80` 前後）、透過が要るものだけ `.png`。

## プロンプトの書き方

英語で書く。次の順に並べると、画風と構図が安定する。

1. **画風**: `Flat vector illustration`・`Isometric 3D render`・`Soft watercolor`・`Minimal line art` など
2. **主題**: 何が・どこで・何をしているか。1 枚に 1 つの主題
3. **構図と余白**: `subject on the right third, empty space on the left for a heading`・`centered, plenty of margin`
4. **配色**: `navy (#1f2a44) and coral (#ff6f59) on an off-white background`。デッキの CSS の色に合わせる
5. **禁止**: `no text, no letters, no numbers, no logos, no watermark`

```text
Flat vector illustration, soft grain texture. A small boat following a lighthouse beam
into a quiet harbor at dusk. Subject on the right third, calm empty sky on the left
for a heading. Navy (#1f2a44) and coral (#ff6f59) on an off-white background.
No text, no letters, no numbers, no logos.
```

- **文字を描かせない。** 画像生成モデルの文字は崩れやすく、直すたびに費用がかかる。見出し・ラベル・グラフの数値は HTML で書く。図解が要るなら、部品のアイコンだけを作って HTML / SVG で組む。
- **抽象的な概念は具体物に置き換える。** 「信頼性」なら「嵐の中で灯り続ける灯台」のように、絵にできる場面にする。
- **人物は抽象化する。** `abstract people, faceless, simple shapes` にすると、手や顔の崩れが目立たず、実在の人物にも似ない。
- **透過のアイコン**: `single icon, centered, simple shapes, no background` と `--background transparent`（OpenAI の png / webp）。影や地面を描かせない。
- **実在の人物・ブランド・他人の作品の画風**を指定しない。拒否されるか、権利上の問題になる。

## 画風を揃える

1 デッキ分は `batch` で作り、次の 2 つで揃える。

- **`style`**: 画風・配色・余白・禁止事項を 1 か所に書く。全画像のプロンプトの先頭に付くので、各画像の `prompt` には主題と構図だけを書く。画像ごとには外せないので、背景色を書くなら透過のアイコンは別の仕様か `generate` で作る。
- **`style_ref`**: 1 枚目を作ってから、ほかの画像の参照画像にする。配色やタッチがよく揃う。ただし OpenAI では構図までほぼ引き継ぐ（同じ崖と灯台が全部の画像に出る）。参照する画像のプロンプトには必ず `Different scene and composition from the reference; keep only the style and palette.` を書く。それでも似るなら `style_ref: false` にする。

### `style` の例

```yaml
# フラットなビジネス資料
style: >-
  Flat vector illustration, clean geometric shapes, navy (#1f2a44) and coral (#ff6f59)
  on an off-white background, generous empty space, no text, no letters, no logos.

# 技術スライド（アイソメトリック）
style: >-
  Isometric 3D illustration, soft lighting, pastel blue and teal palette on a white
  background, simple low-detail objects, no text, no labels, no logos.

# やわらかい読み物
style: >-
  Soft watercolor illustration, light paper texture, muted warm palette, airy composition
  with lots of white space, no text, no letters.
```

## batch の仕様の見本

HTML と同じフォルダに置く（`out` が仕様ファイルからの相対パスになり、そのまま `<img src>` に使える）。

```yaml
style: >-
  Flat vector illustration, soft grain texture, navy (#1f2a44) and coral (#ff6f59)
  palette on an off-white background, generous empty space, no text, no letters, no logos.
style_ref: cover

defaults:
  aspect: "16:9"
  resolution: 1K
  quality: medium

images:
  - id: cover
    prompt: A lighthouse on a rocky cliff at dawn. Subject on the right third, empty sky on the left.
    out: img/cover.png

  - id: problem
    prompt: A small boat lost in thick fog, faint rocks ahead. Different scene and composition from the reference; keep only the style and palette.
    out: img/problem.jpg
    compression: 85
```

```bash
imagegen batch slides/images.yaml --dry-run      # 枚数・見込み費用・縮小版のトークンの合計
imagegen batch slides/images.yaml --max-cost 1   # 生成（見込みが $1 を超えたら呼ばない）
imagegen batch slides/images.yaml --only problem # 1 枚だけ作り直す

# 透過のアイコンは style の背景色が付かないよう、仕様の外で作る
imagegen generate "Flat vector icon of a lighthouse with a coral beam, navy (#1f2a44) and coral (#ff6f59), centered, simple shapes, thick outline, no background, no text" \
  --size 1024x1024 --background transparent -o slides/img/icon-beam.png
```

- 下書きは `defaults.quality: low` で全体を作り、構図が決まってから `medium` / `high` に上げて作り直す（品質を変えると指紋が変わり、全部が作り直される）。
- Gemini で作るなら `defaults` に `model: gemini-nano-banana-2.1` を書き、`quality` と `background: transparent` は外す（透過のアイコンは OpenAI で作る。モデルの一覧は `imagegen models`）。
