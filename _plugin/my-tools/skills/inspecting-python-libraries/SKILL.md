---
name: inspecting-python-libraries
description: "Downloads a PyPI distribution (wheel, or sdist when there is no wheel) and writes a local index of its files, public names, and signatures so the agent can read a Python library as a primary source. Also locates one definition by name and compares two versions. Use when you need to inspect shipped files, public module surface, signatures, implementation, or what changed between versions — not docs. Triggers: wheel をダウンロードする, 配布物の中身を読む, inspect a published package, read the actual source of a PyPI library. Prefer `use-context` for official docs, setup, and migration guides; `grep-app` for how other repos use the library."

# 前提条件: `pyinspect` が PATH 上にインストール済み
# (`uv tool install --editable tools/pyinspect`)であること。このスキルはインストール・
# セットアップは一切行わない。API キー不要。`PYINSPECT_MAX_BYTES` は任意上書き
# （未設定でも動く。requires_env には書かない）。
# このスキルの設計意図・前提条件の背景は同階層の README.md 参照（人間のメンテナ向け）。
allowed-tools: "Bash(pyinspect *) PowerShell(pyinspect *)"
meta:
  tag: []
  requires_repo_tools: pyinspect
  requires_env: none
  dependencies: none
  requires_install: uv tool install --editable tools/pyinspect
  requires_hooks: none
  requires_skills: none
  status: experimental
  description: no description
  version: 1.0.10
---

## エントリポイント: `pyinspect` コマンド

フラグの正本は `--help`。オプション表は転記しない。毎回実行しなくてよい。
未インストール確認やフラグ確認が必要なときだけ `pyinspect --help` を実行する。

未インストール・エラーが出た場合はこのスキルでは対処しない。ユーザーに
`tools/pyinspect/README.md` のセットアップ手順を案内する。

## 最初に見るべき判断フロー

```text
1. 欲しいのは公式ドキュメント・セットアップ・移行ガイドの文章か?
   Yes -> use-context（このスキルは使わない）
   No  -> 2へ

2. 欲しいのは他リポジトリでの実使用例か?
   Yes -> grep-app（このスキルは使わない）
   No  -> 3へ

3. 欲しいのは配布物の中身・実装・実際の公開モジュールか?
   Yes -> pyinspect（このスキル）
   No  -> 通常の知識または別ツール
```

シグネチャや実装の確認は 3。Microsoft/Azure 公式ドキュメントは `ms-learn`。一般 Web は `tav-cli` / `web-lookup`。

npm のパッケージは対象外（`inspecting-npm-packages`）。

入力は PyPI 名と任意バージョンだけ。extras / URL / git+ は対象外。lockfile / `pyproject.toml` のパスを specifier に渡さない。

このリポジトリで使っている版なら `uv.lock` / `pyproject.toml`（無ければ `pip` lock 等）を読んで `name==version` にする。分からなければ latest。

## 起動

リポジトリルートで実行する。stdout のパスは cwd 相対なので、印字されたパスをそのまま Read する。

```text
pyinspect <name>
pyinspect <name>==<version>
pyinspect <name>==<version> --symbol Class.method
pyinspect <name>==<old> --diff <new>
```

目的で選ぶ。

- 関数・クラス・メソッドの場所やシグネチャだけ知りたい → `--symbol`。索引を読まずに、出た行の範囲だけ Read できる。
- 版の違いを知りたい → `--diff`。公開クラスのメソッド・属性の違いも出る。シグネチャが抜粋で切れているものと、名前だけのものは、版ごとに `--symbol` で引く。比べるのはルート直下で公開されているクラスだけなので、サブモジュールだけにあるクラスの違いも版ごとに `--symbol` で引く。
- 全体の構成や公開名を知りたい、または名前が分からない → フラグなしで索引を読む。

版を省略したら毎回 latest を PyPI に問い合わせる。版を付ければ、取得済みのものは通信なしで読める（オフラインでも可）。同じ版で何度実行してもよいので、キャッシュディレクトリを手で探して省略しない。取得済みの版が yanked になったか、wheel が後から追加されたかを確かめるときだけ `--refresh` を付ける。

大きいパッケージの初回取得は時間がかかることがある（進捗は出ない）。ハングと決めつけない。取得自体をスキル読み込み時に走らせない。`--help` 以外の動的注入はしない。

最初は `--import` なしで起動する。公開名とシグネチャは、コードを実行しない索引の Public surface で足りることが多い。`--import` は、Public surface に `Partial` と出たときなど、実行時に決まる名前が要るときだけ付ける。**対象のパッケージだけでなく依存のコードも、ユーザーと同じ権限で動く。** `--module` は `--import` 必須。

`--import` が失敗しても、stdout にパスがあれば索引を Read する。Import 節の理由が `pass --module` なら、一度だけ付けて再実行する。それ以外なら繰り返さず、Public surface とソースを読む。

## 結果の読み方

stdout は `index.md` のパスだけ（`--diff` は比較結果のパス）。中身は出ない。`--symbol` だけは `パス:開始行-終了行: シグネチャ` を直接出す。

1. 終了コードが非 0 でも、stdout にパスがあれば Read する（実体が取れない・サイズ超過・import 失敗でも索引は成果物）。`--symbol` 以外でパスが無いとき（パッケージ/版が 404 など）だけ諦める。
2. `--symbol` で stdout が空なら、終了コードと stderr を見る。
   - 6: 一致する定義が、同じ配布物の基底クラスを含めて無い。stderr に出る基底クラスがほかの配布物のものなら、その配布物で引き直す。無ければ大文字小文字と名前を見直し、索引の Public surface か Grep で探す。関数の中で作られる名前（`self.x = ...` だけの属性など）は出ない。
   - 4: ソースを取得できていない。名前が無いという意味ではない。stderr の索引のパスを Read し、Status で理由を見る。
   - それ以外: 取得に失敗している（パッケージ/版が 404、通信の失敗など）。stderr の理由に従う。通信の失敗で手元にある版が示されたら、その版を付ければ読める。
3. 継承したメンバーは、引いたクラスではなく定義したクラスの名前で出る（継承元は stderr）。別のクラスが出ても誤りではない。追えない基底クラスの注意が stderr にあれば、そちらが先に定義している可能性がある。
4. 索引では、公開名と定義の場所を Public surface で先に見る。`Partial` とあれば、名前の欠けや余分がありうる。無い名前を「存在しない」と断定せず、ソースで確かめる。
5. Recommended paths は入口のヒントであり完全リストではない。目的のファイルは Public surface の場所か File tree から選ぶ。Status のファイル名が sdist なら、ビルドで作られるファイル（拡張モジュールや生成コード）は入っていない。`.pyd` / `.so` は読めないので、隣の `.py` / `.pyi` を読む。
6. Large files にあるファイルは丸ごと読まない。`--symbol` か Grep で行を絞ってから、その範囲を Read する。File tree で `collapsed` と畳まれたディレクトリの中や、truncated で切れた分は、`tree/` を Glob・Grep で探す。一覧に無いことを「存在しない」と判断しない。広く読む必要があれば `aim --parallel`（`aim-cli`）。
7. 索引本文も個別ファイルもチャットに貼らない。必要なパスだけ Read する。
8. 解釈・要約は CLI もスキルもやらない。`--diff` も破壊的変更かどうかは判定しない。`Removed members` に出ても、`self.x = ...` やデコレータで今も使えることがあるので、使えないと言う前に新しい版のソースで確かめる。エージェントがファイルを読んで判断する。
