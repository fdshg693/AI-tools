# textgraph スキルについて

`tools/textgraph/` の `textgraph` CLI を、エージェントが日常の作業の中で使えるようにするスキル。このファイルは人間のメンテナ向けで、設計意図と保守の決まりを書く。エージェントが実行時に読むのは [SKILL.md](SKILL.md)。

## なぜこのスキルがあるか

`--help` だけでは決まらない判断があるため、[tool-companion-skills](../../../../../maintenance/docs/tool-companion-skills.md) の基準に従って併設した。

- どの場面でどのコマンドと差分の指定を使うか
- `check` の理由ごとに、何を直すか。特に、リンクを直してはいけないもの（`untracked`・`stale-pointer`・確かめられないリンク）
- `fix` の候補のどれを信じてよいか。`unique-basename`・`git-rename-basename` は候補が 1 つでも誤ることがあり、ファイル名だけの一致で正しいリンクを壊しかけた例がある
- わざと架空にしたリンクを、どの順で外すか
- `urls` で確かめられなかった URL を、切れと取り違えて消さないこと

## 書き方の方針

- 機能の説明ではなく、場面から引けるようにする。`description` にも、オプション名ではなく日常の言葉（リンク切れ、移動・削除・改名、直し忘れ）を置く。オプション名が並ぶと、コマンドを知らないときに見つからない
- スキルは 1 個のままにする。`check`・`fix`・`impact`・`urls` は同じ作業の中で続けて使う
- インストールは扱わない。入っていないときは、ツールの README を案内する

## 保守

CLI の仕様は [tools/textgraph/README.md](../../../../textgraph/README.md) が正本。仕様を変えたら、先にそちらを直し、次に SKILL.md の次の箇所を確かめる。

- 場面の表のコマンド
- 理由の表。`check` の status と confidence に対応する
- `fix --apply` が書き換える確度
- URL の切れの表。`urls` が出す理由の文言に対応する
- 調べられないものの一覧

フラグの一覧は SKILL.md に写さない。
