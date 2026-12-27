---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] `feedback add` に、本文が外部へ送られるかの表示・`--local-only`・入れている版が古いときの警告を求める FB が未対応で残っている（`43cf454b`）。Step 1 と同じコマンドだが、今回の依頼に無いので入れていない（プラン作成時） → 別のプラン: [skill-tools-1-0 の Step 99](../skill-tools-1-0/99-wrap-up.md)（1.0.0 の後に決める）
- [x] 送信元を記録する前の FB は、`--from` では探せないまま残る（プラン作成時） → 対応しない（送信元は後から分からない。`--from` は、出さなかった件数を表示する）
- [x] サブフォルダで実行すると、設定の `repo_id` が効かず `origin` の値になる。別名で本当の名前を隠しているリポジトリでは、手元の FB ファイルの `from` に本当の名前が残る。メモのフォルダ名では、この場合に `origin` を使わないようにした（Step 4）。FB の `from` はそのまま（Step 1） → 別のプラン: [skill-tools-1-0 の Step 5](../skill-tools-1-0/05-compatibility-and-onboarding.md)
- [x] link で入れたスキルは、ほかのプロジェクトの更新や `store update` でストアが先に新しくなると、自分のプロジェクトの `skills update` では `unchanged` になり、変更点が出ない（版の記録だけが進む）。プロジェクトの記録した版との間の CHANGELOG を出すかは決めていない（Step 2） → 別のプラン: 同じ Step 5
- [x] アンブレラで未コミットのまま残っているもの: `maintenance/docs/skill-tools-contract.md` の `repo-notes/` の節と、`tools`・`agent-compat`・`skills` のポインタ。`workflow` にほかの作業者の未コミットの変更があり、検査で止まった（2026-12-28）。`workflow` がきれいになったらコミットする。`docs/cli-reference.md` は `tools/` のコミットで作り直され、済んでいる（Step 4。Step 5 の終わりでも `workflow` の変更は残っていた） → 別のプラン: アンブレラの `plans/skill-changelog-and-notes-upkeep.md`（契約の節）。ポインタは、アンブレラの運用ルールどおり次に更新する人が進める。2026-12-28 04:53 の時点でも `workflow` は作業中だった
- [x] メモを読む案内のあるスキルはまだ無く、メモも 0 件。案内を置くのは `skills/plans/repo-notes-trial.md` で、`tools/` の push とアンブレラの `main` のポインタ更新が先に要る（Step 5） → 別のプラン: `skills/plans/repo-notes-trial.md`（着手条件も書いてある）

## 完了記録

- **完了範囲**: skill-tools 0.37.0〜0.46.0 で、`repo_id`、FB の送信元と `feedback list --from`、更新時の変更点の表示と `skills diff`、新しいスキルの申請（`proposals`）、リポジトリごとのメモ（配布・書き戻し・`notes`・使う基準の文書）を足した。
- **検証結果**: 2026-12-28 に skill-tools の全テスト（1696 件成功、4 件スキップ）と `ruff check` が通った。メモを実際のスキルで使う確認は、まだしていない（`repo-notes-trial` で行う）。
- **計画との差分**: 各ステップの「計画との差分」を参照。要件と対象外は変えていない。
- **残っていること**: push と、アンブレラのコミット（契約の `repo-notes/` の節とポインタ）。
