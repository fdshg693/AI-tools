# リンク方式（`--mode link`）とストア

[README](../README.md) に戻る。`store` サブコマンドの挙動は `skill-tools store --help`（[cli-reference.md](cli-reference.md#skill-tools-store)）。

`skills install` の配置方式は `copy`（既定。プロジェクトにスキルをコピーする）と `link` の 2 つです。`link` では、skill-tools が管理するグローバルな置き場（ストア）にスキルを 1 回だけコピーし、プロジェクトの配置先（`.claude/skills/<name>` など）にはストアを指すリンクを置きます。リンクは Windows では Junction（管理者権限も開発者モードも不要）、それ以外ではディレクトリの symlink です。ストアを更新すると、そこを指す全プロジェクトが最新に追従します。ユーザー全体（`--global`）には入れたくないが多くのプロジェクトで使うスキルを、常に最新のまま配るための方式です。

```yaml
# skills install で --mode を省略したときの方式（既定 copy）
install_mode: copy

store:
  path: ~/skill-store # 省略時は下記の既定の場所。相対パスはこの設定ファイル基準
```

- 方式は `--mode copy|link`、省略時は設定の `install_mode`、それも無ければ `copy` です。`install_mode` が `copy`／`link` 以外なら終了コード `2` です。target ごと・スキルごとの方式の指定はありません。
- `--global` は常にコピーです。`--mode link --global` は終了コード `2`、設定の `install_mode: link` で `--global` を実行したときは stderr に注記を出してコピーします（ユーザー全体の置き場は 1 か所なので、リンクにする利点がないため）。
- ストアの既定の場所は `SKILL_TOOLS_HOME/store`、無ければ Windows は `%LOCALAPPDATA%\skill-tools\store`、それ以外は `$XDG_STATE_HOME/skill-tools/store`（既定 `~/.local/state/skill-tools/store`）です。`--global` の管理情報と同じく、キャッシュ領域には置きません（キャッシュを消すと全プロジェクトのリンク先が消えるため）。`config show` が `store.path` と `install_mode` を出し、`config init` が書くファイルにも既定値を明記します。
- ストアは「source（local のパス、または GitHub の owner/repository/ref）× canonical ID」ごとに最新の 1 つだけを持ち、`<store>/<source key>/<canonical ID の hash>/<スキル名>` に置きます。版を分けないので、古い版を指し続けるリンクはできません。ストア自体の manifest・journal は `<store>/.skill-tools/` にあり、どのプロジェクトのどのパスがどの entry にリンクしているかを `<store>/.skill-tools/referrers.json` に記録します。
- リンク先は常にストアのコピーで、local source の checkout を直接は指しません（[バンドルコピーの除外/包含ポリシー](bundle-policy.md)を効かせ、開発途中の変更をそのまま見せないため）。

**リンクにする前に知っておくこと**

- **リンクしたスキルのファイルを編集すると、ストアのコピーが変わり、そこを指す全プロジェクトに効きます。** さらにストアの drift として扱われ、次の `skills update`／`store update` は `--force` なしでは止まります。直した内容を残すなら、local source から入れたスキルは `skills upstream <skill>` で source へ書き戻します（source を直し、ストアの記録を付け直すので drift は消えます）。プロジェクトだけで手を入れたいスキルは `copy` にします。
- **リポジトリごとのメモ（[`repo_notes`](configuration.md#repo_notes)）は入りません。** 1 つのストアを複数のリポジトリで使うので、リポジトリごとに選べないためです。省いたときは `note:` で、source での場所と、読むためのコマンド（`notes show`）を知らせます。リンク先の `repo-notes/` に書いたファイルは `skills upstream` でも書き戻しません。残すなら source のスキルのフォルダに直接書きます。ストアにだけあるうちは、`skills update`・`store update`・`store gc` が止まります（[safety.md](safety.md)）。
- **リンクにした配置先は `.gitignore` に入れてください。** Git for Windows は Junction をふつうのディレクトリとして扱い、`git add -A` でリンク先の中身を通常のファイルとしてコミットしてしまいます。Windows 以外の symlink はリンク先の絶対パスとして記録され、他の環境では壊れたリンクになります。skill-tools は `.gitignore` を編集しません。
- **リンクのスキルを読まないエージェントや版があります。** Claude Code は Windows の Junction のスキルを読みます（確認済み）が、symlink のスキルディレクトリを読まない不具合の報告がまだ open です（主に macOS/Linux）。Codex・Cursor・Kilo Code は修正済みと報告されています。Antigravity はリンクのスキルを読まない報告があります。スキルが一覧に出なければ `skills install --mode copy --overwrite <skill>` でコピーに戻します。
- **リンクのスキルを改造・改名するときは、先に `skills install --mode copy --overwrite <skill>` で copy 方式に入れ直してから `skills remove --keep-files <skill>` で管理から外します。** リンクを手で改名すると、元の場所にリンクが無いので `store gc` が猶予の後にストアの実体を消し、改名したリンクが切れます。リンクを手で消した entry は `skills remove` が manifest から外し（`(directory missing)`）、ストアの参照の記録は `store gc` が回収します。
- **Windows では、リンク経由でストアのファイルを開いているプロセスがあるとストアを更新できません。** 更新は置き場の名前の入れ替えで行うため、エディタやエージェントがスキルのファイルを開いていると失敗します（終了コード `4`。途中の変更は戻されます）。それらを閉じてから再実行します。
- **`store.path` を変えると既存のリンクは古いストアを指したままになり、新しいストアの設定では `skills update` が止まります。** 移行は、各プロジェクトで `skills remove <skill>` → 設定を変更 → `skills install --mode link <skill>` と入れ直し、最後に古いストアを指す設定で `store gc` を実行して古いストアを片付けます（参照元が分からない場合は `store list --json` の `referrers` を見ます）。
