---
type: Plan Step
---

# Step 3: `claude -p` の挙動の確認

## やること

`dispatch` が頼る `claude -p` の挙動を、一時フォルダと小さいモデルで実際に起動して確かめ、Step 4・5 の決定事項を確定させる。サーバーの変更を待たずに進めてよい。

## 調査観点

手元の版は 2.1.358。`claude --help` で、下のフラグがあることだけは確認済み。

1. **権限**: `--permission-mode auto` と `--permission-prompts none` を組み合わせると、確認が要る操作だけが断られて続きが進むか。断られた操作が `--output-format json` の結果に残るか。ユーザー設定の許可の既定値より、フラグが優先されるか。
2. **Bash の許可**: 上の権限で、子が `agent-mailbox show`・`reply`・`done` を実行できるか。できなければ、`--allowedTools` に足す最小の書き方。
3. **結果**: JSON の結果から、正常終了・上限・利用枠切れ・認証切れを見分けられるか。終了コードとの関係。
4. **再開**: `--session-id` で決めた ID の会話を、同じフォルダで `-p --resume` すると続きになるか。対話の `claude --resume <ID>` でも開けるか。
5. **環境変数**: Claude Code の中や、スケジューラー（PATH が短い）から起動したときの違い。引き継ぐと困る変数（`CLAUDECODE` など）。macOS の LaunchAgent から、ログイン情報を読めるか。
6. **受信フック**: 子に `AGENT_MAILBOX_DISABLE=1` を渡すと、フックが止まり、子の `agent-mailbox` コマンドは使えるか。
7. **打ち切り**: 時間切れで止めたとき、子の Bash などが残らないか。`--max-budget-usd` が、サブスクリプションのログインでも効くか。
8. **長い処理**: 子がバックグラウンドの処理を残して応答を終えたとき、`-p` はいつ終わるか。

公式の説明は、`web-lookup` スキルで Claude Code の「headless」「permission modes」「CLI reference」を確かめる。食い違ったら実機の結果を採る。

## 調査結果

（実行後に、要約・確かめた版・参照 URL を書く）

## 作業単位

- [ ] 観点 1〜4 を確かめ、Step 4・5 の決定事項に反映する
- [ ] 観点 5〜8 を確かめ、同じく反映する

## 進め方

- **実行主体**: メインエージェント。`bypassPermissions` は使わない。LaunchAgent の確認で登録したものは、終わったら消す。Windows と WSL では確かめられないので、残りを報告事項に書く。
