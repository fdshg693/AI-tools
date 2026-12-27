---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] `feedback add` に、本文が外部へ送られるかの表示・`--local-only`・入れている版が古いときの警告を求める FB が未対応で残っている（`43cf454b`）。Step 1 と同じコマンドだが、今回の依頼に無いので入れていない（プラン作成時）
- [ ] 送信元を記録する前の FB は、`--from` では探せないまま残る（プラン作成時）
- [ ] サブフォルダで実行すると、設定の `repo_id` が効かず `origin` の値になる。別名で本当の名前を隠しているリポジトリでは、手元の FB ファイルの `from` に本当の名前が残る。メモのフォルダ名では、この場合に `origin` を使わないようにした（Step 4）。FB の `from` はそのまま（Step 1）
- [ ] link で入れたスキルは、ほかのプロジェクトの更新や `store update` でストアが先に新しくなると、自分のプロジェクトの `skills update` では `unchanged` になり、変更点が出ない（版の記録だけが進む）。プロジェクトの記録した版との間の CHANGELOG を出すかは決めていない（Step 2）
- [ ] アンブレラで未コミットのまま残っているもの: `maintenance/docs/skill-tools-contract.md` の `repo-notes/` の節と、`tools`・`agent-compat`・`skills` のポインタ。`workflow` にほかの作業者の未コミットの変更があり、検査で止まった（2026-12-28）。`workflow` がきれいになったらコミットする。`docs/cli-reference.md` は `tools/` のコミットで作り直され、済んでいる（Step 4。Step 5 の終わりでも `workflow` の変更は残っていた）
- [ ] メモを読む案内のあるスキルはまだ無く、メモも 0 件。案内を置くのは `skills/plans/repo-notes-trial.md` で、`tools/` の push とアンブレラの `main` のポインタ更新が先に要る（Step 5）

## 完了記録
