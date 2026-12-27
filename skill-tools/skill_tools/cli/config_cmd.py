"""Config show, explain, and init commands."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from ..config import (
    FB_DIR_ENV,
    cloud_feedback_dir,
    fetch_feedback_enabled,
    LAYER_LABELS,
    TelemetrySettings,
    create_source,
    doctor_settings,
    initialize_user_config,
    my_installs,
    projects_recording_enabled,
    source_identity,
    telemetry_dir,
    telemetry_settings,
)
from ..index.build import read_index
from ..install.scope import InstallScope
from ..locations import package_dir, pyproject_path, readme_path
from ..install.state import load_project_manifest
from ..models import ConfigError, IndexError, InstallError
from ..repo_identity import resolve_repo_identity
from ..telemetry import outbox_dir, pending_count, sender_name
from ..telemetry.outbox import known_install_id
from .arguments import (
    _examples,
    _add_runtime_arguments,
    _add_scope_arguments,
    _configured_source_description,
    _index_matches_configured_source,
    _load_runtime_config,
)


CONFIG_FILE_NAME = "skill-tools.yaml"


def _add_config_command(commands) -> None:
    config_command = commands.add_parser(
        "config",
        help="inspect the resolved configuration",
        description=(
            "The configuration is the global config file plus the project's skill-tools.yaml "
            "(or one file given by --config). Layers and keys: docs/configuration.md."
        ),
    )
    config_commands = config_command.add_subparsers(
        dest="config_command", required=True, metavar="<config command>"
    )
    show = config_commands.add_parser(
        "show",
        help="show the selected config, source, and index path",
        description=(
            "Print the config files used (global, the current directory's, the project's "
            "with found/missing), the source, the index path, the feedback path, the "
            "resolved self_skill, the repo_id of the project's repository (from the config or "
            "its origin remote), whether telemetry is on (and why), and the first 8 digits of this machine's install_id. source.* is where the skill catalog comes from, not where "
            "this CLI is; the CLI's own files are package.pyproject / package.readme (or "
            "package.dir for an install without pyproject.toml). source.fingerprint is shown "
            "only when an index of the same source exists. API keys are never printed."
        ),
        epilog=_examples(
            "skill-tools config show",
            "skill-tools config show --global",
            "skill-tools config show --config <repo>/tools/skill-tools/skill-tools.yaml.example",
        ),
    )
    _add_runtime_arguments(show)
    _add_scope_arguments(show, global_option=True)
    explain = config_commands.add_parser(
        "explain",
        help="show where skills install and which config key of which layer decides it",
        description=(
            "For each skill and target, print the destination and the key and layer (built-in "
            "default, global config, project skill-tools.yaml, or --config) that decided it, "
            "plus `managed at ...` for entries already in the manifest. Changes nothing. "
            "Resolution order: docs/configuration.md."
        ),
        epilog=_examples(
            "skill-tools config explain alpha", "skill-tools config explain --target agents"
        ),
    )
    _add_runtime_arguments(explain)
    _add_scope_arguments(explain, global_option=True)
    explain.add_argument(
        "--target",
        help=(
            "configured target name(s), comma-separated "
            "(default: --target omitted and every configured target)"
        ),
    )
    explain.add_argument(
        "skills",
        nargs="*",
        help=(
            "skills to explain (canonical ID, unique name, or `self`); without any, "
            "explain the destination of a skill without per-skill settings and of "
            "each skill that has them"
        ),
    )
    init = config_commands.add_parser(
        "init",
        help="create the global config file with explicit default values",
        epilog=_examples("skill-tools config init"),
    )
    init.add_argument("--force", action="store_true", help="replace an existing global config")


def _print_config_files(config, cwd: Path, scope: InstallScope) -> None:
    """Print the configuration files and their status."""
    cwd_yaml = cwd / CONFIG_FILE_NAME
    project_yaml = None if scope.config_dir is None else scope.config_dir / CONFIG_FILE_NAME
    if config.global_config_path is not None:
        state = "found" if config.global_config_exists else "missing; using embedded defaults"
        print(f"config.global: {config.global_config_path} ({state})")
        if scope.is_global:
            print(f"config.cwd: {cwd_yaml} (not read: --global)")
        elif scope.explicit:
            print(f"config.cwd: {cwd_yaml} (not read: --project-dir)")
        else:
            print(f"config.cwd: {config.cwd_config_path}")
        if project_yaml is not None:
            found = "found" if project_yaml.is_file() else "missing"
            print(f"config.project: {project_yaml} ({found})")
    elif scope.explicit and project_yaml is not None:
        # --config / SKILL_TOOLS_CONFIG is a single file; the project's yaml is not merged.
        print(f"config.project: {project_yaml} (not read: explicit config file)")


def _print_scope(config, scope: InstallScope) -> None:
    """Print the install scope and global destinations."""
    print(f"scope: {scope.kind}")
    print(f"scope.root: {scope.root}")
    print(f"scope.state_dir: {scope.state_dir}")
    if scope.is_global:
        print(f"skills.global_destination: {config.global_destination}")
        for name in config.targets:
            print(f"targets.{name}.global_destination: {config.global_destination_for(name)}")


def _print_source(identity: dict[str, str]) -> None:
    """Print the configured source identity."""
    print(f"source.type: {identity['type']}")
    if identity["type"] == "local":
        print(f"source.path: {identity['path']}")
    else:
        print(f"source.owner: {identity['owner']}")
        print(f"source.repository: {identity['repository']}")
        print(f"source.ref: {identity['ref']}")


def _print_index_state(config) -> None:
    """Print the matching index fingerprint and resolved commit."""
    # Never recompute the fingerprint here: for a local source it hashes every
    # visible file. Only echo the value an index matching this source stored.
    fingerprint = None
    commit = None
    try:
        index = read_index(config.index.path)
        if _index_matches_configured_source(index, config):
            fingerprint = dict(index["source"]["fingerprint"])
            commit = index["source"]["descriptor"].get("commit")
        else:
            print("index.source: mismatch")
    except IndexError:
        print("index: missing")
    if fingerprint is not None:
        print(f"source.fingerprint: {json.dumps(fingerprint, ensure_ascii=False, sort_keys=True)}")
    if commit:
        print(f"resolved.commit: {commit}")


def _print_package_paths() -> None:
    """Print the installed package paths."""
    pyproject = pyproject_path()
    if pyproject is not None:
        print(f"package.pyproject: {pyproject}")
        readme = readme_path()
        if readme is not None:
            print(f"package.readme: {readme}")
    else:
        print("package.pyproject: (not shipped with this install)")
        print(f"package.dir: {package_dir()}")


def _telemetry_user(settings: TelemetrySettings) -> str:
    """The name that is sent, and where it comes from. Git is read only when sending is on."""

    if settings.user is None and not settings.enabled:
        return "(not set; once sending is on, feedback carries the global Git user.name)"
    sender = sender_name(settings)
    if sender.from_git:
        return f"{sender.name} (global Git user.name; sent with feedback only)"
    if sender.name:
        return f"{sender.name} (global config)"
    reason = "no global Git user.name" if settings.user is None else "global config"
    return f"(anonymous: {reason})"


def _command_config_show(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    config = _load_runtime_config(args, cwd, scope=scope)
    identity = source_identity(config)
    print(f"config: {config.config_path if config.config_path else '(defaults)'}")
    _print_config_files(config, cwd, scope)
    _print_scope(config, scope)
    _print_source(identity)
    print(f"index.path: {config.index.path}")
    print(f"fb.path: {config.fb.path}")
    override = os.environ.get(FB_DIR_ENV, "").strip()
    if override:
        print(f"fb.path: {Path(override).expanduser().resolve()} ({FB_DIR_ENV})")
    print(f"self_skill: {config.self_skill}")
    if scope.is_global:
        print("repo_id: (none: --global)")
    else:
        repository = resolve_repo_identity(config, scope.root)
        print(f"repo_id: {repository.repo_id or '(none)'} ({repository.reason})")
    print(f"repo_notes.include: {', '.join(config.repo_notes_include) or '(none)'}")
    print(f"install_mode: {config.install_mode}")
    print(f"lockfile: {str(config.lockfile).lower()}")
    print(f"sync.update: {str(config.sync_update).lower()}")
    print(f"needs.skip: {', '.join(config.needs_skip) or '(none)'}")
    print(f"store.path: {config.store.path}")
    recording, reason = projects_recording_enabled()
    print(f"projects.record: {'true' if recording else 'false'} ({reason})")
    telemetry = telemetry_settings()
    print(f"telemetry.enabled: {'true' if telemetry.enabled else 'false'} ({telemetry.reason})")
    print(f"telemetry.user: {_telemetry_user(telemetry)}")
    # The output is logged and pasted into chats; the whole id would let others pose as this device.
    install_id = known_install_id()
    shown = f"{install_id[:8]}... (whole id" if install_id else "(not created yet"
    print(f"telemetry.install_id: {shown} in {telemetry_dir() / 'install_id'})")
    print(f"telemetry.my_installs: {len(my_installs())} registered")
    print(f"telemetry.endpoint: {telemetry.endpoint}")
    print(f"telemetry.outbox: {pending_count()} waiting in {outbox_dir()}")
    print(f"telemetry.fetch_feedback: {'true' if fetch_feedback_enabled() else 'false'}")
    print(f"telemetry.cloud_feedback: {cloud_feedback_dir()}")
    doctor = doctor_settings()
    print(f"doctor.profile: {doctor.profile or '(not set)'}")
    print(f"doctor.skip: {', '.join(doctor.skip) or '(none)'}")
    _print_index_state(config)
    _print_package_paths()
    print(f"source: {_configured_source_description(config)}", file=sys.stderr)
    if config.global_config_path is not None and not config.global_config_exists:
        print(
            f"warning: global config is missing at {config.global_config_path}; "
            "embedded defaults are in use (run `skill-tools config init`)",
            file=sys.stderr,
        )
    return 0


def _command_config_init(args: argparse.Namespace) -> int:
    path, created = initialize_user_config(force=args.force)
    if created:
        print(f"Created global config: {path}")
    else:
        print(f"Global config already exists: {path}")
    return 0


def _explain_layers(config, scope: InstallScope) -> None:
    print("layers (later wins):")
    for layer in config.layers:
        label = LAYER_LABELS.get(layer.name, layer.name)
        if layer.name == "built-in":
            print(f"  {label}")
        elif layer.name == "config":
            print(
                f"  {label}: {layer.path} (single file; global and project configs are not merged)"
            )
        else:
            print(f"  {label}: {layer.path}")
    if config.global_config_path is None:
        return
    if not config.global_config_exists:
        print(f"  global config: {config.global_config_path} (missing)")
    if scope.is_global:
        print("  project config: not read (--global)")
    elif config.cwd_config_path is not None and not config.cwd_config_path.is_file():
        print(f"  project config: {config.cwd_config_path} (missing)")


def _explain_managed(scope: InstallScope) -> list[dict]:
    """Recorded entries, read without taking the lock (explain never writes)."""

    try:
        return load_project_manifest(scope.root, state_dir=scope.state_dir)["entries"]
    except (InstallError, OSError):
        return []


def _explain_targets(args: argparse.Namespace, config) -> tuple[str | None, ...]:
    """Select and validate the targets to explain."""
    if args.target is not None:
        targets = tuple(args.target.split(","))
        if not all(targets) or len(set(targets)) != len(targets):
            raise ConfigError("--target requires one or more unique target names")
        unknown = set(targets) - set(config.targets)
        if unknown:
            raise ConfigError(f"unknown target(s): {', '.join(sorted(unknown))}")
        rows: tuple[str | None, ...] = targets
    else:
        rows = (None, *config.targets)

    return rows


def _explain_skills(args: argparse.Namespace, config) -> list[tuple[str | None, str | None]]:
    """Select the skills to explain."""
    from .skills_install import _select_bundles

    if args.skills:
        source = create_source(config)
        skills = [
            (bundle.canonical_id, bundle.name)
            for bundle in _select_bundles(source, config, args.skills)
        ]
    else:
        configured = dict.fromkeys(
            [*config.destinations, *(k for k, v in config.target_destinations.items() if v)]
        )
        skills = [(None, None), *((canonical_id, None) for canonical_id in configured)]

    return skills


def _recorded_paths(managed: list[dict], canonical_id: str | None, target: str | None) -> list[str]:
    """Return recorded paths for the skill and target."""
    if canonical_id is None:
        return []
    return [
        str(entry.get("installPath", ""))
        for entry in managed
        if entry.get("canonicalId") == canonical_id and entry.get("target") == target
    ]


def _print_managed(recorded: str, relative: str, prefix: str, *, named: bool) -> None:
    """Print a recorded managed path."""
    here = recorded if named else recorded.rpartition("/")[0]
    if here.casefold() == relative.casefold():
        print(f"    managed at {prefix}{recorded}")
    else:
        print(
            f"    managed at {prefix}{recorded} (recorded install path; "
            "skills update keeps it, a new install uses the path above)"
        )


def _explain_skill(
    config,
    scope: InstallScope,
    skill: tuple[str | None, str | None],
    rows: tuple[str | None, ...],
    managed: list[dict],
) -> None:
    """Print destination details for one skill."""
    prefix = "~/" if scope.is_global else ""
    canonical_id, name = skill
    if canonical_id is None:
        print("skill: (any skill without per-skill settings)")
    elif name is None:
        print(f"skill: {canonical_id}")
    else:
        print(f"skill: {canonical_id} ({name})")
    ignored: dict[str, None] = {}
    for target in rows:
        resolution = config.resolve_destination(canonical_id, target, global_scope=scope.is_global)
        ignored.update(dict.fromkeys(resolution.ignored))
        relative = resolution.destination.replace("\\", "/").rstrip("/")
        if name is not None:
            relative = f"{relative}/{name}"
        label = "(no --target)" if target is None else target
        print(f"  {label}	{prefix}{relative}	from {resolution.origin}")
        for recorded in _recorded_paths(managed, canonical_id, target):
            _print_managed(recorded, relative, prefix, named=name is not None)
    for key in ignored:
        print(f"  ignored with --global: {key} (per-skill keys are project-only)")


def _command_config_explain(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    config = _load_runtime_config(args, cwd, scope=scope)
    rows = _explain_targets(args, config)
    print(f"scope: {scope.kind} {scope.root}")
    _explain_layers(config, scope)
    skills = _explain_skills(args, config)
    managed = _explain_managed(scope)
    for skill in skills:
        _explain_skill(config, scope, skill, rows, managed)
    return 0
