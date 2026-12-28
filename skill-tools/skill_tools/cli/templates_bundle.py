"""`templates install`: the skills, hooks, and tools that come with a template.

The planning and the hook stage are those of `skills install` (``needs_install``), with
the template in the place of a skill that needs the parts.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..catalog import discover_catalog
from ..hooks.install import HookChangeSet, expected_hook_entry, parse_agents
from ..install.plan import check_plan
from ..install.scope import InstallScope
from ..install.state import load_project_manifest
from ..needs.bundle import BundleRoot, missing_parts
from ..repo_notes import project_records
from .bundle_notice import note_missing_parts
from .doctor_cmd import warn_missing_setup
from .lock_cmd import auto_write_lockfile
from .needs_install import (
    Additions,
    finish_hook_stage,
    plan_additions,
    print_additions,
    run_hook_stage,
)
from .needs_notice import source_hook_support
from .skills_install import _apply_install, _resolve_install_mode, _show_plan


@dataclass
class BundleInstall:
    """The missing parts of ``roots``, checked but not written."""

    scope: InstallScope
    config: Any
    source: Any
    roots: Sequence[BundleRoot]
    additions: Additions
    mode: str = "copy"
    hooks: HookChangeSet | None = None

    def __bool__(self) -> bool:
        return bool(self.additions)

    def upcoming(self) -> dict[str, list[dict[str, Any]]]:
        """The manifest entries to come, as far as the template's file checks read them."""

        root = self.scope.root
        return {
            "entries": [
                {"installPath": item.target.relative_to(root).as_posix()}
                for item in self.additions.skills
            ],
            "hooks": [
                expected_hook_entry(self.source, target, self.config.hooks, home=root)
                for target in self.additions.hooks
            ],
        }

    def show(self, *, dry_run: bool) -> None:
        print_additions(self.additions)
        self._note_tools()
        _show_plan(self.scope, self.config, self.source, self.additions.skills, self.mode, dry_run)
        if dry_run and self.hooks is not None:
            finish_hook_stage(self.scope, self.source, self.additions, self.hooks, dry_run=True)

    def apply(self, args: argparse.Namespace, cwd: Path) -> None:
        """Write the skills, then the hooks, and bring skill-tools.lock up to date."""

        scope, config, source, additions = self.scope, self.config, self.source, self.additions
        if additions.skills:
            _apply_install(scope, config, source, tuple(additions.skills), self.mode)
        if additions.hooks:
            result = run_hook_stage(scope, config, source, additions, dry_run=False)
            finish_hook_stage(scope, source, additions, result, dry_run=False)
        auto_write_lockfile(args, cwd, scope)

    def warn_setup(self) -> None:
        # A tool named by the bundle was pointed out already; this adds its own settings.
        warn_missing_setup(
            self.source,
            scope=self.scope,
            skills=[item.bundle for item in self.additions.skills],
            hooks=[target.key for target in self.additions.hooks],
            tools=list(self._tools()),
        )

    def _tools(self) -> dict[str, str]:
        """Tool key -> the first template that comes with it."""

        tools: dict[str, str] = {}
        for root in self.roots:
            for tool in root.template.bundle.tools:
                if tool not in self.config.needs_skip:
                    tools.setdefault(tool, root.skill.name)
        return tools

    def _note_tools(self) -> None:
        for tool, template in self._tools().items():
            if shutil.which(tool) is None:
                print(
                    f"note: {template} is used with the tool {tool}, which is not on PATH; "
                    f"install it with `skill-tools tools install {tool}`",
                    file=sys.stderr,
                )


def plan_bundle(
    args: argparse.Namespace, scope: InstallScope, config, source, roots: Sequence[BundleRoot]
) -> BundleInstall:
    """Resolve and check what ``roots`` come with and lack. Nothing is printed or written."""

    agents = None if args.agent is None else parse_agents(args.agent, config.hooks)
    result = BundleInstall(scope, config, source, roots, Additions())
    skills = [root.skill for root in roots]
    if args.no_deps or not any(skill.needs.skills or skill.needs.hooks for skill in skills):
        return result
    # A GitHub source may download more repositories, so only when a skill has to be found.
    records = discover_catalog(source) if any(skill.needs.skills for skill in skills) else ()
    if config.install_mode != "link":
        records = project_records(records, config, scope)
    manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
    result.additions = plan_additions(scope, config, source, records, skills, manifest, agents)
    if result.additions.skills:
        result.mode = _resolve_install_mode(None, config.install_mode, scope)
        check_plan(scope.root, result.additions.skills, state_dir=scope.state_dir)
    if result.additions.hooks:
        result.hooks = run_hook_stage(scope, config, source, result.additions, dry_run=True)
    return result


def note_missing_bundle(scope: InstallScope, config, source, roots: Sequence[BundleRoot]) -> None:
    """`templates install --no-deps` and `templates update`: name what ``roots`` lack."""

    manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
    supports = source_hook_support(config, source, None)
    note_missing_parts(scope, missing_parts(scope, config, roots, manifest, supports))
