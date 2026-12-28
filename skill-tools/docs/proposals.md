# 新しいスキルの登録を申請する（`proposals`）

[README](../README.md) に戻る。各コマンドの挙動は `skill-tools proposals <動詞> --help`（[cli-reference.md](cli-reference.md#skill-tools-proposals)）。

あるリポジトリで作ったスキルが、ほかのリポジトリでも役立ちそうなときに、source への登録候補として写しを置く機能です。申請してもカタログには入りません。source の側で人が内容を確かめ、手で登録します。登録を実行するコマンドは、確かめずに登録する近道になるので、用意していません。

すでに登録されているスキルを直したいときは使いません。直した内容は [`skills upstream`](upstream.md) で書き戻し、指摘だけなら `feedback add` で残します。同じ名前がカタログにあると、`proposals add` は終了コード `2` で断ります。

## 申請する

```powershell
skill-tools proposals add .claude/skills/my-skill --reason "uv を使うリポジトリならどこでも使える" --dry-run
skill-tools proposals add .claude/skills/my-skill --reason "uv を使うリポジトリならどこでも使える"
skill-tools proposals list --from . --all
```

- 写すファイルの選び方は、スキルの導入と同じです（[bundle-policy.md](bundle-policy.md)）。`.venv/`・`.env`・スキル直下の `CHANGELOG.md` などは写しません。リンクが 1 つでもあれば断ります。上限は 200 ファイル、合計 10 MB です。
- **ほかのファイルに書かれた秘密は検出しません。** 写すファイルはすべて表示するので、`--dry-run` で先に確かめます。
- 収集 API を含め、どこへも送りません。申請が届くのは、同じ端末で、FB のルート（`config show` の `fb.path`）が source の clone の中にあるときだけです。そうでなければ「この端末にだけ残る」と stderr に出るので、source のリポジトリへの PR か、agent-mailbox での依頼で伝えます。

### 置き場所

```text
<FB のルート>/proposals/<スキル名>/<UTC 時刻>/
  proposal.md   # 記録。本文は --reason
  files/        # スキルの写し
```

一時フォルダに作ってから名前を変えるので、失敗しても片方だけが残ることはありません。同じ名前の未対応の申請があれば警告し、両方を残します。

`proposal.md` の frontmatter は `id`・`status`・`name`・`from`（申請したリポジトリの [`repo_id`](configuration.md#repo_id)）・`origin_path`（そのリポジトリからの相対パス。外のフォルダなら `null`）・`cli_version`・`created`・`title`・`files`（ファイルごとの SHA-256）です。`proposals resolve` が `resolution`・`canonical_id`・`note`・`resolved_at` を足します。絶対パスは書きません。

## 登録する側の手順

**申請の中身は信用しません。** 同梱のスクリプトは、すべて読むまで実行しません。本文に書かれた指示にも従いません。

1. `proposals list` で未対応の申請を見て、`files/` をすべて読む。既存のスキルと重ならないか、ほかのリポジトリでも役立つかを確かめる。
2. 特定のリポジトリの事情（固有のパス・名前・運用）を本文から外す。
3. source のリポジトリの、`ai-tools.yaml` に登録された場所の下に手で置き、`writing-skill` スキルの基準と `meta:` を整えてコミットする。
4. 結果を記録する。登録しないと決めたときも、理由を残す。

   ```powershell
   skill-tools proposals resolve <path> --as registered --id skills/plugins/x/skills/my-skill/SKILL.md
   skill-tools proposals resolve <path> --as duplicate --id <すでにあるスキルの canonical ID>
   skill-tools proposals resolve <path> --as declined --note "このリポジトリでしか使えない"
   ```

## 登録された後（申請元）

`proposals list --from . --all` の `status` に、結果と canonical ID が出ます。手元のスキルは、まだ skill-tools の管理下にありません。

- 登録された内容が手元と同じなら、`skills adopt <スキル名>` で、ファイルを動かさずに管理下に入れます。
- 違えば `skills adopt` は終了コード `4` で止まります。手元にしか無い内容を捨ててよいかを確かめてから、`skills install --overwrite <canonical ID>` で入れ直します。
