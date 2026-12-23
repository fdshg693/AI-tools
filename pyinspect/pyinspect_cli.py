r"""CLI entry point for ``pyinspect``: fetch one PyPI distribution and write an index.

One command, no subcommands. stdout is the ``index.md`` path only (same
contract as ``mslearn`` / web-lookup), except that ``--symbol`` prints one
line per matching definition and ``--diff`` prints the path of the comparison. The index is an inventory — name,
status, file tree, recommended paths — not a summary of the library.

Example (after ``uv tool install --editable tools/pyinspect``):

    pyinspect requests
    pyinspect requests==2.32.3
    pyinspect requests==2.32.3 --refresh
    pyinspect beautifulsoup4 --import --module bs4
    pyinspect requests --symbol Session.get
    pyinspect requests==2.31.0 --diff 2.32.3
"""

from __future__ import annotations

import argparse
import io
import sys
import tomllib
from collections.abc import Sequence

from pyinspect_core.config import EXIT_RUNTIME_ERROR, EXIT_SUCCESS, EXIT_USAGE
from pyinspect_core.environment import (
    PYINSPECT_ROOT,
    get_max_bytes,
    get_output_dir,
    load_environment,
)
from pyinspect_core.inspect import InspectOutcome, run_inspect
from pyinspect_core.pypi import NotFoundError, PyInspectError, UsageError


def tool_version() -> str:
    data = tomllib.loads((PYINSPECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"]).strip()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pyinspect",
        description=(
            "Download one PyPI wheel, or the sdist of a version without wheels (JSON "
            "size check first), and write a local file-tree index. Prints only the index.md "
            "path, the matches of --symbol, or the path of the --diff file."
        ),
    )
    parser.add_argument("--version", action="version", version=f"pyinspect {tool_version()}")
    parser.add_argument(
        "specifier",
        help="PyPI project name, or NAME==VERSION. extras / URLs / ranges are rejected.",
    )
    parser.add_argument(
        "--import",
        dest="do_import",
        action="store_true",
        help=(
            "Also install the wheel and its dependencies (wheels only, released at "
            "least 7 days ago) into an ephemeral venv, import it, and list public "
            "names. This runs code from the package and its dependencies with your "
            "OS permissions. Fails for a version that has only an sdist. Off by default."
        ),
    )
    parser.add_argument(
        "--module",
        help="Import name when inference from top_level.txt is empty or ambiguous. Requires --import.",
    )
    parser.add_argument(
        "--symbol",
        help=(
            "Print where a function, class, method, or variable is defined, as "
            "PATH:START-END: SIGNATURE lines, instead of the index path. Takes a name or "
            "a dotted path (Session.get, requests.Session). An inherited member is looked "
            "up in the base classes of the same distribution, and stderr names the class "
            "it comes from. Case-sensitive. Runs no package code. Cannot be combined with --import."
        ),
    )
    parser.add_argument(
        "--diff",
        metavar="VERSION",
        help=(
            "Compare with this version of the same package and print the path of a "
            "Markdown file: requirements, files, public names, and members of public "
            "classes (inherited ones too) that were added, removed, or changed, always "
            "from the older version to the newer one. "
            "Runs no package code. Cannot be combined with --import or --symbol."
        ),
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help=(
            "Ask PyPI again for a pinned version that is already cached, to update its "
            "yanked state or to pick up a wheel added later. Without this flag such a "
            "version is read from the cache with no request. The file is downloaded "
            "again only if the choice changes. A name without a version always asks PyPI."
        ),
    )
    return parser


def _print_symbol(outcome: InspectOutcome) -> None:
    if outcome.search is not None:
        # A Windows pipe defaults to the ANSI code page, which cannot hold every signature.
        if isinstance(sys.stdout, io.TextIOWrapper):
            sys.stdout.reconfigure(encoding="utf-8")
        for line in outcome.search.lines:
            print(line)
        for note in outcome.search.notes:
            print(note, file=sys.stderr)
    if outcome.index_path is not None and outcome.exit_code != EXIT_SUCCESS:
        print(f"index: {outcome.index_path.as_posix()}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    load_environment()
    try:
        max_bytes = get_max_bytes()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE

    try:
        outcome = run_inspect(
            args.specifier,
            do_import=args.do_import,
            module=args.module,
            symbol=args.symbol,
            diff=args.diff,
            refresh=args.refresh,
            output_dir=get_output_dir(),
            max_bytes=max_bytes,
        )
    except UsageError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    except NotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return exc.exit_code
    except PyInspectError as exc:
        print(str(exc), file=sys.stderr)
        return exc.exit_code
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR

    if args.symbol is not None:
        _print_symbol(outcome)
    elif outcome.index_path is not None:
        print(outcome.index_path.as_posix())
    return outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
