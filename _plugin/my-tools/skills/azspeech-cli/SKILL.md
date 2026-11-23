---
name: azspeech-cli
description: Turns text or multi-speaker dialogue into an mp3/wav audio file with this project's `azspeech` CLI (Azure AI Speech text-to-speech). Covers choosing between `say` (one speaker, text or SSML) and `dialogue` (a YAML script that assigns a voice, style and speed to each speaker), picking Japanese voices from `azspeech voices`, writing scripts that sound natural, checking cost and length with `--dry-run` before synthesizing, and handling the output path. Use when asked to read text aloud, make narration, or produce a conversation/podcast-style audio file.

# 前提条件: `azspeech` コマンドが PATH 上にインストール済み（`uv tool install --editable tools/azspeech`）で、
# Azure Speech のキーとリージョンが環境変数（AZURE_SPEECH_KEY・AZURE_SPEECH_REGION）か
# グローバル設定 ~/.config/azspeech/config.toml にあること。このスキルはインストール・リソース作成・キー設定を一切行わない。
# 出力先は AZSPEECH_OUTPUT_DIR かプロジェクト設定 .azspeech.toml の output_dir で変えられる（既定は git ルート基準の temp/azspeech）
# フラグの表はこのスキルに転記しない。正本は `azspeech --ai-help`（下で動的に埋め込む）
# SKILL.md は薄いエントリ。台本の書き方と声の選び方は同階層の dialogue.md
# このスキルの設計意図は同階層の README.md 参照（人間のメンテナ向け）
meta:
  tag: []
  requires_repo_tools: azspeech
  requires_env: AZURE_SPEECH_KEY, AZURE_SPEECH_REGION, AZSPEECH_OUTPUT_DIR
  dependencies: httpx, PyYAML
  requires_install: uv tool install --editable tools/azspeech
  requires_hooks: none
  requires_skills: none
  status: experimental
  description: no description
  version: 1.0.1
---

# azspeech でテキスト・対話を音声ファイルにする

## エントリポイント: `azspeech` コマンド

サブコマンド・フラグ・台本の形式・出力の正本は次の出力。フラグの表はこのスキルに書かない。

```!
azspeech --ai-help
```

`azspeech` が見つからない、またはキー・リージョンが無いというエラーが出たら、このスキルでは対処しない（インストールやキー設定を試みない）。ユーザーに、`azspeech` のインストールとキー・リージョンの設定が必要なことを伝える（手順は `azspeech` の README にある）。設定の状態は `azspeech config` で確認できる（キーの値は出ない）。キーを画面に出すコマンド（`az cognitiveservices account keys list` など）は実行しない。

## どれを使うか

```text
話者は 1 人か？
  Yes → 細かい制御（読み方の指定・強調・部分ごとの声の切り替え）が要るか？
          No  → azspeech say "<テキスト>"（長文は標準入力か、ファイルを cat して渡す）
          Yes → SSML ファイルを書いて azspeech say --ssml <file>
  No  → 台本 YAML を書いて azspeech dialogue <台本.yaml>（SSML は書かない）
```

迷ったら、2 人以上なら `dialogue`、1 人なら `say`。複数話者を `say --ssml` で書くのは、`dialogue` で表せない制御が要るときだけ。

## 手順

1. **声を決める** — 話者ごとに `azspeech voices --locale ja-JP` から選ぶ。性別・性格・用途の手がかりと選び方は [dialogue.md](dialogue.md) の「声の選び方」。声の名前は推測で書かず、一覧にある `ShortName` を使う。
2. **原稿を書く** — 1 人なら本文、2 人以上なら台本 YAML。自然に聞こえる書き方は [dialogue.md](dialogue.md) の「台本の書き方」。台本は `temp/` など gitignore された場所に置く（ユーザーが置き場所を指定したらそこ）。
3. **合成前に確かめる** — `dialogue` は `--dry-run`、`say` は `--print-ssml`。API を呼ばずに、SSML・リクエスト数・長さ・課金文字数の概算が出る。声やスタイルの誤りもここで分かる（`dialogue --dry-run` はキーがあれば声の一覧と照合し、誤りがあればエラーで止まる。照合したことの表示は無いので、エラーが出なければ通ったと見てよい）。
4. **合成する** — `-o` を省くと `temp/azspeech/` に日時付きの名前で書く。ユーザーが置き場所や名前を指定したら `-o <path>`（拡張子 `.mp3` / `.wav` で形式が決まる。特に指定が無ければ mp3）。
5. **結果を伝える** — 成功時の標準出力は書き出したファイルの絶対パスだけ。そのパス、標準エラーに出た長さ・課金文字数の概算、話者ごとの声の割り当てとその理由をユーザーに伝える。AI は音声を聞けないので、仕上がり（声の合い方・間合い）はユーザーに聞いてもらい、指摘に応じて台本を直して作り直す。

## 課金と長さ

- S0 の従量課金。合成のたびに文字数（マークアップ込み、漢字は 1 字 2 文字）で課金される。試しに作り直すときは、直した箇所だけの短い台本で確かめてから全体を合成する。
- HD 音声（名前に `:DragonHD` を含む）は標準の声より単価が高い。ユーザーが音質を求めたときだけ使う。
- 1 回の `say` は 10 分まで（超えた分は黙って切れる）。`say` で長文を読ませるときは `--print-ssml` の概算を見て、10 分を超えるなら段落で分けて合成する。`dialogue` は長い台本を自動で分けてつなぐ。

## エラーのとき

- 終了コード 2 は引数の誤り、1 は設定・API・ファイルの誤り。メッセージは標準エラーに出る。
- 「その声に無いスタイル」「HD 音声に rate / style」などの検証エラーは、メッセージどおり台本を直す。
- HTTP 400 で本文が空なら、声の名前の誤りを疑い `azspeech voices --name <一部>` で確かめる。
- 429・5xx は CLI が 3 回まで再試行する。それでも失敗したら、少し時間を置くか別の声を使う。
