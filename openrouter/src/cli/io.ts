import type { FetchLike } from '../core';

/** CLI の入出力。テストでは fetch と出力先を差し替える。 */
export type CliIO = {
  stdout: (text: string) => void;
  stderr: (text: string) => void;
  /** 省略するとグローバルの fetch。 */
  fetch?: FetchLike;
};

/** 使い方の誤り（終了コード 2）。 */
export class UsageError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'UsageError';
  }
}
