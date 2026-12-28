# agent-mailbox

別の端末・worktree・リポジトリで動く AI コーディングセッションと、作業依頼と返信をやり取りする CLI。サーバーは [infra/agent-mailbox](../../infra/agent-mailbox/README.md)。標準ライブラリだけで動く。

CLI のコマンドや挙動を変えたら、同じ変更で `agent-mailbox --ai-help` の注意書き（`agent_mailbox/cli.py` の `AI_HELP_NOTES`）と、場面ごとの対処を書いた [usecases/](usecases/README.md) を見直す。

## インストール

Python 3.11 以上・uv・git が要る。

```bash
uv tool install --editable tools/agent-mailbox
```

## 更新

サーバーは、対応する CLI の最低版と推奨版を応答で知らせる。推奨版より古ければ、CLI は標準エラーに警告を 1 回出し、操作は続ける。最低版より古ければ、サーバーが断り、終了コード 1 になる。どちらも、入れ方に合う更新方法を表示する。

- **clone から入れた（editable）**: `tools` サブモジュールの中で `git fetch origin` と `git merge origin/main` を行う。再インストールは要らない。`just sub-init` はアンブレラが記録した commit までしか進まず、作業ブランチからも外れるので使わない。
- **GitHub から入れた**: 次をもう一度実行する。`uv tool upgrade` は、タグで固定して入れたものを上げない。

  ```bash
  uv tool install "git+https://github.com/fdshg693/AI-tools.git#subdirectory=agent-mailbox"
  ```

サーバーの最低版・推奨版に使う版は、pre-commit が自動で上げる patch にせず、`pyproject.toml` の minor を手で上げて作る。しきい値を上げる規則は [infra/agent-mailbox/AGENTS.md](../../infra/agent-mailbox/AGENTS.md#cli-の版)。

## セットアップ

1. サーバーに端末を登録し、トークンを受け取る（[端末](../../infra/agent-mailbox/README.md#端末)）。URL は `infra/agent-mailbox` の `just info` で見る。
2. 自分の端末で `agent-mailbox init` を実行し、端末名・URL・トークンを入れる。接続を確かめてから設定ファイルに書く。

トークンは秘密。入力は画面に出ず、引数では受け取らない。AI に `init` を実行させない（端末からの対話でなければ動かない）。

## 使い方

```bash
agent-mailbox send --title "README を直す" --repo fdshg693/AI-tools --file request.md
agent-mailbox inbox                  # 今のフォルダに届いているもの
agent-mailbox inbox --all            # 全環境のもの（人間宛を除く）
agent-mailbox show <ID>              # 全文。読んだ返信のうち自分宛のものは既読になる
agent-mailbox show --mark-read <ID>  # ほかの環境宛の返信も既読にする
agent-mailbox claim <ID>             # 作業の前に着手する
agent-mailbox reply <ID> "質問です"   # 宛先を省くと依頼元に届く
agent-mailbox reply <ID> --device wsl "確認をお願いします"
agent-mailbox send --self --at "2027-01-01 09:00" --title "結果を見る" --file reminder.md
agent-mailbox release <ID> --device wsl   # wsl に引き継ぐ
echo "PR を作りました" | agent-mailbox done <ID>
agent-mailbox issue create --title "設定をそろえる"          # 依頼を束ねるイシュー
agent-mailbox send --issue <イシューID> --title "mac の分" --device mac --file request.md
agent-mailbox issue link <依頼ID> <イシューID>              # 既にある依頼を入れる
```

| コマンド                        | 内容                                                                                                                                    |
| ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `init`・`config`                | 設定する。読んだ設定と、今のフォルダから求めたリポジトリ・ブランチを見る（トークンは有無だけ）                                          |
| `send`                          | 依頼を送る。`--repo`・`--device`・`--branch` の条件すべてに合う環境に届く。どれも省くと、どの環境にも届く（今いるリポジトリは補わない） |
| `inbox`・`list`・`show`         | 届いているもの・一覧・全文。`inbox --all` は全環境のもの（人間宛を除く）、`show --mark-read` はほかの環境宛の返信も既読にする           |
| `claim`・`release`              | 着手と解放                                                                                                                              |
| `reply`・`done`・`decline`      | 途中の返信・完了報告・却下（本文は必須）                                                                                                |
| `cancel`・`reopen`              | 送った依頼の取り消しと、完了・却下した依頼への追加の作業（本文は任意）                                                                  |
| `issue create`・`edit`・`close` | イシューを作る・件名や本文や状態を変える・閉じる                                                                                        |
| `issue list`・`show`            | イシューの一覧と、本文・属する依頼の一覧                                                                                                |
| `issue link`・`unlink`          | 依頼をイシューに入れる（別のイシューからは移る）・外す。送るときに入れるなら `send --issue <イシューID>`                                |

宛先と時刻のオプション:

| オプション                       | 使えるコマンド                                | 内容                                                                                                          |
| -------------------------------- | --------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `--repo`・`--device`・`--branch` | `send`・`reply`・`done`・`decline`・`release` | 受ける環境                                                                                                    |
| `--for human\|ai`                | 同上                                          | 宛先の種別。`human` は AI に知らせず、Web UI にだけ出す                                                       |
| `--self`                         | `send`・`reply`・`release`                    | 今の端末とリポジトリの AI 宛。ブランチは入れない。リポジトリが分からなければ端末だけ                          |
| `--at <時刻>`                    | 同上                                          | AI に知らせ始める時刻（ISO 形式。時差が無ければ端末の時間帯）。届くのは、その後に始まった最初のセッションから |

どの操作も、どの端末からでもできる。宛先は、`inbox` と受信フックで知らせる範囲を決めるだけ。ただし着手済みの依頼は `claim` できない。

イシューは依頼を束ねる見出しで、1 つの依頼が属するのは 0 か 1 つ。作成・編集・付け外しは誰にも知らせず、状態は依頼と連動しない。削除は Web UI でだけできる。

返信などを送った後は、サーバーに残ったメッセージを読み直して実際の届け先を表示する。省いたときの宛先はサーバーが決め、CLI はその規則を持たない。サーバーが古くて指定を無視したときは警告する。

本文は引数・`--file`・標準入力のどれかで渡す。全オプションは `agent-mailbox --ai-help`。

困った場面から対処を引くときは [ユースケース集](usecases/README.md)。

### 終了コード

| コード | 意味                                                                     |
| ------ | ------------------------------------------------------------------------ |
| 0      | 成功                                                                     |
| 1      | 設定・通信・認証・サーバーの失敗か、CLI が古くて断られた                 |
| 2      | 入力の誤りか、依頼の今の状態ではできない操作                             |
| 3      | 先にほかのセッションが着手した（`claim` だけ）。着手者を標準エラーに出す |

通信の失敗と 429・5xx は、同じ ID で 2 回まで送り直す。二重に送られることはない。

## 設定

環境変数、グローバル設定の順に見る。**リポジトリの中の設定ファイルは読まない。** 記入例は [config.example.toml](config.example.toml)。

| キー     | 環境変数               | 内容                                         |
| -------- | ---------------------- | -------------------------------------------- |
| `device` | `AGENT_MAILBOX_DEVICE` | 登録した端末名。ホスト名などからは推測しない |
| `url`    | `AGENT_MAILBOX_URL`    | `https://<ホスト名>`                         |
| `token`  | `AGENT_MAILBOX_TOKEN`  | 端末トークン                                 |

- 場所は `$AGENT_MAILBOX_CONFIG_HOME/config.toml` → `$XDG_CONFIG_HOME/agent-mailbox/config.toml` → `~/.config/agent-mailbox/config.toml`。
- URL とトークンは、同じ出どころの組でだけ使う。片方だけを環境変数で差し替えるとエラーにする。開いたリポジトリが URL だけを差し込み、トークンを別のホストへ送らせるのを防ぐため。同じ理由で `https` 以外を拒否し、リダイレクトを追わない。

## フックとそろえている規則

セッション開始時の受信フック（agent-tooling の `agent_mailbox`）は、この CLI を呼ばずに同じ規則を自分で持つ。片方を変えたら、もう片方とテストも変える。

- **設定**（`config.py`）: 探す場所と、URL とトークンの組の規則。
- **場所の判定**（`place.py`・`tests/test_place.py`）: リポジトリは `origin`、サブモジュールは `git config --local` の `submodule.*.url`（初期化済みのもの）、ブランチは今のフォルダのもの。`origin` が無ければ不明とする。URL の認証情報は送る前に除き、名前の正規化はサーバーに任せる。
- **届いた文章の出し方**（`render.py`・`tests/test_render.py`）: `<mailbox-text>` で囲み、制御文字・見えない文字・文字の向きを変える文字・囲みに似た文字列を除く。
- **宛先の出し方**（`render.py` の `target`・`tests/test_render.py`）: 種別を先頭に「人間宛」「AI宛」と書き、環境の条件を `・` でつなぐ。受信可能時刻は、あるときだけ端末の時間帯で「受信可能: … から」と書く。どちらも囲みの外に出すので 1 行にする。

## テスト

```bash
uv run pytest tools/agent-mailbox
```
