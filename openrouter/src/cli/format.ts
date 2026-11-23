/** 表（等幅整形）と JSON の出力。 */

/** 1 行目を見出しにして、見出しの下に `-` の区切り線を入れる。各セルは左寄せで 2 スペース区切り。 */
export function alignTable(header: readonly string[], rows: readonly (readonly string[])[]): string {
  const all = [header, ...rows];
  const widths = header.map((_, i) => Math.max(...all.map((row) => (row[i] ?? '').length)));
  const line = (row: readonly string[]) =>
    row
      .map((cell, i) => cell.padEnd(widths[i] ?? 0))
      .join('  ')
      .trimEnd();
  return [line(header), widths.map((w) => '-'.repeat(w)).join('  '), ...rows.map(line)].join('\n');
}

export function toJson(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

/** 指数は小数第 3 位まで、末尾の 0 は落とす（旧 model-list と同じ）。 */
export function formatIndex(value: number): string {
  return value.toFixed(3).replace(/\.?0+$/, '');
}

/** 価格（$/M）は小数第 2 位まで。 */
export function formatPrice(value: number): string {
  return value.toFixed(2);
}
