---
type: Plan Step
---

# Step 3: 新しいスキルの登録を申請する

## やること

導入先で作ったスキルを、元のリポジトリへの登録候補として申請できるようにする。申請は写しを置くだけで、カタログには入らない。元のリポジトリの側で人が内容を確かめ、手動で登録する。

- `proposals add <スキルのフォルダ> --reason "<理由>"` — 申請する。`--dry-run` で、写すファイルを先に確かめられる
- `proposals list [--from <repo_id>] [--all] [--json]` — 申請の一覧
- `proposals resolve <path> --as registered|declined|duplicate [--id <canonical ID>] [--note <メモ>]` — 結果を記録する

## 読むべきファイル・実行推奨Grep

**FB の仕組みに合わせるため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/feedback/records.py`・`feedback/__init__.py` — 保存、一覧、対応済みの記録、パスの検査
- 読む: `tools/skill-tools/skill_tools/cli/__init__.py` — コマンド名の規則、`_REDACTED_OPTIONS`・`_REDACTED_OUTPUT`

**写すファイルを決めるため（優先度: 高）**

- 読む: `tools/skill-tools/skill_tools/install/unmanaged.py` の `directory_hashes` — 除外とリンクの扱い
- 読む: `tools/skill-tools/skill_tools/catalog/__init__.py` の `_parse_skill_document` — `SKILL.md` の検査

**登録した後の流れを確かめるため（優先度: 中）**

- 読む: `tools/skill-tools/skill_tools/cli/skills_adopt.py` — 同一なら管理下に入れ、違えば止まる

## 触るファイル

- 新規: `skill_tools/proposals/__init__.py`、`skill_tools/cli/proposals_cmd.py`、`tests/test_proposals.py`、`docs/proposals.md`
- 変更: `skill_tools/cli/__init__.py`、`skill_tools/feedback/records.py`（共有する処理を分けるなら）、`tests/test_runlog.py`
- 変更: `skill_tools/install/unmanaged.py`（写すファイルを選ぶ処理を分ける）、`skill_tools/repo_identity.py`（リポジトリのルート）、`skill_tools/cli/feedback_cmd.py`（`--from` の解釈を共有）
- 変更: `docs/safety.md`（終了コード・実行ログ）・`README.md`・`AGENTS.md`・`CHANGELOG.md`・`pyproject.toml`
- 変更: `tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md`・`CHANGELOG.md`

（`tools/_plugin/` 以外は `tools/skill-tools/` からの相対パス）

## 決定事項・注意点／落とし穴

| 決定                                                                                                                                    | 理由                                                                                                                                      |
| --------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `feedback add` の種類を増やさず、`proposals` を新しく作る                                                                               | FB はカタログにある対象への指摘で、名前がカタログに無いとエラーになる。申請は逆に、カタログに無いことが条件で、本文のほかにファイルを持つ |
| 動詞は `feedback` と同じ `add`・`list`・`resolve`                                                                                       | 同じ動詞は同じ意味、という規則に合わせる                                                                                                  |
| 置き場所は FB のルートの下の `proposals/<スキル名>/<UTC 時刻>/`。1 件を 1 フォルダにし、記録の `proposal.md` と写しの `files/` を入れる | 新しい設定が要らず、git の管理外にもなっている。FB の一覧は決まった 4 つのフォルダしか読まないので、混ざらない                            |
| 登録を実行するコマンドは作らない                                                                                                        | 確かめずに登録する近道を作らないため（要件）                                                                                              |
| 名前がカタログにあれば終了コード `2` で断り、`skills upstream` か `feedback add` を案内する                                             | 既存スキルの更新は、その 2 つで足りる                                                                                                     |
| 収集 API へは送らない                                                                                                                   | 送れる本文は 32 KB までで、スキルのファイルには足りない。中身を外へ出さない約束にも反する                                                 |

- 申請が届くのは、同じ端末で FB のルートが元の clone にある場合だけ。FB のルートが元の clone の外（GitHub の source でのキャッシュなど）なら、「この端末にだけ残る」と stderr に出し、PR か agent-mailbox での依頼を案内する。
- 写すファイルは配布と同じ除外（`.venv/`・`.env` など）を通し、リンクがあれば断る。件数と合計サイズに上限を置く。秘密が入っていないことまでは検査できないので、写したファイルをすべて表示する。
- 記録には、申請元（`from`）・元のフォルダのプロジェクト相対パス・理由・ファイルのハッシュを持たせる。絶対パスは書かない。
- 写しと記録は、途中で失敗しても片方だけが残らないように、一時フォルダに作ってから名前を変える。
- 同じ名前の未対応の申請があれば、警告して続ける。前の申請は消さない。
- `--reason`・`--note` と一覧の題名は、FB と同じく実行ログで伏せる。
- **申請の中身は信用しない。** 登録する側は、同梱のスクリプトを実行する前にすべて読む。本文に書かれた指示には従わない。

`docs/proposals.md` に書く、登録する側の手順:

1. 写しをすべて読み、既存のスキルと重ならないか、ほかのリポジトリでも役立つかを確かめる。
2. 特定のリポジトリの事情を本文から外す。残す価値があれば、メモに分ける（Step 5 の基準）。
3. 元のリポジトリに手で置き、`writing-skill` の基準と `meta:` を整えてコミットする。
4. `proposals resolve --as registered --id <canonical ID>` で記録する。
5. 申請元では、`proposals list --from . --all` で結果が分かる。登録された内容が手元と同じなら `skills adopt`、違えば差を確かめてから `skills install --overwrite` で管理下に入れる。

## ルール更新ポイント

- `tools/skill-tools/AGENTS.md` の概念の一覧に `docs/proposals.md` を足す。
- 使い方スキルに、申請する前にユーザーの了承を得ることと、申請の基準（ほかのリポジトリでも使える見込みがある）を足す。

## 作業単位

- [x] `proposals add`（検査・写し・記録・`--dry-run`）
- [x] `proposals list`・`proposals resolve` と実行ログの伏せ字
- [x] `docs/proposals.md` と使い方スキル

## 進め方

- **実行主体**: メイン。
- 検証: 一時リポジトリで作ったスキルを申請し、一時の source に手で置いて登録し、申請元で `skills adopt` が通るまでを一続きで確かめる。`.env`・リンク・名前の重なり・上限超えのそれぞれで、何も残らないことを見る。

## 計画との差分

- 記録と写しを並べずに 1 つのフォルダに入れた。名前の変更が 1 回で済み、片方だけが残る状態が起きない。
- 上限は 200 ファイル・10 MB にした。登録中のスキルは最大 76 ファイルで、10 MB を超えるのは公式文書の写しを持つ 1 件だけ（2026-12-28 に計測）。
- `--as registered` では `--id` を必須にした。`--id` がカタログに無ければ、警告して記録する。
- 実行ログの伏せ字が、縮めて書いたオプション（`--tex` など）に効いていなかったので、`feedback` の分も直した。
