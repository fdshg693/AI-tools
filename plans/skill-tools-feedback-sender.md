---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  mark-own-installs: done
  register-own-devices: paused
  send-git-name: done
  wrap-up: todo
---

# skill-tools の FB の送信者を見分ける 実装プラン

## やること

収集 API に届いたフィードバック（FB）を、メンテナ自身のものとほかの人のものに確実に分け、ほかの人の分もできる範囲で見分けられるようにする。

今も、送る記録には端末ごとの乱数 `install_id` と、設定したときだけの `telemetry.user` が付いている。足りないのは次の 3 つ。

1. **自分の端末の判定**（`mark-own-installs`）: 読む側のグローバル設定に自分の端末の `install_id` を登録し、`feedback list --cloud` に「誰から」の列と絞り込みを足す。
2. **自分の端末の登録**（`register-own-devices`）: 使っている全端末の ID を登録する。届いている分にも、さかのぼって効く。
3. **名前の自動付与**（`send-git-name`）: `telemetry.user` を書いていない端末では、FB に Git の `user.name` を付ける。

対象外: 送信者の認証（署名・ログイン）、同じ人の複数端末を 1 人にまとめること、インストールなどのイベントへの名前の付与、手元の FB ファイルへの名前の記録、収集 API の変更。

## 読むべきファイル・実行推奨Grep

**送る側の流れを確かめるため（優先度: 高）**

- 読む: `skill-tools/skill_tools/telemetry/__init__.py` — `queue_feedback`・`_consented`・`_tell_once`（案内を 1 度だけ出す形）
- 読む: `skill-tools/skill_tools/telemetry/records.py` — `clean_user`・`feedback_record`
- 読む: `skill-tools/skill_tools/repo_identity.py` の `_git` — 読み取り専用の git の呼び方

**読む側の流れを確かめるため（優先度: 高）**

- 読む: `skill-tools/skill_tools/cli/feedback_cmd.py` — `_command_feedback_list`・`_cloud_records`・`_row`
- 読む: `skill-tools/skill_tools/feedback/records.py` — `FbRecord` と `to_json`。`sender` は「書いたリポジトリ」の意味で使用済み
- 読む: `skill-tools/skill_tools/telemetry/outbox.py` の `known_install_id`

**設定キーの足し方を確かめるため（優先度: 中）**

- Grep: `fetch_feedback`（`skill-tools/`） — 直近に足した `telemetry` のキー。同じ場所をすべて直す
- 読む: `skill-tools/tests/conftest.py` — 送信と設定の隔離。実行者の Git の設定は、まだ隔離していない（`GIT_CONFIG_GLOBAL` の指定が無い）

## 触るファイル

`mark-own-installs`

- 変更: `skill-tools/skill_tools/config/model.py`・`parse.py`・`load.py`・`__init__.py` — キー `telemetry.my_installs`（UUID のリスト）
- 変更: `skill-tools/skill_tools/feedback/records.py`・`cli/feedback_cmd.py` — `by` 列、`--by`、JSON の `mine`、`--help`
- 変更: `skill-tools/skill_tools/cli/config_cmd.py` — `config show` に、この端末の `install_id` の先頭 8 桁とファイルの場所、登録済みの件数
- 変更: `skill-tools/tests/test_fb_cloud.py`・`test_cli_config.py`

`register-own-devices`

- 変更（コミットしない）: FB を読む端末の `~/.config/skill-tools/skill-tools.yaml`
- 変更（アンブレラ）: `registry/device-setup.yaml` — `skill-tools-telemetry` の `reason` に、自分の端末を増やしたときの登録を足す（ID は書かない）

`send-git-name`

- 変更: `skill-tools/skill_tools/telemetry/__init__.py` — 名前の決定と案内（Git の読み取りは小さい新規モジュールに分けてよい）
- 変更: `skill-tools/skill_tools/cli/config_cmd.py`（`telemetry.user` の値と根拠）・`feedback_cmd.py`（`add --help`）、`telemetry/records.py`（`clean_user` の説明）
- 変更: `skill-tools/tests/conftest.py`・`test_telemetry.py`

両方の実装ステップで、それぞれの挙動に合わせて直す

- 変更: `skill-tools/docs/telemetry.md`・`docs/configuration.md`・`skill-tools.yaml.example`・`CHANGELOG.md`・`pyproject.toml`
- 変更: `_plugin/my-tools/skills/skill-tools-cli/SKILL.md` — `feedback` の節の、付く名前の説明と `--cloud` の読み方（`meta.version` も上げる）
- 変更: `skill-tools/docs/safety.md` — `feedback list` が終了コード `2` になる条件（`mark-own-installs` だけ）
- 生成: `skill-tools/docs/cli-reference.md` — `--help` から作る。版を上げるコミットでフックが作り直すので、手で直さない
- 変更（アンブレラ）: `maintenance/docs/tool-companion-skills.md` — FB で送る内容の説明（`send-git-name` だけ）

## 決定事項・注意点／落とし穴

### 自分の端末の判定

| 決定                                                                                                  | 理由                                                                                                                    |
| ----------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| 自分かどうかは `install_id` だけで決め、名前は使わない                                                | 送信用のキーは公開されていて、名前は誰でも名乗れる。`install_id` は推測できない乱数で、届いた先を読めるのはメンテナだけ |
| 登録は読む側の `telemetry.my_installs` に書く。読んでいる端末自身の ID は、書かなくても自分とみなす   | 送る側に印を足すと、公開の API では誰でもまねできる。過去に届いた分にも効かない                                         |
| 登録していない ID は「自分」にしない                                                                  | 間違えるとしても、自分の新しい端末がほかの人に見えるだけで、他人の FB を自分のものと取り違えない                        |
| 一覧の `by` 列は、自分なら `me`、ほかは `名前 (ID の先頭 8 桁)`、名前が無ければ `anonymous (8 桁)`    | 同名の人も匿名の人も端末ごとに分かれる。`me` と名乗られても `me (8 桁)` になり、区別がつく                              |
| 手元の FB ファイルは `me` とする。`by` 列は、`origin` 列と同じくクラウドも読むときだけ出す            | 手元だけの一覧では全部が自分になり、列を足す意味が無い                                                                  |
| 絞り込みは `--by me` と `--by others` だけにし、クラウドを読まないときに使えば終了コード `2`          | 手元だけの一覧で `others` が 0 件だと、届いていないと誤解する。名前での絞り込みは、必要になってから足す                 |
| `--by` を付けたときは、クラウドの取得の失敗を `--cloud` と同じくエラー（終了コード `1`）にする        | `fetch_feedback: true` だけだと警告で続き、`--by others` が 0 件に見える                                                |
| `config show` には ID の先頭 8 桁だけを出す。全桁は、案内した場所の `telemetry/install_id` を直接読む | `config show` の出力は実行ログに残り、エージェントが会話や issue に貼りやすい。全桁が漏れると判定が破れる               |
| JSON には真偽値 `mine` を足し、既存の `user`・`install_id` はそのまま残す                             | 今の読み手を壊さない                                                                                                    |

- **ID を公開しない。** `install_id` を知られると、自分になりすました記録を送れる。このリポジトリは公開なので、プラン・docs・コミット・FB の本文・テストに本物の ID を書かない。`docs/telemetry.md` にもこの注意を書く。
- 状態ディレクトリを消すと ID が変わり、登録し直しになる。逆に、状態ディレクトリごと他人に渡すと、その人も自分に見える。
- 新しいキーがグローバル設定にあると、古い版では全コマンドが終了コード `2` で止まる。更新してから書く。`docs/configuration.md` の表に足す。
- `install_id` は最初の送信のときに作られる。まだ無い端末では、`config show` は「未作成」と出し、新しく作らない。
- 届いた記録に `install_id` が無ければ、自分とはみなさず `anonymous (no id)` と出す。
- `my_installs` が UUID のリストでなければ設定の誤りにする。大文字は小文字にそろえて受け付ける（ID は小文字なので、そろえないと黙って一致しない）。グローバル設定が読めないまま一覧を続ける場合は、判定できないことを警告する。黙って全件を他人にしない。
- 列を足すのはクラウドも読む一覧だけだが、表の列の位置は変わる。機械で読むのは `--json` と決まっているので許容する。

### 名前の自動付与

| 決定                                                                                                                      | 理由                                                                                                                                                    |
| ------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 名前は、`telemetry.user` → グローバルの Git の `user.name` → 無し（匿名）の順で決める                                     | 明示した設定を優先する。Git に登録していない人は匿名のままでよい（ユーザーの要望）                                                                      |
| `telemetry.user: ""` と書けば、Git の名前も使わず匿名にする                                                               | 新しいキーを足さずに断れる。今も書ける値なので、古い版も止まらない                                                                                      |
| リポジトリごとの Git の名前は使わない                                                                                     | 仕事用の名前などが、意図せず送られるのを防ぐ。同じ端末の名前が場所によって変わることも無い                                                              |
| メールアドレス、OS のユーザー名、GitHub のアカウント名は送らない                                                          | 見分けるには名前と ID で足りる                                                                                                                          |
| 送信に同意していない端末では、Git を読むことも案内もしない。`config show` も Git を読まず、名前は同意したら使うとだけ示す | 今の「既定では何も送らない」を保つ                                                                                                                      |
| Git の名前を初めて使う前に、stderr へ 1 度だけ案内し、その 1 件は名前を付けずに送る。次の FB から付ける                   | すでに同意した人は、設定しない限り名前は送られないという説明で同意している。知らせる前に送る内容を増やさない。その 1 件も `install_id` では見分けられる |

- **`git config --global --get user.name` だけでは足りない。** `--global` を付けると、`[include]` 先が既定で読まれない。この端末も名前が include 先にあり、空が返る（2026-12-28 に確認）。`--includes` を付ける。条件付きの include が今いるリポジトリで変わらないよう、ホームで実行する。
- 断るには `user: ""` と引用符まで書く。`user:` だけだと YAML では値なしになり、未設定と同じで Git の名前が付く。空白だけの値は `""` と同じに扱う。どちらも docs に書く。
- `feedback add` は主にエージェントが実行するので、案内を人が見ないまま、次の FB から名前が送られうる。案内が出たらユーザーに伝えるよう `SKILL.md` に書く。
- `repo_identity.py` の `_git` には時間切れが無い。共有の関数は変えず、名前を読む側だけに付ける。
- Git が無い、失敗する、返ってこない（短い時間切れを付ける）ときは匿名で続ける。`queue_feedback` は例外を黙って捨てるので、名前の取得の失敗で FB の送信まで消えないよう、取得する側で受け止める。
- 名前は送信待ちに入れる時点で決まる。すでに待っている FB には付かない。
- 収集 API は `user` を 256 バイトまで受け取り、`clean_user` は 64 文字で切るので、API のデプロイは要らない。

### 進める時期

[skill-tools-1-0](skill-tools-1-0/00-overview.md) は、1.0.0 までは機能を足さないと決めている。このプランは **1.0.0 の前に行う例外**とする案で書いた。何を送るかの変更は、互換性を約束する前に済ませるほうがよいため。1.0.0 は、最後に挙動を変えた版から 2 週間待つので、その分遅れうる。遅れを抑えるため、2 つの実装ステップは間を空けずに出す。

- 2026-12-28 にユーザーが了承した。最初のコミットで `skill-tools-1-0/` の `00-overview.md`（例外の表）、`05-compatibility-and-onboarding.md`（「試験的」の候補に `my_installs`・`--by`・`mine` を足す）、`06-release-1-0.md`（待つ期間の起点）を直した。

## ルール更新ポイント

- `skill-tools/AGENTS.md`: 追記は不要（送信と `feedback list --cloud` の参照先は `docs/telemetry.md` のまま）。
- `skill-tools/docs/telemetry.md`: 「送るもの」「送らないもの」「設定」「届いたフィードバックを読む」を、各ステップと同じコミットで直す。
- アンブレラの `registry/device-setup.yaml`・`maintenance/docs/tool-companion-skills.md`: 上の「触るファイル」のとおり。

## 進め方

- **実行主体**: メインのエージェント。`steps` の順に進める。`mark-own-installs` と `send-git-name` は、`tools/` でそれぞれ 1 コミットにし、版をマイナーで上げる。
- **コミットは 2 段階**: `tools/` の中でコミットし、アンブレラのファイルは、ステップの完了時にポインタを更新するコミットへ一緒に入れる。`register-own-devices` は設定の作業で、コミットするのはプランの状態と、アンブレラの `device-setup.yaml` だけ。
- 触るファイルは多いが、大半は 1〜数行の説明の更新で、新しい層も外部の調査も無いので、単一ファイルのままにする。
- `mark-own-installs` の検証: 読んでいる端末・登録した端末・登録していない端末・`me` と名乗る他人・同名の 2 台・匿名の表示を、テストで確かめる。`--by` と手元の写しの除外の併用、`fetch_feedback: true` での取得の失敗、`--config` を付けてグローバル設定が壊れている場合も確かめる。
- `register-own-devices` の手順: この端末に取得済みの 35 件（2026-12-28）は、送信元の ID が 4 種類で、名前はすべて空だった。1 つはこの端末、1 つは件数 1・版 `0.0.0-deploy-check` の動作確認とみられる。残る 2 つを自分の端末と決めつけず、各端末の状態ディレクトリの `telemetry/install_id` をユーザーに見てもらって確かめる（古い版にもあるファイルなので、ほかの端末への配布や更新を待たなくてよい）。ほかの人の分の可能性もある。終わったら `feedback list --cloud --all --by others` に自分の分が残っていないかを見る。
- `send-git-name` の検証: `telemetry.user` あり・`""`・Git の名前だけ（include 先を含む）・どちらも無し・Git 無し・同意なしの 6 通りで、送る内容と案内を確かめる。テストは `GIT_CONFIG_GLOBAL` で隔離し、実行者の本物の名前に左右されないようにする。
- push・PR は、ユーザーの了承を得てから行う。

## 中断メモ

- **済んだこと**: `mark-own-installs`（0.47.0）、`send-git-name`（0.48.0）。ユーザーの確認を待つ間に、`send-git-name` を先に済ませた
- **残り**: `register-own-devices` と `wrap-up`。アンブレラのコミット（`tools` のポインタと、編集済みで未コミットの `maintenance/docs/tool-companion-skills.md`）は、別の作業の `agent-compat` の未コミットの変更でフックが止まったので、それが片付いてから行う。`registry/device-setup.yaml` は未編集
- **次にやること**: この端末のほかに届いている 2 つの送信元（11 件・版 0.23.3〜0.23.6 と、5 件・版 0.23.7〜0.31.0）が自分の端末かを、各端末の `telemetry/install_id` で確かめ、自分のものだけ `telemetry.my_installs` に書く。登録した後に `feedback list --cloud --all --by others` を見る
- **再開条件**: ユーザーが、ほかの端末の `install_id` を確かめたとき

## 報告事項

- `just skill-tool-impact` が、`workflow/agentflow-workflows/logs/` の中にある、開けない `SKILL.md` のせいで落ちる（このプランの変更とは無関係）。下流は grep で確かめた。

## 完了記録
