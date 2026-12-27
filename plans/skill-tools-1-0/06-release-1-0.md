---
type: Plan Step
---

# Step 6: 1.0.0 にする

## やること

条件がそろったことを確かめ、`skill-tools` を 1.0.0 にする。

## 読むべきファイル・実行推奨Grep

**版の上げ方を確かめるため（優先度: 高）**

- 読む: `registry/repo-tools.yaml` の `skill-tools` — `release` の有無（タグと GitHub Release を作る対象か）
- 読む: `tools/.github/workflows/tool-release.yml`
- 読む: `tools/skill-tools/tests/test_changelog.py` — 見出しの形と版の順

**0.x を前提にした記述を直すため（優先度: 中）**

- Grep: `0\.\d+\.\d+ 以前|0\.\d+\.x`（`tools/skill-tools/docs/`・`README.md`）

## 触るファイル

- 変更: `tools/skill-tools/pyproject.toml`・`CHANGELOG.md`・`docs/`
- 変更: `registry/repo-tools.yaml` — GitHub Release を作ると決めた場合だけ

## 決定事項・注意点／落とし穴

次をすべて満たしたときだけ 1.0.0 にする。

- Step 1〜5 が `done` である
- 定期実行の `skill-tools-live` が、予定された実行で 2 週続けて成功している
- 最後に挙動を変えた版から 2 週間、互換性を壊す修正が要らなかった（2026-12-28 の時点では 0.47.0 で、早くても 2027-01-11。`plans/skill-tools-feedback-sender.md` の `send-git-name` で挙動を変える版をもう 1 つ出すので、起点はその版になる。その後に挙動を変えた版を出せば数え直す）
- 手元の `feedback list` と、ほかの端末から届いた記録（`infra/skill-tools-telemetry/README.md` の `just export`、または `feedback list --cloud`）に、未対応の不具合が無い

| 決定                                         | 理由                                               |
| -------------------------------------------- | -------------------------------------------------- |
| 1.0.0 には新しい挙動を入れない               | 問題が起きたとき、1.0.0 で入った変更を疑わずに済む |
| 条件を満たさなければ、日付に合わせて出さない | 互換性の約束は後から取り消せない                   |

- 2 週間待つので、待つ間は `paused` にし、再開条件に日付を書く。
- 今の `skill-tools` には `release: true` が無い。付けると、タグと GitHub Release に加えて `site/tools-site` の公開対象にもなるので、両方まとめて決める。
- 手で上げた版は、pre-commit の自動バンプが尊重する。

## ルール更新ポイント

- なし。

## 作業単位

- [ ] 条件を確かめ、結果をユーザーに見せて 1.0.0 にしてよいか、GitHub Release を作るかを聞く
- [ ] 版・CHANGELOG・docs を更新する
- [ ] `main` に入った後、GitHub から入れた CLI が `1.0.0` を表示し、`skill-tools-live` が通ることを確かめる

## 進め方

- **実行主体**: メイン。
- 検証: 上の条件と、最後の作業単位の確認。
