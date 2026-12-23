---
name: inspecting-npm-packages
description: "Downloads an npm package tarball and writes a local index of its files, entry points, public names, and signatures so the agent can read a JavaScript/TypeScript library as a primary source. Also locates one definition by name and compares two versions. Use when you need to inspect shipped files, public exports, type definitions, signatures, implementation, or what changed between versions of an npm package — not docs. Triggers: npm パッケージの中身を読む, 型定義やシグネチャを確認する, npm の版の違いを調べる, inspect a published npm package, read the actual source of an npm library. Prefer `use-context` for official docs, setup, and migration guides; `grep-app` for how other repos use the library; `inspecting-python-libraries` for PyPI."

# 前提条件: `npminspect` が PATH 上にインストール済み（Node.js 22 以上と pnpm が要る）であること。
# このスキルはインストール・セットアップは一切行わない。API キー不要。`NPMINSPECT_OUTPUT_DIR` と
# `NPMINSPECT_MAX_BYTES` は任意上書き（未設定でも動く。requires_env には書かない）。
# このスキルの設計意図・前提条件の背景は同階層の README.md 参照（人間のメンテナ向け）。
allowed-tools: "Bash(npminspect *) PowerShell(npminspect *)"
meta:
  tag: []
  requires_repo_tools: npminspect
  requires_env: none
  dependencies: none
  requires_install: cd tools/npminspect && pnpm install && pnpm build && pnpm add -g .
  requires_hooks: none
  requires_skills: none
  status: experimental
  description: npm パッケージの配布物を取得し、公開名・シグネチャ・実装・版の違いを一次ソースとして読む
  version: 1.0.2
---

## エントリポイント: `npminspect` コマンド

フラグの正本は `--help`。オプション表は転記しない。毎回実行しなくてよい。
未インストール確認やフラグ確認が必要なときだけ `npminspect --help` を実行する。

未インストール・エラーが出た場合はこのスキルでは対処しない。ユーザーに
`tools/npminspect/README.md` のインストール手順を案内する。

## 最初に見るべき判断フロー

```text
1. 欲しいのは公式ドキュメント・セットアップ・移行ガイドの文章か?
   Yes -> use-context（このスキルは使わない）
   No  -> 2へ

2. 欲しいのは他リポジトリでの実使用例か?
   Yes -> grep-app（このスキルは使わない）
   No  -> 3へ

3. PyPI のパッケージか?
   Yes -> inspecting-python-libraries（このスキルは使わない）
   No  -> 4へ

4. 知りたい版が手元の node_modules にあり、読むファイルも分かっているか?
   Yes -> そのファイルを直接 Read / Grep する（CLI は要らない）
   No  -> npminspect（このスキル）
```

node_modules に版があっても、公開名の一覧・定義の検索・版の比較には `npminspect` を使う。

入力は npm の名前（`@scope/name` も可）と、完全な版か dist-tag（`next@canary`）。範囲（`^1.2.0`）・URL・`npm:` の別名・私設レジストリは対象外。

このリポジトリで使っている版を調べるなら、`pnpm-lock.yaml`（または `package-lock.json`・`yarn.lock`）から解決済みの版を読んで `name@version` にする。`package.json` の範囲をそのまま渡さない。lockfile に複数の版があれば、対象のワークスペースが使う版を選ぶ。分からなければ latest。

「4 系」のようにメジャーだけ指定されたら、版を省略して latest を取り、出たパスの版がその系列かを確かめる。違えば完全な版を選んで付け直す。

## 起動

```text
npminspect <name>
npminspect <name>@<version>
npminspect <name>@<version> --symbol Class.method
npminspect <name>@<old> --diff <new>
npminspect <name>@<version> --import
```

目的で選ぶ。

- 関数・クラス・型・メソッドの場所やシグネチャだけ知りたい → `--symbol`。索引を読まずに、出た行の範囲だけ Read できる。実装の場所が分かれば `implementation of` の行も出る。入口を絞るなら `zod/v4#ZodString`、ルートの入口なら `zod#ZodString` の形。`$` を含む名前は、シェルに展開されないよう単一引用符で囲む。
- 版の違いを知りたい → `--diff`。シグネチャが抜粋で切れているものと、名前だけのものは、版ごとに `--symbol` で引く。
- 実行時の公開名を知りたい → まずフラグなしで索引を読む。Public surface が `Partial` で、しかもソースの Grep でも名前が決まらないときだけ `--import`（`lodash` など）。対象と依存のコードがユーザーと同じ権限で動くので、既定では使わず、使う前にユーザーに確認する。別の入口は `--module ./sub`。
- 全体の構成や公開名を知りたい、または名前が分からない → フラグなしで索引を読む。

版を省略するか dist-tag を付けると、毎回レジストリに問い合わせる。完全な版なら、取得済みのものは通信なしで読める（オフラインでも可）。同じ版で何度実行してもよいので、キャッシュディレクトリを手で探して省略しない。取得済みの版が deprecated になったかを確かめるときだけ `--refresh` を付ける。

大きいパッケージの初回取得は時間がかかることがある（進捗は出ない）。ハングと決めつけない。インストールスクリプトは実行しない。パッケージのコードも、`--import` を付けない限り実行しない。

## 結果の読み方

stdout は `index.md` のパスだけ（`--diff` は比較結果のパス）。中身は出ない。`--symbol` だけは `パス:開始行-終了行: シグネチャ` を直接出す。パスは印字されたまま Read する。

1. 終了コードが非 0 でも、stdout にパスがあれば Read する（サイズ超過などで実体が無くても索引は成果物）。`--symbol` 以外でパスが無いとき（パッケージ/版が 404 など）だけ諦める。
2. `--symbol` で stdout が空なら、終了コードと stderr を見る。
   - 6: 一致する定義が無い。stderr に依存の名前が出ていれば、その依存のパッケージで引き直す。無ければ大文字小文字と名前を見直し、索引の Public surface か Grep で探す。
   - 4: ファイルを取得できていない。名前が無いという意味ではない。stderr の索引のパスを Read し、Status で理由を見る。
   - それ以外: 取得に失敗している（パッケージ/版が 404、通信の失敗など）。stderr の理由に従う。通信の失敗で手元にある版が示されたら、その版を付ければ読める。
3. `--symbol` は複数行出ることがある。同じ名前の値と interface、オーバーロード、別の入口（`zod` の `v3` と `v4` など）はどれも正しい結果なので、使う側が import するものを選ぶ。どれか決まらなければ、`<入口>#<名前>` の形で引き直す。
4. 継承したメンバーは、引いた型ではなく定義した型の名前で出る（継承元は stderr）。メンバーの一覧が欲しいときは、`--symbol` で出た範囲を Read し、`extends` の先の型も `--symbol` で引いて読む。
5. 索引では、公開名と定義の場所を Public surface で先に見る。`Partial` とあれば、名前の欠けや余分がありうる。`external:` は依存からの再 export で、中身は依存のパッケージを引く。無い名前を「存在しない」と断定せず、ソースで確かめる。
6. 型定義が無く、Public surface に `@types/<name>` のコマンドが出ていたら、シグネチャはそちらで引く。`@types` は本体と版がずれることがあるので、挙動は本体のソースで確かめる。
7. 型定義は実行時の挙動を保証しない。既定値・例外・分岐を知りたいときは `implementation of` の行を読む。その行が無ければ、stderr が示す場所を Grep する。
8. Recommended paths は入口のヒントであり完全リストではない。目的のファイルは Public surface の場所か File tree から選ぶ。
9. Large files にあるファイルは丸ごと読まない。`--symbol` か Grep で行を絞ってから、その範囲を Read する。`minified` と付くものは行で絞れないので読まない。File tree で畳まれた所や打ち切られた分は、`tree/` を Glob・Grep で探す。一覧に無いことを「存在しない」と判断しない。`temp/` は gitignore されているので、検索が 0 件なら、`tree/` を検索の起点に直接指定しているか、ignore を無視する指定（`rg --no-ignore`）があるかを確かめる。
10. `--diff` は、Notes があれば先に読む。比べられなかったものや、縮めた一覧がそこに書かれる。関数のオプションの増減などは `types that are not exported` に出る。比べるのは名前と型の宣言だけなので、`No differences` は「挙動も同じ」ではない。挙動の変化は、Files の Changed にある `.js` を両方の版の `tree/` で diff して調べる。
11. `--diff` は破壊的変更かどうかを判定しない。`Removed` に出ても、別の入口や型だけの変更のことがあるので、使えないと言う前に新しい版のソースで確かめる。
12. `--import` の結果は索引の最後の Import 節に出る。`Names only in default` の名前は、名前付きの import ではなく default から使う。終了コード 5 は import だけの失敗で、索引のほかの節は使える。理由が「公開から 7 日未満の依存」なら古い版を試す。ほかの理由なら、同じ指定で繰り返さず、ソースを読む。
13. 索引本文も個別ファイルもチャットに貼らない。必要なパスだけ Read し、解釈はエージェントがファイルを読んで行う。
