# inspecting-npm-packages スキルについて

`tools/npminspect/` の `npminspect` CLI を、Claude が会話の中からすぐ使えるようにするためのスキル。このファイルは人間のメンテナ向けで、設計意図と前提条件を説明する。Claude が実行時に読むのは [SKILL.md](SKILL.md) であり、こちらは参照しない。

## なぜこのスキルがあるか

- `use-context`（Context7）はドキュメント索引。npm の tarball に入っている型定義・実装・公開面と、版どうしの違いは対象外。その穴を埋める。
- CLI の `--help` だけでは「いつ `node_modules` を直接読めば足りるか」「非 0 終了でも索引を Read するか」「索引・`--symbol`・`--diff` のどれを使うか」が固定されない。スキルは判断だけを持つ。
- PyPI 用の [inspecting-python-libraries](../inspecting-python-libraries/README.md) とは統合しない。前提の CLI が違い、`requires_repo_tools` と `allowed-tools` を分けたほうが、片方だけ入れた端末でも正しく動く。

## 前提条件（重要）

- `npminspect` コマンドは事前にインストール済みであること（Node.js 22 以上と pnpm が要る）。
  手順は `tools/npminspect/README.md`。`dist/` は Git に入らないので、ビルドしてから入れる。
  このスキルはインストール処理を一切行わず、CLI 本体も同梱しない
- `pnpm add -g .` はリンクなので、CLI を更新したら `tools/npminspect` で `pnpm build` し直す
- API キー不要。`NPMINSPECT_OUTPUT_DIR`・`NPMINSPECT_MAX_BYTES` は任意上書き
- 未インストールでこのスキルが呼ばれた場合、Claude はこのスキルではエラーに対処せず、
  `tools/npminspect/README.md` の手順をユーザーに案内する

## 他のスキルとの境界

| 欲しいもの                                                   | 使うもの                      |
| ------------------------------------------------------------ | ----------------------------- |
| 公式ドキュメント・セットアップ・移行ガイドの文章             | `use-context`                 |
| 他リポジトリでの実使用例                                     | `grep-app`                    |
| PyPI の配布物                                                | `inspecting-python-libraries` |
| npm の配布物の中身・型定義・実装・公開名・版の違い           | このスキル                    |
| 手元の `node_modules` にある版の、場所が分かっているファイル | 直接 Read（スキル不要）       |

## 情報源と保守

- CLI 本体の設計意図・フラグ・終了コードの一次情報は `tools/npminspect/README.md` と `npminspect --help`
- SKILL.md には判断だけを書く。オプション表・終了コード表は転記しない
- `skills/CATALOG.md` / `.claude-plugin/skill-catalog.json` は手編集しない（コミット時 lefthook）
