"""Build docs/cli-reference.md: every command's ``--help`` on one Markdown page.

``python -m skill_tools.cli.help_doc`` prints the page; ``--write PATH`` writes it and
``--check PATH`` exits 1 when PATH differs. The pre-commit hook of the umbrella
repository regenerates the page when the skill-tools version changes.

argparse's output depends on the terminal width and on the Python minor version, so
the width is fixed here and the page is generated with the umbrella's Python
(``.python-version``).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from . import build_parser, tool_version

PROG = "skill-tools"
WIDTH = 100
"""Fixed help width: argparse reads COLUMNS, which differs per terminal."""

_ENVIRONMENT = {"COLUMNS": str(WIDTH), "NO_COLOR": "1"}
_UNSET = ("FORCE_COLOR", "PYTHON_COLORS")


@contextmanager
def _fixed_environment() -> Iterator[None]:
    saved = {name: os.environ.get(name) for name in (*_ENVIRONMENT, *_UNSET)}
    os.environ.update(_ENVIRONMENT)
    for name in _UNSET:
        os.environ.pop(name, None)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _subcommands(parser: argparse.ArgumentParser) -> list[tuple[str, argparse.ArgumentParser]]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return list(action.choices.items())
    return []


def iter_commands(
    parser: argparse.ArgumentParser, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], argparse.ArgumentParser]]:
    """Yield ``(command words, parser)`` for the parser and every subcommand, depth first."""

    yield path, parser
    for name, sub in _subcommands(parser):
        yield from iter_commands(sub, (*path, name))


def render() -> str:
    """The whole reference page."""

    with _fixed_environment():
        parser = build_parser(prog=PROG)
        sections = [
            "# skill-tools CLI reference",
            f"> 生成物。手編集しない。生成元: {tool_version(PROG)}。"
            "`python -m skill_tools.cli.help_doc --write docs/cli-reference.md` で作り直す"
            "（コマンドの説明の正本は各パーサーの help / description / epilog）。",
        ]
        for path, command in iter_commands(parser):
            level = "#" * min(len(path) + 1, 3) if path else "##"
            title = " ".join((PROG, *path))
            sections.append(f"{level} {title}\n\n```text\n{command.format_help().rstrip()}\n```")
    return "\n\n".join(sections) + "\n"


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m skill_tools.cli.help_doc",
        description="Print, write, or check the generated CLI reference page.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", type=Path, metavar="PATH", help="write the page to PATH")
    mode.add_argument(
        "--check", type=Path, metavar="PATH", help="exit 1 when PATH differs from the page"
    )
    args = parser.parse_args(argv)
    page = render()
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        with args.write.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(page)
        return 0
    if args.check:
        if _read(args.check) != page:
            print(f"{args.check} is out of date; regenerate it with --write", file=sys.stderr)
            return 1
        return 0
    sys.stdout.write(page)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
