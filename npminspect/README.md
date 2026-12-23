# npminspect — npm パッケージの取得と索引

npm で公開されているパッケージの **tarball を取得・展開**し、メタデータ・入口・公開名とシグネチャ・ファイルツリー・先に読むパスを `index.md` に残す CLI。ドキュメントでは足りないときに、配布物の中身を一次ソースとして読むために使う。PyPI 版は [pyinspect](../pyinspect/README.md)。

解釈・要約はしない。パッケージのコードもライフサイクルスクリプトも実行しない。stdout には `index.md` のパスだけを出し（`--symbol` は一致した定義の行を出す）、中身はエージェントが Read する。

## 前提条件

- Node.js 22 以上、pnpm
- API キー不要

## インストール

このリポジトリ（アンブレラ）の中でビルドし、グローバルに入れる。

```bash
cd tools/npminspect
pnpm install
pnpm build
pnpm add -g .
```

## 使い方

```bash
# 版省略: dist-tag の latest。毎回レジストリで解決し、確定した版でキャッシュする
npminspect zod

# 版の指定。キャッシュにあれば通信しない
npminspect zod@4.1.0
npminspect @types/node@22.0.0

# ほかの dist-tag
npminspect next@canary

# キャッシュ済みの版でも、レジストリの情報（deprecated など）を取り直す
npminspect zod@4.1.0 --refresh

# 定義の場所とシグネチャ、実装の場所を引く（索引を読まずに、必要な行だけ読める）
npminspect zod@4.1.0 --symbol ZodString.min

# 有効な設定と、その出どころを表示する
npminspect --show-config
```

フラグの正本は `npminspect --help`。版の範囲（`^1.2.0`・`1.x`・`v1.2.3`）、URL、`npm:` の別名、公式以外のレジストリには対応しない。

## 出力契約

- stdout: `index.md` のパス 1 行だけ（Windows でも `/` 区切り）。cwd の下なら相対パス、それ以外は絶対パス。そのまま開ける。例外は `--symbol`（下の節）
- stderr: 失敗の理由、`deprecated` のメッセージ、metadata-only になった理由
- キャッシュ: `temp/npm-inspect/<name>/<version>/`（既定では git ルートの下。スコープ付きは `@scope/name` の 2 段）。自動では削除しない

| ファイル             | 内容                                                             |
| -------------------- | ---------------------------------------------------------------- |
| `index.md`           | 索引。実行のたびに、下のファイルから作り直す                     |
| `tree/`              | 展開したファイル                                                 |
| `package.tgz`        | 検証済みの tarball                                               |
| `registry.json`      | レジストリの応答と取得日時                                       |
| `types-package.json` | `@types/<name>` があるか。型定義の無いパッケージだけ             |
| `.complete`          | 状態。完了の印を兼ねる。無いか壊れていれば、キャッシュを取り直す |

### 索引

節は Metadata / Status / Recommended paths / Public surface / Large files / File tree の順。

- Metadata の `Type definitions`: `bundled`（同梱）、`none`（無し）、一部の入口だけにあれば `bundled for 1 of 3 entry points`。`@types/<name>` は Public surface に書く
- Metadata の `Entry points`: `exports` のキー（最大 30 件）。無ければ `.` だけ。`null` で塞がれたものは出ない
- Metadata の `Install scripts`: `preinstall`・`install`・`postinstall` のうち、あるもの。実行はしない
- Status の `State`: `fetched`、`metadata-only:over-size`、`metadata-only:unextractable`。`Reason` は使ったファイルとサイズか、実体が無い理由。`Registry checked` はレジストリの情報を取得した日時（UTC）
- 推奨パスは最大 8 件: `package.json`、README（翻訳版は除く）、`.` の型定義と実装、ほかの入口の型定義（無ければ実装）
  - 型定義の入口は、TypeScript の解決（`NodeNext`）に従う。ESM の import で見つからなければ CommonJS の require で探す
  - 実装の入口は、`exports` を `node`・`import`・`default`（次に `node`・`require`・`default`）の条件で辿る。`exports` が無ければ `main`、次に `index.js`
  - `*` を含むパターン、`/` で終わるもの、`.json` は解決しない
- Large files: 50,000 バイト以上の `.js`・`.cjs`・`.mjs`・`.ts`・`.cts`・`.mts` を大きい順に最大 10 件。1 行が平均 300 バイトを超えるものには `minified` と付く。行の範囲では読めない
- File tree では、`test`・`tests`・`__tests__`（入口を含むものを除く）と、同梱の `node_modules` を、件数と合計バイト数の 1 行に畳む。25,000 バイトを超えるときは深いディレクトリから畳み、それでも収まらなければ打ち切って、その旨を書く。一覧に無いファイルも `tree/` にはある

### Public surface

入口（サブパス）ごとに、公開名・定義の場所（`パス:開始行-終了行`）・シグネチャを 1 行ずつ書く。TypeScript の型チェッカーで読むだけで、パッケージのコードは実行しない。

- 型定義があればそれを読み、無ければ JavaScript（ES モジュールと CommonJS）を読む。`Entry` が読んだファイル
- 再 export は、同じパッケージの中なら定義まで追う。値を先に、型だけの名前を後に並べる
- シグネチャは宣言の本文から作る。コメントと関数・クラスの本体は省く。推論した型は書かない（依存が無いので `any` に化けるため）
- `(type only)`: クラスや関数だが、`export type` で公開されているので値としては使えない。`interface` と `type` には付けない
- `(N definitions)`: オーバーロードか、同じ名前の宣言の結合。種類が混ざるときは `(2 definitions: value, interface)` のように書き、値の宣言の場所を出す
- `export =`: `export =` か `module.exports =` の値そのもの。その値のプロパティも公開名に数える
- `external: <指定子>`: 依存からの再 export。依存は取得しないので、中身は分からない。`external: global` は標準ライブラリの型
- `definition not found`: 定義の行が無い。`Record<…>` などから計算で作られた名前か、同梱されていないファイルからの再 export
- `module`: 名前空間としての再 export（`export * as ns`）で、ファイル全体を指す
- `Partial: <理由>`: 一覧が確実ではないという印。依存への `export *`（`vue` など）、実行しないと決まらない export（`lodash` など）、読めるファイルが無い入口に付く
- `Same as`: 公開名と定義がすべて同じ入口。1 つにまとめる
- 入口の型定義がモジュールでないとき（`@types/node`）は、`declare module "fs"` の名前ごとに並べる
- `Globals`: 型定義がグローバルに足す名前。`Syntax errors`: 構文エラーのあるファイル。続きは読めているが、名前が欠けることがある
- 上限は、入口 8 件、入口ごとに 200 件、1 行 160 文字。出なかった入口は名前だけを書く。長い関数は型を省いて `(types omitted)` と書き、それでも長ければ切る
- 型定義が無ければ、`@types/<name>` の有無を 1 度だけレジストリに聞き、あればコマンドを書く。キャッシュだけで済む実行では聞かず、未確認と書く。`deprecated` のもの（中身の無いスタブ）は書かない

解析は 60 秒・約 2 GB まで。超えたら `Not available` と理由を書き、索引のほかの節は作る。

型定義に書かれていない名前（内部の API など）は出ない。逆に、型定義にあっても実行時には無い名前が出ることがある。

### `--symbol`

索引のパスの代わりに、一致した定義を 1 件 1 行で stdout に出す。索引も作る。パッケージのコードは実行しない。

```text
temp/npm-inspect/hono/5.0.5/tree/dist/context.d.ts:475-475: get json(): JSONRespond (in Context)
temp/npm-inspect/hono/5.0.5/tree/dist/context.js:157-163: implementation of Context.json
```

- 形は `<パス>:<開始行>-<終了行>: <シグネチャ>`。パスの起点は索引のパスと同じ。クラス・インターフェース・名前空間などの中の定義には `(in <名前>)` を付ける
- 引ける形は `ZodString`、`ZodString.min`、`zod/v4#ZodString`。`#` の前は import するときの入口で、`@types/node` では `fs#readFile` のようにモジュール名を書く。大文字と小文字は区別する。あいまい検索はしない
- 公開名を先に探し、すべての入口の分を出す（同じ定義は 1 度だけ）。`default` と、`export =` の値の名前でも引ける
- 公開名に無ければ、`tree/` の中の宣言を、名前の末尾との一致で探す（`min` だけでも、メンバーに当たる）。並びは型定義、ほかのファイル、テストと同梱の `node_modules` の順。関数の中の宣言と、圧縮されたファイルは対象外。`#` を付けたときは、ここは探さない
- オーバーロードと、同じ名前の宣言の結合はすべて出す
- メンバーは継承したものも引ける。どのクラスのものかを stderr に書く。パッケージに無い基底クラスがあれば、そちらが定義している可能性があるので、それも書く
- 依存からの再 export は、一致なしとして扱い、依存の名前を stderr に書く
- 最大 50 件で、超えた件数は stderr に出す。シグネチャは 1,000 文字まで。長い関数は型を省いて `(types omitted)` と書き、それでも長ければ切る
- 一致が無い（終了コード 6）・実体が無い（終了コード 4）ときは、stdout は空で、索引のパスを stderr に出す

型定義に当たったときは、実装の場所が分かれば、続けて `<パス>:<開始行>-<終了行>: implementation of <引いた名前>` を出す。この行が増えることは、pyinspect との意図した差。上限の件数には数えない。

1. `.d.ts.map` が指すファイルが `tree/` にあり、その位置の名前が一致すれば、それを使う
2. 無ければ、入口の JavaScript から同じ名前を定義まで辿る。実装での名前は違うことがある（`moment` の `utc` は `createUTC`）。関数・クラス・変数に着いたときだけ使い、圧縮されたファイルは使わない

どちらでも決まらなければ、Grep するとよい場所を stderr に書く。`interface` と `type`、JavaScript の無いパッケージ、公開されていない宣言で 1 が使えないときは、何も書かない。

## 設定

どれも任意。上ほど優先し、キーごとに決まる。記入例は [config.example.toml](config.example.toml)。

1. 環境変数（空文字も「設定済み」とみなし、既定値になる）
2. `.npminspect.toml` — cwd から git ルートまで遡り、近いものが勝つ
3. `$NPMINSPECT_CONFIG_HOME/config.toml` → `$XDG_CONFIG_HOME/npminspect/config.toml` → `~/.config/npminspect/config.toml`
4. 既定値

| キー         | 環境変数                | 既定               | 意味                                                       |
| ------------ | ----------------------- | ------------------ | ---------------------------------------------------------- |
| `output_dir` | `NPMINSPECT_OUTPUT_DIR` | `temp/npm-inspect` | キャッシュのルート                                         |
| `max_bytes`  | `NPMINSPECT_MAX_BYTES`  | `50000000`         | ダウンロードの上限。展開後の合計は、この 10 倍までを受ける |

`.npminspect.toml` に書いた相対パスは、そのファイルのディレクトリ基準。それ以外の相対パスは git ルート基準（git 管理外では cwd）。cwd 基準の pyinspect とは違う。未知のキーや型の間違いは終了コード 2 で止める。

## 取得の方針

1. `GET https://registry.npmjs.org/<name>/<版または dist-tag>` で 1 版分だけを取る
2. 展開後のサイズ（`dist.unpackedSize`。無い版もある）が上限を超えていれば、ダウンロードしない。圧縮サイズは `Content-Length` と受信量で判定し、超えた時点で止める
3. `integrity`（無い古い版は `shasum`）を検証する。合わなければ何も残さず、終了コード 1
4. 先頭の 1 階層を外して `tree/` に展開する。リンクと特殊ファイルは作らず、件数を `Reason` に書く
5. 展開先の外を指すパス、壊れた書庫、大文字と小文字だけが違う名前（区別しないディスクのとき）、Windows で使えない名前があれば、展開したものを残さず metadata-only にする

`deprecated` の版も普通に取得し、索引と stderr に書くだけ。30 秒間データが来なければ、通信の失敗とする。

### 通信を省く条件

- 完全な版を指定し、その実体がキャッシュにあれば、通信しない。あとから `deprecated` になったことには、`--refresh` を付けるまで気づかない
- `--refresh` でも、tarball が同じならダウンロードはしない
- 版の省略と dist-tag の指定では、毎回レジストリに聞く。失敗したらキャッシュで代用せずに終了コード 1 で終わり、手元にある版を stderr に出す
- metadata-only は、上限の変更で結果が変わるので、毎回取り直す

同じ版を同時に取得しても壊れない。ロックは使わず、作業用の `<version>.tmp-<pid>/` を完成させてから改名する。強制終了すると、これが残ることがある。消してよい。

## 終了コード

| code | 意味                                                                                                         |
| ---- | ------------------------------------------------------------------------------------------------------------ |
| 0    | 実体がキャッシュにある                                                                                       |
| 1    | 実行時の失敗（ネットワーク、検証、ディスク）                                                                 |
| 2    | 使い方か設定の誤り                                                                                           |
| 3    | パッケージか版がレジストリに無い。どちらかを stderr に書く                                                   |
| 4    | metadata-only（サイズ超過、展開できない）。`index.md` は書き、パスも stdout に出す（`--symbol` では stderr） |
| 6    | `--symbol` に一致する定義が無い。stdout は空                                                                 |

番号の意味は pyinspect と同じ。

## 開発

```bash
pnpm test        # node --import tsx --test。通信しない
pnpm typecheck
pnpm build       # dist/
```

- `typescript` は実行時にも使うので `dependencies` に置き、6.0 系に留める。7 系の解析 API は、OS ごとの実行ファイルを別プロセスで動かす別物のため。`program.ts` は型定義に無い内部の API も使うので、版を上げたら実際のパッケージで出力を確かめる
- 実際のレジストリでの確認は、ビルド後に手で行う

```text
tools/npminspect/
├── config.example.toml
├── src/
│   ├── bin.ts          # bin のエントリ（process との接続だけ）
│   ├── cli.ts          # 引数・出力・終了コード
│   ├── config.ts       # 定数・エラーの型・レイヤー設定
│   ├── inspect.ts      # 全体の流れ
│   ├── registry.ts     # 指定の解釈・レジストリへの通信・検証
│   ├── archive.ts      # tarball の安全な展開
│   ├── cache.ts        # キャッシュの配置・完了の印・置換
│   ├── layout.ts       # 入口の解決・畳むディレクトリの判定
│   ├── program.ts      # TypeScript のプログラムと、公開名の列挙・定義の追跡
│   ├── signature.ts    # 宣言から 1 行のシグネチャを作る
│   ├── symbol.ts       # `--symbol` の検索と、実装の場所
│   ├── surface-worker.ts # 解析の Worker のエントリ
│   ├── surface.ts      # Worker の起動と、Public surface の書式
│   └── index-file.ts   # index.md の組み立て
└── tests/
```
