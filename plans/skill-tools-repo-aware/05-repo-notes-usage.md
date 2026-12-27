---
type: Plan Step
---

# Step 5: メモを探して読むコマンドと、使う基準

## やること

- `notes list [<skill>] [--from <repo_id>] [--json]` — 元にあるメモの一覧（スキル・リポジトリ・ファイル数・サイズ）。棚卸しにも使う
- `notes show <skill> [--from <repo_id>]` — メモの本文と、元での場所を出す。省くと自分のリポジトリの分
- メモを使ってよい場面、書き方、棚卸しの基準を `docs/repo-notes.md` と使い方スキルに書く。
- link 方式と `--global` でメモを省いたときの `note:`（`skill_tools/cli/skills_common.py` の `note_omitted_repo_notes`）に、`notes show` の案内を足す。
- `skills/` とアンブレラで行う作業を、それぞれの `plans/` に書く。

## 読むべきファイル・実行推奨Grep

**コマンドの形をそろえるため（優先度: 高）**

- 読む: Step 4 で作った `skill_tools/repo_notes.py`、`skill_tools/cli/feedback_cmd.py` の一覧の出し方

**基準の例を実物に合わせるため（優先度: 高）**

- 読む: `skills/plugins/cc-knowledge/skills/claude-cli-use/SKILL.md`・`claude-agent-sdk/SKILL.md` — 試すスキルの候補。メモへの案内を置く場所
- 読む: `skills/plugins/cc-knowledge/skills/writing-skill/writing.md` — 本文から分ける基準との重なり

**引き継ぎ先を決めるため（優先度: 中）**

- 読む: `maintenance/plugin/skills/skill-dogfooding/SKILL.md`・`maintenance/docs/skill-risk-maintenance.md` — 棚卸しを組み込める周回があるか
- 読む: `maintenance/docs/skill-md-commits.md`、`site/skills-site/scripts/build-catalog.mjs` — 版の検査と、サイトに載るファイル

## 触るファイル

- 新規: `skill_tools/cli/notes_cmd.py`、`tests/test_notes_cmd.py`、`docs/repo-notes.md`
- 変更: `skill_tools/cli/__init__.py`・`README.md`・`AGENTS.md`・`CHANGELOG.md`・`pyproject.toml`
- 変更: `tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md`・`CHANGELOG.md`
- 新規: `skills/plans/` とアンブレラの `plans/` に 1 つずつ（内容は下）

（リポジトリ名で始まらないものは `tools/skill-tools/` からの相対パス）

## 決定事項・注意点／落とし穴

| 決定                                                                                   | 理由                                                                                                  |
| -------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `notes` は元を直接読み、導入の方式や設定に関係なく使える                               | 設定を変えずに、必要になったときだけほかのリポジトリの例を見られる。link 方式と `--global` でも読める |
| `notes` に書き込みの動詞は作らない                                                     | 書く場所は導入先のファイルで、戻すのは `skills upstream`。入口を増やすと、気軽なメモ置き場になる      |
| メモを読む案内は、`SKILL.md` に案内を書いたスキルだけに置く。全スキルには広げない      | 案内が無いスキルのメモは読まれないので、使うスキルを選ぶことがそのまま歯止めになる                    |
| ほかのリポジトリのメモは参考として扱い、自分のメモや本文と食い違えば自分の側を優先する | 前提になる版や制約がリポジトリごとに違う                                                              |

`docs/repo-notes.md` に書く基準（使い方スキルには要点とリンクを置く）:

**使ってよいのは、次の 3 つをすべて満たすときだけ。迷ったら書かない。**

1. ツールやライブラリを使うためのスキルである（例: `claude-cli-use`・`claude-agent-sdk`）。
2. そのリポジトリで実際に試して分かった具体的な内容で、公式文書や一般論では分からない。
3. 無いと、次に同じスキルを使うときに同じ調査や失敗を繰り返す。

| 書きたいこと                                             | 書く場所                                  |
| -------------------------------------------------------- | ----------------------------------------- |
| どのリポジトリでも役立つ                                 | スキルの本文（`skills upstream` か FB）   |
| そのスキルを使わないときにも要る、リポジトリの規約や構成 | そのリポジトリの `CLAUDE.md`・`AGENTS.md` |
| 今の作業の記録や進み具合                                 | プランなど。スキルには書かない            |
| 秘密・公開できない名前や内容                             | 書かない                                  |
| 上のどれでもなく、3 つの条件を満たす                     | `repo-notes/<repo_id>/`                   |

**書き方**: 1 リポジトリ 1 スキルにつき、まず `README.md` 1 つ。Markdown だけを置き、サブフォルダは作らない。確かめた日と、ツールやライブラリの版を書く。結論と、それを使っているファイルの場所を書き、コードを長く写さない。

**棚卸し**: `notes list` で一覧し、1 件ずつ次のどれかに決める。2 つ以上のリポジトリに同じ内容があれば本文へ移して消す。確かめた版が古ければ、確かめ直すか消す。リポジトリが無くなった、または 3 つの条件を満たさなくなれば消す。

別のプランに書くこと:

- **`skills/`**: `claude-cli-use` と `claude-agent-sdk` の 2 つだけで試す。`SKILL.md` に「`repo-notes/` に自分のリポジトリの分があれば先に読む。無ければ進む」と案内を足す。使った結果を見てから、ほかのスキルへ広げるかを決める。着手条件は、Step 4 の `.gitignore` の除外を含む `tools/` が push され、アンブレラの `main` のポインタも進んでいること。逆の順だと、古い skill-tools が全リポジトリのメモを配る。
- **アンブレラ**: スキルの `CHANGELOG.md` の形式の検査と、書く基準（Step 2）。棚卸しを定期的に行う手順。`repo-notes/` を skills-site に載せるかどうか。プラグインとして入れると全リポジトリのメモが入ることの確認。`maintenance/docs/skill-tools-contract.md` にスキルの `CHANGELOG.md` の扱いを足すこと。

- プランを作るときに、各リポジトリの未完了のプランを `just plans` で確かめる。

## ルール更新ポイント

- `tools/skill-tools/AGENTS.md` の概念の一覧に `docs/repo-notes.md` を足す。
- 使い方スキルの節は、使わない場面から書き始める。

## 作業単位

- [x] `notes list`・`notes show`
- [x] `docs/repo-notes.md` と使い方スキル
- [x] `skills/plans/` のプランを書く
- [x] アンブレラの `plans/` のプランを書く

## 進め方

- **実行主体**: メイン。
- 検証: 基準の文書だけを渡したサブエージェントに、メモにすべき例とすべきでない例を混ぜて 6 件ほど判定させる。すべきでない例をメモにすると答えたら、基準を直す。

## 計画との差分

- 基準の文書だけを渡した判定（8 件）で、メモにすべきでない 5 件はすべて外れ、すべき 2 件は残った。1 件（公式文書の内容）は表の順番の矛盾で「本文」にもなったので、行を入れ替えた。一般論とリポジトリ固有の部分を分ける決まりと、案内の無いスキルには書かない決まりも足した。直した後の再判定はしていない。
- `docs/repo-notes.md` に合わせ、`docs/safety.md`・`configuration.md`・`link-mode-and-store.md`・`upstream.md` にも 1 文ずつ足した。
- 書いたプラン: `skills/plans/repo-notes-trial.md`（`7c13d0e`）と、アンブレラの `plans/skill-changelog-and-notes-upkeep.md`（`af58634`）。レビューは各 1 回受け、指摘を反映した。
