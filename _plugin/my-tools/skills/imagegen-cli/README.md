# imagegen-cli スキルについて

`tools/llm/imagegen/` の `imagegen` CLI（OpenAI Image API / Gemini の画像生成）を、Claude が HTML のスライドや資料を作る流れの中で使えるようにするスキル。このファイルは人間のメンテナ向けで、設計意図と保守の注意を書く。Claude が実行時に読むのは [SKILL.md](SKILL.md)・[reading-images.md](reading-images.md)・[prompting.md](prompting.md)。

## ファイル構成

- `SKILL.md` — 入口。`imagegen --ai-help` の埋め込み、**読み方の規則**（要点はすべてここ）、作り方の手順、`batch`、エラーの扱い
- `reading-images.md` — トークンの目安の表、自分で読むかサブエージェントに任せるかの判断、サブエージェントへの依頼文の型、既存の画像を読む前の `inspect`
- `prompting.md` — 置き方ごとの寸法、プロンプトの並べ方、文字を描かせない理由、`style` の例と `batch` の仕様の見本

## なぜこのスキルがあるか

`imagegen --help` で分かるのはフラグまで。次は CLI の仕様ではなく使い方の判断なので、スキルに持たせた。

- **画像の読み方。** Claude Code の Read は大きな画像を黙って縮小して送るので、失敗せずに 1 枚最大 4,784 トークンを使う。会話内の画像は毎ターン送り直され、20 枚を超えると長辺 3,000 px 超の画像が拒否される。そこで「元画像は読まない・縮小版だけを読む・確認は新規のサブエージェント（fork は親の画像を引き継ぐので不可）」を規則にした。根拠（2026-11-24 確認）:
  - Claude の画像トークンの式と自動縮小、20 枚超の寸法の制限: <https://platform.claude.com/docs/en/build-with-claude/vision>（CLI 側の要約は `tools/llm/imagegen/README.md` の「トークン推定」）
  - Read は大きな画像を縮小・再圧縮して送る: <https://code.claude.com/docs/en/tools-reference.md#read-tool-behavior>（閾値は未公開）
  - サブエージェントは新しいコンテキストで起動し要約だけが戻る: <https://code.claude.com/docs/en/sub-agents.md#what-loads-at-startup>。画像に限った記述は無く、fork が親の画像を引き継ぐのは履歴を引き継ぐ仕組みからの推論
- **試用で分かったこと（2026-11-24）。** 新規のサブエージェントにこのスキルだけを読ませ、既存の画像で 3 枚のスライドを作らせた。元画像は自分では読まず、確認を新規のサブエージェントに任せた（そのサブエージェントは透過の確認に元画像を 1 枚だけ読んだ）。迷った箇所を受けて、自分で読むのは 1〜2 枚まで、既存の画像は長辺 768 px 超なら縮小版、`style_ref` を使う画像には構図を変える指示を必ず書く、`style` に背景色を書いたら透過のアイコンは仕様の外で作る、を足した。
- **依頼文の型。** 型が無いとサブエージェントは画像を説明するだけで終わり、修正の判断材料にならないので、確かめること・返す形式・元画像を読んでよい条件を指定させる。
- **作り方の判断。** レイアウトからの寸法、プロバイダの使い分け、画像に文字を描かせない方針、`batch` の `style` と `style_ref` の使い分け（OpenAI では `style_ref` が構図まで引き継ぐ）、`--dry-run` と `--max-cost` で費用を見てから作る流れ。

## 設計の判断

- 読み方の規則は `reading-images.md` に分けたが、要点は `SKILL.md` に置いた。分けた本文は読まれないことがあり、トークン浪費を防ぐ規則は入口で必ず目に入る必要がある。
- フラグの表は転記せず `imagegen --ai-help` を正本にした（`azspeech-cli`・`aim-cli` と同じ）。
- セットアップ（インストール・キー）は扱わず、`tools/llm/imagegen/README.md` へ案内する（`maintenance/docs/tool-companion-skills.md`）。
- 費用の確認を求める目安（合計 $1 超）は、`batch` の見本 5 枚が medium で約 $0.2 であることから決めた仮の値。

## 前提条件と責務の境界

- `imagegen` のインストール（`uv tool install --editable tools/llm/imagegen`）と、`OPENAI_API_KEY`・`GEMINI_API_KEY` のどちらかの設定（環境変数か `~/.config/imagegen/config.toml`）は済んでいる前提。
- `imagegen inspect` はキー無しで動くので、キーが無い環境でも「既存の画像を読む前に確かめる」部分は使える。

## 保守（変わったら見直す箇所）

| 変わったもの                                       | 見直す箇所                                                                                                                                                   |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Claude の画像トークンの式・段階ごとの上限          | `reading-images.md` の「トークンの目安」の表と、`SKILL.md` の 4,784・約 450・20 枚 / 3,000 px。CLI 側は `tools/llm/imagegen/imagegen_core/tokens.py`         |
| Claude Code の Read の挙動・サブエージェント・fork | `SKILL.md` の「読み方の規則」5・6 と `reading-images.md` の依頼文の型                                                                                        |
| CLI のフラグ・JSON の項目・`batch` の仕様のキー    | `imagegen_cli.py` の `AI_HELP_NOTES` を直せば入口は追従する。`prompting.md` の見本と寸法の表は `imagegen batch --dry-run`・`generate --dry-run` で確かめ直す |
| プロバイダ・モデル・料金                           | `SKILL.md` の「プロバイダを決める」、`prompting.md` の Gemini の注記、README の費用の目安                                                                    |
| 縮小版の既定（長辺 768 px・`.preview.jpg`）        | `SKILL.md` の規則 2 と `reading-images.md` の表                                                                                                              |

`prompting.md` の `batch` の見本は、取り出して `imagegen batch <file> --dry-run` が通る形に保つ（2026-11-24 に確認）。
