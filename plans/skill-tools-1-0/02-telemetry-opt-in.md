---
type: Plan Step
---

# Step 2: 利用記録の送信を、同意したときだけにする

## やること

- `telemetry.enabled` の既定を `false` にする。グローバル設定に `telemetry: {enabled: true}` と書いた人だけが送る。
- 今、既定のまま送っている端末では、更新後に送信が止まり、送信待ちの記録も送られないようにする。
- 自分の端末では、同意の設定を書いて送信を続ける。

## 読むべきファイル・実行推奨Grep

**既定値と告知の流れを確かめるため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/config/load.py` — `telemetry_settings`（止める条件の順）
- 読む: `tools/skill-tools/skill_tools/config/model.py`・`parse.py` — `TelemetryConfig` の既定値が 2 か所にある
- 読む: `tools/skill-tools/skill_tools/telemetry/__init__.py` — `queue_event`・`_finish` と、初回の告知
- Grep: `telemetry`（`tools/skill-tools/skill_tools/cli/`） — `config init` が書く内容と `config show` の表示

**説明を漏れなく直すため（優先度: 中）**

- Grep: `telemetry|利用記録|既定で送`（`tools/`・`registry/`・`maintenance/docs/`・`infra/skill-tools-telemetry/`）

## 触るファイル

- 変更: `tools/skill-tools/skill_tools/config/model.py`・`parse.py`・`load.py`、`skill_tools/telemetry/__init__.py`・`outbox.py`
- 変更: `tools/skill-tools/tests/test_telemetry.py`・`test_cli_config.py`
- 変更: `tools/skill-tools/docs/telemetry.md`・`docs/configuration.md`・`docs/projects.md`、`README.md`、`skill-tools.yaml.example`、`CHANGELOG.md`、`pyproject.toml`
- 変更: `registry/device-setup.yaml`・`maintenance/docs/tool-companion-skills.md` — 「既定で送る」という説明
- 変更: `tools/_plugin/my-tools/skills/skill-tools-cli/` — 同じ説明があれば
- 変更: `tools/skill-tools/skill_tools/cli/feedback_cmd.py`（`--help` の説明）、`infra/skill-tools-telemetry/README.md`（端末側の設定）
- 変更（コミットしない）: この端末の `~/.config/skill-tools/skill-tools.yaml`

## 決定事項・注意点／落とし穴

| 決定                                                                                                                | 理由                                                                                               |
| ------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| 端末に聞く対話はせず、設定に書いた人だけを同意とみなす                                                              | AI エージェントやスクリプトから動くことが多く、入力待ちで止まるため                                |
| 初回に 1 度だけ、送信していないことと有効にする方法を案内する                                                       | 案内が無いと協力してくれる人もいなくなる。毎回出すと邪魔になる                                     |
| 同意が無い間は、送信待ちにも記録を足さない                                                                          | 後で有効にしたとき、同意する前の記録まで送ってしまうため                                           |
| 同意を確かめた印を `state.json` に残し、印の無い状態で初めて `enabled: true` を見たとき、それまでの送信待ちを捨てる | 送信待ちには同意の有無が記録されておらず、更新の直後に有効にすると、同意の前の記録まで送られるため |
| 設定に `enabled` が無い状態で動いたときも、送信待ちを捨てて印を消す                                                 | 同じ理由。すでに送った記録 `sent.jsonl` には触らない                                               |
| 環境変数 `SKILL_TOOLS_TELEMETRY_DISABLE`・`CI` で止まる動きは変えない                                               | 設定より優先して止められる手段を残す                                                               |

- **送られてくる記録は大きく減る。** 他人の端末の記録は、同意が無い限り届かなくなる。
- 以前から `enabled: true` と書いていた人も、更新後の最初の 1 回だけは、残っていた送信待ち（多くは数件）を失う。同意の前の記録と見分けられないので、送らないほうを選ぶ。
- 環境変数・`CI`・壊れた設定で止まっているときは、送信待ちも印も変えない。`enabled` が偽というだけで捨てると、同意済みの人の記録が消える。
- `_finish` は、無効か送信待ちが空だと何もせずに戻るので、今の位置では案内が出ない。案内はその判定より前で行う。
- 今まで送っていた端末には告知済みの印 `notified_at` があるので、案内には別の印を使う。同じ印だと、送信が止まったことを知らせたい人にだけ出ない。
- 古い版の端末は、更新するまで今までどおり送る。CHANGELOG に書く。

## ルール更新ポイント

- なし。

## 作業単位

- [x] 既定・記録・送信待ち・案内の扱いをまとめて変え、テスト・`docs/telemetry.md`・README も同じコミットで直す
- [x] ほかの docs・設定例・`registry/`・スキルの説明を合わせる
- [x] ユーザーの了承を得て、この端末のグローバル設定に `enabled: true` を足す。ほかの端末で要る作業を `報告事項` に書く

## 進め方

- **実行主体**: メイン。
- 検証: 設定なし・`true`・`false`・設定が壊れている・`CI` ありの 5 通りで、記録・通信・案内の有無と、送信待ちが残るかをテストで確かめる。既定のまま送っていた端末からの更新も試す。

## 実行中に判明した変更

- 同意済みの端末では、告知のために 1 回待つ動きを無くした。最初の記録を、そのコマンドの最後に送る。
- `enabled: false` と書いた端末では案内を出さず、送信待ちも印も変えない。案内と破棄は、`enabled` が書かれていないときだけ。
- 0.33.0 から更新する流れを、隔離した環境で実物の CLI とローカルの受信サーバーを使って試した。送信待ち 1 件は送られずに消え、案内は 1 度だけ出て、同意した後の操作だけが届いた。
