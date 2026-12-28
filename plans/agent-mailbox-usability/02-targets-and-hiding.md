---
type: Plan Step
---

# Step 2: 宛先の追加と dismiss・snooze

着手の条件: infra のプラン [agent-mailbox-places-and-hiding](../../../infra/plans/agent-mailbox-places-and-hiding/00-overview.md) の `05-deploy` が終わっていること。

## やること

- `send`・`reply`・`done`・`decline`・`release` に `--folder <名前>` と `--cwd <パス>` を足す。
- `list` に `--branch`・`--folder` の絞り込みを足す。
- `dismiss <ID>` と `snooze <ID> --until <時刻>` を足す。
- セッションの情報に、作業フォルダと git のルートを入れる。

## 読むべきファイル・実行推奨Grep

**宛先の組み立てと表示を確かめるため（優先度: 高）**

- `agent-mailbox/agent_mailbox/cli.py` — `read_address`・`warn_ignored`・`add_address`・`_message`・`AI_HELP_NOTES`
- `agent-mailbox/agent_mailbox/place.py` — `Place.session`
- `agent-mailbox/agent_mailbox/render.py` — `target`・`addressed`・`party`・`inbox`・`thread`

**フックと対になる規則を確かめるため（優先度: 高）**

- `agent-mailbox/README.md` の「フックとそろえている規則」
- `../agent-compat/hooks/agent-tooling/agent_tooling/hooks/scenarios/agent_mailbox/place.py`・`text.py`

**テストの書き方（優先度: 中）**

- `agent-mailbox/tests/conftest.py`・`test_cli.py`・`test_place.py`・`test_render.py`

## 触るファイル

### 変更

- `agent-mailbox/agent_mailbox/place.py` — 作業フォルダと git のルート（どちらも実パス）
- `agent-mailbox/agent_mailbox/cli.py`・`render.py`、`tests/`
- `agent-mailbox/pyproject.toml` — minor を手で上げる
- `agent-mailbox/README.md`・`usecases/`
- `_plugin/my-tools/skills/agent-mailbox-cli/SKILL.md`・`README.md`

## 決定事項・注意点／落とし穴

**宛先**

- `--folder` は、git のルートか作業フォルダの名前に一致する環境。`--cwd` は、そのパスかその下で開いた環境。一致の判定はサーバーが行う。
- `--cwd` には端末が要る。パスは端末ごとに違うため。`--device` が無ければエラーにする。自分の端末宛なら相対パスと `~` を実パスに直し、ほかの端末宛なら絶対パスだけを受け付けて、そのまま送る。
- `--self` は今までどおり端末とリポジトリ。リポジトリが分からないときは、端末だけでなくフォルダ名も付ける。`--self --folder`・`--self --cwd` で、さらに絞れる。
- 未知の宛先は、古いサーバーが 400 で断る。今の `warn_ignored` に足す必要は無い。

**dismiss**

- 範囲は `--as` で選ぶ。既定の `here`（今の端末とリポジトリ。リポジトリ不明なら端末とフォルダ名）のほか、`repo`（どの端末でも、このリポジトリ）・`device`（この端末の全部）・`branch`（端末・リポジトリ・ブランチ）・`folder`（端末・リポジトリ・フォルダ名）。
- 隠すのは、今出ている未着手・着手中・未読の返信だけ。その環境に宛てた新しいメッセージは、また知らせる。依頼の状態も、ほかの環境の通知も変えない。
- 実行の直前に依頼を読み、その版を付けて送る。間に変わっていたら断られるので、読み直しを案内する。未読の返信も一緒に隠したときは、その投稿者と冒頭を表示し、読まずに隠したことに気づけるようにする。
- `--undo` で取り消す。隠したものは `inbox --all` に印を付けて出し、`show` には隠した環境の一覧を出す。
- 自分の環境宛の返信を `show` で読んだときの既読は、今のまま変えない。

**snooze**

- `--until` は必須（`--undo` のときは付けない）で、`--at` と同じ読み方。本文（任意）はメモとしてやり取りに残る。
- 着手中の依頼では、着手者の環境（端末とリポジトリ）から隠す。未着手の依頼では、今の環境からだけ隠す。どちらも着手者と宛先は変わらない。
- 依頼元には知らせない（やり取りには残る）。知らせたいときは `reply` を使う。もう一度実行すると期限が置き換わる。`--undo` は、着手中なら着手者の環境、未着手なら今の環境の記録を消す。
- 時刻ちょうどには届かず、その後に始まった最初のセッションから出る。`--at` と同じ注意書きを `--ai-help` に入れる。

**スキル**

- `dismiss` は、ユーザーが関係ないと言ったときだけ使う。`repo` と `device` は、ほかの場所の通知も止めるので、範囲を伝えて了承を得る。
- 「先送りすると決まったら `claim` してから `release --at`」を `snooze` に置き換える。
- 着手者が `claude-dispatch` の依頼は、無人の実行が続きを担当している。対話で続けるときは、`release` してから `claim` する。
- `meta.version` を上げる。

## ルール更新ポイント

- `agent-mailbox/README.md` の「フックとそろえている規則」に、作業フォルダと git のルートの求め方、新しい宛先の出し方を足す。

## 作業単位

- [ ] 作業フォルダと git のルートを送り、新しい宛先を表示できるようにする
- [ ] `--folder`・`--cwd`・`--self` の変更と、`list` の絞り込み
- [ ] `dismiss`・`snooze` と、`inbox`・`show` の表示
- [ ] スキル・README・ユースケース

## 進め方

- **実行主体**: メインエージェント。最後に `example-test/` のリポジトリ名を付けた一時フォルダ 2 つで、本物のサーバーを通して確かめ、送った依頼は `cancel` する。
