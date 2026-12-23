/** Build `index.md` from what the cache directory holds. */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { TREE_DIRNAME, type CacheEntry } from './cache';
import {
  LARGE_FILE_BYTES,
  LARGE_FILE_LIMIT,
  MINIFIED_BYTES_PER_LINE,
  RECOMMENDED_PATH_LIMIT,
  SUBPATH_LIMIT,
  TREE_BYTE_LIMIT,
  TREE_ENTRY_LIMIT,
  oneLine,
} from './config';
import { foldableDir, type Layout, type TreeFile } from './layout';
import { isObject, type JsonObject, type Release } from './registry';

/** A file, or a folded directory with its totals. */
export interface TreeEntry extends TreeFile {
  /** Number of files in a folded directory. */
  folded?: number;
}

const PREFIX = `${TREE_DIRNAME}/`;
const SOURCE_FILE = /\.[cm]?[jt]s$/;
const INSTALL_SCRIPTS = ['preinstall', 'install', 'postinstall'];
const NONE = '(none)';

/** Fold files into the directory that `dirOf` names, at the position of the first one. */
function foldInto(
  entries: readonly TreeEntry[],
  dirOf: (entry: TreeEntry) => string | undefined,
): TreeEntry[] {
  const result = new Map<string, TreeEntry>();
  for (const entry of entries) {
    const dir = dirOf(entry);
    if (dir === undefined) {
      result.set(entry.name, entry);
      continue;
    }
    const previous = result.get(dir);
    result.set(dir, {
      name: dir,
      size: (previous?.size ?? 0) + entry.size,
      folded: (previous?.folded ?? 0) + (entry.folded ?? 1),
    });
  }
  return [...result.values()];
}

export function foldTree(files: readonly TreeFile[], layout: Layout): TreeEntry[] {
  return foldInto(files, (entry) => foldableDir(entry.name, layout));
}

function treeLine(entry: TreeEntry): string {
  const name = oneLine(PREFIX + entry.name);
  return entry.folded === undefined
    ? `- ${name} (${entry.size} bytes)`
    : `- ${name} (collapsed: ${entry.folded} files, ${entry.size} bytes)`;
}

function byteSize(lines: readonly string[]): number {
  return lines.reduce((sum, line) => sum + Buffer.byteLength(line) + 1, 0);
}

function pathParts(name: string): string[] {
  return name.replace(/\/$/, '').split('/');
}

/**
 * List the entries, folded at the deepest level that fits `byteLimit`. If even the top level does
 * not fit, cut the list there.
 */
export function formatTree(
  entries: readonly TreeEntry[],
  limit = TREE_ENTRY_LIMIT,
  byteLimit = TREE_BYTE_LIMIT,
): string[] {
  if (!entries.length) return [`- ${NONE}`];
  let notes: string[] = [];
  let lines = entries.map(treeLine);
  let depth = entries.reduce((max, entry) => Math.max(max, pathParts(entry.name).length), 1);
  while (byteSize([...notes, ...lines]) > byteLimit && depth > 1) {
    depth--;
    lines = foldInto(entries, (entry) => {
      const parts = pathParts(entry.name);
      return parts.length > depth ? `${parts.slice(0, depth).join('/')}/` : undefined;
    }).map(treeLine);
    notes = [
      `- (directories collapsed to keep this list within ${byteLimit} bytes; ` +
        `search \`${PREFIX}\` directly for files not listed)`,
    ];
  }
  const total = lines.length;
  if (total <= limit && byteSize([...notes, ...lines]) <= byteLimit) return [...notes, ...lines];

  const truncated = (count: number) => `- (truncated: showing ${count} of ${total} entries)`;
  // Reserve the longest possible truncation line, so the whole list fits.
  let room = byteLimit - byteSize([...notes, truncated(total)]);
  const kept: string[] = [];
  for (const line of lines.slice(0, limit)) {
    room -= byteSize([line]);
    if (room < 0) break;
    kept.push(line);
  }
  return [...notes, ...kept, truncated(kept.length)];
}

function isMinified(file: string, size: number): boolean {
  const newlines = readFileSync(file).reduce((count, byte) => count + (byte === 10 ? 1 : 0), 0);
  return size / (newlines + 1) > MINIFIED_BYTES_PER_LINE;
}

/** Largest sources first. Pass folded entries, so that tests stay out. */
export function formatLargeFiles(entries: readonly TreeEntry[], treeDir: string): string[] {
  const large = entries
    .filter((entry) => entry.folded === undefined && SOURCE_FILE.test(entry.name))
    .filter((entry) => entry.size >= LARGE_FILE_BYTES)
    .sort((a, b) => b.size - a.size)
    .slice(0, LARGE_FILE_LIMIT);
  if (!large.length) return [`- ${NONE}`];
  return large.map(({ name, size }) => {
    const mark = isMinified(path.join(treeDir, name), size) ? ', minified' : '';
    return `- ${oneLine(PREFIX + name)} (${size} bytes${mark})`;
  });
}

/** Files to read first, by fixed rules: the entry point `.` always comes before other ones. */
export function recommendedPaths(files: readonly TreeFile[], layout: Layout): string[] {
  const names = files.map((file) => file.name);
  const readmes = names.filter((name) => /^readme[^/]*$/i.test(name));
  // Translations such as README.ja.md would use up the list.
  const readme = readmes.find((name) => /^readme(?:\.md)?$/i.test(name)) ?? readmes[0];
  const found = new Set<string>();
  if (names.includes('package.json')) found.add('package.json');
  if (readme !== undefined) found.add(readme);
  for (const { subpath, types, implementation } of layout.entryPoints) {
    if (types !== undefined) found.add(types);
    if (implementation !== undefined && (subpath === '.' || types === undefined)) {
      found.add(implementation);
    }
  }
  return [...found].slice(0, RECOMMENDED_PATH_LIMIT);
}

function text(value: unknown): string {
  return typeof value === 'string' ? oneLine(value) : '';
}

function licenseText(manifest: JsonObject): string {
  const { license, licenses } = manifest;
  const values = Array.isArray(licenses) ? [license, ...licenses] : [license];
  const names = values.map((value) => text(isObject(value) ? value.type : value));
  return names.filter(Boolean).join(', ') || NONE;
}

/** The entries of an object. Old packages also use an array of strings. */
function textMap(value: unknown): Map<string, string> {
  if (Array.isArray(value)) {
    return new Map(value.map((item): [string, string] => [text(item), '']).filter(([key]) => key));
  }
  if (!isObject(value)) return new Map();
  return new Map(Object.entries(value).map(([key, item]) => [oneLine(key), text(item)]));
}

const pairs = (values: ReadonlyMap<string, string>): string[] =>
  [...values].map(([key, item]) => `${key} ${item}`.trim());

/** The parts of a manifest that hold names with values. */
export interface ManifestMaps {
  engines: Map<string, string>;
  bin: Map<string, string>;
  dependencies: Map<string, string>;
  peerDependencies: Map<string, string>;
  optionalDependencies: Map<string, string>;
}

export function manifestMaps({ name, manifest }: Release): ManifestMaps {
  const optional = textMap(manifest.optionalDependencies);
  const peerMeta = isObject(manifest.peerDependenciesMeta) ? manifest.peerDependenciesMeta : {};
  const peers = [...textMap(manifest.peerDependencies)].map(([peer, range]): [string, string] => {
    const meta = Object.hasOwn(peerMeta, peer) ? peerMeta[peer] : undefined;
    return [peer, isObject(meta) && meta.optional === true ? `${range} (optional)`.trim() : range];
  });
  return {
    engines: textMap(manifest.engines),
    bin:
      typeof manifest.bin === 'string'
        ? new Map([[name.split('/').at(-1)!, text(manifest.bin)]])
        : textMap(manifest.bin),
    // The registry repeats the optional ones in `dependencies`.
    dependencies: new Map(
      [...textMap(manifest.dependencies)].filter(([key]) => !optional.has(key)),
    ),
    peerDependencies: new Map(peers),
    optionalDependencies: optional,
  };
}

export const moduleType = (manifest: JsonObject): string =>
  manifest.type === 'module' ? 'module' : 'commonjs';

function listField(label: string, items: readonly string[]): string[] {
  return items.length
    ? [`- ${label}:`, ...items.map((item) => `  - ${item}`)]
    : [`- ${label}: ${NONE}`];
}

function typesText(layout: Layout | undefined): string {
  if (layout === undefined) return '(unknown)';
  const typed = layout.entryPoints.filter((entry) => entry.types !== undefined).length;
  const total = layout.entryPoints.length;
  if (typed === 0) return 'none';
  return typed === total ? 'bundled' : `bundled for ${typed} of ${total} entry points`;
}

function subpathText(layout: Layout | undefined): string {
  if (layout === undefined) return '(unknown)';
  const names = [...layout.entryPoints.map((entry) => entry.subpath), ...layout.unresolved];
  const shown = names.slice(0, SUBPATH_LIMIT).map((name) => `\`${oneLine(name)}\``);
  const rest = names.length - shown.length;
  const more = rest > 0 ? ` (${rest} more in \`exports\` of ${PREFIX}package.json)` : '';
  return shown.length ? shown.join(', ') + more : NONE;
}

/** The message of a deprecated version; an empty one means that it is not deprecated. */
export function deprecation(manifest: JsonObject): string {
  return manifest.deprecated === true ? '(no message)' : text(manifest.deprecated);
}

function metadataLines({ release }: CacheEntry, layout: Layout | undefined): string[] {
  const { manifest } = release;
  const scripts = isObject(manifest.scripts) ? manifest.scripts : {};
  const installScripts = INSTALL_SCRIPTS.filter((name) => text(scripts[name]));
  const maps = manifestMaps(release);
  return [
    `- Name: ${release.name}`,
    `- Version: ${release.version}`,
    `- Description: ${text(manifest.description) || NONE}`,
    `- License: ${licenseText(manifest)}`,
    `- Engines: ${pairs(maps.engines).join(', ') || NONE}`,
    `- Type: ${moduleType(manifest)}`,
    `- Bin: ${pairs(maps.bin).join(', ') || NONE}`,
    ...listField('Dependencies', pairs(maps.dependencies)),
    ...listField('Peer dependencies', pairs(maps.peerDependencies)),
    ...listField('Optional dependencies', pairs(maps.optionalDependencies)),
    `- Install scripts: ${installScripts.length ? `${installScripts.join(', ')} (not run)` : NONE}`,
    `- Deprecated: ${deprecation(manifest) || 'no'}`,
    `- Type definitions: ${typesText(layout)}`,
    `- Entry points: ${subpathText(layout)}`,
  ];
}

/** What was read from the unpacked files. */
export interface Contents {
  files: TreeFile[];
  layout: Layout;
  /** Lines of the public surface section. */
  surface: string[];
  /** Lines of the import section, which is left out when there are none. */
  imports?: string[];
}

/** `contents` is undefined when there are no files. */
export function renderIndex(entry: CacheEntry, contents: Contents | undefined): string {
  const treeDir = path.join(entry.dir, TREE_DIRNAME);
  const { files = [], layout, surface = [`- ${NONE}`], imports = [] } = contents ?? {};
  // Fold before the tree limit applies, so that tests cannot use up the entries.
  const entries = layout ? foldTree(files, layout) : [];
  const recommended = layout ? recommendedPaths(files, layout) : [];
  const sections: [string, string[]][] = [
    ['Metadata', metadataLines(entry, layout)],
    [
      'Status',
      [
        `- State: ${entry.state.status}`,
        `- Reason: ${entry.state.reason}`,
        `- Registry checked: ${entry.release.checkedAt}`,
      ],
    ],
    [
      'Recommended paths',
      recommended.length ? recommended.map((name) => `- ${oneLine(PREFIX + name)}`) : [`- ${NONE}`],
    ],
    ['Public surface', surface],
    ['Large files', formatLargeFiles(entries, treeDir)],
    ['File tree', formatTree(entries)],
    ...(imports.length ? [['Import', imports] as [string, string[]]] : []),
  ];
  const body = sections.map(([title, lines]) => `## ${title}\n\n${lines.join('\n')}\n`);
  return `# ${entry.release.name} ${entry.release.version}\n\n${body.join('\n')}`;
}
