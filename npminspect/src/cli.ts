/**
 * Entry point of `npminspect`: fetch one npm package and write an index.
 *
 * stdout is only the path of `index.md`, or the matches of `--symbol`, or the path of what
 * `--diff` found. The index is an inventory
 * (metadata, status, files, public names, paths to read first), not a summary of the package.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { CliError, EXIT, describeSettings, errorText, loadSettings, processHost } from './config';

const HELP = `Usage: npminspect <name>[@<version or dist-tag>] [options]

Download one npm package tarball and write a local index of its metadata, entry points,
public names with signatures, and files. Prints only the path of index.md. Runs no install
scripts, and no package code without --import.

Arguments:
  <name>           npm package name. Without a version, the dist-tag "latest".
                   Ranges (^1.2.0), URLs, and aliases are rejected.

Options:
  --symbol <name>  Print where a definition is, one per line, instead of the path of index.md:
                     PATH:START-END: SIGNATURE
                   Then, if it can be found, the line of its implementation:
                     PATH:START-END: implementation of NAME
                   Forms: ZodString, ZodString.min, zod/v4#ZodString (only that entry point).
                   Case-sensitive. Public names first, then any declaration in the files.
  --diff <version> Compare with another version, and print the path of the comparison instead:
                     metadata, entry points, files, public names, and members of classes.
                   Always from the older version to the newer one. Cannot go with --symbol.
  --import         Also install the package with its dependencies in a temporary directory,
                   import it, and add the names that exist at run time to index.md.
                   RUNS CODE of the package and its dependencies with your permissions:
                   only node_modules is separate. Needs pnpm 12 or later. A result is kept
                   for each version. Cannot go with --symbol or --diff.
  --module <path>  The entry point for --import: ".", "./v4", or zod/v4 (default: ".").
  --refresh        Ask the registry again for a version that is already cached, to update its
                   deprecated state. Without this flag such a version is read from the cache
                   with no request. The tarball is downloaded again only if it changed.
                   A name without a version, or with a dist-tag, always asks the registry.
  --show-config    Print the settings in effect and where each one comes from.
  --version        Print the version.
  -h, --help       Print this help.

Exit codes:
  0  the files are in the cache
  1  network, checksum, or disk failure
  2  wrong usage or config
  3  the package or the version is not on the registry
  4  metadata only: too large, or the tarball cannot be unpacked (the path is still printed)
  5  the files are in the cache, but --import failed (the path is still printed)
  6  no definition matches --symbol
With --diff, 4 means that at least one version has no files; the metadata is compared.
With --symbol, exit codes 4 and 6 leave stdout empty; the path of index.md goes to stderr.

Settings (environment > .npminspect.toml > global config.toml > default):
  NPMINSPECT_OUTPUT_DIR / output_dir   cache root (default: temp/npm-inspect in the git root)
  NPMINSPECT_MAX_BYTES / max_bytes     largest tarball to download (default: 50000000)

Examples:
  npminspect zod
  npminspect zod@4.1.0
  npminspect zod@4.1.0 --symbol ZodString.min
  npminspect zod@3.25.76 --diff 4.1.0
  npminspect lodash --import
  npminspect @types/node@22.0.0 --refresh`;

function toolVersion(): string {
  // One level up from both src/ and dist/.
  const manifest = readFileSync(new URL('../package.json', import.meta.url), 'utf8');
  return (JSON.parse(manifest) as { version: string }).version;
}

/** Relative to the cwd when the file is below it, so that the path opens as printed. */
export function displayPath(file: string, cwd: string): string {
  const relative = path.relative(cwd, file);
  const outside = /^\.\.(?:[\\/]|$)/.test(relative) || path.isAbsolute(relative);
  return (outside ? file : relative).replaceAll(path.sep, '/');
}

function parse(argv: string[]) {
  return parseArgs({
    args: argv,
    allowPositionals: true,
    options: {
      refresh: { type: 'boolean', default: false },
      symbol: { type: 'string' },
      diff: { type: 'string' },
      import: { type: 'boolean', default: false },
      module: { type: 'string' },
      'show-config': { type: 'boolean', default: false },
      version: { type: 'boolean', default: false },
      help: { type: 'boolean', short: 'h', default: false },
    },
  });
}

export interface Io {
  stdout: (line: string) => void;
  stderr: (line: string) => void;
}

export async function run(argv: string[], io: Io, host = processHost()): Promise<number> {
  let args: ReturnType<typeof parse>;
  try {
    args = parse(argv);
  } catch (error) {
    io.stderr(errorText(error));
    return EXIT.usage;
  }
  const { values, positionals } = args;
  if (values.version) {
    io.stdout(`npminspect ${toolVersion()}`);
    return EXIT.success;
  }
  if (values.help) {
    io.stdout(HELP);
    return EXIT.success;
  }
  try {
    const settings = loadSettings(host);
    if (values['show-config']) {
      describeSettings(settings, host).forEach(io.stdout);
      return EXIT.success;
    }
    const [specifier] = positionals;
    if (specifier === undefined || positionals.length > 1) {
      io.stderr('pass exactly one package: npminspect <name>[@<version or dist-tag>]');
      return EXIT.usage;
    }
    // TypeScript takes a while to load, so do it only when there is work.
    const { inspect } = await import('./inspect');
    const { outputDir, maxBytes } = settings;
    const { refresh, symbol, diff, module } = values;
    const display = (file: string) => displayPath(file, host.cwd);
    const outcome = await inspect(specifier, {
      outputDir,
      maxBytes,
      refresh,
      display,
      runImport: values.import,
      env: host.env,
      ...(module === undefined ? {} : { module }),
      ...(symbol === undefined ? {} : { symbol }),
      ...(diff === undefined ? {} : { diff }),
    });
    outcome.notes.forEach(io.stderr);
    const indexPath = display(outcome.indexPath);
    if (outcome.diffPath !== undefined) io.stdout(display(outcome.diffPath));
    else if (symbol === undefined) io.stdout(indexPath);
    else if (outcome.lines.length) outcome.lines.forEach(io.stdout);
    else io.stderr(`index: ${indexPath}`);
    return outcome.exitCode;
  } catch (error) {
    io.stderr(error instanceof CliError ? error.message : `unexpected error: ${errorText(error)}`);
    return error instanceof CliError ? error.exitCode : EXIT.runtime;
  }
}
