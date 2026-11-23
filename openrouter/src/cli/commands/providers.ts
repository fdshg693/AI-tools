import { fetchModels, uniqueAuthors } from '../../core';
import { toJson } from '../format';
import type { CliIO } from '../io';

/** カタログ全件から作成組織の slug をユニークにしてソートして出す。 */
export async function runProviders(options: { json: boolean }, io: CliIO): Promise<void> {
  const { models } = await fetchModels({ fetch: io.fetch });
  const providers = uniqueAuthors(models);
  io.stdout(options.json ? toJson(providers) : providers.join('\n'));
}
