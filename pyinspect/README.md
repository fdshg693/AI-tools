# pyinspect — PyPI 配布物の取得と索引

PyPI 上のライブラリの**配布物（wheel。無ければ sdist）を取得**し、メタデータ・ファイルツリー・先に読むパスを `index.md` に残す CLI。ドキュメント索引（`ctx7` / web-lookup）では足りない、実装・公開面・配布物の中身を一次ソースとして読む用途。

解釈・要約はしない。stdout には `index.md` のパスだけを出す（`mslearn` と同じ契約。`--symbol` は一致した定義の行を、`--diff` は比較結果のパスを出す）。中身はエージェントが Read する。

フラグの正本は `--help`。

```bash
pyinspect --help
```

## 前提条件

- Python 3.11+ / uv
- `requests` / `packaging` / `python-dotenv`（下記インストールで入る）
- API キー不要（PyPI JSON と files.pythonhosted.org は公開）
- `--import` を使うときだけ、PATH 上の `uv`（隔離 venv の作成と `uv pip install`）と、依存を取るための PyPI への接続

## インストール

リポジトリルートからエディタブルインストールする。

```bash
uv tool install --editable tools/pyinspect
```

インストール後は `pyinspect` が PATH 上で使える。共有 dev venv でテストするだけなら `uv sync` でよい。

## 使い方

```bash
# 版省略: 毎回 latest を JSON で解決し、確定版でキャッシュする
pyinspect requests

# 版ピン
pyinspect requests==2.32.3

# キャッシュ済みの版でも PyPI の情報を取り直す（yanked の状態の更新など）
pyinspect requests==2.32.3 --refresh

# 定義の場所とシグネチャを引く（索引を読まずに、必要な行だけ読める）
pyinspect requests --symbol Session.get

# 2 つの版の違い（依存・ファイル・公開名・クラスのメンバー）を書き出す
pyinspect requests==2.31.0 --diff 2.32.3

# 隔離 venv に依存ごと入れて import し、公開名を列挙（既定では走らない）
pyinspect beautifulsoup4 --import --module bs4
```

`--module` は `--import` 必須。推定（`*.dist-info/top_level.txt`）が 0 件または 2 件以上のときも `--module` が要る。

`--import` は、対象のパッケージに加えて**依存のコードも実行する**。隔離されるのは Python の環境だけで、ファイルやネットワークへの権限は実行したユーザーと同じ。公開名・シグネチャは Public surface（静的解析）で足りることが多いので、実行時に決まる名前を知りたいときだけ付ける。

成功した結果はキャッシュし、同じモジュール名なら再利用する。別の `--module` を渡したときと、前回失敗したときは import し直す。

## 出力契約

- stdout: `index.md` のパス 1 行だけ（Windows でも `/` 区切り）。本文は出さない。例外は `--symbol` と `--diff`（下の節）
- キャッシュ: `temp/py-inspect/<pep503-name>/<version>/`（相対パスは cwd 基準）
- 自動削除なし
- Status の `Reason` は、使ったファイル名とサイズ（実体が無いときはその理由）。`PyPI checked` は、PyPI の情報を取得した日時（UTC）。日時の無い古いキャッシュでは `(unknown)`
- `index.md` の必須節: Metadata / Status / Recommended paths / Public surface / Large files / File tree（この順）。`--import` 時だけ、最後に Import
- パッケージのルートは、上から辿って最初に `__init__.py` か `__init__.pyi` があるディレクトリ（`google/cloud/storage` のような名前空間パッケージや `*-stubs` も拾う）と、直下の `.py`・`.pyi`。`_` 始まりと `tests`・`test` は、ほかにルートが無いときだけ選ぶ
- sdist では、パッケージが `src/` の下にあればそこをルートの起点にする（`tree/src/demo/` の名前は `demo`）。`docs`・`examples`・`tests` などのディレクトリと、`setup.py`・`conftest.py`・`noxfile.py`・`test_*.py` などは、ほかに何も無くてもルートに選ばない。`lib/` など `src/` 以外の置き場所は判別しないので、名前が `lib.demo` のようになる
- 推奨パスは決定的に最大 8 件: 配布物直下の `README*`、ルートの入口のファイル（`.py` と `.pyi` の両方があれば `.py`）、`*.dist-info/METADATA`（sdist では `PKG-INFO`。1 枠を確保）
- Metadata の `Typed`: `py.typed` があれば `yes`、中身が `partial` なら `partial`、無ければ `no`。`*-stubs` は `py.typed` が無くても `yes`。ルートごとに違えば `<名前>: <値>` を並べる。実体が無ければ `(unknown)`
- File tree では、`tests`・`test` という名前のディレクトリを、件数と合計バイト数の 1 行に畳む（ルートとして選んだものは畳まない。`testing` も畳まない）。ファイル自体は `tree/` に残る
- File tree の節が 25,000 バイト（UTF-8）を超えるときは、上限に収まる最も深い段まで、深いディレクトリから同じ形の 1 行に畳み、節の先頭にその旨を書く。最も浅くしても収まらなければ、上限に収まる行まで（最大 2,000 件）で打ち切り、`(truncated: showing N of M entries)` を付ける。一覧に無いファイルは `tree/` を直接探す
- Large files: 50,000 バイト以上の `.py`・`.pyi` を大きい順に最大 10 件。畳んだテストは除く。深さで畳んだディレクトリの中のファイルは含む
- Public surface: 下の節

### Public surface

ルートごとに、公開名・定義の場所（`パス:開始行-終了行`）・シグネチャを 1 行ずつ書く。`ast` で読むだけで、パッケージのコードは実行しない。

- 公開名は、`__all__` が静的に読めればそれだけ。読めるのは文字列のリスト・タプルとその連結、`+=`、`append`・`extend`
- `__all__` が無ければ、`_` で始まらない定義と、同じ配布物からの再 export。外部からの import は `from X import Y as Y` の形だけ含める。`.pyi` では、同じ配布物からの import もこの形だけ（PEP 484）
- `if`・`try` の中（`TYPE_CHECKING` を含む）も読む。`import *` は参照先の公開名で展開する
- 再 export は同じ配布物の中だけ追う。実装の `.py` を優先し、定義が無ければ `.pyi` を見る
- 同じ名前の定義が 1 つのファイルに複数あれば（`overload` や条件分岐）、最初の場所と `(N definitions)` を書く
- `Partial: <パス>: <理由>` は、一覧が確実ではないという印。`__all__` が実行時に決まる、モジュールの `__getattr__` が名前を足しうる、`import *` を展開できない、解析できない、のどれか。名前が欠けていることも、余分なこともある
- 場所の代わりに `external`（外部からの import）、`module`、`compiled`（ソースの無い拡張モジュール）、`definition not found`（`globals()` への代入など、静的に見つからない）と書くことがある
- `Not parsed` は解析できなかったファイル。解析には pyinspect を動かしている Python の文法を使うので、新しい構文だけを使うファイルは読めないことがある
- 表示の上限は、ルート 8 件、ルートごとに 200 件、1 行 160 文字。長い関数は型注釈を省いて `(annotations omitted)` と書き、それでも長ければ切る

実際に import した結果（`--import`）とは差が出る。`__all__` が無いとき、`--import` は `import sys` のような外部の import や、読み込まれたサブモジュールも含めるが、ここには出ない。

### `--symbol`

索引のパスの代わりに、一致した定義を 1 件 1 行で stdout に出す（UTF-8）。索引も作る。パッケージのコードは実行しない。

```text
temp/py-inspect/requests/2.32.3/tree/requests/sessions.py:593-602: def Session.get(self, url, **kwargs)
```

- 形は `<パス>:<開始行>-<終了行>: <シグネチャ>`。パスの起点は索引のパスと同じ。シグネチャは `def`・`async def`・`class`・`variable` のどれかで始まり、クラスの中の定義にはクラス名を付ける
- `Session`・`Session.get`・`requests.sessions.Session`・`requests.Session` のどれでも引ける。公開パスは再 export を定義元まで追い、当たらなければ完全な名前の末尾との一致で探す。大文字と小文字は区別する。あいまい検索はしない
- 対象は、モジュール直下の関数・クラス・代入と、クラスの中のメソッド・属性。関数の中の定義は対象外なので、`__init__` の中で `self.x = ...` とだけ書かれた属性は見つからない
- 同じ名前の定義（`overload`、`.py` と `.pyi`）はすべて出す
- 並びは、公開名、`_` で始まる名前を含むもの、テスト（sdist ではルートの外のファイルも）の順。最大 50 件で、超えた件数は stderr に出す
- シグネチャは 1,000 文字まで。長い関数は型注釈を省いて `(annotations omitted)` と書き、それでも長ければ切る
- `Child.method` の直接の定義が無ければ、同じ配布物の基底クラスを Python の解決順（C3。並べられなければ左からの深さ優先）で辿り、最初に見つかった定義を出す。stdout の行は定義したクラスの名前（`def Base.method(...)`）で書き、どのクラスから継承したかを stderr に出す
  - 直接の定義が 1 件でもあれば継承は見ない。同じ名前の別のクラスに直接の定義があると、継承だけのクラスの分は出ないので、`package.module.Child.method` のように完全なパスで引く
  - 辿れないのは、ほかの配布物のクラス、関数呼び出し、`Base = ...` の代入、`Outer.Inner` のようなクラスの属性。解決順で見つかった定義より前にあれば、そちらが定義している可能性があるので、その旨を stderr に出す。標準ライブラリ・組み込み・`typing_extensions` のクラスも辿らないが、これは書かない
  - 継承を見るのは最後の 1 段だけ。`Child.Meta.flag` の `Meta` 自体が継承されたものなら見つからない
  - どこにも無く `Child` があれば、`Child` の場所と基底クラスを stderr に出す
- 構文エラーで飛ばしたファイルがあれば、件数を stderr に出す
- 一致が無い（終了コード 6）・実体が無い（終了コード 4）ときは、stdout は空で、索引のパスを stderr に出す
- `--import` とは同時に使えない（終了コード 2）

### `--diff`

`<name>==<版> --diff <別の版>` で 2 つの版を比べ、`temp/py-inspect/<name>/diff/<旧>..<新>.md` のパスを stdout に出す。版ごとの索引も作る。パッケージのコードは実行しない。

- 指定の順に関係なく、古い版から新しい版への違いとして書く。版を省略すると latest と比べる。ファイルは毎回作り直す
- 書くのは事実だけで、破壊的変更かどうかは判定しない。本文の差分も出さない。両方の版の `tree/` のパスを書くので、必要なファイルだけを比べる
- Metadata: `Requires-Python` の変化と `Requires-Dist` の増減。`a (>=1)` と `a>=1` のような表記の違いは数えない
- Files: 追加・削除・変更。中身を比べて判定する。`*.dist-info`・`*.egg-info`・`PKG-INFO` は除く。テストのディレクトリは件数だけ。`<name>-<version>.data/` は `*.data/` と書いて比べる
- Public names: ルートごとに、追加・削除・シグネチャの変更。公開名の決め方は Public surface と同じ。`overload` はすべての定義を比べる。代入では値の変更も含む。定義の場所だけが変わったものは数えない
- `Added members`・`Removed members`・`Changed members`: 両方の版で公開されているクラスの、メソッドと属性の違い。同じ配布物の基底クラスから継承したものも比べる
  - 名前は `Client.__init__` の形で、`--symbol` に渡せる。対象は `_` で始まらない名前と特殊メソッド。`__slots__` のような特殊な変数だけの違いは出ない（`__hash__ = None` のように、特殊メソッドと代入が入れ替わったときは出る）
  - 継承元が変わっただけで、シグネチャが同じものは出ない。`def` と `async def`、メソッドと属性の入れ替わりは変更として出る。`@property`・`@classmethod` などのデコレータの違いは出ない
  - 基底クラスの変更のように複数のクラスに共通する違いは 1 回だけ書き、ほかのクラスを `Also in` に最大 5 件と残りの件数で添える。ほかのルートに書いたときは、その名前を書く
  - ほかの配布物など、辿れない基底クラス（`--symbol` の節と同じ）から継承したメンバーは見えない。違いのあるクラスにそれがあれば、一覧の後に書く。標準ライブラリ・組み込み・`typing_extensions` から継承したメンバーも見ないが、これは書かない
  - 対象は、ルート直下の公開名から辿れるクラスだけ。`package.sub.Class` のようにサブモジュールだけで公開されているクラス、`Name = _Class` の代入で公開されているクラス、クラスの中のクラスのメンバーは出ない。版ごとに `--symbol` で引く
  - 「削除」は、クラスと、辿れる基底クラスの本体から定義が無くなったという意味。`__init__` の中の `self.x = ...` や、`dataclass` などのデコレータ、`object` から来るものは見ないので、名前が今も使えることがある（クラス変数がインスタンス属性に変わったときなど）
  - 片方の版にしか無いクラスのメンバーは並べない。クラス自体が Added・Removed に出る
- 公開名の一覧が確実ではない版には `Partial (<版>)` を付ける。その増減は確実ではない。片方の版だけ `__all__` が読めるときも、両方にある名前が増減に見えることがあるので、その旨を書く
- 上限は、追加・削除・変更ごとに 200 件（公開名とメンバーは別に数える）。300 文字を超えるシグネチャは、最初に違う所の前後だけを書く。2 つ目以降の違いは抜粋に出ないことがあるので、全体は版ごとに `--symbol` で引く
- ファイル全体が 48,000 バイト（UTF-8）を超えるときは、追加・変更の一覧の一部を名前だけにする。場所とシグネチャは、公開名の変更・公開名の追加・メンバーの変更・メンバーの追加の順に、一覧の上から収まる分だけ残し、一覧の先頭に残した件数を書く。削除は常に全部書く。名前だけのものは版ごとに `--symbol` で引く。名前とファイルの一覧だけで超えるときは、上限を超えることがある
- 先頭の Notes には、比べ方の注意を書く。wheel と sdist の比較、対象環境の違う wheel、実体の無い版など
- 片方でも metadata-only なら、メタデータだけを比べて終了コード 4。どちらかが PyPI に無ければ終了コード 3 で、何も書かない
- 同じ版どうし、`--import`・`--symbol` との併用は終了コード 2

### 完了の印

完了の印は `index.md` と同階層の `.complete`。書き込みは `<version>.tmp-<pid>/` に行ってから置換する。印が無い／壊れているキャッシュはミスとして消して取り直す。

## 環境変数

任意。`tools/pyinspect/.env.example` をコピーして `.env` を置ける（必須キーは無い）。

| 変数                   | 既定              | 意味                                                                                                                                       |
| ---------------------- | ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `PYINSPECT_OUTPUT_DIR` | `temp/py-inspect` | キャッシュルート。相対パスは cwd 基準                                                                                                      |
| `PYINSPECT_MAX_BYTES`  | `50000000`        | ダウンロード前に `urls[].size` と比較する上限。sdist は、展開後の合計がこの 10 倍を超えても展開しない。`--import` で入れる依存には効かない |

## 取得の方針

1. `GET https://pypi.org/pypi/<name>/json`（版ピンなら `/<name>/<version>/json`）
2. `packagetype == bdist_wheel` の `urls[]` から選ぶ。使える wheel が 1 つも無い版だけ、sdist（`.tar.gz`、次に `.zip`）を使う
   - wheel がサイズ超過のときは sdist に落とさない。実際に入るものと中身が違うため
   - sdist を使ったときの Status の `State` は `fetched:sdist`。ビルドで作られるファイル（拡張モジュールや生成コード）は入っていない
3. 読む用: `py3-none-any`（または `py2.py3-none-any`）の次に現行 interpreter タグに合う wheel、その次に他プラットフォーム。`--import` 用は現行 interpreter タグだけ
4. `urls[].size` が上限超なら HTTP GET しない（metadata-only）
5. 展開するだけで、ビルドはしない。`setup.py` は実行しない
   - sdist は外側の `<name>-<version>/` を外して `tree/` に置く。リンクは展開せず、件数を `Reason` に書く
   - 展開先の外を指すパス、壊れた書庫、大文字と小文字だけが違う名前（区別しないディスクのとき）、長すぎるパスなどで展開できなければ、`metadata-only:sdist-unextractable` にして理由を `Reason` に書く。途中まで展開したものは残さない
   - `.tar.gz` の展開には `tarfile` の `data` フィルタを使う。無い Python（3.11.4 より前）では展開しない
6. `--import` は、選んだ `.whl` と依存を隔離 venv に入れて import し、終わったら venv を消す。sdist しか無い版では、ビルドでコードが動くので行わない（終了コード 5）
   - venv には pyinspect 自身と同じ Python を使う
   - 依存は wheel だけを入れる（`--only-binary :all:`）。sdist のビルドで任意のコードが動くのを防ぐため
   - 公開から 7 日未満の依存は入れない（`--exclude-newer`）。対象のパッケージ自身には効かない。同時に公開される組（boto3 と botocore など）の最新版は、このために失敗することがある
   - uv の設定ファイルは読まない（`--no-config`）
   - 制限時間は、venv の作成と導入がそれぞれ 300 秒、import が 60 秒

### 通信を省く条件

`<name>==<version>` の実体がキャッシュにあれば、PyPI に一切通信しない。オフラインでも使える。版の表記は揺れてよい（`1.0` で `1.0.0` のキャッシュに当たる）。

- **`--refresh` を付けるまで、あとから yanked になったことや、追加された wheel には気づかない。** いつの情報かは索引の `PyPI checked` で分かる
- `--refresh` は PyPI の情報を取り直す。選ぶファイルが同じならダウンロードはしない。sdist のあとで wheel が公開されていれば、wheel に切り替わる（版の省略時も同じ）
- 版を省略したときは、latest を確かめるために毎回通信する。失敗したらキャッシュで代用せずに終了コード 1 で終わり、手元にある版を stderr に出す
- 実体の無いキャッシュ（metadata-only）は、上限の変更や wheel の追加で結果が変わるので、毎回通信する
- `--import` は、この Python で使える wheel が手元に無いときだけ通信する。依存の導入では、これとは別に uv が通信する

版省略で latest が yanked なら実体を取らない（取得済みならそれを使い、索引の `Yanked` を更新する。`--import` も取得済みの wheel だけを使う）。版ピンの yanked は取り、索引に記録する。

## 終了コード

| code | 意味                                                                                                                                                                                                     |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0    | 実体取得まで成功（sdist を含む。`--import` なし、または import も成功）                                                                                                                                  |
| 1    | 実行時（ネットワーク・JSON 破損など）                                                                                                                                                                    |
| 2    | 使い方（`--module` のみ、`--symbol`・`--diff`・`--import` の併用、同じ版どうしの `--diff`、範囲指定など）                                                                                                |
| 3    | パッケージまたは版が PyPI で 404。パスは出さない                                                                                                                                                         |
| 4    | metadata-only（wheel も使える sdist も無し・サイズ超過・sdist を展開できない・yanked-latest）。`index.md` は書く。`--diff` では片方でも該当すれば 4                                                      |
| 5    | 実体はあるが `--import` が失敗（依存の導入・import・モジュール名の推定・sdist しか無い・取得済みの版で import 用の wheel がサイズ超過か yanked-latest）。理由は索引の Import 節に 1 行で書く。パスは出す |
| 6    | `--symbol` に一致する定義が、継承元を含めて無い。stdout は空                                                                                                                                             |

4 と 5 は非 0 でも stdout にパスを出す（`--symbol` のときの 4 は stderr に出す）。呼び出し側はパスを Read してよい。

## ファイル構成

```text
tools/pyinspect/
├── README.md
├── pyproject.toml
├── pyinspect_cli.py          ← エントリ。1コマンド
├── pyinspect_core/
│   ├── config.py
│   ├── environment.py
│   ├── pypi.py               ← specifier / JSON / 配布物の選択 / GET
│   ├── cache.py
│   ├── sdist.py              ← sdist の安全な展開
│   ├── layout.py             ← パッケージのルート・型の有無・テストの検出
│   ├── surface.py            ← 公開名・定義の場所・シグネチャの静的解析、`--symbol` の検索
│   ├── index.py
│   ├── diff.py               ← 2 つの版の比較
│   ├── importer.py
│   └── inspect.py
└── tests/
```
