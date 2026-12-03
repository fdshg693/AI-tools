# azspeech

Azure AI Speech の CLI。使える声の一覧（`voices`）、1 話者のテキスト・SSML を音声ファイル（mp3 / wav）にする合成（`say`）、話者ごとに声を割り当てた対話台本を 1 本の音声にする合成（`dialogue`）を持つ。Speech SDK は使わず、REST API を `httpx` で呼ぶ。将来の音声認識（`transcribe`）も同じ CLI・同じ設定に足していく。

CLI のフラグを変えたら、同じ変更で `azspeech --ai-help` の注意書き（`azspeech_cli.py` の `AI_HELP_NOTES`）を見直す。

## 前提

- Python 3.11+ / uv
- Azure の Speech リソース（キーとリージョン）。作り方は [infra/azure-speech](../../infra/azure-speech/README.md)

## インストール

```bash
uv tool install --editable tools/azspeech
```

リポジトリ共通のテスト用 venv に入れるだけなら、リポジトリルートで `uv sync`（`uv run azspeech ...` で動く）。

## セットアップ（キーとリージョン）

Speech リソースを作ったら、`infra/azure-speech` で次を実行する。キーを画面に出さずに、グローバル設定 `~/.config/azspeech/config.toml` へ `key`・`region`・`endpoint` を書く。

```bash
cd infra/azure-speech
just set-cli-key
azspeech config   # 読み込んだファイルと各設定値の出どころ（キーは有無だけ）
```

手で設定するなら [config.example.toml](config.example.toml) をグローバル設定にコピーして埋めるか、環境変数 `AZURE_SPEECH_KEY`・`AZURE_SPEECH_REGION` を設定する。`set-cli-key` は `XDG_CONFIG_HOME` は見るが `AZSPEECH_CONFIG_HOME` は見ないので、後者で場所を変えているときは `just set-cli-key --config <path>` を使う。

## 使い方

```bash
azspeech voices --locale ja-JP                  # 日本語の声の一覧（表）
azspeech voices --locale ja --with-styles       # スタイルを持つ声だけ
azspeech voices --type hd --json                # HD 音声を API の項目のまま JSON で

azspeech say "こんにちは"                         # 既定の声（ja-JP-NanamiNeural）で mp3
azspeech say "元気？" --style cheerful --rate +10% -o greet.wav
echo "標準入力から読む" | azspeech say --voice ja-JP-KeitaNeural
azspeech say --ssml script.ssml -o out.mp3      # SSML をそのまま合成
azspeech say "テスト" --print-ssml               # 合成せず SSML と課金文字数の概算を出す

azspeech dialogue talk.yaml -o talk.mp3         # 対話台本を 1 本の音声に
azspeech dialogue talk.yaml --dry-run           # 合成せず SSML・リクエスト数・長さ・課金文字数の概算

azspeech --ai-help                              # エージェント向けに全サブコマンドの使い方と注意点
azspeech --version
```

| サブコマンド | 内容                                                                                                                                                    |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `voices`     | 声の一覧。`--locale`（`ja-JP` か `ja`）・`--gender`・`--type neural\|hd`・`--with-styles`・`--name`（部分一致）で絞る。`--json` で API の項目をそのまま |
| `say`        | テキスト（引数、省略か `-` で標準入力）か `--ssml <file>` を合成する。`--voice`・`--rate`・`--pitch`・`--style`・`--style-degree`・`-o`・`--format`     |
| `dialogue`   | YAML の対話台本（下の「対話台本」）を合成して 1 ファイルにする。`-` で標準入力。`-o`・`--format`・`--dry-run`                                           |
| `config`     | cwd・git ルート・読み込んだ設定ファイル（優先順）・各設定値とその出どころ                                                                               |

### 出力

- 成功時は、書き出したファイルの絶対パスだけを標準出力に出す。課金文字数の概算・再試行・警告・エラーは標準エラー。
- `-o` を省くと `<output_dir>/say-<YYYYMMDD-HHMMSS>.mp3`（`dialogue` は `dialogue-...`）（既定の `output_dir` は git ルート基準の `temp/azspeech`）。`-o` の相対パスは cwd 基準。
- 出力形式は拡張子で決める: `.mp3` → `audio-24khz-96kbitrate-mono-mp3`、`.wav` → `riff-24khz-16bit-mono-pcm`。ほかの形式は `--format` に Azure の形式名（例: `riff-48khz-16bit-mono-pcm`）を渡す。
- Azure の mp3 は固定ビットレートで、ID3 や Xing ヘッダーが付かず先頭から MPEG フレームになる（実機で確認）。
- 終了コード: 0 成功、1 設定・API・ファイルのエラー、2 引数の誤り。

### 声とオプションの注意

- ja-JP でスタイル（`--style`）を持つのは `ja-JP-NanamiNeural`（`chat`・`cheerful`・`customerservice`）だけ。ロールを持つ ja-JP の声は無い。
- HD 音声（名前に `:DragonHD` を含む。ja-JP は `ja-JP-Nanami:DragonHDLatestNeural`・`ja-JP-Masaru:DragonHDLatestNeural`）は `--style`・`--rate`・`--pitch` に対応しないので、指定すると合成前にエラーにする（Azure は黙って無視するため）。HD 音声は `southeastasia` などのリージョンでだけ使える（`japaneast` 不可）。
- `--rate` は `+10%`・`-20%`・`1.2`・`slow` など、`--pitch` は `+5%`・`-2st`・`+50Hz`・`high` など。形式が違えばエラー。
- `--ssml` のときは `--voice` などのフラグを使えない（SSML の中に書く）。
- 存在しない声の名前は HTTP 400 で、応答本文が空のことがある。`azspeech voices` で名前を確かめる。

### 対話台本（`dialogue`）

見本は [examples/dialogue.example.yaml](examples/dialogue.example.yaml)。

```yaml
cast: # 話者名 → 声（文字列）か、声と話し方（マッピング）
  司会: { voice: ja-JP-NanamiNeural, style: cheerful }
  ケイタ: { voice: ja-JP-KeitaNeural, rate: "+5%" }
  マユ: ja-JP-MayuNeural
defaults:
  pause: 300ms # 2 行目以降の各行の前に入れる間合い（任意）
lines:
  - 司会: こんにちは。 # 「話者名: セリフ」
  - マユ: どうも。
    rate: "-10%" # 行ごとの上書き
  - speaker: ケイタ # speaker / text で書いてもよい
    text: よろしく。
    pause: 800ms # この行の前の間合い（defaults.pause より優先）
  - 司会: では。
    style: null # null で cast の値を外す
```

- `cast` のキー: `voice`（必須）・`style`・`style_degree`（0.01〜2、`style` 必須）・`rate`・`pitch`。値の形式は `say` のフラグと同じ。
- `lines` の行で上書きできるキー: `style`・`style_degree`・`rate`・`pitch`・`pause`。`pause` は `300ms`・`1.5s`・`500`（ms）で、0〜20 秒。
- セリフはプレーンテキストで書く（`&`・`<` は CLI がエスケープする）。SSML で細かく制御したいときは `say --ssml` を使う。
- 合成の前に声の一覧を 1 回取り、存在しない声・その声に無いスタイル（Azure は黙って無視する）をエラーにする。HD 音声の話者に `style`・`rate`・`pitch` を付けてもエラー。DragonHDOmni の声は間合い（`<break>`）にも対応しないので、その行の `pause` はエラーにし、`defaults.pause` は付けない。
- 同じ話者・同じ話し方の行が続けば 1 つの `<voice>` にまとめ、行の間は `<break>` にする。
- 分割: 1 リクエストを `<voice>` 40 個・約 8 分（Azure の上限は 50 個・10 分）までに収め、超えたら行の境界で次のリクエストに分ける。1 行が単独で約 8 分を超えたらエラー（行を分ける）。長さは声の `WordsPerMinute`・`rate`・間合いから概算する。
- 連結: 分けた音声は ffmpeg なしで 1 ファイルにつなぐ。mp3 は MPEG フレームをそのまま連結し（ID3・Xing ヘッダーがあれば取り除く）、wav は `wave` で PCM をつなぐ。分割が要る台本の出力は mp3 か wav だけ（`--format` でほかの形式を指定するとエラー）。
- `--dry-run` はリクエストごとの SSML を標準出力に、行数・リクエスト数・長さ・課金文字数の概算を標準エラーに出す。設定（キー）が無くても動くが、そのときは声の照合を省き、長さは言語ごとの既定の速さで概算する。

### 上限と課金

- 1 回の合成で作れる音声は 10 分まで。超えた分は黙って切り捨てられるので、声の `WordsPerMinute`（日本語は 1 分あたりの文字数、約 300）から概算して 10 分を超えそうなら警告する。長い文章は分けて合成する。
- 課金は合成した文字数。`<speak>`・`<voice>` 以外のマークアップも数え、漢字は 1 字 2 文字。`say` は合成前に概算を標準エラーに出す（`--print-ssml` なら API を呼ばずに見られる）。HD 音声は標準の声より単価が高い。
- 429 と 5xx は `Retry-After`（無ければ指数バックオフ）で 3 回まで再試行する。標準の声の 429 は、レート上限（S0 は 30 TPS）だけでなく、その声のバックエンドの容量不足でも返る。
- 声の一覧はキャッシュしない（一覧の取得は課金されない）。

### 未検証・既知の課題

実機で確かめたのは `southeastasia`・S0 での `voices`、`say`（mp3・wav・スタイル・DragonHD）、`dialogue`（1 リクエストと、上限を下げて 3 リクエストに分けた mp3・wav の連結）まで（2026-11-23）。

- DragonHDOmni（`<声>:DragonHDOmniLatestNeural`）と MAI-Voice-2-Flash の ja-JP の声は、ドキュメントにはあるが `voices` の一覧に出なかった。Omni 向けの検証（`pause` のエラーなど）はテストだけで、実機では試していない。
- 長さの概算はやや短めに出る（見本の台本で概算 0.5 分、実際は約 34 秒）。上限の 8 分は 10 分に対して余裕を取っているが、ぎりぎりの台本では注意。
- `dialogue --dry-run` は、声の一覧と照合したかどうか（キーが無いと省く）を表示しない。
- F0 で HD 音声が使えるかは未確認。

### 音声認識（`transcribe`）を足すときのメモ

- fast transcription: `POST https://{name}.cognitiveservices.azure.com/speechtotext/transcriptions:transcribe?api-version=2025-10-15`。multipart/form-data（`audio` と `definition` の JSON）で、TTS と同じキーを `Ocp-Apim-Subscription-Key` に付ける。同期で結果が返る。このため設定に `endpoint` を用意してある。
- 話者分離は `definition` の `"diarization": {"maxSpeakers": 2, "enabled": true}`、言語は `"locales": ["ja-JP"]`。
- F0 では fast / batch transcription が使えない。S0 の上限は 600 リクエスト / 分、1 ファイル 500MB 未満・5 時間未満。

## 設定

上ほど優先し、キー単位で決まる。正本は `azspeech_core/config.py` の docstring。

| 優先 | ソース                             | 置き場所                                                                                                         |
| ---- | ---------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| 1    | 環境変数（空文字でも「設定済み」） | 下表                                                                                                             |
| 2    | プロジェクト設定                   | cwd から git ルートまで遡って見つかる `.azspeech.toml`（近いものが勝つ。git 管理外では cwd のみ）                |
| 3    | グローバル設定                     | `$AZSPEECH_CONFIG_HOME/config.toml` → `$XDG_CONFIG_HOME/azspeech/config.toml` → `~/.config/azspeech/config.toml` |
| 4    | 既定値                             | `output_dir = "temp/azspeech"`                                                                                   |

| キー（TOML） | 環境変数                | 必須 | 備考                                                                                      |
| ------------ | ----------------------- | ---- | ----------------------------------------------------------------------------------------- |
| `key`        | `AZURE_SPEECH_KEY`      | ○    | **グローバル設定か環境変数のみ**。`.azspeech.toml` に書くとエラー（コミットされうるため） |
| `region`     | `AZURE_SPEECH_REGION`   | ○    | 例: `southeastasia`                                                                       |
| `endpoint`   | `AZURE_SPEECH_ENDPOINT` | -    | `https://<name>.cognitiveservices.azure.com`。TTS では使わない（将来の音声認識用）        |
| `output_dir` | `AZSPEECH_OUTPUT_DIR`   | -    | `-o` 省略時の出力先                                                                       |

- `output_dir` の相対パスは、プロジェクト設定に書いたときだけそのファイルのディレクトリ基準。それ以外（グローバル設定・環境変数・既定値）は cwd の git ルート基準（git 管理外なら cwd）。絶対パスと `~` はそのまま。
- 値はすべて文字列。未知のキーや型違いは、設定ファイルのパス付きのエラーで止まる。
- 必須キーが無いときは、探した場所（環境変数・各設定ファイルの絶対パス）とそれぞれの状態をエラーに出す。

## ファイル構成

- `azspeech_cli.py` — 引数解析とサブコマンド、`--version`・`--ai-help`
- `azspeech_core/config.py` — レイヤー設定と `azspeech config` の表示
- `azspeech_core/client.py` — REST 呼び出し（合成・声の一覧）、再試行、エラーの変換
- `azspeech_core/ssml.py` — SSML の組み立てとエスケープ、オプションの検査、課金文字数と音声の長さの概算
- `azspeech_core/voices.py` — 声の一覧の絞り込みと表示
- `azspeech_core/output.py` — 出力形式の決定と書き出し
- `azspeech_core/script.py` — 対話台本の読み込みと検証（声の一覧との照合を含む）
- `azspeech_core/dialogue.py` — 台本 → SSML（`<voice>` のまとめと分割）
- `azspeech_core/concat.py` — 分けて合成した mp3 / wav の連結
- `examples/dialogue.example.yaml` — 対話台本の見本
- `tests/` — HTTP をモックしたテスト（`uv run pytest tools/azspeech`）
- `config.example.toml` — 設定の見本
