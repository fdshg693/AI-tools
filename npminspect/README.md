# npminspect — npm パッケージの取得と索引

npm で公開されているパッケージの **tarball を取得・展開**し、メタデータ・入口・公開名とシグネチャ・ファイルツリー・先に読むパスを `index.md` に残す CLI。ドキュメントでは足りないときに、配布物の中身を一次ソースとして読むために使う。PyPI 版は [pyinspect](../pyinspect/README.md)。

解釈・要約はしない。ライフサイクルスクリプトは実行せず、パッケージのコードも `--import` を付けたときしか実行しない。stdout には `index.md` のパスだけを出し（`--symbol` は一致した定義の行を、`--diff` は比較結果のパスを出す）、中身はエージェントが Read する。

## 前提条件

- Node.js 22 以上、pnpm
- API キー不要
- `--import` を使うときだけ、PATH 上の pnpm 12 以上と、依存を取るための npm レジストリへの接続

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

# 2 つの版の違い（依存・入口・ファイル・公開名・クラスのメンバー）を書き出す
npminspect zod@3.25.76 --diff 4.1.0

# 実際に import して、実行時の公開名を索引に足す（パッケージと依存のコードが動く）
npminspect lodash@4.18.1 --import
npminspect zod@4.1.0 --import --module ./v4

# 有効な設定と、その出どころを表示する
npminspect --show-config
```

フラグの正本は `npminspect --help`。版の範囲（`^1.2.0`・`1.x`・`v1.2.3`）、URL、`npm:` の別名、公式以外のレジストリには対応しない。

## 出力契約

- stdout: `index.md` のパス 1 行だけ（Windows でも `/` 区切り）。cwd の下なら相対パス、それ以外は絶対パス。そのまま開ける。例外は `--symbol` と `--diff`（下の節）
- stderr: 失敗の理由、`deprecated` のメッセージ、metadata-only になった理由
- キャッシュ: `temp/npm-inspect/<name>/<version>/`（既定では git ルートの下。スコープ付きは `@scope/name` の 2 段）。自動では削除しない

| ファイル             | 内容                                                             |
| -------------------- | ---------------------------------------------------------------- |
| `index.md`           | 索引。実行のたびに、下のファイルから作り直す                     |
| `tree/`              | 展開したファイル                                                 |
| `package.tgz`        | 検証済みの tarball                                               |
| `registry.json`      | レジストリの応答と取得日時                                       |
| `types-package.json` | `@types/<name>` があるか。型定義の無いパッケージだけ             |
| `imports.json`       | `--import` が成功した結果。入口ごと                              |
| `.complete`          | 状態。完了の印を兼ねる。無いか壊れていれば、キャッシュを取り直す |

### 索引

節は Metadata / Status / Recommended paths / Public surface / Large files / File tree の順。`--import` の結果があるときだけ、最後に Import が付く。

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

どちらでも決まらなければ、Grep するとよい場所を stderr に書く。入口の JavaScript から辿れないとき（型だけで公開されたクラスなど）は、型定義と対になる場所のファイル（`dist/types/context.d.ts` なら `dist/context.js`）に名前があればそれを、無ければ入口を書く。推定なので、実装の行としては出さない。`interface` と `type`、JavaScript の無いパッケージ、公開されていない宣言で 1 が使えないときは、何も書かない。

### `--diff`

`<name>@<版> --diff <別の版>` で 2 つの版を比べ、`temp/npm-inspect/<name>/diff/<旧>..<新>.md` のパスを stdout に出す。版ごとの索引も作る。パッケージのコードは実行しない。

- 指定の順に関係なく、古い版から新しい版への違いとして書く。版を省略すると latest と比べる。`--diff` に渡せるのは完全な版だけ。ファイルは毎回作り直す
- 書くのは事実だけで、破壊的変更かどうかは判定しない。本文の差分も出さない。両方の版の `tree/` のパスを書くので、必要なファイルだけを比べる
- Metadata: `engines`・`type`・`bin`・依存 3 種の変化と、入口（`exports` のキー）の増減。片方の版だけ `exports` が無ければ、そちらではどのファイルも import できるので、その旨を書く
- Files: 追加・削除・変更。中身を比べて判定する。テストと同梱の `node_modules` は件数だけ。片方の版にしか無い名前は、ハッシュの部分を `*` に置き換えて比べ、`dist/index-*.d.ts` のように書く。同じ形のファイルが複数あれば、件数と合計のサイズを書く
- Public names: 入口（`@types/node` ではモジュール名）ごとに、追加・削除・変更。公開名の決め方は Public surface と同じ
  - 定義の場所、空白・コメント・引用符・区切り記号（`,` と `;`）、オーバーロードの順だけが違うものは数えない。値から型だけの公開（`export type`）への変化は数え、`(type only)` と書く
  - オーバーロードと宣言の結合では、もう片方の版に無い定義だけを `(1 of 3 definitions)` を付けて書く
  - 名前空間の中の名前も `z.string` の形で比べる（1 段だけ）。入口の公開名と同じ違いなら、名前空間の名前だけを一覧の後に書く
  - 同じ違いは 1 回だけ書き、ほかの場所を `Also in` に最大 5 件と残りの件数で添える。`zod/v4#string` の形は `--symbol` に渡せる
- `… types that are not exported`・`… members of types that are not exported`: 公開名の宣言やメンバーが使っている、どの入口からも公開されていない型の違い（関数のオプションの型など）。非公開の型が使う非公開の型も辿る。`Used by` は、それを使っている公開名
  - 両方の版にある型だけを比べる。片方にしか無ければ、使う側の宣言の違いとして出る。同じ名前の型は、使っている公開名が重なるものどうしを比べる
  - 使っている型がほかの入口で公開されていれば、その違いは、公開している入口にだけ書く
- `No differences` は、名前と型の宣言に違いが無いという意味。実装だけの変化は Files の `Changed` で分かる
- `Removed members`・`Added members`・`Changed members`: 両方の版で公開されているクラスとインターフェースのメンバーの違い。同じパッケージの中で継承したものも比べ、定義したクラスの分として 1 回だけ書く
  - `private`・`#x`・`_` で始まる名前は対象外。`(call)`・`(new)`・`(index)` は、名前の無いシグネチャ
  - 依存の基底クラスから継承したメンバーは見えない。違いのあるクラスにそれがあれば、一覧の後に書く
  - `type A = B` の別名や、型を付けた定数（`const a: B`）は、宣言の文だけを比べる。`B` の変化は、`B` の違いとして出る。片方の版にしか無いクラスのメンバーも並べない
- 先頭の Notes には、比べ方の注意を書く。片方だけ型定義がある、名前の一覧が確実ではない（`Partial`）、バンドラーが付けた名前（`ToolSet$1` など）を含む、構文エラーがある、実体が無い、など
- 上限は、一覧ごとに 200 件。300 文字を超えるシグネチャは、最初に違う所の前後だけを書く
- 全体が 48,000 バイト（UTF-8）を超えるときは、次の順に縮め、Notes にその旨を書く。入口が数百あると、それでも超えることがある
  1. ファイルの一覧を 40 件ずつにする
  2. 追加・変更の一覧を名前だけにする（`names only`）。場所とシグネチャは、公開名の変更・公開名の追加・メンバーの変更・メンバーの追加・公開されていない型の順に、収まる分だけ残す。削除の場所とシグネチャは省かない
  3. 名前だけでも超えるなら、一覧の件数を半分ずつ減らす
- 片方でも metadata-only なら、メタデータだけを比べて終了コード 4。どちらかがレジストリに無ければ終了コード 3 で、何も書かない
- 解析に失敗した版があれば、公開名は `Not available` と理由だけを書く（stderr にも出す）。終了コードは変わらない
- 同じ版どうしと、`--symbol` との併用は終了コード 2

### `--import`

一時ディレクトリに依存ごと入れて実際に import し、実行時の公開名を索引の最後の Import 節に書く。型定義の無い CommonJS（`lodash` など）のように、Public surface が `Partial` で、静的に取れない名前を知りたいときだけ使う。

**対象と依存のコードが、実行したユーザーと同じ権限で動く。** 隔離されるのは `node_modules` と pnpm の store だけで、ファイル・環境変数・ネットワークには触れる。信用できないパッケージには使わない。

- `--module` で入口を選ぶ。`.`（既定）、`./v4`、`zod/v4` の形。`--module` だけなら終了コード 2
- `Names` は名前空間のキー。CommonJS では、`module.exports` のキーのうち `Names` に無いものを `Names only in default` に書く。これは名前付きの import では取れない。Node が足す `module.exports` という名前は除く。どちらも 1,000 件まで
- import で解決できない入口は、require で探す（`exports` の無いパッケージの `./fp` など）
- 失敗すると終了コード 5。理由を stderr と、その回の索引の Import 節に 1 行で書き、索引のパスも出す
- 成功した結果だけを保存する。同じ版の同じ入口なら再利用し、コードは動かさない（`--refresh` でも同じ）。取り直すには `imports.json` を消す。保存した結果は、`--import` を付けない実行の索引にも出る
- 導入は 300 秒、import は 60 秒まで。超えたら、起動した子プロセスごと止める
- `--symbol`・`--diff` とは同時に使えない（終了コード 2）
- `NPMINSPECT_MAX_BYTES` は依存には効かない

導入は、キャッシュの `package.tgz` を `pnpm add --ignore-scripts` に渡して行う。設定は一時ディレクトリの `pnpm-workspace.yaml` で固定する。利用者の `.npmrc`・グローバル設定・`pnpm_config_*`・`npm_config_*` は使わない。

- ライフサイクルスクリプトは動かない。スクリプトで作るネイティブのモジュールが要るパッケージは失敗する
- 依存は、公開から 7 日以上たったものだけを使う。公開直後の依存を固定しているパッケージは失敗するので、古い版を試す。対象そのものには、この待機はかからない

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

| code | 意味                                                                                                                                            |
| ---- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| 0    | 実体がキャッシュにある                                                                                                                          |
| 1    | 実行時の失敗（ネットワーク、検証、ディスク）                                                                                                    |
| 2    | 使い方か設定の誤り                                                                                                                              |
| 3    | パッケージか版がレジストリに無い。どちらかを stderr に書く                                                                                      |
| 4    | metadata-only（サイズ超過、展開できない）。`index.md` は書き、パスも stdout に出す（`--symbol` では stderr）。`--diff` では片方でも該当すれば 4 |
| 5    | 実体はあるが `--import` が失敗（依存の導入・import・制限時間・pnpm が無いか古い）。`index.md` は書き、パスも stdout に出す                      |
| 6    | `--symbol` に一致する定義が無い。stdout は空                                                                                                    |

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
│   ├── api.ts          # `--diff` が比べる公開名とメンバーを集める
│   ├── diff.ts         # `--diff` の比較と書式
│   ├── importer.ts     # `--import` の隔離した導入と import、Import 節の書式
│   ├── surface-worker.ts # 解析の Worker のエントリ
│   ├── surface.ts      # Worker の起動と、Public surface の書式
│   └── index-file.ts   # index.md の組み立て
└── tests/
```
