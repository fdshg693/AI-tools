---
type: Plan Step
---

# Step 6: 見つかった不便の改善

## やること

ユースケース集で対応が残った場面を直す。候補は下の表で、Step 1 で足したものを加え、着手するときに採否をユーザーと決める。

| 候補                                                                    | 場面   | 触る所        | 勧め                                            |
| ----------------------------------------------------------------------- | ------ | ------------- | ----------------------------------------------- |
| `list --sent`: この端末から送った依頼と、その状態・未読の報告           | 11     | CLI・サーバー | 採る                                            |
| `list --older-than 3d`: 長く動いていない依頼。`inbox` に着手からの日数  | 12・13 | CLI だけ      | 採る                                            |
| `show --keep-unread`: 既読にせずに読む                                  | 15     | CLI だけ      | 採る                                            |
| `send --device a --device b`: 端末ごとに 1 件ずつ作り、イシューで束ねる | 14     | CLI だけ      | 採る                                            |
| `wait <ID>`: 返事が来るまで待つ                                         | 16     | CLI だけ      | `dispatch` を使ってから決める（流量制限に響く） |
| `inbox`・`show` の `--json`                                             | —      | CLI だけ      | 包む側で要るとわかったら                        |
| ID の先頭 8 文字での指定                                                | —      | CLI だけ      | 人間が手で打つ場面が多ければ                    |

## 読むべきファイル・実行推奨Grep

- 優先: `agent-mailbox/usecases/`（Step 1〜5 の結果）、`skill-tools feedback` に届いた agent-mailbox の声
- `agent-mailbox/agent_mailbox/cli.py` — `cmd_list`・`cmd_show`・`cmd_send`
- `../infra/agent-mailbox/lambda/mailbox.py` — `listing`

## 触るファイル

### 変更

- `agent-mailbox/agent_mailbox/cli.py`・`render.py`、`tests/`
- `agent-mailbox/README.md`・`usecases/`
- `_plugin/my-tools/skills/agent-mailbox-cli/SKILL.md`
- `list --sent` を採るなら `../infra/agent-mailbox/lambda/mailbox.py`（infra 側にプランを足す）

## 決定事項・注意点／落とし穴

- 一覧のページ送りは更新の新しい順。`--older-than` は古い側だけが欲しいので、CLI が続きをたどる回数に上限を置く。
- `send --device` の複数指定は、途中で失敗すると一部だけ送られる。送れた分と送れなかった分を表示し、同じ ID で送り直せるようにする。
- `show --keep-unread` は、既読にする呼び出しを省くだけ。`--mark-read` とは一緒に使えない。

## ルール更新ポイント

- なし（使い方は `--ai-help`、判断はスキルに足す）。

## 作業単位

- Step 5 の後に決める（採った候補ごとに 1 つ）

## 進め方

- **実行主体**: メインエージェント。採否はユーザーに確認する。
