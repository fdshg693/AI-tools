"""The `skills` command group: parsers and the subcommand table."""

from __future__ import annotations

from ..config import INSTALL_MODES
from ..hooks.catalog import AGENTS
from ..install.unmanaged import DEFAULT_TARGET
from .arguments import (
    _add_runtime_arguments,
    _examples,
    _add_scope_arguments,
    _add_update_argument,
)
from .skills_adopt import _command_adopt
from .skills_diff import _command_diff
from .skills_install import _command_install, _command_list
from .skills_manage import _command_installed, _command_remove
from .skills_sync import _command_sync
from .skills_update import _command_update
from .skills_upstream import _command_upstream

SKILLS_LIST_COMMANDS = {"list": _command_list}
"""Subcommands that read the catalog only: ``handler(args, cwd)``."""

SKILLS_SCOPED_COMMANDS = {
    "install": _command_install,
    "installed": _command_installed,
    "update": _command_update,
    "diff": _command_diff,
    "sync": _command_sync,
    "remove": _command_remove,
    "adopt": _command_adopt,
    "upstream": _command_upstream,
}
"""Subcommands that act on a scope: ``handler(args, cwd, scope, *, sources=None)``."""


def _add_skills_command(commands) -> None:
    skills = commands.add_parser(
        "skills",
        help="list, install, update, sync, and remove the skills registered in ai-tools.yaml",
        description=(
            "Skills registered in the source's ai-tools.yaml. A skill is chosen by canonical "
            "ID (the repo-relative path of its SKILL.md), a unique skill name, or an absolute "
            "path / GitHub blob URL of its SKILL.md. What skill-tools installs is recorded in "
            "the scope's manifest (.skill-tools/manifest.json); update, remove, sync, and "
            "status act on that record only.\n\n"
            "Scopes: the current directory by default, --project-dir P for another project, "
            "--global for the user-wide location (~/.claude/skills by default), and for some "
            "commands --all-projects for every scope in the projects ledger. Normally the "
            "source comes from skill-tools.yaml; --source / --repo / --github-* / --index-path "
            "are overrides for CI and migrations. Configuration: docs/configuration.md."
        ),
    )
    sub = skills.add_subparsers(dest="skills_command", required=True, metavar="<skills command>")
    _add_list_command(sub)
    _add_install_command(sub)
    _add_installed_command(sub)
    _add_update_command(sub)
    _add_diff_command(sub)
    _add_sync_command(sub)
    _add_remove_command(sub)
    _add_adopt_command(sub)
    _add_upstream_command(sub)


def _add_list_command(sub) -> None:
    parser = sub.add_parser(
        "list",
        help="list deployable skills as source path, name, and file count",
        description=(
            "Print `source path<TAB>skill name<TAB>file count` for every skill in the "
            "catalog; the resolved source goes to stderr. The source path is the SKILL.md's "
            "absolute path for a local source and a blob URL pinned to the commit for GitHub."
        ),
        epilog=_examples(
            "skill-tools skills list",
            "skill-tools skills list --source local --repo <repo>",
            "skill-tools skills list --with-counts",
        ),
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
        "install",
        help="install skills selected by source path, unique name, or `self`",
        description=(
            "Stage the selected skills from the source and copy (or with --mode link, link) "
            "them into the destination, then record them in the manifest. Only files allowed "
            "by the bundle policy are copied (no .venv, no .env; docs/bundle-policy.md).\n\n"
            "- An existing directory is left alone unless --overwrite; with --overwrite a "
            "copy and a link can replace each other. A file in the directory's repo-notes/ that is "
            "only there stops the command (exit 4).\n"
            "- --target installs to every named target of `targets` in skill-tools.yaml; "
            "--dry-run shows the source, canonical ID, target, destination, and the config "
            "key that decided it (`config explain` shows the layers).\n"
            "- `self` expands to self_skill, the companion skill of skill-tools; it wins over "
            "a catalog skill of the same name (pass its canonical ID instead).\n"
            "- --mode link copies the skill into the shared store once (an existing store "
            "entry is reused, not updated) and places a link to it (docs/link-mode-and-store.md).\n"
            "- Of the skill's repo-notes/ only the notes of this repository (repo_id) and of those "
            "in repo_notes.include are copied; link mode and --global leave them all out "
            "(docs/configuration.md).\n"
            "- What a skill needs (meta.needs_skills / needs_hooks) and is not there is installed "
            "along in the same scope, and named with `needed by`; --no-deps only warns. The hooks "
            "are registered for the agent that reads the skill, or for --agent; when nothing "
            "tells which agent that is, the command stops with exit 2. Parts already there are "
            "not touched, --overwrite or not. Naming an installed skill again adds what it "
            "lacks and leaves the skill alone. Details: docs/needs.md.\n"
            "- `related:` lists the other skills the named ones refer to; they are optional.\n"
            "- A skill that exists in the source but is not registered in ai-tools.yaml is "
            "reported as such (exit 2).\n"
            "- Installing into a project warns when the same skill is also installed "
            "user-wide, managed or not; agents may load both copies.\n"
            "- A project root that is the home directory or above it stops with exit 2; use "
            "--global."
        ),
        epilog=_examples(
            "skill-tools skills install alpha",
            "skill-tools skills install --target claude,agents alpha",
            "skill-tools skills install self",
            "skill-tools skills install --project-dir ../other-project alpha",
            "skill-tools skills install --global --dry-run alpha",
            "skill-tools skills install --mode link alpha",
            "skill-tools skills install --no-deps alpha",
            "skill-tools skills install --source github --dry-run alpha",
        ),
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
        help="replace an existing destination skill directory (of the named skills only)",
    )
    parser.add_argument(
        "--no-deps",
        action="store_true",
        help="do not install the skills and hooks the named skills need; warn about them",
    )
    parser.add_argument(
        "--agent",
        help="register the needed hooks for these agents, comma-separated: "
        + ", ".join(AGENTS)
        + " (default: the agent that reads the skill's destination, else hooks.default_agents)",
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
        "installed",
        help="list skills recorded in this project's managed manifest",
        description=(
            "List the manifest without reading the source, the catalog, or the network. TSV "
            "columns: canonical_id, target ((default) without --target), install_path, source "
            "(local paths shown absolute), mode (copy or link), version ((none) if the skill "
            "has none). --json prints the manifest entries as recorded. A link entry's version "
            "is the store entry's version when the link was placed or last updated here.\n\n"
            "--unmanaged instead lists skill directories in the scope's destinations (the "
            "default .claude/skills, every target's destination, per-skill destinations) that "
            "the manifest does not record, and compares each with the catalog skill of the "
            "same name: identical, modified (with the files that differ), unknown (no such "
            "catalog skill or unreadable SKILL.md), or store-link (a link into the store left "
            "out of the manifest). Links pointing elsewhere are not followed or listed. "
            "--offline skips the source and reports `unchecked`. Finding some still exits 0. "
            "Bring identical ones under management with `skills adopt`.\n\n"
            "--check-lock compares the manifest with skill-tools.lock only and exits 4 on a "
            "difference (docs/lockfile.md)."
        ),
        epilog=_examples(
            "skill-tools skills installed --json",
            "skill-tools skills installed --global",
            "skill-tools skills installed --unmanaged",
            "skill-tools skills installed --unmanaged --global --offline",
            "skill-tools skills installed --check-lock",
        ),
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
    update = sub.add_parser(
        "update",
        help="update skills managed in this project",
        description=(
            "Update managed entries from the same source they were installed from (a GitHub "
            "source re-resolves the same owner/repository/ref). Skills are chosen by canonical "
            "ID, bundle name, or install path; none means every managed skill.\n\n"
            "- An entry whose recorded source differs from the configured one is refused (no "
            "silent switch); a skill gone from the catalog is warned about and kept.\n"
            "- An entry whose bundle hashes all match is shown `unchanged` and not rewritten; "
            "only a missing version is filled into the manifest. Output adds the version, "
            "e.g. `1.0.0 -> 1.1.0` or `1.1.0 (content changed, version not bumped)`.\n"
            "- Below each updated skill come the files that changed in the source since the "
            "install (`changed` / `added` / `removed`) and, when the skill's directory in the "
            "source has a CHANGELOG.md, its entries after the recorded version up to the new "
            "one. When they cannot be picked (no version, not bumped, not X.Y.Z), a line says "
            "why. --dry-run prints the same. Changed repo notes are listed apart (`repo note "
            "added`) and are no reason for a new version.\n"
            "- Files edited by hand (drift) stop the update and are listed; --force replaces "
            "them. Files the manifest does not record (.venv/, __pycache__/) are not drift.\n"
            "- A file in the skill's repo-notes/ that is only here stops the update (exit 4), as "
            "it would be lost: hand it back with `skills upstream`, or discard it with --force.\n"
            "- A link entry updates the shared store entry, which changes every project "
            "linked to it; the output says how many links share it.\n"
            "- An entry whose directory is gone exits 4: --force reinstalls a copy-mode "
            "entry; reinstall a link with `skills install --overwrite`, or stop managing it "
            "with `skills remove`.\n"
            "- Skills and hooks that the installed skills need but lack are warned about at the "
            "end (docs/needs.md).\n"
            "- --all-projects runs it in every ledger scope (docs/projects.md)."
        ),
        epilog=_examples(
            "skill-tools skills update --dry-run",
            "skill-tools skills update alpha",
            "skill-tools skills update --global",
            "skill-tools skills update --all-projects --dry-run",
        ),
    )
    _add_runtime_arguments(update)
    _add_scope_arguments(update, global_option=True, all_projects=True)
    update.add_argument("skills", nargs="*", help="canonical skill IDs or unique bundle names")
    update.add_argument(
        "--dry-run", action="store_true", help="show update targets without copying"
    )
    update.add_argument("--force", action="store_true", help="replace drifted managed directories")


def _add_diff_command(sub) -> None:
    diff = sub.add_parser(
        "diff",
        help="show how an installed skill differs from its source now",
        description=(
            "Print a unified diff from the installed files to the source's files, for every "
            "place the skill is installed in the scope. Edits made at the install location are "
            "part of it: a `-` line is what you have, a `+` line what `skills update` would "
            "bring. Nothing is written, and differences still exit 0.\n\n"
            "- A file that is not UTF-8 is only named. The skill's CHANGELOG.md is not "
            "installed and so not compared; `skills update --dry-run` shows it, with a list of "
            "the changed files.\n"
            "- The manifest's source must be the configured one (exit 4), as for `skills "
            "update`. A skill gone from the catalog exits 2, a missing installation exits 4."
        ),
        epilog=_examples(
            "skill-tools skills diff alpha",
            "skill-tools skills diff --global alpha",
        ),
    )
    _add_runtime_arguments(diff, index_path=False)
    _add_scope_arguments(diff, global_option=True)
    diff.add_argument("skill", help="canonical skill ID, bundle name, or install path")


def _add_sync_command(sub) -> None:
    sync = sub.add_parser(
        "sync",
        help="make the managed skills match install_skills in the config: install the listed "
        "skills that are missing and remove managed skills that are no longer listed",
        description=(
            "Treat install_skills in skill-tools.yaml as the wanted list: install the listed "
            "skills that are not managed yet (like `skills install`, with install_mode and "
            "no --target) and remove managed skills that are no longer listed (like `skills "
            "remove`). Skills are compared by canonical ID only; skills already managed are "
            "not touched unless --update, and unmanaged directories are never removed.\n\n"
            "- Every check (drift of skills to remove, destinations of skills to add) runs "
            "before any change; one failure changes nothing (exit 4).\n"
            "- A missing or empty install_skills, or a selector not in the catalog, exits 2.\n"
            "- Skills that a wanted skill needs (meta.needs_skills) count as listed: they are "
            "installed when nothing provides them and never removed (`note: ... (needed by X)`). "
            "A missing hook is only warned about. needs.skip leaves a part out (docs/needs.md).\n"
            "- --update (or sync.update: true) also updates the listed managed skills, like "
            "`skills update`; then --force also overwrites drift of the skills being updated. "
            "--no-update overrides sync.update once.\n"
            "- --locked first checks skill-tools.lock against install_skills, the source, and "
            "the installed skills, and stops with exit 4 on a difference (docs/lockfile.md); "
            "not with --update or --global.\n"
            "- A managed skill whose directory is gone is dropped from the manifest when it is "
            "removed, and warned about when it stays listed."
        ),
        epilog=_examples(
            "skill-tools skills sync --dry-run",
            "skill-tools skills sync",
            "skill-tools skills sync --update --dry-run",
            "skill-tools skills sync --locked",
            "skill-tools skills sync --all-projects",
        ),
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
    remove = sub.add_parser(
        "remove",
        help="remove skills recorded in this project's manifest",
        description=(
            "Remove managed skills chosen by canonical ID, bundle name, or install path (none: "
            "every managed skill). Needs no source, catalog, or network.\n\n"
            "- A skill that another managed skill needs is removed with a warning "
            "(docs/needs.md).\n"
            "- Files edited by hand (drift) stop the removal and are listed; --force deletes "
            "them. Files the manifest does not record are deleted with the directory "
            "(a note says so), but a file in repo-notes/ that is only here stops the removal; "
            "--force deletes it too. Directories outside the manifest are never searched.\n"
            "- A link entry removes only the link; the store entry stays until `store gc`.\n"
            "- An entry whose directory is already gone is dropped from the manifest "
            "(`forget ... (directory missing)`).\n"
            "- --keep-files stops managing named copy-mode skills and leaves the files "
            "(`forget ... (files kept)`): do this before modifying or renaming an installed "
            "skill, and drop it from install_skills too. Not with --force; link-mode entries "
            "are refused (reinstall with --mode copy --overwrite first)."
        ),
        epilog=_examples(
            "skill-tools skills remove alpha --dry-run",
            "skill-tools skills remove --global alpha",
            "skill-tools skills remove --keep-files alpha",
        ),
    )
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
        description=(
            "Record directories that `skills installed --unmanaged` reports as identical in "
            "the manifest as copy-mode entries, with the same hashes, version, and source "
            "`skills install` would record; from then on update, remove, and sync manage "
            "them. Files are not moved; only the manifest is written.\n\n"
            "- Choose by directory path (scope-relative or from the current directory) or by "
            "skill name (every matching directory), or --all for every identical one (others "
            "are skipped with `skip: ...`).\n"
            "- If any chosen directory cannot be adopted nothing is recorded: modified and "
            "store-link exit 4 (reinstall with `skills install --overwrite`), unknown exits 2, "
            "no match exits 4.\n"
            "- The target is found from the directory; when none or several targets match, "
            "exit 2 and choose with --target (`default` = no target).\n"
            "- A home-directory project root exits 2; adopt ~/.claude/skills with --global."
        ),
        epilog=_examples(
            "skill-tools skills adopt --dry-run alpha",
            "skill-tools skills adopt --all",
            "skill-tools skills adopt --global .claude/skills/alpha",
        ),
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


def _add_upstream_command(sub) -> None:
    upstream = sub.add_parser(
        "upstream",
        help="write skill files edited at the install location back to the local source clone",
        description=(
            "For skills edited where they are installed, write the changed files back into the "
            "skill's directory in the configured local source (a clone on this machine), and "
            "record the new hashes so the next `skills update` does not stop on drift. Nothing "
            "is committed: commit in the source repository yourself.\n\n"
            "A link-mode skill was edited in its skill store copy: that copy is written back "
            "and the store entry's hashes are re-recorded (the project's own entry does not "
            "change), so every project linking to it stays current.\n\n"
            "Each recorded file is compared three ways: the installed file, the source file, "
            "and the hash recorded at install. A file changed only here is written; a file "
            "already equal to the source is only re-recorded; a file changed here and in the "
            "source (or gone from the source) is a conflict.\n\n"
            "- Every chosen skill is planned first; one conflict writes nothing (exit 4). "
            "--force writes the installed version over the source anyway.\n"
            "- Files deleted here are skipped unless --include-deleted (SKILL.md is never "
            "deleted). New files are skipped unless --include-new; files the bundle policy or "
            "the source's .gitignore would leave out are never added, and files bundled only "
            "through an include: in .skill-tools (.env etc.) are never written back.\n"
            "- Notes in repo-notes/<repo_id>/ of this repository go back without --include-new. "
            "Those of other repositories, files that are not Markdown right in that folder, and "
            "notes in a shared copy (link mode, --global) are skipped with the reason, with "
            "--force too. The source may be public: no secrets or private names in notes.\n"
            "- Only entries installed from the configured local source are written (another "
            "source, or a GitHub source: exit 3). A skill gone from the catalog exits 2; a "
            "missing installed directory or a broken link exits 4 (with --all: skipped).\n"
            "- Files in the source that changed since install are left alone; the next "
            "`skills update` brings them in. Other projects with a copy of the same skill pick "
            "up the change on their next `skills update`.\n"
            "- A write that fails restores the source files it changed. Copy entries and each "
            "skill store are written in separate steps, each planned again first. The output "
            "lists the git repositories written to: bump meta.version (not for repo notes alone) "
            "and commit there.\n\n"
            "--patch [FILE] writes nothing to the source or the manifest: it prints (or saves "
            "to FILE) a git-style diff from the skill as installed to the installed files, with "
            "paths relative to the source root, for `git apply` in the source repository or "
            "for a `feedback add` body. It works for any source: a GitHub entry is compared "
            "with the commit recorded at install, a local one with its clone. A file whose "
            "original is no longer there (changed in the source since install, or the clone "
            "is gone) is left out as `base unavailable`, and so is a non-UTF-8 file "
            "(`binary`); --include-new / --include-deleted work as above."
        ),
        epilog=_examples(
            "skill-tools skills upstream --dry-run alpha",
            "skill-tools skills upstream alpha",
            "skill-tools skills upstream --all --include-new",
            "skill-tools skills upstream --global alpha",
            "skill-tools skills upstream alpha --patch > alpha.patch",
            "skill-tools skills upstream --patch alpha.patch --all",
        ),
    )
    _add_runtime_arguments(upstream, index_path=False)
    _add_scope_arguments(upstream, global_option=True)
    upstream.add_argument(
        "skills", nargs="*", help="canonical skill IDs, bundle names, or install paths"
    )
    upstream.add_argument("--all", action="store_true", help="every managed skill in the scope")
    upstream.add_argument(
        "--dry-run", action="store_true", help="show what would be written without writing"
    )
    upstream.add_argument(
        "--force",
        action="store_true",
        help="on a conflict, write the installed version over the source file",
    )
    upstream.add_argument(
        "--include-new",
        action="store_true",
        help="also add files created at the install location to the source",
    )
    upstream.add_argument(
        "--include-deleted",
        action="store_true",
        help="also delete from the source the files deleted at the install location",
    )
    upstream.add_argument(
        "--patch",
        nargs="?",
        const="-",
        metavar="FILE",
        help="write nothing; print the changes as a diff for `git apply`, or save it to FILE "
        "(without FILE, put --patch after the skill names)",
    )
