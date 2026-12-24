/** Compare two cached versions: metadata, files, and public names. No verdicts. */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import type { Api, ApiClass, ApiMember, ApiModule, ApiName, HiddenType } from './api';
import { INDEX_NAME, TREE_DIRNAME, isFetched, type CacheEntry } from './cache';
import {
  DIFF_ALSO_LIMIT,
  DIFF_BYTE_LIMIT,
  DIFF_CONTEXT_CHARS,
  DIFF_LIST_LIMIT,
  DIFF_REDUCED_FILE_LIMIT,
  DIFF_SIGNATURE_LIMIT,
  oneLine,
} from './config';
import { deprecation, manifestMaps, moduleType } from './index-file';
import { exportTargets, foldableDir, type Layout, type TreeFile } from './layout';
import type { PublicName } from './program';
import { formatName, nameList, type SurfaceFailure } from './surface';

/** What was read from the files of one version. */
export interface SideContents {
  files: TreeFile[];
  layout: Layout;
  api: Api | SurfaceFailure;
}

export interface Side {
  entry: CacheEntry;
  /** Undefined when there are no files. */
  contents?: SideContents;
}

type Pair<T> = readonly [older: T, newer: T];

const NONE = '(none)';
const PREFIX = `${TREE_DIRNAME}/`;
const versionOf = (side: Side): string => side.entry.release.version;
const byText = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0);

function bothOf<T, U>([a, b]: Pair<T>, read: (item: T) => U): Pair<U> {
  return [read(a), read(b)];
}

// --- Lists that get shorter when the file is too large ---

interface Item {
  name: string;
  /** With the location and the signature. */
  text: string;
}

interface Listing {
  title: string;
  items: Item[];
  /** Lower keeps its details first. Undefined: always in full. */
  priority?: number;
  /** How many items from the top are written in full. */
  detailed: number;
  /** The most items to write when the whole file is too large. */
  reducedLimit: number;
}

type Block = string | Listing;

const REDUCED_NOTE =
  'This file would be too large with all details, so some lists give only names or fewer items. ' +
  'Look up a name with `--symbol` in each version.';

/** Nothing when there are no items. */
function listing(title: string, items: Item[], options: Partial<Listing> = {}): Listing[] {
  if (!items.length) return [];
  return [
    {
      title,
      items,
      detailed: items.length,
      reducedLimit: DIFF_LIST_LIMIT,
      ...options,
    },
  ];
}

const plain = (lines: readonly string[]): Item[] =>
  lines.map((text) => ({ name: text, text: `- ${text}` }));

function renderListing({ title, items, detailed }: Listing, limit: number): string[] {
  const shown = items.slice(0, limit);
  const details =
    detailed >= shown.length
      ? ''
      : detailed
        ? `; details of the first ${detailed}`
        : '; names only';
  const lines = [`#### ${title} (${items.length}${details})`, ''];
  lines.push(...shown.map((item, index) => (index < detailed ? item.text : `- ${item.name}`)));
  if (shown.length < items.length) {
    lines.push(`- (truncated: showing ${shown.length} of ${items.length})`);
  }
  return [...lines, ''];
}

function render(blocks: readonly Block[], limitOf: (item: Listing) => number): string {
  return blocks
    .flatMap((block) =>
      typeof block === 'string' ? [block] : renderListing(block, limitOf(block)),
    )
    .join('\n');
}

/** The text with as many details, and then as many names, as `byteLimit` allows. */
function reduce(blocks: readonly Block[], byteLimit: number): string {
  const listings = blocks
    .filter((block) => typeof block !== 'string')
    .filter((block) => block.priority !== undefined)
    .sort((a, b) => a.priority! - b.priority!);
  for (const item of listings) item.detailed = 0;
  let limit = DIFF_LIST_LIMIT;
  const limitOf = (item: Listing) => Math.min(limit, item.reducedLimit);
  let left: number;
  for (;;) {
    left = byteLimit - Buffer.byteLength(render(blocks, limitOf));
    if (left >= 0 || limit === 1) break;
    limit = Math.floor(limit / 2);
  }
  // `; details of the first 100` is longer than `; names only`.
  left -= 16 * listings.length;
  for (const list of listings) {
    for (const { name, text } of list.items.slice(0, limitOf(list))) {
      left -= Buffer.byteLength(text) - Buffer.byteLength(`- ${name}`);
      if (left < 0) return render(blocks, limitOf);
      list.detailed++;
    }
  }
  return render(blocks, limitOf);
}

// --- Metadata ---

function valueLine(label: string, [before, after]: Pair<string>): string {
  return `- ${label}: ${before === after ? `${after} (unchanged)` : `${before} -> ${after}`}`;
}

function mapLines(label: string, [before, after]: Pair<ReadonlyMap<string, string>>): string[] {
  const line = (kind: string, name: string, text: string) =>
    `  - ${kind}: ${name} ${text}`.trimEnd();
  const lines = [
    ...[...before].filter(([name]) => !after.has(name)).map((item) => line('removed', ...item)),
    ...[...after].filter(([name]) => !before.has(name)).map((item) => line('added', ...item)),
    ...[...after].flatMap(([name, value]) => {
      const old = before.get(name);
      return old === undefined || old === value
        ? []
        : [line('changed', name, `${old || NONE} -> ${value || NONE}`)];
    }),
  ];
  return lines.length ? [`- ${label}:`, ...lines] : [`- ${label}: unchanged (${after.size})`];
}

/** The importable paths, from what the registry says: that is there also without files. */
function subpathsOf({ entry }: Side): string[] {
  const { manifest } = entry.release;
  return [...exportTargets(manifest)]
    .filter(([, target]) => target !== null)
    .map(([subpath]) => oneLine(subpath));
}

function metadataBlocks(sides: Pair<Side>): Block[] {
  const releases = bothOf(sides, (side) => side.entry.release);
  const maps = bothOf(releases, manifestMaps);
  const bins = bothOf(
    maps,
    ({ bin }) => new Map([...bin].map(([name, file]) => [name, file.replace(/^\.\//, '')])),
  );
  const [before, after] = bothOf(sides, subpathsOf);
  const removed = before.filter((subpath) => !after.includes(subpath));
  const added = after.filter((subpath) => !before.includes(subpath));
  const open = sides.filter(({ entry }) => (entry.release.manifest.exports ?? null) === null);
  return [
    ...mapLines(
      'Engines',
      bothOf(maps, (item) => item.engines),
    ),
    valueLine(
      'Type',
      bothOf(releases, (release) => moduleType(release.manifest)),
    ),
    ...mapLines('Bin', bins),
    ...mapLines(
      'Dependencies',
      bothOf(maps, (item) => item.dependencies),
    ),
    ...mapLines(
      'Peer dependencies',
      bothOf(maps, (item) => item.peerDependencies),
    ),
    ...mapLines(
      'Optional dependencies',
      bothOf(maps, (item) => item.optionalDependencies),
    ),
    `- Entry points: ${before.length} -> ${after.length}`,
    ...(open.length === 1
      ? [
          `- Only ${versionOf(open[0]!)} has no \`exports\`: there, every file can be imported ` +
            'by its path',
        ]
      : []),
    '',
    ...listing('Removed entry points', plain(removed)),
    ...listing('Added entry points', plain(added)),
  ];
}

// --- Files ---

/** `dist/index-*.d.ts` for `dist/index-gE3uGlDW.d.ts`. With `loose`, words count as hashes too. */
export function withoutHash(file: string, loose = false): string {
  const slash = file.lastIndexOf('/') + 1;
  const base = file.slice(slash).replace(
    // Bundlers write 8 characters, or a longer hexadecimal number. `baseTrim` is no hash.
    /([-.])([\w-]{8}|[0-9a-f]{9,64})(?=\.)/g,
    (whole, separator: string, hash: string) =>
      loose ||
      /[0-9]/.test(hash) ||
      (/[A-Z]/.test(hash) && !/^[A-Za-z][a-z]+(?:[A-Z][a-z]+)*$/.test(hash))
        ? `${separator}*`
        : whole,
  );
  return file.slice(0, slash) + base;
}

function groupBy<T>(items: Iterable<T>, keyOf: (item: T) => string): Map<string, T[]> {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const key = keyOf(item);
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  return groups;
}

function fileBlocks(sides: Pair<Side>, contents: Pair<SideContents>): Block[] {
  const roots = bothOf(sides, ({ entry }) => path.join(entry.dir, TREE_DIRNAME));
  const kinds = ['Removed', 'Added', 'Changed'] as const;
  const lines = {
    Removed: [] as string[],
    Added: [] as string[],
    Changed: [] as string[],
  };
  const folded = { Removed: 0, Added: 0, Changed: 0 };
  const isFolded = (file: TreeFile, side: 0 | 1) =>
    foldableDir(file.name, contents[side].layout) !== undefined;
  const read = (file: TreeFile, side: 0 | 1) => readFileSync(path.join(roots[side], file.name));

  /** Whether both have the same contents, in any order. */
  const isSame = (before: TreeFile[], after: TreeFile[]): boolean => {
    if (before.length !== after.length) return false;
    const rest = after.map((file) => ({
      size: file.size,
      data: read(file, 1),
    }));
    return before.every((file) => {
      if (!rest.some(({ size }) => size === file.size)) return false;
      const data = read(file, 0);
      const index = rest.findIndex((other) => data.equals(other.data));
      if (index !== -1) rest.splice(index, 1);
      return index !== -1;
    });
  };
  const add = (name: string, before: TreeFile[], after: TreeFile[]): void => {
    if (before.length && after.length && isSame(before, after)) return;
    const kind = !before.length ? 'Added' : !after.length ? 'Removed' : 'Changed';
    if (before.some((file) => isFolded(file, 0)) || after.some((file) => isFolded(file, 1))) {
      folded[kind] += Math.max(before.length, after.length);
      return;
    }
    const total = (files: TreeFile[]) => files.reduce((sum, { size }) => sum + size, 0);
    const counts = [before, after].filter((files) => files.length);
    const isGroup = counts.some((files) => files.length > 1);
    const files = isGroup ? `${counts.map((group) => group.length).join(' -> ')} files, ` : '';
    lines[kind].push(`${oneLine(PREFIX + name)} (${files}${counts.map(total).join(' -> ')} bytes)`);
  };

  const [before, after] = bothOf(
    contents,
    ({ files }) => new Map(files.map((file) => [file.name, file])),
  );
  for (const [name, file] of before) {
    const other = after.get(name);
    if (other) add(name, [file], [other]);
  }
  // Only the files without a partner: a name that looks like a hash may be a plain name.
  const unmatched = [
    ...[...before.keys()].filter((name) => !after.has(name)),
    ...[...after.keys()].filter((name) => !before.has(name)),
  ];
  const patterns = new Set(unmatched.map((name) => withoutHash(name)));
  // `krZefcrg` could be a word, unless another file has a clear hash in the same place.
  const patternOf = ({ name }: TreeFile): string => {
    const loose = withoutHash(name, true);
    return patterns.has(loose) ? loose : withoutHash(name);
  };
  const lost = groupBy(
    [...before.values()].filter(({ name }) => !after.has(name)),
    patternOf,
  );
  const found = groupBy(
    [...after.values()].filter(({ name }) => !before.has(name)),
    patternOf,
  );
  for (const name of new Set([...lost.keys(), ...found.keys()])) {
    const [gone = [], come = []] = [lost.get(name), found.get(name)];
    // A single file can be opened by its real name.
    const all = [...gone, ...come];
    add(all.length === 1 ? all[0]!.name : name, gone, come);
  }

  const blocks: Block[] = kinds.flatMap((kind) =>
    listing(kind, plain(lines[kind].sort(byText)), {
      reducedLimit: DIFF_REDUCED_FILE_LIMIT,
    }),
  );
  if (kinds.some((kind) => folded[kind])) {
    const counts = kinds.map((kind) => `${folded[kind]} ${kind.toLowerCase()}`).join(', ');
    blocks.push(`- In test directories and bundled \`node_modules\`: ${counts}`, '');
  }
  return blocks.length ? blocks : ['- No differences', ''];
}

// --- Public names ---

/** Both texts, or when one is too long, the part where they start to differ. */
function excerpts([a, b]: Pair<string>): Pair<string> {
  if (Math.max(a.length, b.length) <= DIFF_SIGNATURE_LIMIT) return [a, b];
  let common = 0;
  while (common < Math.min(a.length, b.length) && a[common] === b[common]) common++;
  const start = Math.max(common - DIFF_CONTEXT_CHARS, 0);
  const end = start + DIFF_SIGNATURE_LIMIT;
  return bothOf([a, b], (text) => {
    return (start ? '…' : '') + text.slice(start, end) + (text.length > end ? '…' : '');
  });
}

type Comparable = PublicName & { signatures: string[]; keys: string[] };

/** Equal for two versions when there is no difference to report. */
function identity({ target, typeOnly, keys }: Comparable): string {
  const from = target.kind === 'external' ? target.from : '';
  // The order of definitions says little: merged ones may come from several files.
  return JSON.stringify([target.kind, from, typeOnly, [...keys].sort()]);
}

function signatureText(item: Comparable, other: Comparable): string {
  const { signatures, keys, target, typeOnly } = item;
  const isType =
    target.kind === 'definition' &&
    target.definitions.every((kind) => kind === 'interface' || kind === 'type');
  const typeMark = typeOnly && !isType ? ' (type only)' : '';
  if (target.kind === 'external') return `external: ${oneLine(target.from)}${typeMark}`;
  if (target.kind === 'missing') return `definition not found${typeMark}`;
  if (target.kind === 'module') return `module${typeMark}`;
  if (Math.max(signatures.length, other.signatures.length) < 2) {
    return (signatures[0] ?? '') + typeMark;
  }
  const own = signatures.filter((_, index) => !other.keys.includes(keys[index]!));
  const count = `${signatures.length} definition${signatures.length > 1 ? 's' : ''}`;
  if (!own.length) return `(${count}, all of them in both versions)${typeMark}`;
  const rest = own.length < signatures.length ? `${own.length} of ` : '';
  return `${own.join('; ')} (${rest}${count})${typeMark}`;
}

function locationOf({ target }: PublicName): string {
  if (target.kind === 'module') return `${oneLine(PREFIX + target.path)} `;
  if (target.kind !== 'definition') return '';
  return `${oneLine(PREFIX + target.path)}:${target.line}-${target.endLine} `;
}

interface Place {
  module: string;
  name: string;
}

interface Difference extends Place {
  before?: Comparable;
  after?: Comparable;
  /** Other places of the same difference, or for a hidden type the public names that use it. */
  also: Place[];
}

type HiddenPair = Pair<HiddenType> & { readonly places: Place[] };

/**
 * The same hidden types of two versions. Names such as `Options` are common, so both must have a
 * user in common. A type without a partner is left out: the names that use it differ then.
 */
function pairHidden([before, after]: Pair<HiddenType[]>): HiddenPair[] {
  // Bundlers rename: `Options$1`.
  const nameOf = ({ name }: HiddenType) => name.replace(/\$\d+$/, '');
  const pathOf = ({ target }: HiddenType) => ('path' in target ? target.path : '');
  const contentOf = (item: HiddenType) =>
    JSON.stringify([identity(item), item.class?.members.map((x) => [x.name, identity(x)])]);
  const later = groupBy(after, nameOf);
  const pairs: HiddenPair[] = [];
  for (const [name, olds] of groupBy(before, nameOf)) {
    const candidates = olds.flatMap((a) => {
      const users = new Set(a.usedBy.map((place) => JSON.stringify(place)));
      return (later.get(name) ?? []).flatMap((b) => {
        const places = b.usedBy.filter((place) => users.has(JSON.stringify(place)));
        if (!places.length) return [];
        const score =
          (contentOf(a) === contentOf(b) ? 4 : 0) +
          (pathOf(a) === pathOf(b) ? 2 : 0) +
          (a.name === b.name ? 1 : 0);
        return [
          {
            pair: Object.assign([a, b] as const, { places }),
            score,
            shared: places.length,
          },
        ];
      });
    });
    const taken = new Set<HiddenType>();
    for (const { pair } of candidates.sort((x, y) => y.score - x.score || y.shared - x.shared)) {
      if (pair.some((item) => taken.has(item))) continue;
      pair.forEach((item) => taken.add(item));
      pairs.push(pair);
    }
  }
  return pairs;
}

/** What to write about one module. */
interface Report {
  names: Difference[];
  members: Difference[];
  /** Of types that are not exported: the type itself, and its members. */
  hidden: Difference[];
  hiddenMembers: Difference[];
  /** Classes in `members` with base classes that are not in the package. */
  unknownBases: Set<string>;
  /** Other modules that list a difference of this one. */
  elsewhere: Set<string>;
  /** Namespaces whose names repeat differences in `names`. */
  repeatedIn: Set<string>;
}

class Comparison {
  readonly reports = new Map<string, Report>();
  /** The same difference in several places is listed once. */
  private readonly known = new Map<string, Difference>();
  /** The definitions of the members that are compared in a public class. */
  private readonly comparedMembers = new Set<string>();

  constructor(
    private readonly packageName: string,
    private readonly versions: Pair<string>,
    shared: ReadonlyMap<string, Pair<ApiModule>>,
    hidden: Pair<HiddenType[]>,
  ) {
    for (const name of shared.keys()) {
      this.reports.set(name, {
        names: [],
        members: [],
        hidden: [],
        hiddenMembers: [],
        unknownBases: new Set(),
        elsewhere: new Set(),
        repeatedIn: new Set(),
      });
    }
    const classes = new Map<string, { classes: Pair<ApiClass>; places: Place[] }>();
    const namespaces: [Place, Pair<ApiName[]>][] = [];
    const compare = (scope: Place, pair: Pair<ApiName[]>): void => {
      const [before, after] = bothOf(pair, (items) => new Map(items.map((x) => [x.name, x])));
      for (const name of [...new Set([...before.keys(), ...after.keys()])].sort(byText)) {
        const [a, b] = [before.get(name), after.get(name)];
        const place = {
          module: scope.module,
          name: scope.name ? `${scope.name}.${name}` : name,
        };
        this.addName(name, place, a, b);
        if (a?.children && b?.children) namespaces.push([place, [a.children, b.children]]);
        if (!a?.class || !b?.class) continue;
        const key = JSON.stringify([a.class.id, b.class.id]);
        const known = classes.get(key);
        if (known) known.places.push(place);
        else classes.set(key, { classes: [a.class, b.class], places: [place] });
      }
    };
    for (const [module, pair] of shared) {
      compare(
        { module, name: '' },
        bothOf(pair, (item) => item.names),
      );
    }
    // Later, so that a name is listed by itself and not as a part of a namespace. The children
    // of a namespace have no children, so the list does not grow here.
    for (const [place, pair] of [...namespaces]) compare(place, pair);
    this.compareMembers([...classes.values()]);
    this.compareHidden(pairHidden(hidden));
  }

  private compareHidden(pairs: readonly HiddenPair[]): void {
    const add = (
      list: 'hidden' | 'hiddenMembers',
      name: string,
      places: Place[],
      before?: Comparable,
      after?: Comparable,
    ): void => {
      const { module } = places[0]!;
      const difference: Difference = {
        module,
        name,
        also: places,
        ...(before ? { before } : {}),
        ...(after ? { after } : {}),
      };
      this.known.set(JSON.stringify([list, this.known.size]), difference);
      this.reports.get(module)![list].push(difference);
      for (const place of places) {
        if (place.module !== module) this.reports.get(place.module)!.elsewhere.add(module);
      }
    };
    const inherited: (() => void)[] = [];
    for (const pair of pairs) {
      const [a, b] = pair;
      const { places } = pair;
      if (identity(a) !== identity(b)) add('hidden', b.name, places, a, b);
      if (!a.class || !b.class) continue;
      const [before, after] = bothOf(
        [a.class, b.class],
        ({ members }) => new Map(members.map((member) => [member.name, member])),
      );
      for (const name of new Set([...before.keys(), ...after.keys()])) {
        const [x, y] = [before.get(name), after.get(name)];
        if (x && y && identity(x) === identity(y)) continue;
        const addOnce = () => {
          const key = JSON.stringify([x?.id, y?.id]);
          if (this.comparedMembers.has(key)) return;
          this.comparedMembers.add(key);
          add('hiddenMembers', `${b.name}.${name.replace(/^static /, '')}`, places, x, y);
        };
        // Under the type that defines it, if that one is compared too.
        const isOwn = x?.definedIn === a.class.id || y?.definedIn === b.class.id;
        if (isOwn) addOnce();
        else inherited.push(addOnce);
      }
    }
    inherited.forEach((addOnce) => addOnce());
  }

  private add(
    list: 'names' | 'members',
    key: string,
    places: readonly Place[],
    before: Comparable | undefined,
    after: Comparable | undefined,
  ): void {
    let difference = this.known.get(key);
    let others = places;
    if (!difference) {
      const [first, ...rest] = places;
      difference = {
        ...first!,
        also: [],
        ...(before ? { before } : {}),
        ...(after ? { after } : {}),
      };
      others = rest;
      this.known.set(key, difference);
      this.reports.get(first!.module)![list].push(difference);
    }
    for (const place of others) {
      // `z.string` next to `string`, again for each name of the namespace `z`.
      if (list === 'names' && place.name.endsWith(`.${difference.name}`)) {
        const name = place.name.slice(0, -difference.name.length - 1);
        const label = this.labelOf({ module: place.module, name }, difference.module);
        this.reports.get(difference.module)!.repeatedIn.add(label);
      } else difference.also.push(place);
      if (place.module !== difference.module) {
        this.reports.get(place.module)!.elsewhere.add(difference.module);
      }
    }
  }

  private addName(name: string, place: Place, a?: ApiName, b?: ApiName): void {
    const ids = [a && identity(a), b && identity(b)];
    if (ids[0] !== ids[1]) this.add('names', JSON.stringify([name, ids]), [place], a, b);
  }

  private compareMembers(classes: { classes: Pair<ApiClass>; places: Place[] }[]): void {
    // An inherited member differs in every class that has it: group by its definitions.
    const groups = new Map<
      string,
      {
        pair: [ApiMember | undefined, ApiMember | undefined];
        places: Place[];
        ownPlace?: Place;
      }
    >();
    for (const { classes: pair, places } of classes) {
      const [before, after] = bothOf(pair, ({ members }) => {
        return new Map(members.map((member) => [member.name, member]));
      });
      let differs = false;
      for (const name of new Set([...before.keys(), ...after.keys()])) {
        const [a, b] = [before.get(name), after.get(name)];
        if (a && b && identity(a) === identity(b)) continue;
        differs = true;
        const key = JSON.stringify([a?.id, b?.id]);
        this.comparedMembers.add(key);
        const group = groups.get(key) ?? { pair: [a, b], places: [] };
        groups.set(key, group);
        group.places.push(places[0]!);
        const isOwn = a?.definedIn === pair[0].id || b?.definedIn === pair[1].id;
        if (isOwn) group.ownPlace ??= places[0]!;
      }
      const bases = bothOf(pair, (item) => item.unknownBases.join(', '));
      if (differs && bases.some(Boolean)) {
        const [a, b] = bothOf(bases, (text) => text || NONE);
        const { module, name } = places[0]!;
        this.reports.get(module)!.unknownBases.add(`${name}: ${a === b ? a : `${a} -> ${b}`}`);
      }
      // The class itself has more names; its members are listed under the first one.
      for (const place of places) {
        if (differs && place.module !== places[0]!.module) {
          this.reports.get(place.module)!.elsewhere.add(places[0]!.module);
        }
      }
    }
    for (const { pair, places, ownPlace } of groups.values()) {
      const [a, b] = pair;
      const member = (a ?? b)!.name.replace(/^static /, '');
      const sorted = ownPlace ? [ownPlace, ...places.filter((item) => item !== ownPlace)] : places;
      const named = sorted.map(({ module, name }) => ({
        module,
        name: `${name}.${member}`,
      }));
      const key = JSON.stringify([named[0]!.name, a && identity(a), b && identity(b), 'member']);
      this.add('members', key, named, a, b);
    }
  }

  private labelOf({ module, name }: Place, from: string): string {
    if (module === from) return name;
    // As `--symbol` takes it.
    const entry = /^\.(?:\/|$)/.test(module) ? this.packageName + module.slice(1) : module;
    return `${entry}#${name}`;
  }

  private itemOf({ module, name, before, after, also }: Difference, isHidden: boolean): Item {
    const labels = [...new Set(also.map((place) => this.labelOf(place, module)))];
    const more = labels.length - DIFF_ALSO_LIMIT;
    const others =
      labels.slice(0, DIFF_ALSO_LIMIT).join(', ') + (more > 0 ? `, and ${more} more` : '');
    const tail = labels.length
      ? `\n  - ${isHidden ? 'Used by' : 'Also in'}: ${oneLine(others)}`
      : '';
    const label = oneLine(name);
    if (!before || !after) {
      const { typeOnly, target } = (before ?? after)!;
      return {
        name: label,
        text: formatName({ name, typeOnly, target }) + tail,
      };
    }
    const texts = excerpts([signatureText(before, after), signatureText(after, before)]);
    const lines = [before, after].map(
      (item, index) => `  - ${this.versions[index]}: ${locationOf(item)}${texts[index]}`,
    );
    return { name: label, text: [`- ${label}`, ...lines].join('\n') + tail };
  }

  /** The blocks for a module; undefined when it has no differences of its own. */
  blocksOf(module: string): Block[] | undefined {
    const { names, members, hidden, hiddenMembers, unknownBases, elsewhere, repeatedIn } =
      this.reports.get(module)!;
    if (![names, members, hidden, hiddenMembers].some((list) => list.length)) return undefined;
    const listings = (items: Difference[], suffix: string, priority: number, isHidden = false) => {
      const sorted = [...items].sort((a, b) => byText(a.name, b.name));
      const pick = (test: (item: Difference) => boolean) =>
        sorted.filter(test).map((item) => this.itemOf(item, isHidden));
      return [
        ...listing(
          `Removed${suffix}`,
          pick((item) => !item.after),
        ),
        ...listing(
          `Added${suffix}`,
          pick((item) => !item.before),
          { priority: priority + 1 },
        ),
        ...listing(
          `Changed${suffix}`,
          pick((item) => !!item.before && !!item.after),
          { priority },
        ),
      ];
    };
    const blocks: Block[] = listings(names, '', 0);
    if (repeatedIn.size) {
      blocks.push(`- Some of these are also in the namespaces: ${nameList([...repeatedIn])}`, '');
    }
    blocks.push(...listings(members, ' members', 2));
    if (unknownBases.size) {
      blocks.push(
        ...listing('Classes above with base classes outside the package', plain([...unknownBases])),
        'Members from those base classes are not seen, so the added and removed members of these ' +
          'classes are not certain.',
        '',
      );
    }
    blocks.push(
      ...listings(hidden, ' types that are not exported', 4, true),
      ...listings(hiddenMembers, ' members of types that are not exported', 6, true),
    );
    if (elsewhere.size) {
      blocks.push(`- More differences of these names are under: ${nameList([...elsewhere])}`, '');
    }
    return blocks;
  }

  /** Whether a changed signature has a name such as `ToolSet$1`, which a bundler makes up. */
  hasBundlerNames(): boolean {
    return [...this.known.values()].some(
      ({ before, after }) =>
        before && after && [...before.keys, ...after.keys].some((key) => /\w\$\d+\b/.test(key)),
    );
  }
}

function nameBlocks(
  sides: Pair<Side>,
  apis: Pair<Api | SurfaceFailure>,
): { blocks: Block[]; notes: string[] } {
  const versions = bothOf(sides, versionOf);
  const failures = apis.flatMap((api, index) =>
    'error' in api ? [`- Not available for ${versions[index]}: ${api.error}`] : [],
  );
  if (failures.length) return { blocks: [...failures, ''], notes: [] };
  const [before, after] = bothOf(
    apis as Pair<Api>,
    (api) => new Map(api.modules.map((module) => [module.name, module])),
  );
  const shared = new Map(
    [...before].flatMap(([name, a]): [string, Pair<ApiModule>][] => {
      const b = after.get(name);
      return b ? [[name, [a, b]]] : [];
    }),
  );
  // Entry points in only one of the versions are not compared.
  const hidden = bothOf(apis as Pair<Api>, (api) =>
    api.hidden.map((item) => ({
      ...item,
      usedBy: item.usedBy.filter((place) => shared.has(place.module)),
    })),
  );
  const comparison = new Comparison(sides[1].entry.release.name, versions, shared, hidden);

  const blocks: Block[] = [];
  const only = [
    [...before.keys()].filter((name) => !after.has(name)),
    [...after.keys()].filter((name) => !before.has(name)),
  ];
  only.forEach((names, index) => {
    if (names.length) blocks.push(`- Only in ${versions[index]}: ${nameList(names)}`);
  });
  const same: string[] = [];
  const listed: string[] = [];
  const partial: string[] = [];
  const details: Block[] = [];
  for (const [name, pair] of shared) {
    const found = comparison.blocksOf(name);
    const reasons = pair.flatMap((module, index) =>
      module.partial.map((reason) => `- Partial (${versions[index]}): ${oneLine(reason)}`),
    );
    if (reasons.length) partial.push(name);
    if (!found) {
      const { elsewhere } = comparison.reports.get(name)!;
      (elsewhere.size ? listed : same).push(name);
      continue;
    }
    const [a, b] = bothOf(pair, (module) => module.names.length);
    details.push(`### ${oneLine(name)}`, '', `- Names: ${a} -> ${b}`, ...reasons);
    if (pair[0].typed !== pair[1].typed) {
      const typed = versions[pair[0].typed ? 0 : 1];
      details.push(
        `- Only ${typed} has type definitions here; the other names are read from JavaScript, so ` +
          'signatures differ for that reason alone.',
      );
    }
    details.push('', ...found);
  }
  if (listed.length) {
    blocks.push(`- Only differences that are listed under other entry points: ${nameList(listed)}`);
  }
  if (same.length) blocks.push(`- No differences: ${nameList(same)}`);
  if (!blocks.length && !details.length) blocks.push(`- ${NONE}`);
  if (blocks.length) blocks.push('');

  const notes: string[] = [];
  if (partial.length) {
    notes.push(
      `The list of names may be incomplete for: ${nameList(partial)}. Added and removed names ` +
        'there are not certain.',
    );
  }
  if (comparison.hasBundlerNames()) {
    notes.push(
      'Some signatures have names such as `Name$1`, which a bundler makes up. They can differ ' +
        'without a change in the package.',
    );
  }
  (apis as Pair<Api>).forEach(({ syntaxErrors }, index) => {
    const [first] = syntaxErrors;
    if (!first) return;
    const files = `${syntaxErrors.length} file${syntaxErrors.length > 1 ? 's' : ''}`;
    notes.push(
      `${versions[index]} has syntax errors in ${files} (first: ${oneLine(PREFIX + first[0])}), ` +
        'so names can be missing.',
    );
  });
  return { blocks: [...blocks, ...details], notes };
}

// --- The whole file ---

function versionLines(label: string, side: Side, display: (file: string) => string): string[] {
  const { dir, release, state } = side.entry;
  const deprecated = deprecation(release.manifest) ? ', deprecated' : '';
  return [
    `- ${label}: ${release.version} (${oneLine(state.reason)}${deprecated})`,
    `  - Index: ${display(path.join(dir, INDEX_NAME))}`,
    ...(side.contents ? [`  - Files: ${display(path.join(dir, TREE_DIRNAME))}/`] : []),
  ];
}

/** `sides` is the older version, then the newer one. */
export function renderDiff(
  sides: Pair<Side>,
  display: (file: string) => string = (file) => file,
  byteLimit = DIFF_BYTE_LIMIT,
): string {
  const [older, newer] = sides;
  const notes = sides
    .filter(({ entry }) => !isFetched(entry))
    .map(
      (side) =>
        `${versionOf(side)} has no files here (${oneLine(side.entry.state.reason)}), so only the ` +
        'metadata is compared.',
    );
  const body: Block[] = [];
  if (older.contents && newer.contents) {
    const contents: Pair<SideContents> = [older.contents, newer.contents];
    const typed = bothOf(contents, ({ layout }) => layout.entryPoints.some((item) => item.types));
    if (typed[0] !== typed[1]) {
      notes.push(
        `Only ${versionOf(typed[0] ? older : newer)} has type definitions. The names of the ` +
          'other version are read from JavaScript, so the two lists are not alike.',
      );
    }
    const names = nameBlocks(
      sides,
      bothOf(contents, (item) => item.api),
    );
    notes.push(...names.notes);
    body.push('## Files', '', ...fileBlocks(sides, contents));
    body.push('## Public names', '', ...names.blocks);
  }
  const { name } = newer.entry.release;
  const compose = (lines: readonly string[]): Block[] => [
    `# ${name} ${versionOf(older)} -> ${versionOf(newer)}`,
    '',
    ...(lines.length ? ['## Notes', '', ...lines.map((note) => `- ${note}`), ''] : []),
    '## Versions',
    '',
    ...versionLines('Old', older, display),
    ...versionLines('New', newer, display),
    '',
    '## Metadata',
    '',
    ...metadataBlocks(sides),
    ...body,
  ];
  const full = render(compose(notes), () => DIFF_LIST_LIMIT);
  if (Buffer.byteLength(full) <= byteLimit) return full;
  return reduce(compose([...notes, REDUCED_NOTE]), byteLimit);
}
