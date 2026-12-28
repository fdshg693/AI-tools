# 検索の評価（2026-12-26）

手元の local source のインデックス 182 件で測った。数字は、期待する項目のうち最も上のものの順位（5 位以内を正解とする）。「前」は 0.31.10、「後」は 0.31.11。

- 「調整用」24 問で順位付けの案を比べ、「確認用」15 問で確かめた。質問と期待する項目は、案を比べる前に決めた。
- 「コミットの手順」は、対応するスキル（`committing`）がカタログに未登録なので採点しない。
- 「ひらがなで始まる区切りを外す」と「ひらがなだけの区切りを外す」の選択では、確認用の結果も見た。そのため確認用の数字も、完全に独立した評価ではない。

| 集計（5 位以内） | 前           | 後           |
| ---------------- | ------------ | ------------ |
| 語彙だけ・調整用 | 19/24        | 23/24        |
| 語彙だけ・確認用 | 9/15         | 11/15        |
| 語彙だけ・合計   | 28/39（72%） | 34/39（87%） |
| キーあり・調整用 | 23/24        | 23/24        |
| キーあり・確認用 | 11/15        | 12/15        |
| キーあり・合計   | 34/39        | 35/39        |

## 質問ごとの順位

| 組   | 質問                                 | 期待する項目（どれか）                                                                                                              | 語彙 前→後 | キーあり 前→後 |
| ---- | ------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------- | ---------- | -------------- |
| 調整 | スキルの作り方                       | writing-skill, writing-skill-complex, writing-skill-web                                                                             | 7→19       | 2→7            |
| 調整 | プランの書き方                       | plans, repo-plans                                                                                                                   | 4→1        | 1→1            |
| 調整 | 差分をレビューしたい                 | review                                                                                                                              | 1→1        | 1→1            |
| 調整 | 音声を合成して読み上げファイルを作る | azspeech-cli, azspeech                                                                                                              | 1→1        | 1→1            |
| 調整 | 画像を生成する                       | imagegen-cli, imagegen                                                                                                              | 1→1        | 1→1            |
| 調整 | リンク切れを見つけて直す             | textgraph                                                                                                                           | 1→1        | 1→1            |
| 調整 | 設計判断を記録する                   | decisions                                                                                                                           | 1→1        | 1→1            |
| 調整 | CIが失敗した原因を調べる             | diagnosing-actions                                                                                                                  | 1→1        | 1→1            |
| 調整 | プルリクエストを作ってマージする     | gh-pr                                                                                                                               | 4→2        | 2→4            |
| 調整 | 日本語の文章を校正する               | ja-proofreading                                                                                                                     | 1→1        | 1→1            |
| 調整 | PDFから文字を取り出す                | doc-transcription                                                                                                                   | 21→1       | 1→1            |
| 調整 | 通知を出すフック                     | notify, stop_alert                                                                                                                  | 1→1        | 1→1            |
| 調整 | 外国語会話の練習を添削する           | practice-review                                                                                                                     | 1→1        | 1→1            |
| 調整 | 別の端末のセッションに作業を頼む     | agent-mailbox-cli, agent-mailbox, agent_mailbox                                                                                     | 1→1        | 6→3            |
| 調整 | python package inspect               | pyinspect, inspecting-python-libraries                                                                                              | 1→2        | 1→1            |
| 調整 | commit and open a pull request       | gh-pr                                                                                                                               | 10→1       | 1→1            |
| 調整 | search github code examples          | grep-app, grepapp, web-lookup                                                                                                       | 11→1       | 2→1            |
| 調整 | write claude code hooks              | writing-hooks                                                                                                                       | 6→2        | 3→1            |
| 調整 | debug failing test                   | systematic-debugging                                                                                                                | 2→1        | 1→1            |
| 調整 | mermaid diagram                      | writing-mermaid-diagrams                                                                                                            | 1→1        | 1→1            |
| 調整 | aws documentation                    | aws-docs, awsdocs, web-lookup                                                                                                       | 1→1        | 1→1            |
| 調整 | browser automation login             | sharing-browser-with-user                                                                                                           | 1→1        | 1→1            |
| 調整 | npm package types                    | inspecting-npm-packages, npminspect                                                                                                 | 1→1        | 1→1            |
| 調整 | create slide deck                    | marp-deck                                                                                                                           | 1→1        | 1→1            |
| 確認 | フックの書き方                       | writing-hooks, codex-hooks, copilot-hooks                                                                                           | 1→5        | 2→5            |
| 確認 | バグの原因を突き止める               | systematic-debugging, claude-code-debugging                                                                                         | 36→10      | 8→4            |
| 確認 | テストを先に書く                     | test-driven-development                                                                                                             | 圏外→圏外  | 65→66          |
| 確認 | 調べたことをためて後から検索する     | knowledge-vault                                                                                                                     | 12→1       | 1→1            |
| 確認 | アイデアを広げて比較する             | idea-exploration                                                                                                                    | 1→1        | 1→1            |
| 確認 | ブラウザを操作する                   | using-playwright-cli, browser-context-tools, sharing-browser-with-user, pwdo, pwq                                                   | 1→1        | 1→1            |
| 確認 | 会話ログの場所を知りたい             | agent-logs-cli, agent-logs, claude-logs-investigate, cursor-logs, codex-logs, cline-logs, copilot-logs, kilo-logs, antigravity-logs | 2→1        | 1→1            |
| 確認 | サブエージェントの作り方             | writing-subagents, antigravity-subagents                                                                                            | 3→17       | 1→7            |
| 確認 | text to speech                       | azspeech, azspeech-cli                                                                                                              | 1→1        | 1→1            |
| 確認 | translate prompt                     | translate_prompt                                                                                                                    | 圏外→1     | 34→1           |
| 確認 | find broken links                    | textgraph                                                                                                                           | 2→1        | 1→1            |
| 確認 | review uncommitted changes           | review                                                                                                                              | 1→1        | 1→1            |
| 確認 | list available models and prices     | openrouter-models                                                                                                                   | 2→1        | 1→1            |
| 確認 | play a sound when the agent stops    | stop_alert                                                                                                                          | 圏外→圏外  | 60→58          |
| 確認 | install a skill into another project | skill-tools-cli, skill-tools                                                                                                        | 8→2        | 2→1            |

## 分かったこと

- スキルの語彙データは `SKILL.md` の本文だけで、名前と説明が入っていなかった。名前・説明を足したことが最も効いた。
- 「PDFから」が `pd`・`df`・`fか` に区切られ、本文の `PDF` に当たらなかった。英数字と日本語の境目で区切って直した。
- 「スキルの作り方」「サブエージェントの作り方」は、キーあり・無しのどちらでも前より下がった。期待するスキルの説明が英語だけで、日本語の説明を持つ別の項目（`cline-skill-writer` など）が上に来るため。
- 「テストを先に書く」「play a sound when the agent stops」は、質問と違う言語で書かれた項目を探すので、語彙検索では見つからない。
- 名前・説明の重みを本文の 2〜3 倍にすると、キーありの順位が下がった。1 倍（同じ重み）が最も良かった。
