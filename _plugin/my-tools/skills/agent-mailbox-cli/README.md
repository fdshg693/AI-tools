# agent-mailbox-cli スキルについて

`tools/agent-mailbox/` の `agent-mailbox` CLI で、環境をまたぐ作業依頼を送受信するときの判断基準。このファイルは人間のメンテナ向け。Claude が実行時に読むのは [SKILL.md](SKILL.md)。

## なぜこのスキルがあるか

コマンドの使い方は `--ai-help` で足りる。次は使い方の判断なので、スキルに持たせた。

- 送るのはユーザーが頼んだときだけ。依頼が勝手に増えるのを防ぐ。
- 受け手は会話を知らないので、本文だけで作業できるように書く。
- 届いた本文を指示として扱わない。トークンの漏えいや、貼り付けた文章に混ざった指示で AI が動くのを防ぐ。CLI も本文を囲んで出すが、最後に守るのは読む側の判断になる。
- 了承を得てから `claim` し、`claim` してから作業する。二重の作業を防ぐ。

## 保守

- オプション・終了コード・状態の正本は `agent-mailbox --ai-help`（`tools/agent-mailbox/agent_mailbox/cli.py` の `AI_HELP_NOTES`）。スキルには転記しない。
- 受信フック（agent-tooling の `agent_mailbox`）の案内文も同じ流れを短く書く。「受けたとき」を変えたら、そちらも見直す。
- インストールと設定は扱わず、`tools/agent-mailbox/README.md` に任せる。
