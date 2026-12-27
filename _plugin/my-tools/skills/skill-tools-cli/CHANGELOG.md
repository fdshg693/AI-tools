# Changelog

このスキルを使う側の対応や判断が変わる変更だけを書く。誤字や言い回しの修正は載せないので、載っていない版があるのは正常。このファイルは導入先に配られず、`skill-tools skills update` が元から読んで表示する。

## 1.13.0 - 2026-12-28

### Added

- スキルを更新する前に、変わった内容を読み、使う側のリポジトリに直す箇所があるかを確かめる手順。変更点の表示には skill-tools 0.39.0 以降、`skills diff` には 0.40.0 以降が要る。

### 導入先の作業

- skill-tools を 0.40.0 以降に更新する（`skill-tools self-update`。clone から editable で入れているなら、clone を更新する）。同じプロジェクトで 0.38.x 以前と混ぜて使うと、`CHANGELOG.md` を配るかどうかが違うので、`skill-tools.lock` のハッシュが合わなくなる。
