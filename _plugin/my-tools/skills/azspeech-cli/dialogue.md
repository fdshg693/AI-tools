# 声の選び方と台本の書き方

台本の形式（キー・値の書き方）の正本は `azspeech --ai-help`。足りなければ見本の `tools/azspeech/examples/dialogue.example.yaml` を読む。ここには「どの声を選び、どう書けば自然に聞こえるか」だけを書く。

## 声の選び方

### 候補を出す

```bash
azspeech voices --locale ja-JP                 # 表（名前・性別・種類・スタイル）
azspeech voices --locale ja-JP --json          # VoiceTag（性格・用途）と WordsPerMinute も見られる
azspeech voices --locale ja-JP --with-styles   # スタイルを持つ声だけ
```

`--json` の `VoiceTag.VoicePersonalities`（声の性格）と `VoiceTag.TailoredScenarios`（向いている用途）が、話者に合う声を選ぶ手がかりになる。タグが無い声もある。

### ja-JP の声（2026-11-23 に `southeastasia` で取得した一覧）

声は増減するので、迷ったら上のコマンドで最新を確かめる。

| 声                                  | 性別 | 種類            | 性格（VoicePersonalities） | 用途（TailoredScenarios） | スタイル                              |
| ----------------------------------- | ---- | --------------- | -------------------------- | ------------------------- | ------------------------------------- |
| `ja-JP-NanamiNeural`                | 女   | 標準            | Bright, Cheerful           | Narration, News           | `chat`・`cheerful`・`customerservice` |
| `ja-JP-AoiNeural`                   | 女   | 標準            | Curious, Cheerful          | Audiobook, Narration      | -                                     |
| `ja-JP-MayuNeural`                  | 女   | 標準            | Animated, Bright           | Assistant, Narration      | -                                     |
| `ja-JP-ShioriNeural`                | 女   | 標準            | （タグ無し）               | （タグ無し）              | -                                     |
| `ja-JP-KeitaNeural`                 | 男   | 標準            | Casual, Engaging           | Chat, Narration           | -                                     |
| `ja-JP-DaichiNeural`                | 男   | 標準            | （タグ無し）               | （タグ無し）              | -                                     |
| `ja-JP-NaokiNeural`                 | 男   | 標準            | （タグ無し）               | （タグ無し）              | -                                     |
| `ja-JP-MasaruMultilingualNeural`    | 男   | 標準（Preview） | Bright, Warm               | Chat, Audiobooks          | -                                     |
| `ja-JP-Nanami:DragonHDLatestNeural` | 女   | HD              | （タグ無し）               | （タグ無し）              | 指定不可（文脈から自動）              |
| `ja-JP-Masaru:DragonHDLatestNeural` | 男   | HD              | Bright, Warm               | Chat, Audiobooks          | 指定不可（文脈から自動）              |

### 選ぶときの決まり

- **話者ごとに違う声にする**。同じ声を 2 人に使うと聞き分けられない。男女を混ぜると聞き分けやすい。
- **性別と性格で選ぶ**。台本に年齢・性格の指定があれば `VoicePersonalities` で寄せる（明るい・元気 → Mayu・Aoi・Nanami、くだけた男性 → Keita）。タグに無い性格を声に決めつけない。
- **落ち着いた・丁寧な人物**は、明るいタグの付いた声を避け、タグの無い声（女性 Shiori、男性 Daichi・Naoki）か、`ja-JP-NanamiNeural` に `style: customerservice` を付けたものから選ぶ。どれが合うかは聞かないと分からないので、選んだ理由をユーザーに伝えて作り直しを受け付ける。
- **子ども・少年少女の声は ja-JP に無い**。大人の声を若く聞かせる: 女性の声（Mayu・Aoi）が最も近い。少年は Keita に `pitch: "+8%"`〜`"+12%"` と `rate: "+10%"` を付ける。`pitch` を `+15%` より上げると不自然になりやすい。子どもらしさはセリフの言い回し（短い文・「〜なの？」「すごい！」）でも出す。ユーザーには「子どもの声は無いので大人の声を調整した」と伝える。
- **スタイルで感情を付けたいなら `ja-JP-NanamiNeural`**。ja-JP でスタイルを持つのはこの声だけ（`cheerful` 明るい、`chat` くだけた会話、`customerservice` 丁寧な応対）。ほかの声に `style` を書くとエラー。ほかの声の感情は、セリフの言い回しと `rate`・`pitch` で表す。
- **標準の声を既定にする**。HD 音声は自然だが単価が高く、`style`・`rate`・`pitch` を受け付けない。ユーザーが音質を求めたときだけ使う。
- **Preview の声（`MasaruMultilingualNeural`）は既定では避ける**。多言語の声は入力の言語を自動判定するので、英単語が多いと英語の発音に寄ることがある。
- **割り当ては確認を待たずに進めてよい**（短い台本の合成は安い）。ユーザーの指定があればそれに従う。合成後の報告で割り当てと理由を一覧で示し（例: 「司会 = Nanami（cheerful）、ゲスト = Keita」）、変えたい声を聞く。台本が長い（目安 5 分以上）ときだけ、合成の前に割り当てを示して確認を取る。試聴用に声ごとの短い合成を作るのは、ユーザーが声を比べたいと言ったときだけ。

## 台本の書き方

### セリフ

- **句読点で息継ぎを作る**。読点（、）で短い間、句点（。）で文の区切りの間が入る。1 文が長いと一息で読まれて不自然なので、40 字前後で句点を打つ。
- **感嘆符・疑問符を使う**。「？」で語尾が上がり、「！」で勢いが付く。疑問文には必ず「？」を付ける。
- **ためらい・余韻は「……」や「、」で表す**（例: 「うーん、……そうですね」）。「……」は文の中の短い間（読点より少し長い程度）で、長さは決められない。行と行の間にはっきりした間を入れたいときは、行の `pause` を使う。
- **読み間違えやすい語だけかなで書く**。かなにするのは、固有名詞（人名・地名・商品名）、難読漢字、文脈で読みが割れる語（「行った」いった／おこなった、「方」かた／ほう、「人気」にんき／ひとけ）、英字略語（「AWS」→「エーダブリューエス」）、読み方が揺れる数字・単位。「今日」「日光」のような普通の語は漢字のままでよい（かなを増やすと、かえって区切りやアクセントが崩れる）。迷ったら漢字のまま合成し、ユーザーから読み間違いの指摘があった語だけかなに直す。
- 括弧書きの補足・ト書き（「（笑）」「（小声で）」）はそのまま読み上げられるので書かない。感情は言い回しと下の設定で表す。
- 記号の `&`・`<` はそのまま書いてよい（CLI がエスケープする）。SSML のタグは書かない（文字として読まれる）。

### 間合いと速さ

- `pause` は**その行の前**に入る間（1 行目の前には入らない）。`defaults.pause` は全行の既定で、行に書いた `pause` がそれを上書きする。
- `defaults.pause` は 200〜400ms が会話らしい。掛け合いの速い場面は 150ms 前後、間を取りたい行（話題が変わる・考え込む・オチの前）だけ行の `pause` を 600ms〜1.5s にする。
- `rate` は ±5〜15% の範囲で使う。それより大きいと不自然になりやすい。早口の人物は `+10%`、ゆっくり話す人物は `-10%`、強調や考え込むセリフだけ行で `-10%` にする。
- `pitch` は人物の描き分けにだけ控えめに使う（`+5%`・`-5%` 程度）。同じ声を別人物にするためには使わない（別の声を選ぶ）。
- `style_degree` はスタイルの強さ（既定 1）。`cheerful` が強すぎるなら `0.6` 前後、より強くなら `1.5` 前後。

### 構成

- 冒頭で話者が名乗る・呼びかけると、聞き手が声と人物を結び付けやすい。
- 1 人が長く話し続ける場面は、段落ごとに行を分ける（同じ話者・同じ話し方の行は 1 つの `<voice>` にまとまり、間に `pause` が入る）。
- 台本ができたら `azspeech dialogue <台本> --dry-run` で、行数・長さ・課金文字数の概算を確かめてから合成する。

## 見本

```yaml
cast:
  ナビ: { voice: ja-JP-NanamiNeural, style: cheerful, style_degree: 0.8 }
  タロウ: { voice: ja-JP-KeitaNeural, rate: "+5%" }
defaults:
  pause: 300ms
lines:
  - ナビ: こんにちは、ナビです！今日は、天気の話をしましょう。
  - タロウ: タロウです。明日は、雨がふるみたいですね。
  - ナビ: そうなんです。かさを、わすれないでくださいね。
    style: chat
  - タロウ: うーん、……おりたたみがさ、どこにしまったかな。
    pause: 700ms
    rate: "-10%"
```

より長い見本は `tools/azspeech/examples/dialogue.example.yaml`。
