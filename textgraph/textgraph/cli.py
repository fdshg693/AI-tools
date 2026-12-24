from __future__ import annotations

import argparse
import json
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

from .config import Config, ConfigError, load_config
from .check import (
    EXTERNAL,
    BaselineError,
    Finding,
    compare_baseline,
    find_broken_links,
    findings_to_json,
    load_baseline,
)
from .fix import apply_findings, preview_hunks
from .query import ImpactResult, impact_for, impact_json, resolve_target
from .scan import document_paths, find_repo_root, is_under, scan_links, script_paths
from .snapshot import GitError, WorkTree

PACKAGE_ROOT = Path(__file__).resolve().parent.parent


class CliError(RuntimeError):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def tool_version() -> str:
    data = tomllib.loads((PACKAGE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"]).strip()


def maybe_print_version(argv: Sequence[str] | None) -> bool:
    raw = list(argv if argv is not None else sys.argv[1:])
    if raw == ["--version"]:
        print(f"textgraph {tool_version()}")
        return True
    return False


def main(argv: Sequence[str] | None = None) -> int:
    if maybe_print_version(argv):
        return 0
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command is None:
        parser.print_help()
        return 2
    try:
        root = _resolve_root(args.path)
        config = load_config(root)
        if args.command == "impact":
            return _cmd_impact(root, config, args.target, as_json=args.json)
        if args.command == "check":
            return _cmd_check(
                root,
                config,
                paths=args.paths,
                scripts=args.scripts,
                external=args.external,
                as_json=args.json,
                baseline=args.baseline,
            )
        if args.command == "fix":
            return _cmd_fix(
                root, config, apply=args.apply, scripts=args.scripts, external=args.external
            )
    except (ConfigError, BaselineError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except CliError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    except GitError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="textgraph",
        description="Check local file links in text files",
    )
    parser.add_argument(
        "--path",
        type=Path,
        default=None,
        help="repository root (default: walk from cwd looking for .git)",
    )
    sub = parser.add_subparsers(dest="command")
    impact = sub.add_parser(
        "impact",
        help="show inbound and outbound links for one file",
    )
    impact.add_argument(
        "target",
        help="any file in the repository: relative path, absolute path, or basename",
    )
    impact.add_argument("--json", action="store_true", help="write inbound/outbound as JSON")
    check = sub.add_parser("check", help="report broken outbound links")
    check.add_argument(
        "paths",
        nargs="*",
        type=Path,
        metavar="PATH",
        help="only check links written in these files or directories (default: all)",
    )
    _add_scripts_flag(check)
    check.add_argument(
        "--json",
        action="store_true",
        help='write {"findings": [...], "external": N} as JSON',
    )
    check.add_argument(
        "--baseline",
        type=Path,
        default=None,
        metavar="FILE",
        help=(
            "compare with an earlier `check --json` output and list only new findings "
            "(key: source, raw, status; renamed sources follow git renames)"
        ),
    )
    fix = sub.add_parser(
        "fix",
        help="rewrite unique broken links (dry-run unless --apply)",
    )
    fix.add_argument(
        "--apply",
        action="store_true",
        help="write unique-suffix and git-rename replacements (not git-rename-basename)",
    )
    _add_scripts_flag(fix)
    return parser


def _add_scripts_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--scripts",
        action="store_true",
        help=(
            "also scan script files for the same local-link syntax (no comment-vs-code detection)"
        ),
    )
    parser.add_argument(
        "--external",
        action="store_true",
        help=(
            "also list links that cannot be checked from here: inside submodules, "
            "gitignored, outside the repository (never counted in the exit code)"
        ),
    )


def _resolve_root(path: Path | None) -> Path:
    if path is not None:
        root = path.expanduser().resolve()
        if not (root / ".git").exists():
            raise CliError(f"not a git repository: {root}", code=2)
        return root
    found = find_repo_root(Path.cwd())
    if found is None:
        raise CliError("not a git repository (no .git in cwd or parents)", code=2)
    return found


def _split_external(
    findings: Sequence[Finding], *, show_external: bool
) -> tuple[list[Finding], list[Finding]]:
    """Return (findings to list, real problems) and report hidden externals."""
    problems = [finding for finding in findings if finding.status != EXTERNAL]
    external = len(findings) - len(problems)
    if show_external:
        return list(findings), problems
    if external:
        print(
            f"{external} links not checked (in submodules, gitignored or outside the repository);"
            " use --external to list",
            file=sys.stderr,
        )
    return problems, problems


def _cmd_check(
    root: Path,
    config: Config,
    *,
    paths: Sequence[Path],
    scripts: bool,
    external: bool,
    as_json: bool = False,
    baseline: Path | None = None,
) -> int:
    # Read the baseline first so a broken file fails before the scan.
    baseline_keys = load_baseline(baseline) if baseline is not None else None
    tree = WorkTree(root)
    scopes = _scopes(tree, config, paths, scripts=scripts)
    findings = find_broken_links(tree, config, scripts=scripts, under=scopes)
    external_count = sum(1 for finding in findings if finding.status == EXTERNAL)
    listed, problems = _split_external(findings, show_external=external)
    if baseline_keys is not None:
        # Hidden externals are on neither side, so they are never "resolved".
        if not external:
            baseline_keys = [key for key in baseline_keys if key[2] != EXTERNAL]
        baseline_keys = [key for key in baseline_keys if is_under(key[0], scopes)]
        diff = compare_baseline(tree, listed, baseline_keys)
        listed = list(diff.new)
        problems = [finding for finding in listed if finding.status != EXTERNAL]
        print(f"{diff.resolved} findings resolved since the baseline", file=sys.stderr)
    if as_json:
        print(json.dumps(findings_to_json(listed, external=external_count), indent=2))
    else:
        _print_findings(listed)
        print(f"{len(problems)} broken link{'' if len(problems) == 1 else 's'}")
    return 0 if not problems else 1


def _scopes(
    tree: WorkTree, config: Config, paths: Sequence[Path], *, scripts: bool
) -> tuple[str, ...]:
    """The PATH arguments, relative to the current directory, as repository paths."""
    if not paths:
        return ("",)
    sources = document_paths(tree, config)
    if scripts:
        sources += script_paths(tree, config)
    scopes: list[str] = []
    for path in paths:
        full = path.expanduser().resolve()
        if not full.exists():
            raise CliError(f"no such file or directory: {path}", code=2)
        if not full.is_relative_to(tree.root):
            raise CliError(f"path is outside the repository: {path}", code=2)
        relative = full.relative_to(tree.root).as_posix()
        scope = "" if relative == "." else relative
        if not any(is_under(source, (scope,)) for source in sources):
            # Exiting 0 without a word would read as "checked and fine".
            print(f"nothing to check in {path}", file=sys.stderr)
        scopes.append(scope)
    return tuple(scopes)


def _cmd_fix(root: Path, config: Config, *, apply: bool, scripts: bool, external: bool) -> int:
    tree = WorkTree(root)
    findings, problems = _split_external(
        find_broken_links(tree, config, scripts=scripts),
        show_external=external,
    )
    applyable = [finding for finding in findings if finding.applyable]
    skipped = [finding for finding in findings if not finding.applyable]
    hunks = preview_hunks(root, applyable)
    if apply:
        failed = apply_findings(root, applyable)
        skipped.extend(failed)
        if hunks:
            print("applied")
            print("\n".join(hunks))
        elif not findings:
            print("(none)")
    else:
        if hunks:
            print("would apply")
            print("\n".join(hunks))
        elif not findings:
            print("(none)")
    remaining = skipped
    if remaining:
        if hunks:
            print()
        print("skipped")
        _print_findings(remaining)
    if apply:
        return 0 if not any(f.status != EXTERNAL for f in remaining) else 1
    return 0 if not problems else 1


def _cmd_impact(root: Path, config: Config, raw_target: str, *, as_json: bool) -> int:
    tree = WorkTree(root)
    target = resolve_target(raw_target, root, tree.files, cwd=Path.cwd())
    if target.path is None:
        if target.candidates:
            print("ambiguous path; candidates:", file=sys.stderr)
            for path in target.candidates:
                print(path, file=sys.stderr)
            return 1
        raise CliError(target.error or f"no such file: {raw_target}")
    result = impact_for(scan_links(tree, document_paths(tree, config)), target.path)
    if as_json:
        print(json.dumps(impact_json(result), indent=2))
        return 0
    _print_impact(result)
    return 0


def _print_impact(result: ImpactResult) -> None:
    print(f"target: {result.target}")
    print()
    print("inbound")
    _print_table(
        ("source", "raw", "line", "confidence"),
        [(edge.source, edge.raw, str(edge.line), edge.confidence) for edge in result.inbound],
    )
    print()
    print("outbound")
    _print_table(
        ("raw", "resolved", "line", "confidence"),
        [
            (edge.raw, edge.resolved or "", str(edge.line), edge.confidence)
            for edge in result.outbound
        ],
    )
    if result.unresolved:
        print()
        print("unresolved")
        _print_table(
            ("raw", "line"),
            [(edge.raw, str(edge.line)) for edge in result.unresolved],
        )


def _print_findings(findings: Sequence[Finding]) -> None:
    for finding in findings:
        reason = finding.status
        if finding.confidence != finding.status:
            reason += f" ({finding.confidence})"
        if finding.suggested:
            reason += f": {', '.join(finding.suggested)}"
        print(f"{finding.source}:{finding.line}: {finding.raw} -> {reason}")


def _print_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    if not rows:
        print("(none)")
        return
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    print("  ".join(header.ljust(widths[index]) for index, header in enumerate(headers)))
    for row in rows:
        print("  ".join(row[index].ljust(widths[index]) for index in range(len(headers))))
