# azspeech-cli スキルについて

`tools/azspeech/` の `azspeech` CLI（Azure AI Speech の音声合成）を、Claude が会話の中から使えるようにするためのスキル。このファイルは人間のメンテナ向けで、設計意図と保守の注意を書く。Claude が実行時に読むのは [SKILL.md](SKILL.md) と [dialogue.md](dialogue.md)。

## ファイル構成

- `SKILL.md` — 薄いエントリ。`azspeech --ai-help` の埋め込み、`say` / `dialogue` の選び方、合成までの手順、課金とエラーの扱い
- `dialogue.md` — 声の選び方（ja-JP の声の一覧と `VoiceTag`）と、自然に聞こえる台本の書き方

## なぜこのスキルがあるか

`azspeech --help` で分かるのはフラグまで。次の判断は CLI の仕様ではなく使い方の知識なので、スキルに持たせた。

- 話者に合う声の選び方（`voices --json` の `VoiceTag.VoicePersonalities`・`TailoredScenarios` を手がかりにする、話者ごとに別の声、スタイルを持つ ja-JP の声は Nanami だけ、HD は高い）
- 自然に聞こえる原稿の書き方（句読点・読みのかな書き・間合いと速さの目安）
- 課金がある操作なので、`--dry-run` / `--print-ssml` で概算を見てから合成する流れ
- AI は音声を聞けないので、仕上がりの確認をユーザーに頼む流れ

## 前提条件と責務の境界

- `azspeech` のインストール（`uv tool install --editable tools/azspeech`）と、キー・リージョンの設定（`infra/azure-speech` の `just set-cli-key`）は済んでいる前提。スキルはセットアップをせず、`tools/azspeech/README.md` へ案内する（`maintenance/docs/tool-companion-skills.md`）。
- Speech リソースの作成・削除は `infra/azure-speech/README.md` の範囲で、このスキルは扱わない。

## 保守

- フラグ・台本のキー・出力・終了コードの正本は `azspeech --ai-help`（`tools/azspeech/azspeech_cli.py` の `AI_HELP_NOTES`）と `tools/azspeech/README.md`。スキルには転記しない。CLI のフラグや台本の形式を変えたら、`AI_HELP_NOTES` を直せばスキル側は追従する。
- `dialogue.md` の声の表は 2026-11-23 に `southeastasia` で取った `azspeech voices --locale ja-JP --json` のスナップショット。声が増減したら取り直す。
- `dialogue.md` の見本は `azspeech dialogue --dry-run` で検証が通る形に保つ（台本のキーを変えたら見本も直す）。
- 将来 `transcribe`（音声認識）を足したら、このスキルに入れるか別スキルにするかを決める。入れるなら SKILL.md の「どれを使うか」に分岐を足し、本文は別ファイルにする。
