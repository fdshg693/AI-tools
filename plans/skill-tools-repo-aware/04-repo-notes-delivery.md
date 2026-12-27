---
type: Plan Step
---

# Step 4: リポジトリごとのメモを配り、書き戻す

## やること

元のスキルの `repo-notes/<repo_id>/` に置いたメモから、導入先に必要な分だけを配る。

- 既定では、導入先自身の `repo_id` の分だけを入れる。
- 設定 `repo_notes: {include: [<repo_id>, ...]}` で、ほかのリポジトリの分も入れる。`"*"` は全部。
- 導入先で書いたメモを、`skills upstream` で元のスキルへ書き戻す。
- 書き戻していないメモを、`skills update` や `skills remove` で失わないようにする。

## 読むべきファイル・実行推奨Grep

**配るファイルが決まる場所（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/catalog/__init__.py` の `_bundle_files`・`_skill_record`、`models.py` の `SkillBundle`
- Grep: `discover_catalog`（`tools/skill-tools/skill_tools/`） — カタログを読む箇所すべて。導入・更新・状態・取り込み・書き戻し・ストアで、同じ選び方が要る
- 読む: `tools/skill-tools/skill_tools/projects/fleet.py` の `SourceCache` — カタログを複数のプロジェクトで使い回している
- 読む: `tools/skill-tools/skill_tools/cli/status_cmd.py` の `self.hashes`、`cli/skills_adopt.py` の `_UnmanagedScanner.hashes` — source とスキル ID だけをキーに、ハッシュを使い回している

**メモを失わないため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/install/manifest_verify.py` の `verify_entry`・`unmanaged_paths`
- 読む: `tools/skill-tools/skill_tools/install/installer.py` の `_execute_install_locked`・`execute_remove_locked`
- 読む: `tools/skill-tools/skill_tools/install/upstream.py` の `_plan_new_candidates`・`_plan_added`・`patch_entry`

**一緒に変わるところ（優先度: 中）**

- 読む: `tools/skill-tools/skill_tools/install/store.py` の `ensure`・`collect_garbage`、`install/link_install.py` — どちらもフォルダごと置き換える・消す
- 読む: `tools/skill-tools/skill_tools/install/lockfile.py` の `bundle_hash`、`install/unmanaged.py` の `directory_hashes`、`docs/link-mode-and-store.md`

## 触るファイル

- 新規: `skill_tools/repo_notes.py` — 置き場所の規則と選び方、`tests/test_repo_notes.py`
- 変更: `skill_tools/models.py`、`skill_tools/catalog/__init__.py`、`skill_tools/config/`（`model.py`・`parse.py`・`load.py`）
- 変更: `skill_tools/install/`（`policy.py`・`manifest_verify.py`・`installer.py`・`upstream.py`・`unmanaged.py`・`store.py`・`store_plan.py`・`link_install.py`）
- 変更: `skill_tools/cli/`（`skills_common.py`・`skills_install.py`・`skills_update.py`・`skills_sync.py`・`skills_manage.py`・`skills_adopt.py`・`skills_upstream.py`・`skills_diff.py`・`status_cmd.py`・`store_cmd.py`・`config_cmd.py`・`needs_install.py`・`templates_bundle.py`）
- 変更: `tools/skill-tools/.gitignore` — `repo-notes/` を足す（下を参照）
- 変更: `tests/` の対応するファイル、`docs/configuration.md`・`docs/bundle-policy.md`・`docs/upstream.md`・`docs/link-mode-and-store.md`・`docs/lockfile.md`・`docs/safety.md`・`skill-tools.yaml.example`・`CHANGELOG.md`・`pyproject.toml`

（`tools/skill-tools/` からの相対パス）

## 決定事項・注意点／落とし穴

| 決定                                                                                                    | 理由                                                                                                                                     |
| ------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| カタログは、メモを本体のファイルと分けて持つ。選んで足すのは、プロジェクトの設定が決まった後            | `SourceCache` がカタログを使い回すので、読むときに選ぶと、`--all-projects` で別のプロジェクトの分が混ざる                                |
| 選ぶ処理を通らなければ、メモは入らない                                                                  | 直し忘れがあっても、よそのリポジトリのメモが漏れる側には倒れない                                                                         |
| `tools/skill-tools/.gitignore` に `repo-notes/` を足し、新しい版はメモをこの除外より先に扱う            | 古い skill-tools は、選ぶ処理を知らず全リポジトリの分を配ってしまう。古い版も source のこのファイルを読むので、これで 1 つも配らなくなる |
| 選んだメモは、本体と同じく manifest にハッシュを記録する                                                | 更新・drift の検査・書き戻しを今の仕組みのまま使える。設定を変えたときも、次の `skills update` で増減する                                |
| `skills upstream` は、自分の `repo_id` の新しいメモを、`--include-new` なしでも書き戻す対象にする       | メモを書いた後の操作を 1 つにする。ほかの新しいファイルの扱いは変えない                                                                  |
| ほかのリポジトリのメモへの変更は書き戻さず、名前を出して飛ばす。`--force` でも同じ                      | メモは、そのリポジトリの事情を知る側が直す                                                                                               |
| `repo-notes/` に記録の無いファイルがあれば、`skills update`・`remove`・`sync` は終了コード `4` で止まる | 今の動作では、記録に無いファイルはフォルダごと消え、`note:` が出るだけ。メモは作り直せない                                               |
| link 方式と `--global` には、メモを入れない。`note:` で知らせ、Step 5 の `notes show` を案内する        | どちらも 1 つの写しを複数のリポジトリで共有するので、リポジトリごとに選べない                                                            |

- **止める検査は、フォルダを置き換える・消す処理の共通部分に置く。** `skills update`・`remove`・`sync`、`--overwrite` での入れ直し（copy から link への変更を含む）、`store update`、`store gc` のすべてに効かせる。リンク先で書いたファイルは共有ストアに入り、別のプロジェクトからの更新でも消えるため。
- 検査で数えないもの: 配布から除外されるファイル（キャッシュなど）と `.DS_Store`、これから入れる内容に同じパス・同じハッシュで含まれるファイル。後者が無いと、GitHub の source にパッチで取り込まれた後も止まり続ける。`remove --keep-files` は何も消さないので止めない。
- 止まったときのメッセージには、`skills upstream <skill>`（残す）と `--force`（捨てる）の両方を出す。GitHub の source では `--patch` を案内する。`--patch` にも、自分の新しいメモを `--include-new` なしで含める。
- link 方式の `skills upstream` は、メモを書き戻さない。共有ストアの記録に 1 つのリポジトリのメモが入り、次の更新で消えるため。元のフォルダに直接書くよう案内する。
- **`repo-notes/` で外すのは `.gitignore` のその 1 行だけで、`.env`・`.venv/` などの除外はメモにも効かせる。** 今の `BundlePolicy.keep` は除外を 1 つにまとめて判定するので、判定ごと飛ばすと、メモの中の `.env` が公開リポジトリへ書き戻される。テストで固定する。
- 古い版でも、`.skill-tools` の `include:` が勝つので、メモの中の `uv.lock` だけは配られる。メモには Markdown だけを置く決まりにし、書き戻すときもそれ以外を飛ばす。
- メモは `repo-notes/<repo_id>/` の直下に置き、サブフォルダを作らない。ファイルの親フォルダがそのまま `repo_id` になり、一覧（Step 5）でも迷わない。
- `repo-notes/` の下の `SKILL.md` は、別のスキルとして登録しない。今の `_skill_entries` は登録ルートの下のすべての `SKILL.md` を拾い、frontmatter が無ければカタログ全体が止まる。
- サブフォルダで実行すると、プロジェクトの `skill-tools.yaml` を読まず、`repo_id` は `origin` の値になる（Step 1 で確認）。別名を付けたリポジトリの本当の名前でメモを書き戻さないように、プロジェクトのルートの設定を使っていることを確かめる。
- `repo_id` を変えると、書き戻していないメモは「ほかのリポジトリの分」になり、`update` は止まり `upstream` は飛ばす。フォルダ名を新しい `repo_id` に変えるよう、メッセージで案内する。
- `repo_notes` はグローバル設定にも書ける。プロジェクトの一覧があれば、連結せずに置き換える。
- メモだけを書き戻したときは、「`meta.version` を上げる」と案内しない。上げると、全リポジトリに更新が届く。
- ハッシュの使い回しのキーに、選んだ `repo_id` を加える。
- 書き戻すときは、書き先が公開されうることを stderr に出す: `note: repo notes become part of the source repository; do not include secrets or private names`。
- 選んだ `repo_id` のメモが元に無いのは普通の状態なので、警告しない。`repo_notes.include` に書いた ID がどのスキルにも無いときだけ警告する（打ち間違いの検出）。
- lockfile のハッシュにはメモも入る。fork では `origin` が変わって `--locked` が合わなくなるので、lockfile を使うプロジェクトでは `repo_id` を設定に書くよう docs で勧める。
- メモだけの変更では `meta.version` が上がらない。更新の要否はハッシュで決まるので、そのリポジトリにだけ更新として届く。Step 2 の表示では、メモの変更をほかのファイルと分けて出す。
- 設定に新しいキーを書くと、古い skill-tools の全コマンドが終了コード `2` になる。CHANGELOG に書く。

## 計画との差分

- 止める検査は `skill_tools/install/note_guard.py`（新規）に置いた。
- `skills install --overwrite` と `store gc` には `--force` が無いので、捨てる方法として「ファイルを消す」を案内する。
- 読まれない `skill-tools.yaml`（サブフォルダでの実行、`--config`）に `repo_id` があるときは、`origin` を使わず「自分の `repo_id` は無し」とする。書き戻しは理由を出して飛ばす。
- `.gitignore` の行は `repo-notes/` のままにする。`/repo-notes/` と書くと、古い版が「安全でないパターン」としてエラーにする。
- link 方式と `--global` の `note:` は、まだ無い `notes show` ではなく、source での場所を示す。Step 5 で差し替える。

## ルール更新ポイント

- アンブレラの `maintenance/docs/skill-tools-contract.md` — `repo-notes/` の置き方と、`.gitignore` の `repo-notes/` の行を消してはいけない理由。`tools/` のポインタを更新するコミットに入れる。使い方の基準は Step 5 で書く。

## 作業単位

- [x] 記録の無いメモがあるときに止める検査（ストアを含む）と、`.gitignore` の除外
- [x] メモの選び方と設定、`skills install`・`update`・`sync`・`status`・`adopt`・`diff` への反映
- [x] `skills upstream` での書き戻し
- [x] link 方式・`--global`・lockfile の扱いと docs

## 進め方

- **実行主体**: メイン。2 つ目の作業単位は、選び方がそろわないと `status` が常に「古い」と出るので、途中でコミットしない。
- 検証: リポジトリ A・B の 2 つを用意し、次を確かめる。A に B のメモが入らない。`include` に B を足すと入り、外すと消える。A で書いたメモが元に戻り、B の本体は更新扱いにならない。`status --all-projects` と `skills installed --unmanaged --all-projects` で、互いの結果が混ざらない。リンク先に書いたメモが `store update`・`store gc` で消えない。メモの中の `.env` が配布・書き戻し・`--patch` のどれにも出ない。1 つ前の版の CLI で同じ source から導入すると、メモが 1 つも入らない。
