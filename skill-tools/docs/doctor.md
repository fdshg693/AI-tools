# 端末に足りない設定のチェック（doctor）

[README](../README.md) に戻る。`skill-tools doctor` が調べること・端末側の設定・導入時の警告。

`skill-tools doctor` は、source の `registry/device-setup.yaml` に書かれた項目（API キー・設定ファイル・前提の CLI など）をこの端末で調べ、足りないものと直し方を出します。オプションと状態の一覧の正本は [`skill-tools doctor --help`](cli-reference.md#skill-tools-doctor) です。

```sh
skill-tools doctor               # 足りないもの・自分で確かめるものだけ
skill-tools doctor --all         # 全項目
skill-tools doctor --exit-code   # 必須の不足があれば終了コード 5
```

## しないこと

- **直さない**: 直すコマンドと手順の場所を出すだけです。`[by the user, not an AI agent]` と付いた項目は、秘密の入力やログインを含むので本人が行います。
- **値を出さない**: 設定ファイルには秘密が混ざるため、出すのはキーとファイルの名前だけです。期待と違う値も、読めないファイルのエラーの中身も出しません。
- **疎通を確かめない**: 送信先に届くかは調べません。確かめるコマンドは、各項目の `doc` の手順にあります。
- **ネットワークに出ない**: source が GitHub のときに、一覧そのものを取得する場合だけが例外です。送信待ちの利用記録も、このコマンドでは送りません。
- **任意のコマンドを実行しない**: 実行するのは、版を調べる項目の `<コマンド> --version` だけです。

ほかのコマンドと同じく、手元の[実行ログ](safety.md#run-logs)だけは残ります。

## 終了コード

`--exit-code` が `5` を返すのは次のときです。付けなければ、一覧を出せた時点で `0` です。

- 必須の項目が `missing` か `unknown`
- source に `device-setup.yaml` が無い（古い clone が、何も調べずに合格するのを防ぐため）

任意の項目は、足りなくても `5` になりません。

## 端末側の設定

グローバル設定（`config show` の `config.global`）に書きます。プロジェクトの設定・`--config`・`SKILL_TOOLS_CONFIG` のファイルに書いても無視されます。

```yaml
doctor:
  profile: owner
  skip:
    codex-hook-trust: この端末では Codex を使わない
```

- `profile` — `owner` と書くと、リポジトリの作者が自分で運用する基盤の項目も調べます。それ以外の人は書きません。
- `skip` — この端末で使わない項目の `id` と理由。理由が無いとエラー（終了コード `2`）、一覧に無い `id` は警告になります。

`profile` の書き忘れや `skip` に気づけるよう、調べなかった件数を `not checked:` の行に毎回出します。

**0.20.x 以前の skill-tools は、`doctor` のある設定を読むと全コマンドが止まります。** 先に skill-tools を更新してから書いてください。

## 結果の読み方

- **条件付きの項目**: 「`claude-docker` を使うなら」のように、機械では判定できない条件の付いた項目は、足りなくても既定では件数だけを出します。`--all` で見られます。
- **環境変数**: 起動元によって見えるものが違うので、どこで見つけたか（このプロセス・Claude Code の設定）を出します。変数があって空のときは、設定ファイルにキーがあっても不足とします。多くの CLI は空の環境変数を優先するためです。
- **Claude Code の設定**: 管理者設定と `~/.claude/settings.json` の両方を見て、両方にあれば管理者設定の値で判定します。
- **Codex のフックの信頼**: 分かるのは信頼の記録の有無だけです。フックの登録が変わった後の古い記録は見分けられないので、更新したら Codex の `/hooks` で確かめます。
- **WSL**: Windows とは別の端末として扱います。`/mnt/` の下にある Windows 側のコマンドは、あると数えません。
- **フックの Python**: `python3` は起動元によって別のものになることがあります。見つけた実行ファイルのパスを出します。
- **source が GitHub のとき**: clone の中を見る項目は調べられません。clone ごとの項目は `n/a`、`owner` の項目は `unknown` になります。

## 導入時の警告

`skills install`・`skills sync`・`hooks install`・`hooks sync`・`tools install` は、最後に、新しく入れたものに関係する不足だけを標準エラーに出します。設定は導入の後でもできるので、終了コードは変えません。`--dry-run` では出しません。

スキルに関係する項目は、`SKILL.md` の `meta.requires_repo_tools` と `meta.requires_env` から引きます。必要なツールが PATH に無いことも警告します。

## 新しい一覧と古い skill-tools

知らないチェックの種類や条件は、その項目だけを `unknown` にして続けます。一覧の形式の版（`version`）が上がったときだけ、更新を促して止まります。
