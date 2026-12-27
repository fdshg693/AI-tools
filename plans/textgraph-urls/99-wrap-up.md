---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)に従う。完了を報告するときに、アンブレラの `plans/text-urls-hook.md` に着手できるようになったことも伝える。

## 報告事項

- [x] `_mask_code` は、`~~~` のブロックを隠さず、4 連のバッククォートの中の 3 連で閉じたとみなす（プランのレビューで発見。`check` がコード例の中のリンクを調べることがある） → [textgraph-code-blocks.md](../textgraph-code-blocks.md) に移した

## 完了記録

- **完了範囲**: `textgraph urls` を足した。URL の抽出、差分での絞り込み、自分のリポジトリを指す URL の手元での判定、名前解決と HTTP の検査、`--time-limit`・`--json`・`--dry-run`、設定の `ignore_urls`・`url_default_branch`、README と使い方スキル。
- **検証結果**: textgraph のテスト 511 件が通った。全リポジトリの 774 件を 67 秒で調べ、切れは 89 か所、確かめられなかったものは 64 件（ほとんどが `support.google.com` の 429）。切れは `text-urls-hook` の一覧と一致し、一覧に無かった 3 か所はそのプランに足した。作業ブランチにだけある 4 件は、切れにならなかった。
- **計画との差分**: 各ステップの「計画との差分」にある。どれも要件は変えていない。
