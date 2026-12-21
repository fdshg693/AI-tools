"""`hooks upstream`: carry fixes made to installed hook files back to the hook sources.

The installed file (L) is compared with the hash recorded at install (B) and
the source's generated file (S). Changes are moved through the catalog's
``sourcemap.json`` onto the source modules, the source's ``build`` command
regenerates every distributed file, and the run only counts when the rebuilt
file equals L. Anything else puts the source modules back and rebuilds again.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from ..config import HooksConfig, create_source
from ..hooks.catalog import hook_catalog_path, load_hook_catalog
from ..hooks.install import parse_agents, select_managed_hooks
from ..hooks.registrars import RegistrationDocument
from ..hooks.sourcemap import Sourcemap, SourcemapUnavailable, load_sourcemap
from ..hooks.upstream import (
    SourceEdit,
    Unmapped,
    apply_edits,
    apply_source_edits,
    combine_edits,
    command_available,
    lines,
    map_change,
    partial_text,
    run_command,
    uncommitted,
)
from ..install.manifest import write_manifest
from ..install.scope import InstallScope
from ..install.state import _project_install_lock, load_project_manifest, manifest_path
from ..install.transaction import recover_transaction
from ..install.upstream import _Undo, _mode, source_file_path, unified_patch
from ..models import CatalogError, ConfigError, InstallError, SourceError
from ..source import LocalSource
from .arguments import _entry_matches_source, _load_runtime_config, _source_description
from .skills_upstream import _git_toplevel, _PatchBases, emit_patch

WRITE = "write"
SAME = "same"
CONFLICT = "conflict"
UNMAPPED = "unmapped"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class FilePlan:
    entry: dict
    relative: str
    """The file's key in the entry's ``files`` (install-dir relative)."""
    installed: Path
    generated: PurePosixPath | None
    """Source-root relative path of the generated file the catalog installs here."""
    action: str
    detail: str = ""
    local: bytes = b""
    current: bytes = b""
    """S as read when planning."""
    unmapped: list[Unmapped] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.entry['hookId']}\t{self.entry['agent']}"


def _text(data: bytes) -> str | None:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _selected(args: argparse.Namespace, scope: InstallScope) -> tuple[dict, list[dict]]:
    """The manifest and the managed hook entries chosen by the hook ids and --agent."""

    agents = None if args.agent is None else parse_agents(args.agent, HooksConfig())
    manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
    return manifest, list(select_managed_hooks(manifest["hooks"], args.hooks, agents))


def _skip(problem: Exception, explicit: bool) -> None:
    if explicit:
        raise problem
    print(f"skip: {problem}", file=sys.stderr)


def _registration_notes(root: Path, entry: dict) -> None:
    """Registrations edited by hand are never written back: say where to change them instead."""

    for registration in entry["registrations"]:
        path = root / registration["file"]
        try:
            raw = path.read_bytes() if path.is_file() else None
            found = RegistrationDocument(entry["agent"], registration["file"], raw).remove(
                entry["hookId"],
                registration["event"],
                registration["matcher"],
                registration["sha256"],
            )
        except (OSError, InstallError, ValueError):
            found = False
        if not found:
            print(
                f"skip: {entry['hookId']} ({entry['agent']}): registration edited: "
                f"{registration['file']} {registration['event']}; registrations are not written "
                f"back: change scenarios/{entry['hookId']}/hook.yaml in the source instead",
                file=sys.stderr,
            )


def _plan_files(
    root: Path, source: LocalSource, entry: dict, hook, *, force: bool
) -> list[FilePlan]:
    spec = hook.agent(entry["agent"])
    generated = (
        {}
        if spec is None
        else {item.install_path.as_posix(): item.source_path for item in spec.files}
    )
    plans: list[FilePlan] = []
    for relative, base in sorted(entry["files"].items()):
        installed = root / entry["installDir"] / relative
        if not installed.is_file():
            print(
                f"skip: {entry['hookId']} ({entry['agent']}): {relative}: deleted here; "
                "hooks upstream never deletes source files",
                file=sys.stderr,
            )
            continue
        local = installed.read_bytes()
        if _sha256(local) == base:
            continue
        path = generated.get(relative)
        if path is None:
            plans.append(
                FilePlan(entry, relative, installed, None, CONFLICT, "no longer in the catalog")
            )
            continue
        source_path = source_file_path(source.root, source.root, path.as_posix())
        current = source_path.read_bytes() if source_path.is_file() else None
        plan = FilePlan(
            entry, relative, installed, path, WRITE, local=local, current=current or b""
        )
        if current is None:
            plan.action, plan.detail = CONFLICT, "gone from the source"
        elif _sha256(current) == _sha256(local):
            plan.action = SAME
        elif _sha256(current) != base and not force:
            plan.action = CONFLICT
            plan.detail = "the source's generated file changed too since install"
        elif _text(local) is None or _text(current) is None:
            plan.action, plan.detail = UNMAPPED, "not UTF-8 text"
        elif _sha256(current) != base:
            plan.detail = "force: the source's generated file changed too since install"
        plans.append(plan)
    return plans


def _source_reader(read):
    """A cached ``path -> lines`` reader (None for a missing or non-text file)."""

    cache: dict[PurePosixPath, list[str] | None] = {}

    def reader(path: PurePosixPath) -> list[str] | None:
        if path not in cache:
            data = read(path)
            text = None if data is None else _text(data)
            cache[path] = None if text is None else lines(text)
        return cache[path]

    return reader


def _local_reader(source: LocalSource):
    def read(path: PurePosixPath) -> bytes | None:
        try:
            target = source_file_path(source.root, source.root, path.as_posix())
        except SourceError:
            return None
        return target.read_bytes() if target.is_file() else None

    return _source_reader(read)


def _display(scope: InstallScope, path: Path) -> str:
    return scope.display(path) if path.is_relative_to(scope.root) else str(path)


def _command_hooks_upstream(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    config = _load_runtime_config(args, cwd, scope=scope)
    if args.patch is not None:
        return _command_patch(args, cwd, scope)
    source = create_source(config) if config.source.type == "local" else None
    if not isinstance(source, LocalSource):
        raise SourceError(
            "hooks upstream writes only to a local source (a clone on this machine); the "
            "configured source is GitHub: pass --patch to get the changes as a diff"
        )
    catalog = {hook.id: hook for hook in load_hook_catalog(source)}
    explicit = bool(args.hooks)
    root, state_dir = scope.root, scope.state_dir
    # The project lock is held from planning to recording, build included.
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
        manifest, selected = _selected(args, scope)
        plans: list[FilePlan] = []
        for entry in selected:
            name = f"{entry['hookId']} ({entry['agent']})"
            hook = catalog.get(entry["hookId"])
            if not _entry_matches_source(entry, source, root):
                _skip(
                    SourceError(
                        f"{name} was installed from another source than the configured one; "
                        "not writing to a different clone (pass --patch to get a diff)"
                    ),
                    explicit,
                )
                continue
            if hook is None:
                _skip(CatalogError(f"{name} is no longer in the hook catalog"), explicit)
                continue
            if not hook.distributable:
                print(
                    f"skip: {name}: not distributable; it is installed only in its own "
                    "repository, so edit its sources there",
                    file=sys.stderr,
                )
                continue
            _registration_notes(root, entry)
            plans.extend(_plan_files(root, source, entry, hook, force=args.force))
        if not plans:
            print("(no changed hook files)")
            return 0
        sourcemap, contents, edits = _map_plans(plans, source)
        _print_plans(plans, scope, edits, dry_run=args.dry_run)
        print(f"source: {_source_description(source)}", file=sys.stderr)
        if args.dry_run:
            return 0
        if contents:
            assert sourcemap is not None
            written = _write_and_rebuild(source, sourcemap, contents, plans, manifest, scope)
        else:
            written = []
            _record(manifest, plans, scope)
    _print_follow_up(written, sourcemap, plans)
    return 0


def _map_plans(
    plans: Sequence[FilePlan], source: LocalSource
) -> tuple[Sourcemap | None, dict[PurePosixPath, bytes], list[SourceEdit]]:
    """Map every WRITE file onto the sources; stop (exit 4) on a conflict or an unmapped hunk."""

    writes = [plan for plan in plans if plan.action == WRITE]
    sourcemap = None
    edits = []
    if writes:
        try:
            sourcemap = load_sourcemap(source)
        except SourcemapUnavailable as exc:
            raise InstallError(f"{exc}; pass --patch to get the changes as a diff") from exc
        reader = _local_reader(source)
        for plan in writes:
            assert plan.generated is not None
            change = map_change(
                lines(plan.current.decode("utf-8")),
                lines(plan.local.decode("utf-8")),
                sourcemap.files.get(plan.generated),
                reader,
            )
            plan.unmapped = change.unmapped
            if change.unmapped:
                plan.action = UNMAPPED
            edits.extend(change.edits)
    _stop_on_problems(plans)
    contents: dict[PurePosixPath, bytes] = {}
    combined: list[SourceEdit] = []
    if edits:
        reader = _local_reader(source)
        for path, items in combine_edits(edits).items():
            current = reader(path)
            assert current is not None  # map_change read it
            contents[path] = "".join(apply_edits(current, items)).encode("utf-8")
            combined.extend(items)
    return sourcemap, contents, combined


def _stop_on_problems(plans: Sequence[FilePlan]) -> None:
    problems = 0
    for plan in plans:
        where = f"{plan.entry['hookId']} ({plan.entry['agent']}): {plan.relative}"
        if plan.action == CONFLICT:
            problems += 1
            print(f"conflict: {where}: {plan.detail}", file=sys.stderr)
        elif plan.action == UNMAPPED:
            problems += 1
            if not plan.unmapped:
                print(f"unmapped: {where}: {plan.detail}", file=sys.stderr)
            for item in plan.unmapped:
                print(f"unmapped: {where}: {item.hunk.describe()}: {item.reason}", file=sys.stderr)
    if not problems:
        return
    print(
        "nothing was written; reconcile the source first (a conflict: --force keeps the "
        "installed version), or pass --patch to hand the changes over as a diff",
        file=sys.stderr,
    )
    raise InstallError(f"{problems} hook file(s) cannot be written back")


def _print_plans(
    plans: Sequence[FilePlan],
    scope: InstallScope,
    edits: Sequence[SourceEdit],
    *,
    dry_run: bool,
) -> None:
    for plan in plans:
        verb = plan.action
        if plan.action == WRITE and dry_run:
            verb = "would write"
        detail = f"\t({plan.detail})" if plan.detail else ""
        print(f"{verb}\t{plan.label}\t{_display(scope, plan.installed)}{detail}")
    for edit in edits:
        print(f"{'would edit' if dry_run else 'edit'}\t{edit.describe()}")


def _write_and_rebuild(
    source: LocalSource,
    sourcemap: Sourcemap,
    contents: dict[PurePosixPath, bytes],
    plans: Sequence[FilePlan],
    manifest: dict,
    scope: InstallScope,
) -> list[Path]:
    missing = command_available(sourcemap.build)
    if missing is not None:
        raise InstallError(
            f"the source's build command needs {missing!r}, which is not on PATH "
            f"({sourcemap.build}); install it, or pass --patch to get the changes as a diff"
        )
    catalog = hook_catalog_path(source)
    assert catalog is not None
    generated_dir = source.root / Path(*catalog.parent.parts)
    dirty = uncommitted(generated_dir)
    if dirty:
        raise InstallError(
            f"{generated_dir} has uncommitted changes ({', '.join(dirty[:3])}"
            f"{', ...' if len(dirty) > 3 else ''}); the rebuild would overwrite them. Commit or "
            "set them aside first, or pass --patch"
        )
    with tempfile.TemporaryDirectory(prefix="skill-tools-hooks-upstream-") as backup:
        undo = _Undo(Path(backup))
        try:
            written = apply_source_edits(source.root, contents, undo)
            _rebuild(source, sourcemap, plans)
            _record(manifest, plans, scope)
        except (OSError, InstallError, SourceError) as exc:
            failed = undo.restore()
            rebuilt = run_command(sourcemap.build, source.root)
            notes = []
            if failed:
                notes.append(f"could not restore: {', '.join(failed)}")
            if not rebuilt.ok:
                notes.append(f"rebuilding after the restore failed too: run `{sourcemap.build}`")
            note = f" ({'; '.join(notes)})" if notes else ""
            raise InstallError(
                f"{exc}; the source files were restored and generated/ rebuilt{note}. "
                "Pass --patch to hand the changes over as a diff"
            ) from exc
    return written


def _tail(output: str, count: int = 20) -> str:
    return "\n".join(output.strip().splitlines()[-count:])


def _rebuild(source: LocalSource, sourcemap: Sourcemap, plans: Sequence[FilePlan]) -> None:
    built = run_command(sourcemap.build, source.root)
    if not built.ok:
        raise InstallError(f"the build failed: {sourcemap.build}\n{_tail(built.output)}")
    differing = []
    for plan in plans:
        if plan.generated is None:
            continue
        path = source_file_path(source.root, source.root, plan.generated.as_posix())
        rebuilt = path.read_bytes() if path.is_file() else None
        if rebuilt != plan.local:
            differing.append(f"{plan.generated}")
    if differing:
        raise InstallError(
            "the rebuilt file does not match the installed one (the change did not map back "
            f"exactly): {', '.join(differing)}"
        )
    if sourcemap.check:
        checked = run_command(sourcemap.check, source.root)
        if not checked.ok:
            raise InstallError(f"the check failed: {sourcemap.check}\n{_tail(checked.output)}")


def _record(manifest: dict, plans: Sequence[FilePlan], scope: InstallScope) -> None:
    """Re-record the installed hashes of the written-back files (they now equal the source)."""

    updates: dict[tuple[str, str], dict[str, str]] = {}
    for plan in plans:
        if plan.action in (WRITE, SAME):
            key = (plan.entry["hookId"], plan.entry["agent"])
            updates.setdefault(key, {})[plan.relative] = _sha256(plan.local)
    hooks = []
    for entry in manifest["hooks"]:
        changed = updates.get((entry["hookId"], entry["agent"]))
        hooks.append({**entry, "files": {**entry["files"], **changed}} if changed else entry)
    write_manifest(
        manifest_path(scope.root, state_dir=scope.state_dir), {**manifest, "hooks": hooks}
    )


def _print_follow_up(
    written: Sequence[Path], sourcemap: Sourcemap | None, plans: Sequence[FilePlan]
) -> None:
    if not written:
        print("nothing to write; the manifest now records the files that already match")
        return
    assert sourcemap is not None
    print(
        f"wrote {len(written)} source file(s); `{sourcemap.build}` rebuilt the distributed "
        "files and they match the installed ones",
        file=sys.stderr,
    )
    counts: dict[Path, int] = {}
    for path in written:
        top = _git_toplevel(path.parent)
        if top is not None:
            counts[top] = counts.get(top, 0) + 1
    for top, count in sorted(counts.items()):
        print(f"  {count} file(s) in the git repository {top}", file=sys.stderr)
    hooks = sorted({plan.entry["hookId"] for plan in plans})
    print(
        "next: commit the sources and generated/ together in the repository above (for a "
        "submodule, commit there first and then update the pointer). Other agents of "
        f"{', '.join(hooks)} and other projects get the rebuilt files with "
        "`skill-tools hooks update`",
        file=sys.stderr,
    )


# -- --patch ----------------------------------------------------------------


def _command_patch(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    """``--patch``: the changes as a diff of the source modules; nothing is written there."""

    if args.force:
        raise ConfigError("--patch writes nothing to the source; it does not take --force")
    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
        _, selected = _selected(args, scope)
    bases = _PatchBases(root)
    per_source: dict[int, _PatchSource] = {}
    diffs: list[str] = []
    for entry in selected:
        name = f"{entry['hookId']} ({entry['agent']})"
        source = bases.open(entry["source"])
        if source is None:
            print(f"skip: {name}: its source cannot be read (the clone is gone)", file=sys.stderr)
            continue
        state = per_source.setdefault(id(source), _PatchSource(source))
        hook = state.catalog.get(entry["hookId"])
        if hook is None:
            print(f"skip: {name}: no longer in its source's hook catalog", file=sys.stderr)
            continue
        diffs.extend(state.add(entry, hook, root))
    for state in per_source.values():
        diffs.extend(state.source_diffs())
    return emit_patch(diffs, args.patch, cwd)


class _PatchSource:
    """The edits gathered for one source; diffs of its modules come out at the end."""

    def __init__(self, source) -> None:
        self.source = source
        self.catalog = {hook.id: hook for hook in load_hook_catalog(source)}
        try:
            self.sourcemap: Sourcemap | None = load_sourcemap(source)
        except SourcemapUnavailable as exc:
            print(f"note: {exc}; changes stay diffs of the generated files", file=sys.stderr)
            self.sourcemap = None
        self.reader = _source_reader(self._read)
        self.edits: list[SourceEdit] = []

    def _read(self, path: PurePosixPath) -> bytes | None:
        if isinstance(self.source, LocalSource):
            return self._read_local(path)
        try:
            return self.source.read_file(path)
        except SourceError:
            return None

    def _read_local(self, path: PurePosixPath) -> bytes | None:
        try:
            target = source_file_path(self.source.root, self.source.root, path.as_posix())
        except SourceError:
            return None
        return target.read_bytes() if target.is_file() else None

    def _mode(self, path: PurePosixPath) -> str:
        if isinstance(self.source, LocalSource):
            return _mode(self.source.root / Path(*path.parts))
        return "100644"

    def add(self, entry: dict, hook, root: Path) -> list[str]:
        """Gather one entry's edits; returns diffs of the generated files for unmapped hunks."""

        name = f"{entry['hookId']} ({entry['agent']})"
        spec = hook.agent(entry["agent"])
        generated = (
            {}
            if spec is None
            else {item.install_path.as_posix(): item.source_path for item in spec.files}
        )
        diffs: list[str] = []
        for relative, base in sorted(entry["files"].items()):
            installed = root / entry["installDir"] / relative
            if not installed.is_file():
                print(f"skip: {name}: {relative}: deleted here", file=sys.stderr)
                continue
            local = installed.read_bytes()
            if _sha256(local) == base:
                continue
            path = generated.get(relative)
            original = None if path is None else self._read(path)
            if path is None or original is None or _sha256(original) != base:
                print(f"skip: {name}: {relative}: base unavailable", file=sys.stderr)
                continue
            old, new = _text(original), _text(local)
            if old is None or new is None:
                print(f"skip: {name}: {relative}: binary", file=sys.stderr)
                continue
            old_lines, new_lines = lines(old), lines(new)
            file_map = None if self.sourcemap is None else self.sourcemap.files.get(path)
            change = map_change(old_lines, new_lines, file_map, self.reader)
            self.edits.extend(change.edits)
            if change.edits:
                print(f"patch\t{name}\t{relative}\t(mapped to the sources)", file=sys.stderr)
            if change.unmapped:
                for item in change.unmapped:
                    print(
                        f"unmapped: {name}: {relative}: {item.hunk.describe()}: {item.reason}",
                        file=sys.stderr,
                    )
                text = partial_text(old_lines, new_lines, [item.hunk for item in change.unmapped])
                mode = self._mode(path)
                diffs.append(
                    f"# skill-tools: not mapped to a source file; make this change in the "
                    f"sources of {path} by hand\n"
                    + unified_patch(path.as_posix(), old, text, old_mode=mode, new_mode=mode)
                )
        return diffs

    def source_diffs(self) -> list[str]:
        diffs = []
        for path, items in combine_edits(self.edits).items():
            current = self.reader(path)
            assert current is not None
            new = "".join(apply_edits(current, items))
            mode = self._mode(path)
            diffs.append(
                unified_patch(path.as_posix(), "".join(current), new, old_mode=mode, new_mode=mode)
            )
        return diffs
