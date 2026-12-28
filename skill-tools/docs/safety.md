# 安全性・終了コード・実行ログ

[README](../README.md) に戻る。transaction・journal・manifest schema・終了コード・Run logs。

## Safety

- GitHub source は指定 ref を commit SHA に固定し、truncated tree は拒否します。
- GitHub source はサブモジュール（gitlink）を辿ります。`.gitmodules` の URL（github.com のもの、または `../<repo>.git` の相対指定）から、記録された commit のツリーを取得し、サブモジュールのパスの下のファイルとして扱います。ツリーは、そのサブモジュールの中か親のパスを初めて参照したときに取ります（入れ子も段ごとに同じ）。使わないサブモジュールのツリーは取りません。`.gitmodules` が無い・記載が無い・github.com 以外の URL のときは、ファイルを黙って欠落させずエラーで止まります（この検査は通信が要らないので、使わないサブモジュールも対象です）。API を呼ぶのは commit の解決と、参照したリポジトリごとのツリーの取得で、レート制限に当たるときは環境変数 `GITHUB_TOKEN` を設定します（設定すれば `Authorization` ヘッダーで送ります）。
- 参照したサブモジュールのツリーを取れない（通信の失敗・レート制限・truncated・不正なパスなど）ときは、`SourceUnavailableError` で終了コード `3` になり、同じ実行の中では取り直しません。書き込みの前なら何も書きません。**「ツリーを取れない」を「ファイルが無い」と扱わない**ため、この例外は `SourceError` を継承しません（`except SourceError` で「無い」と読み替える処理が多いため）。`SkillToolsError` で広く捕まえて先へ進む処理では、この例外を分けて、止めるか警告を出します。止めずに警告だけ出すのは、`feedback add` / `feedback list` の版の欄と、必要な部品が足りないという最後の案内（`--no-deps`・`skills sync`・各 `update`）です。
- GitHub source のファイルの中身は、そのリポジトリのファイルを初めて読むときに、解決済みの commit の書庫（tar.gz）を 1 回だけダウンロードしてメモリから読みます（API のレート制限には数えられません）。ディスクには展開しません。使うのは、ツリーと同じパスにあり、計算した git の blob sha がツリーと一致した通常ファイルだけです。一致しない・書庫に無いファイルは、1 件ずつ blob API で読みます。書庫が取れない・壊れている・大きすぎる（圧縮後 200 MB、展開後 1 GB まで）ときは、stderr に警告を 1 行出し、そのリポジトリ全体を blob API で読みます。どの場合も、導入されるのは commit に記録されたバイト列です。トークンは、書庫のリダイレクト先には送りません。
- symlink の検査・走査の除外は Windows の Junction にも同じく効きます（`Path.is_symlink()` は Junction で False のため、`skill_tools/fs_links.py` の `is_link_like` で判定）。local source で git が Junction 越しに列挙したファイルは数えません。
- local source は Git 管理対象または `.gitignore` 対象外のファイルだけを束ね、さらに[バンドルコピーの除外/包含ポリシー](bundle-policy.md)（既定除外 → `.gitignore` → `.skill-tools` の `include:`）で絞り込みます。
- 配置は staging 完了後に置換し、後続失敗時は完了済みの置換を rollback します。
- managed install/update/removeはproject単位lockと`.skill-tools/transaction.json` journalで複数directoryとmanifestの変更を追跡し、次回のmanaged操作時に中断journalを検出してrollbackまたは安全に停止します。通常のprocess terminationで復旧できるよう設計していますが、複数directoryとmanifestを単一OS atomic operationとはみなさず、電断・ストレージ障害時の完全な原子性は保証しません。
- フック操作も同じlockとjournalに乗ります。フックは他のファイルと共有するdirectory（`.claude/hooks/` の `logs/` `state/` 等）や登録JSONを扱うため、directory単位ではなく**ファイル単位**でバックアップ（状態ディレクトリの `backups/`。プロジェクトでは `.skill-tools/backups/`、`--global` ではグローバルの状態ディレクトリ）→ 適用を記録し（journal schema v3。バックアップのパスを状態ディレクトリ相対で書く。v2 の journal も復旧できます）、中断時はバックアップから戻します。登録ファイル・manifestは一時ファイル→renameで置換するので、エージェントが途中状態を読むことはありません。
- `skills install` が必須のフックも入れるときは、検査を全部終えてから、スキル、フックの順に別々の transaction で書きます。間で失敗するとスキルだけが残り、同じコマンドの再実行でフックが入ります（[needs.md](needs.md#skills-install)）。
- 同梱の部品がある `templates install` は、全部を検査してから、スキル・フック・テンプレートを別々の transaction で書きます。間で失敗したら、同じコマンドで残りが入ります。
- テンプレートの記録は manifest ではなく、プロジェクトのルートの `skill-tools.templates.lock` にあります（[templates.md](templates.md)）。ファイルの変更は、フックと同じ lock と journal（ファイル単位）で lock と一緒に適用し、中断時は戻します。このとき manifest が無ければ空のものを作り、v1〜v3 なら v4 にします。manifest が壊れているとテンプレートの操作も止まります。
- manifestは schema v4（スキルの `entries` とフックの `hooks` の2配列。スキルの entry は方式 `mode` を持ち、リンクの entry はストア相対の位置 `store` を持ってファイルの hash は持ちません。v4 で、スキルの版 `version`（SKILL.md の `meta.version`。無いスキルでは持ちません）が任意で加わりました）です。v1〜v3 のmanifestはそのまま読め、次の書き込みでv4になります。
- **v4 の manifest は、0.9.x 以前の skill-tools では変更だけでなく読むこともできません**（`managed manifest schema version is unsupported` で止まり、`skills installed` も動きません）。新しい skill-tools で `skills install` / `skills update` / `skills sync` / `skills remove` / `hooks ...` を一度でも実行したプロジェクト（`--global` とストアも同じ）は、そのマシン・他のマシンの古い skill-tools でも扱えなくなるので、使うすべての環境で skill-tools を更新してください。`skills update` は中身が変わらなくても版を書き足すために manifest を書き直すので、全プロジェクトにまとめて `skills update` を実行すると、1 回で全プロジェクトの manifest が v4 になります。同じく古い skill-tools は新しい版の journal（リンクの操作は journal schema v4）も「unsupported」として拒否します。
- リンクの entry の drift 検査: 配置先がリンクでない（ふつうのディレクトリに置き換わっている）、または記録したストアの entry 以外を指しているときは、`--force` を付けても `skills update` / `skills remove` は止まります（リンクの代わりに置かれた利用者のディレクトリを消さないため）。リンク先のストアの entry が消えているときは、`--force` を付けた `skills update` が作り直し、`skills remove --force` はリンクを消します。ストアの中身の drift は、ストアの manifest の hash で検査します。
- **スキルの `repo-notes/`（リポジトリごとのメモ）にある、ほかのどこにも無いファイルは、フォルダごと消しません。** manifest に記録の無いファイルは、ふつうはフォルダと一緒に消えますが、メモは作り直せないためです。`skills update` / `remove` / `sync`、`skills install --overwrite`（copy から link への変更を含む）、`store update`、`store gc` は、フォルダを置き換える・消す前に調べ、あれば名前を出して終了コード `4` で止まります（ロックの中でも調べ直します）。残すときは `skills upstream <skill>`（GitHub source では `--patch`。[upstream.md](upstream.md)）、捨てるときは `--force`、`--force` の無いコマンドではファイルを消します。数えないのは、記録・これから入れる内容のどちらかと同じ内容のもの、リンク、キャッシュ・`.env`・`.DS_Store` です。
- drift の検査で止めない例外: 配置先そのもの（copy 方式のディレクトリ、link 方式のリンク）が無い entry は、`skills remove` と `skills sync` の削除の段階が `--force` なしで manifest から外します（消すものが無いため。警告は出します）。判定はロックの中でやり直し、計画の後で現れた・消えたものがあれば何も変えずに止まります。`skills remove --keep-files` は drift を検査せず、ファイルを残して manifest からだけ外します（copy 方式のみ）。`store gc` は今までどおり欠落を許しません。詳細は `skill-tools skills remove --help`（[cli-reference.md](cli-reference.md#skill-tools-skills-remove)）。
- リンクを消す・置き換える・中断から戻すときは、リンクそのものだけを扱い、リンク先（ストア）の中身は消しません。プロジェクトのルートやスキルの配置先がストアの中に解決されるとき（リンクの中を CWD にした、など）は、`skills install` / `skills update` / `hooks install|update` は終了コード `2` で止まります。
- manifestのlocal source pathはproject内にある場合だけ相対化し、外部sourceは絶対pathとして残ります。machine-localな情報になり得るため、manifestを共有・公開する前に内容を確認してください。secretは記録しません。
- `tools install` は `repo-tools.yaml` の `install` 文字列を source ルートでそのまま実行します（`uv tool install` / `pnpm add -g` 等）。信頼できる source のこのファイルだけを対象にし、GitHub source では実行しません。
- プロジェクトのルートがホーム、またはホームの祖先のとき（ホームで実行した、または `--project-dir ~` を付けた）、`skills install` / `skills update` / `skills sync` / `hooks install` / `hooks update` は終了コード `2` で止まり `--global` を案内します（0.6.0 からの挙動の変更です。以前はホームの `.claude/skills` と `.skill-tools/` に入っていました）。同じファイルを、ホームの manifest とグローバルの manifest が別々に管理する状態を防ぐためです。すでにホームで入れたスキルは、ホームで `skill-tools skills installed` で確認して `skill-tools skills remove` で片付けてから、`skill-tools skills install --global <skill>...` で入れ直します（`skills installed` / `skills remove` はホームでも動きます）。フックも同じく `hooks installed` / `hooks remove` で片付けてから `hooks install --global` で入れ直します。
- source・index・destination をコード位置や CWD から暗黙推測しません。

## 終了コード

終了コードは `0`（成功）、`2`（catalog / configuration / index、`skills install` で必須のフックを登録するエージェントが決まらない、プロジェクト台帳・イベント記録が読めない・不正、`projects forget` の対象が台帳に無い、`feedback resolve` の対象が FB ルートと、クラウドから取得した FB のフォルダ（`feedback-cloud/`）の外・FB ファイルの形でない・リンクを経由する、`feedback list` の `--since` の書式誤りと、`--from` の書式誤り・`--from .` で `repo_id` が決まらない・クラウドを読まないのに `--by` を付けた、`feedback add` の名前不一致・曖昧・使用法エラー、および `proposals add` で申請できないフォルダ（`SKILL.md` が無い・不正、リンクを含む、上限を超える）・カタログにある名前・空の理由、`proposals list` の `--from` の誤り、`proposals resolve` の対象が申請でない・リンクを経由する・`--id` の過不足、`notes` の `--from` の誤り・自分の `repo_id` が決まらない）、`3`（source）、`4`（install: skill・フック・テンプレートの配置と drift・tool install コマンド。`templates install` / `update` は、衝突が残るとほかのファイルを取り込んだうえで `4` を返します。`--dry-run` でも同じです）、`1`（`index build` での埋め込み API の失敗、`feedback add` の空本文、`feedback list` の `--cloud` か `--by` でクラウドの FB を読めない、FB ファイルの書き込み失敗などその他）です。`5` は `status --exit-code` と `doctor --exit-code` だけが返します。`status` では、要対応の entry（最新でない・drift・欠落など）があることを表します（[cli-reference.md](cli-reference.md#skill-tools-status)）。`doctor --exit-code` も同じ `5` を返し、必須の設定が足りない・確かめられない、または source に `device-setup.yaml` が無いことを表します（[doctor.md](doctor.md)）。導入コマンドの最後に出る設定不足の警告は、終了コードを変えません。`--all-projects` を付けた変更系コマンドは、全スコープを処理し終えてから、失敗したスコープの終了コードのうち最大の値で終わります（[projects.md](projects.md#全スコープへの操作--all-projects)）。

## Run logs

Every `skill-tools` invocation appends its arguments and result to `logs/`, resolved relative to the installed `skill_tools` package（この checkout では `tools/skill-tools/logs`）。`SKILL_TOOLS_LOG_DIR` で保存先を、`SKILL_TOOLS_LOG_MAX_BYTES` でローテーション閾値（既定 `1000000` バイト）を、`SKILL_TOOLS_LOG_DISABLE=1` で記録の無効化を指定できます。

```text
logs/
  input/0001.log    # 実行された CWD と引数
  output/0001.log   # stdout / stderr と終了コード
  .state.json
```

- 入力と出力は別ファイルに分かれ、同じ連番（`0001.log` 同士）と各アイテムの `run` マーカーで紐づきます。通常は `logs/input/` だけを眺めれば十分で、対応する出力が必要なときだけ同じ番号の `logs/output/` を開きます。
- `index search`結果のstdoutはライブ表示しますが、本文snippetを保存しないようrun logでは`[search output redacted]`に置き換えます。
- `feedback add` も実行ログの対象です。`feedback add` の `--text`・`--title` と `feedback resolve` の `--note` の値は input ログでは `[feedback text redacted]` に置き換えます。`feedback list` の stdout は題名（本文の先頭行）を含むので、output ログでは `[feedback list output redacted]` に置き換えます。標準入力で渡した本文は引数に出ません。保存パス（stdout）は通常どおり残します。本文の正本は FB ファイルです。
- `proposals add` の `--reason` と `proposals resolve` の `--note` の値も、input ログでは `[proposals text redacted]` に置き換えます。写したファイルの名前（stdout）は残します。`proposals list` の stdout は題名（理由の先頭行）を含むので、output ログでは `[proposals list output redacted]` に置き換えます。
- ローテーションはサイズのみで判定し、アイテム（1 回の実行）の途中では切りません。閾値を超える大きなアイテムは 1 件だけそのまま書き切ります。
- ログの書き込みに失敗してもコマンドの結果や終了コードには影響しません。

プロジェクト台帳 `projects.json` とイベント記録 `events.jsonl` も、書き込みに失敗したときは警告だけでコマンドの結果や終了コードを変えません（[projects.md](projects.md)）。利用記録の送信は、失敗しても警告も出しません（[telemetry.md](telemetry.md)）。
