"""The `skills` command group: parsers and the subcommand table."""

from __future__ import annotations

from ..config import INSTALL_MODES
from ..install.unmanaged import DEFAULT_TARGET
from .arguments import (
    _add_runtime_arguments,
    _add_scope_arguments,
    _add_update_argument,
)
from .skills_adopt import _command_adopt
from .skills_install import _command_install, _command_list
from .skills_manage import _command_installed, _command_remove
from .skills_sync import _command_sync
from .skills_update import _command_update

SKILLS_LIST_COMMANDS = {"list": _command_list}
"""Subcommands that read the catalog only: ``handler(args, cwd)``."""

SKILLS_SCOPED_COMMANDS = {
    "install": _command_install,
    "installed": _command_installed,
    "update": _command_update,
    "sync": _command_sync,
    "remove": _command_remove,
    "adopt": _command_adopt,
}
"""Subcommands that act on a scope: ``handler(args, cwd, scope, *, sources=None)``."""


def _add_skills_command(commands) -> None:
    skills = commands.add_parser(
        "skills",
        help="list, install, update, sync, and remove the skills registered in ai-tools.yaml",
    )
    sub = skills.add_subparsers(dest="skills_command", required=True, metavar="<skills command>")
    _add_list_command(sub)
    _add_install_command(sub)
    _add_installed_command(sub)
    _add_update_command(sub)
    _add_sync_command(sub)
    _add_remove_command(sub)
    _add_adopt_command(sub)


def _add_list_command(sub) -> None:
    parser = sub.add_parser(
        "list", help="list deployable skills as source path, name, and file count"
    )
    _add_runtime_arguments(parser)
    parser.add_argument(
        "--with-counts",
        action="store_true",
        help="add a column with the number of ledger scopes that manage each skill now "
        "(see `skill-tools projects report`)",
    )


def _add_install_command(sub) -> None:
    parser = sub.add_parser(
        "install", help="install skills selected by source path, unique name, or `self`"
    )
    _add_runtime_arguments(parser)
    _add_scope_arguments(parser, global_option=True)
    parser.add_argument(
        "skills",
        nargs="+",
        help=(
            "absolute path, GitHub blob URL, canonical ID, unique name, "
            "or `self` (the configured skill-tools companion skill)"
        ),
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="show destinations without copying files"
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace an existing destination skill directory",
    )
    parser.add_argument(
        "--target",
        help="install to configured target name(s), comma-separated",
    )
    parser.add_argument(
        "--mode",
        choices=INSTALL_MODES,
        default=None,
        help=(
            "copy the skill into the project, or link it to one shared copy in the skill "
            "store (default: install_mode from the config, else copy)"
        ),
    )


def _add_installed_command(sub) -> None:
    installed = sub.add_parser(
        "installed", help="list skills recorded in this project's managed manifest"
    )
    _add_runtime_arguments(installed, index_path=False)
    _add_scope_arguments(installed, global_option=True, all_projects=True)
    installed.add_argument("--json", action="store_true", help="write managed entries as JSON")
    installed.add_argument(
        "--check-lock",
        action="store_true",
        help="compare the manifest with skill-tools.lock; list differences and exit 4 if any",
    )
    installed.add_argument(
        "--unmanaged",
        action="store_true",
        help="list skill directories in the destinations that the manifest does not record, "
        "and whether each is identical to, a modified copy of, or absent from the catalog "
        "(reads the config and the source, so --config / --source ... apply)",
    )
    installed.add_argument(
        "--offline",
        action="store_true",
        help="with --unmanaged: do not read the source; show only names and places",
    )


def _add_update_command(sub) -> None:
    update = sub.add_parser("update", help="update skills managed in this project")
    _add_runtime_arguments(update)
    _add_scope_arguments(update, global_option=True, all_projects=True)
    update.add_argument("skills", nargs="*", help="canonical skill IDs or unique bundle names")
    update.add_argument(
        "--dry-run", action="store_true", help="show update targets without copying"
    )
    update.add_argument("--force", action="store_true", help="replace drifted managed directories")


def _add_sync_command(sub) -> None:
    sync = sub.add_parser(
        "sync",
        help="make the managed skills match install_skills in the config: install the listed "
        "skills that are missing and remove managed skills that are no longer listed",
    )
    _add_runtime_arguments(sync)
    _add_scope_arguments(sync, global_option=True, all_projects=True)
    sync.add_argument("--dry-run", action="store_true", help="show changes without applying")
    sync.add_argument(
        "--overwrite",
        action="store_true",
        help="replace unmanaged directories that already exist at a new skill's destination",
    )
    sync.add_argument(
        "--force",
        action="store_true",
        help="delete drifted managed directories of unlisted skills (with --update, also "
        "replace drifted directories of the skills being updated)",
    )
    _add_update_argument(sync, "skills")
    sync.add_argument(
        "--locked",
        action="store_true",
        help="stop without changes (exit 4) unless skill-tools.lock matches install_skills, "
        "the source's bundles, and the skills already installed",
    )


def _add_remove_command(sub) -> None:
    remove = sub.add_parser("remove", help="remove skills recorded in this project's manifest")
    _add_scope_arguments(remove, global_option=True)
    remove.add_argument("skills", nargs="*", help="canonical skill IDs or bundle names")
    remove.add_argument("--dry-run", action="store_true", help="show directories without removing")
    remove.add_argument(
        "--force",
        action="store_true",
        help="delete drifted managed directories, including unrecorded files",
    )
    remove.add_argument(
        "--keep-files",
        action="store_true",
        help="stop managing the named copy-mode skills but leave their files in place "
        "(e.g. before modifying or renaming one); skills must be named",
    )


def _add_adopt_command(sub) -> None:
    adopt = sub.add_parser(
        "adopt",
        help="record unmanaged skill directories that are identical to a catalog skill in the "
        "manifest, without moving files (see `skills installed --unmanaged`)",
    )
    _add_runtime_arguments(adopt, index_path=False)
    _add_scope_arguments(adopt, global_option=True)
    adopt.add_argument(
        "skills",
        nargs="*",
        help="directory path (root-relative, or a path from the current directory) or "
        "skill name of an unmanaged skill",
    )
    adopt.add_argument(
        "--all", action="store_true", help="adopt every identical unmanaged skill in the scope"
    )
    adopt.add_argument(
        "--target",
        help=f"target to record when several place the skill in the same directory "
        f"(`{DEFAULT_TARGET}` = no target)",
    )
    adopt.add_argument("--dry-run", action="store_true", help="show what would be adopted")
