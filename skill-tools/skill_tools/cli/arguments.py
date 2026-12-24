"""Shared CLI arguments, runtime config, and source labels."""

from __future__ import annotations

import argparse
import sys
import textwrap
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..config import apply_cli_overrides, load_config, source_identity
from ..install.scope import InstallScope
from ..source import GitHubSource


class HelpFormatter(argparse.HelpFormatter):
    """Wrap ``description`` / ``epilog`` paragraphs but keep their layout.

    Paragraphs are separated by a blank line. In a paragraph, a line starting with
    ``- `` begins a bullet (wrapped with a hanging indent), a line starting with a
    space is kept verbatim (example command lines), and any other line continues the
    previous text or bullet.
    """

    def _split_lines(self, text: str, width: int) -> list[str]:
        """Argument help: never break inside names like ai-tools.yaml or --dry-run."""

        return textwrap.wrap(
            " ".join(text.split()), width, break_long_words=False, break_on_hyphens=False
        )

    def _fill_text(self, text: str, width: int, indent: str) -> str:
        paragraphs = []
        for paragraph in textwrap.dedent(text).strip("\n").split("\n\n"):
            items: list[list[str]] = []
            for line in paragraph.splitlines():
                if line.startswith(" "):
                    items.append(["raw", line])
                elif line.startswith("- "):
                    items.append(["bullet", line])
                elif items and items[-1][0] != "raw":
                    items[-1][1] += " " + line.strip()
                else:
                    items.append(["text", line.strip()])
            lines: list[str] = []
            for kind, body in items:
                if kind == "raw":
                    lines.append(indent + body)
                    continue
                lines.extend(
                    textwrap.wrap(
                        body,
                        width,
                        initial_indent=indent,
                        subsequent_indent=indent + ("  " if kind == "bullet" else ""),
                        break_long_words=False,
                        break_on_hyphens=False,
                    )
                )
            paragraphs.append("\n".join(lines))
        return "\n\n".join(paragraphs)


class SkillToolsParser(argparse.ArgumentParser):
    """ArgumentParser whose help keeps the layout of descriptions and examples.

    Subparsers are created with the parent's class, so every subcommand uses it too.
    """

    def __init__(self, *args: Any, formatter_class=HelpFormatter, **kwargs: Any) -> None:
        super().__init__(*args, formatter_class=formatter_class, **kwargs)


def _examples(*commands: str) -> str:
    """An ``epilog`` listing example command lines, kept verbatim by HelpFormatter."""

    return "examples:\n" + "\n".join(f"  {command}" for command in commands)


def _add_runtime_arguments(parser: argparse.ArgumentParser, *, index_path: bool = True) -> None:
    parser.add_argument("--config", type=Path, help="path to skill-tools.yaml")
    parser.add_argument(
        "--source",
        choices=("local", "github"),
        default=None,
        help="override the configured skill catalog source",
    )
    parser.add_argument("--repo", type=Path, help="local repository clone (with --source local)")
    parser.add_argument(
        "--github-owner",
        default=None,
        help="GitHub owner override",
    )
    parser.add_argument(
        "--github-repo",
        dest="github_repository",
        default=None,
        help="GitHub repository override",
    )
    parser.add_argument(
        "--github-ref",
        default=None,
        help="GitHub ref override",
    )
    if index_path:
        parser.add_argument("--index-path", type=Path, help="override the CLI index path")


def _add_scope_arguments(
    parser: argparse.ArgumentParser, *, global_option: bool = False, all_projects: bool = False
) -> None:
    """Options that choose where install/manage commands place files and keep state."""

    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--project-dir",
        type=Path,
        help=(
            "project root to install into and manage (default: the current directory); "
            "an existing directory, relative to the current directory; its skill-tools.yaml "
            "is used instead of the current directory's"
        ),
    )
    if global_option:
        group.add_argument(
            "--global",
            dest="global_scope",
            action="store_true",
            help=(
                "install into and manage the user-wide location under the home directory "
                "(e.g. ~/.claude/skills); no project skill-tools.yaml is read"
            ),
        )
    if all_projects:
        group.add_argument(
            "--all-projects",
            action="store_true",
            help=(
                "every scope in the projects ledger (`skill-tools projects list`), one after "
                "another; each project's own skill-tools.yaml is read"
            ),
        )


def _add_update_argument(parser: argparse.ArgumentParser, kind: str) -> None:
    """``--update`` / ``--no-update`` for ``skills sync`` and ``hooks sync``."""

    parser.add_argument(
        "--update",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=f"also update the managed {kind} that stay listed, like the update command "
        "(default: sync.update from the config, false if unset)",
    )


def resolve_sync_update(args: argparse.Namespace, config) -> bool:
    """Whether a sync runs its update stage: ``--[no-]update`` wins over ``sync.update``.

    ``skills sync --locked`` never updates (an explicit ``--update`` is refused earlier).
    """

    if getattr(args, "locked", False):
        return False
    if args.update is not None:
        return args.update
    return config.sync_update


def _load_runtime_config(args: argparse.Namespace, cwd: Path, *, scope: InstallScope | None = None):
    """Load config; ``scope`` (when given) decides where the project skill-tools.yaml is.

    Relative ``--index-path`` values still resolve against the real ``cwd``.
    """

    config_dir = cwd if scope is None else scope.config_dir
    config = load_config(config_path=getattr(args, "config", None), cwd=cwd, config_dir=config_dir)
    for warning in config.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return apply_cli_overrides(
        config,
        source_type=getattr(args, "source", None),
        repo=getattr(args, "repo", None),
        github_owner=getattr(args, "github_owner", None),
        github_repository=getattr(args, "github_repository", None),
        github_ref=getattr(args, "github_ref", None),
        index_path=getattr(args, "index_path", None),
        cwd=cwd,
    )


def describe_source(descriptor: Mapping[str, Any]) -> str:
    """The one display form of a source descriptor: ``local <path>`` or ``github owner/repo@ref``."""

    if descriptor.get("type") == "local":
        return f"local {descriptor.get('path')}"
    return (
        f"github {descriptor.get('owner')}/{descriptor.get('repository')}@{descriptor.get('ref')}"
    )


def _source_description(source) -> str:
    if isinstance(source, GitHubSource):
        return describe_source(
            {
                "type": "github",
                "owner": source.owner,
                "repository": source.repository,
                "ref": source.commit_sha,
            }
        )
    return describe_source({"type": "local", "path": source.root})


def _manifest_source_label(source: Mapping[str, Any], root: Path) -> str:
    """A manifest source for display; a project-relative local path is shown absolute.

    The manifest keeps the relative form (it moves with the project); the
    display resolves it so the same source reads the same in every listing.
    """

    if source.get("type") != "local":
        return describe_source(source)
    path = Path(str(source.get("path")))
    return describe_source(
        {"type": "local", "path": path if path.is_absolute() else (root / path).resolve()}
    )


def _configured_source_description(config) -> str:
    return describe_source(source_identity(config))


def _index_matches_configured_source(index: Mapping[str, Any], config) -> bool:
    descriptor = index["source"]["descriptor"]
    identity = source_identity(config)
    return all(descriptor.get(key) == value for key, value in identity.items())


def _entry_matches_source(entry: Mapping[str, Any], source, root: Path) -> bool:
    """Compare a manifest entry's source; relative local paths are relative to ``root``."""

    recorded = entry["source"]
    current = dict(source.descriptor)
    if recorded.get("type") != current.get("type"):
        return False
    keys = (
        ("type", "path")
        if current.get("type") == "local"
        else (
            "type",
            "owner",
            "repository",
            "ref",
        )
    )
    for key in keys:
        old, new = recorded.get(key), current.get(key)
        if key == "path":
            old_path = Path(old).expanduser()
            if not old_path.is_absolute():
                old_path = root / old_path
            new_path = Path(new).expanduser()
            if old_path.resolve() != new_path.resolve():
                return False
        elif old != new:
            return False
    return True


def command_key(args: argparse.Namespace) -> tuple[str, str | None]:
    """``(group, subcommand)`` of a parsed command line; the subcommand is None for a
    top-level command (``status``, ``lock``, ``self-update``).

    A group's subparsers use the dest ``<group>_command`` (``skills_command`` ...).
    """

    group = args.command
    return group, getattr(args, f"{group.replace('-', '_')}_command", None)
