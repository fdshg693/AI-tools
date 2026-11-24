---
name: imagegen-cli
description: Generates illustrations, hero images and transparent icons for HTML slides and documents with this project's `imagegen` CLI (OpenAI Image API / Gemini), and covers how to look at generated or existing images without spending thousands of tokens per Read. Includes choosing size and provider, prompts that keep a deck in one style, multi-image decks with `imagegen batch`, cost limits, edits with reference images, and embedding in HTML. Use when asked to add images, illustrations or icons to slides, an HTML page or a document, to generate, regenerate or edit an image, or before reading a large image file or screenshot.

# 前提条件: `imagegen` コマンドが PATH 上にインストール済み（`uv tool install --editable tools/llm/imagegen`）で、
# 使うプロバイダのキー（OPENAI_API_KEY か GEMINI_API_KEY のどちらか一方でよい）が環境変数か
# グローバル設定 ~/.config/imagegen/config.toml にあること。このスキルはインストール・キー設定を一切行わない。
# `imagegen inspect` だけはキー無しで動く。
# フラグの表はこのスキルに転記しない。正本は `imagegen --ai-help`（下で動的に埋め込む）
# SKILL.md は薄いエントリ。読み方の規則の要点は必ずここに置き、詳細は reading-images.md、プロンプトは prompting.md
# このスキルの設計意図は同階層の README.md 参照（人間のメンテナ向け）
meta:
  tag: []
  requires_repo_tools: imagegen
  requires_env: OPENAI_API_KEY, GEMINI_API_KEY
  dependencies: httpx, Pillow, PyYAML
  requires_install: uv tool install --editable tools/llm/imagegen
  requires_hooks: none
  requires_skills: none
  status: experimental
  description: no description
  version: 1.0.0
---

# imagegen で資料・スライドの画像を作り、安く確かめる

## エントリポイント: `imagegen` コマンド

サブコマンド・フラグ・出力の JSON・`batch` の仕様の正本は次の出力。フラグの表はこのスキルに書かない。

```!
imagegen --ai-help
```

`imagegen` が見つからない、またはキーが無いというエラーが出たら、このスキルでは対処しない（インストールやキー設定を試みない）。ユーザーに、`imagegen` のインストールと `OPENAI_API_KEY` か `GEMINI_API_KEY` の設定が必要なことを伝える（手順は `imagegen` の README にある）。設定の状態は `imagegen config` で確認できる（キーの値は出ない）。

## 読み方の規則（必ず守る）

画像は Read しても失敗しない。大きな画像は黙って縮小され、1 枚で最大 4,784 トークンを使う。だから次を守る。

1. **元画像を Read しない。** 何を作ったか・寸法・費用は、標準出力の JSON とサイドカー `<name>.json` で判断する。
2. **見た目を確かめるときは縮小版だけを読む。** `<name>.preview.jpg`（透過があれば `.preview.webp`）を読む。既定の長辺は 768 px で、16:9 なら約 450 トークン。JSON の `preview_tokens_estimate` で量を見てから読む。
3. **読む前に `read_warnings` を見る。** JSON に `read_warnings` があれば、内容を理解してから読むかどうか決める。
4. **既存の画像は、先に `imagegen inspect <file>` で確かめる。** スクリーンショットや手元の素材も含む。長辺が 768 px を超えるなら `inspect --preview` で縮小版を作って、そちらを読む。キーは要らない。
5. **3 枚以上の確認、画像どうしの比較（画風が揃っているか）、細部の確認は、新規のサブエージェントに任せる。** 返させるのは言葉での評価だけにする。fork（親の会話を引き継ぐ種類）は使わない。fork は親が読んだ画像も引き継ぐので、節約にならない。依頼文の型は [reading-images.md](reading-images.md) にある。
6. **1 セッションで読む画像の枚数を抑える。** 会話内の画像が 20 枚を超えると、長辺 3,000 px 超の画像が拒否される。読んだ画像は毎ターン送り直される。自分で読むのは、1〜2 枚の縮小版で全体の印象（構図・配色）を見るときだけにする。

元画像を読んでよいのは、縮小版では判断できない細部（小さな文字・細い線・透過の境目）を確かめるときのサブエージェントだけ。自分では読まない。

## 作り方の手順

1. **レイアウトから寸法を決める。** HTML 上の表示サイズを先に決め、それに合わせて作る。目安は [prompting.md](prompting.md) の「寸法の選び方」。
   - 全面の背景・表紙: `--aspect 16:9`（スライドなら 1K〜2K）
   - 2 カラムの片側: `--aspect 4:3` か `1:1`
   - アイコン: `--size 1024x1024 --background transparent`（透過は OpenAI だけ）
2. **プロバイダを決める。** 迷ったら既定の OpenAI を使う。
   - OpenAI（既定）: 透過背景・`WxH` の自由指定・圧縮率・マスク編集が要るとき
   - Gemini（`--model gemini-...`）: 参照画像を多く使って人物・物体を揃えたいとき、1K を安く量産したいとき。出力には SynthID の透かしが入る。透過と品質の指定は使えない
3. **プロンプトを書く。** 画像に文字を描かせない。見出し・ラベル・数字は HTML 側で書く。文字の載る側に余白を残す。書き方は [prompting.md](prompting.md)。
4. **費用を見てから作る。**
   - 1 枚なら `imagegen generate "<prompt>" -o <path> --dry-run` で出力先と見込み費用を確かめる
   - 2 枚以上（1 デッキ分など）は `batch` の仕様 YAML を書き、まず `imagegen batch <spec.yaml> --dry-run` を実行する。枚数・見込み費用の合計・縮小版のトークンの合計を見る
   - 見込みが大きいとき（目安: 合計 $1 超）は、ユーザーに伝えてから作る。`--max-cost` を付けると、上限を超えたときに呼ばずに止まる
   - 下書きは `--quality low`、決まったら `medium` / `high` で作り直す
5. **生成する。** `-o` に、HTML から相対パスで参照する場所を指定する（例: `slides/img/cover.png`）。既存ファイルは `--force` が無ければ上書きされない。
6. **結果を判断する。** 標準出力の JSON（`path`・寸法・`cost_usd`・`tokens_estimate`・`preview`）で判断する。見た目の確認は上の「読み方の規則」に従う。
7. **直す。** 1 枚だけ直すなら、`batch` の仕様のプロンプトを直して `--only <id>` で作り直す。`batch` は変わっていない画像をスキップする。構図を保って一部だけ変えるなら `generate --ref <元画像> "<変える内容>"` を使う（場所の指定は OpenAI の `--mask`、Gemini はプロンプトで指定）。
8. **HTML に載せる。** 載せるのは元画像。縮小版は載せない。
   - `<img src="img/cover.png" width="1536" height="864" alt="…">`。`src` は HTML からの相対パス。`width` と `height` は JSON の値を使う（レイアウトのずれを防ぐ）。`alt` は画像の役割を 1 文で書く。
   - 背景に敷くなら CSS の `background-image` と `background-size: cover`
   - サイズを抑えたいときは `.jpg` / `.webp` と `--compression 80` 前後。透過が要るときだけ `.png`
9. **ユーザーに伝える。** 作った画像のパス、合計の費用（`cost_usd` の和）、確認した方法（縮小版を読んだ・サブエージェントに確認させた）を伝える。仕上がりの最終判断はユーザーに頼む。

## 1 デッキ分を揃えて作る（`batch`）

- 共通の `style`（画風・配色・「no text」）を仕様の先頭に書く。全プロンプトの先頭に付く。
- `style_ref: <id>` で、1 枚目を作ってからほかの画像の参照画像にする。OpenAI では構図までほぼ引き継ぐ。参照する画像のプロンプトには、構図を変えることを必ず書く（`Different scene and composition from the reference`）。それでも似せたくない画像は `style_ref: false` にして、`style` の文だけで揃える。
- `style` は画像ごとに外せない。背景色を `style` に書いたら、透過のアイコンは同じ仕様に入れず、別の仕様か `generate` で作る。
- 仕様の見本と `style` の例は [prompting.md](prompting.md) の「batch の仕様の見本」にある。仕様ファイルは HTML と同じフォルダに置くと、`out` がそのまま `<img src>` に使える。

## エラーのとき

- 終了コード 2 は引数の誤り（プロバイダが対応しない指定を含む）、1 は設定・API・ファイルの誤り（既存ファイル、費用の上限超え、`batch` で 1 枚でも失敗）。メッセージは標準エラーに出る。
- 「Gemini で透過」「Gemini で `--quality`」はエラーになる。透過は OpenAI の png / webp で作る。
- `batch` が「この仕様で作っていないファイルがある」で止まったら、上書きしてよいかユーザーに確かめてから `--force` を付ける。
- 安全性のフィルターで拒否されたら、プロンプトの表現を変える。`--param moderation=low`（OpenAI）は、ユーザーが求めたときだけ使う。
