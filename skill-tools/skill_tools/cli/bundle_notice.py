"""The parts that the installed templates come with: finding them, and wording what is missing."""

from __future__ import annotations

import sys
from collections.abc import Iterable

from ..install.scope import InstallScope
from ..models import TemplateRecord
from ..needs.bundle import BundleRoot, bundle_roots
from ..needs.check import MissingNeed
from ..templates.catalog import load_template_catalog
from ..templates.lock import load_template_lock
from .needs_notice import need_label


def _read_catalog(source) -> dict[str, TemplateRecord]:
    return {template.name: template for template in load_template_catalog(source)}


def bundles_to_keep(scope: InstallScope, config, source, sources) -> list[BundleRoot]:
    """What a sync that is about to remove something must not remove.

    Raises when the templates lock or the source's catalog cannot be read: a sync must
    stop then, as it could not tell what belongs to a template.
    """

    entries = {} if scope.is_global else load_template_lock(scope.root)
    if not entries:
        return []
    if sources is None:
        catalog = _read_catalog(source)
    else:
        catalog = sources.catalog(config, "templates", _read_catalog)
    for name in sorted({name for _, name in entries} - catalog.keys()):
        print(
            f"warning: the template {name} is not in the source, so skills and hooks it came "
            "with are not kept",
            file=sys.stderr,
        )
    return bundle_roots(config, catalog, entries)


def bundle_fix_command(scope: InstallScope, root: BundleRoot) -> str:
    """The command that adds what is missing of ``root`` and leaves its files alone."""

    words = ["skill-tools", "templates", "install"]
    if scope.explicit:
        words += ["--project-dir", f'"{scope.root}"']
    words.append(root.template.name)
    if root.to != root.template.install_to.as_posix():
        words += ["--to", f'"{root.to}"' if " " in root.to else root.to]
    return " ".join(words)


def note_missing_parts(
    scope: InstallScope, missing: Iterable[tuple[MissingNeed, BundleRoot]]
) -> None:
    for need, root in missing:
        print(
            f"note: {need_label(need)} comes with {', '.join(need.needed_by)} but is not "
            f"installed; run `{bundle_fix_command(scope, root)}`",
            file=sys.stderr,
        )
