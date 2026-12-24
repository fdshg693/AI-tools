"""Install plans: resolving and validating each skill's destination before any change."""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..config import SkillToolsConfig
from .manifest import MANIFEST_RELATIVE_PATH
from .state import _state_directory
from ..models import ConfigError, InstallError, SkillBundle
from ..fs_links import is_link_like


@dataclass(frozen=True)
class InstallPlan:
    """A selected bundle and its final on-disk path.

    A ``link`` plan places a directory link at ``target`` pointing at
    ``link_target`` (the store entry at store-relative ``store_path``) instead
    of copying the bundle. ``target`` is never resolved through its last
    component, so an existing link there is replaced, not followed.
    """

    bundle: SkillBundle
    target: Path
    target_name: str | None = None
    overwrite: bool = False
    mode: str = "copy"
    store_path: str | None = None
    link_target: Path | None = None


def _safe_destination_parts(destination: str) -> tuple[str, ...]:
    native = Path(destination)
    if not destination or native.is_absolute() or ".." in native.parts:
        raise ConfigError(f"destination must be a safe relative path: {destination!r}")
    return native.parts


def resolve_install_target(
    cwd: Path,
    bundle: SkillBundle,
    config: SkillToolsConfig,
    target_name: str | None = None,
    *,
    global_scope: bool = False,
) -> Path:
    """Compute the final `<destination>/<skill-name>` directory within cwd.

    ``global_scope`` uses the home-relative ``global_destination`` resolution
    and ignores per-skill (project-only) destination overrides.
    """

    project = cwd.resolve()
    destination = (
        config.global_destination_for(target_name)
        if global_scope
        else config.destination_for(bundle.canonical_id, target_name)
    )
    destination_root = (project / Path(*_safe_destination_parts(destination))).resolve()
    if not destination_root.is_relative_to(project):
        raise ConfigError(f"destination resolves outside the project: {destination!r}")
    # The last component is not resolved: an existing link there (a link install
    # pointing at the store) is the thing to replace, not a path to follow.
    target = destination_root / bundle.name
    if target.parent != destination_root or bundle.name in {"", ".", ".."}:
        raise ConfigError(f"skill target resolves outside the project: {bundle.name!r}")
    return target


def check_targets(config: SkillToolsConfig, targets: tuple[str, ...] | None) -> None:
    """Refuse an empty, repeated, or unknown ``--target`` selection."""

    if targets is None:
        return
    if not targets or len(set(targets)) != len(targets):
        raise ConfigError("--target requires one or more unique target names")
    unknown = set(targets) - set(config.targets)
    if unknown:
        raise ConfigError(f"unknown target(s): {', '.join(sorted(unknown))}")


def plan_items(
    cwd: Path,
    bundles: Iterable[SkillBundle],
    config: SkillToolsConfig,
    overwrite: bool,
    targets: tuple[str | None, ...] | None = None,
    *,
    global_scope: bool = False,
) -> tuple[InstallPlan, ...]:
    """Every bundle at every target, with its destination; `check_plan` validates them."""

    return tuple(
        InstallPlan(
            bundle=bundle,
            target=resolve_install_target(
                cwd, bundle, config, target_name, global_scope=global_scope
            ),
            target_name=target_name,
            overwrite=overwrite,
        )
        for bundle in bundles
        for target_name in (targets if targets is not None else (None,))
    )


def build_plan(
    cwd: Path,
    bundles: tuple[SkillBundle, ...],
    config: SkillToolsConfig,
    overwrite: bool,
    targets: tuple[str, ...] | None = None,
    *,
    state_dir: Path | None = None,
    global_scope: bool = False,
) -> tuple[InstallPlan, ...]:
    """Validate destination mapping before changing any filesystem state."""

    check_targets(config, targets)
    plan = plan_items(cwd, bundles, config, overwrite, targets, global_scope=global_scope)
    check_plan(cwd, plan, state_dir=state_dir)
    return plan


def check_plan(cwd: Path, plan: Sequence[InstallPlan], *, state_dir: Path | None = None) -> None:
    """Refuse destinations that collide or already exist (unless the item overwrites)."""

    targets_seen: set[str] = set()
    # Both the scope's state directory and `<root>/.skill-tools` (another scope's
    # state when the root is shared, e.g. home) are off limits.
    metadata_paths = {
        _state_directory(cwd, state_dir).resolve().as_posix().casefold(),
        (cwd.resolve() / MANIFEST_RELATIVE_PATH.parent).as_posix().casefold(),
    }
    for item in plan:
        target_key = item.target.as_posix().casefold()
        for metadata_path in metadata_paths:
            if (
                target_key == metadata_path
                or target_key.startswith(metadata_path + "/")
                or metadata_path.startswith(target_key + "/")
            ):
                raise InstallError(f"skill destination overlaps managed metadata: {item.target}")
        if target_key in targets_seen:
            raise InstallError(
                f"selected skills would both replace {item.target}; select one skill name per destination"
            )
        targets_seen.add(target_key)
        for other in plan:
            if other is item:
                continue
            other_key = other.target.as_posix().casefold()
            if target_key.startswith(other_key.rstrip("/") + "/") or other_key.startswith(
                target_key.rstrip("/") + "/"
            ):
                raise InstallError(
                    f"skill destinations have a file/directory conflict: {item.target}"
                )
        for parent in item.target.parents:
            if parent == cwd.resolve():
                break
            if parent.is_file():
                raise InstallError(f"existing file blocks skill destination: {parent}")
        _check_existing_target(item.target, item.overwrite)


def _check_existing_target(target: Path, overwrite: bool) -> None:
    """An existing directory or link (even a broken one) may be replaced only with overwrite."""

    if not os.path.lexists(target):
        return
    if not is_link_like(target) and not target.is_dir():
        raise InstallError(f"existing skill target is not a directory: {target}")
    if not overwrite:
        raise InstallError(f"skill already exists: {target} (use --overwrite to replace it)")


def _validate_plan_target(item: InstallPlan, cwd: Path, overwrite: bool | None) -> None:
    """Re-check a target just before writing; ``overwrite`` None means each item's own."""

    project = cwd.resolve()
    # Resolve only the parent: the target itself may be a link to replace.
    parent = item.target.parent.resolve()
    if not parent.is_relative_to(project):
        raise ConfigError(f"destination resolves outside the project: {item.target}")
    if parent != item.target.parent:
        raise InstallError(f"skill destination changed during installation: {item.target}")
    _check_existing_target(item.target, item.overwrite if overwrite is None else overwrite)
