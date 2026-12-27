from __future__ import annotations

import argparse
import json
import sys
import time
import tomllib
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from .check import (
    EXTERNAL,
    STALE_POINTER,
    UNTRACKED,
    Finding,
    find_broken_links,
    findings_to_json,
    split_new,
    with_prefix,
)
from .config import Config, ConfigError, config_of
from .fetch import BROKEN, UNVERIFIED, Verdict
from .fix import apply_findings, preview_hunks
from .moves import with_moves
from .query import (
    ChangedTarget,
    ImpactResult,
    all_files,
    all_links,
    changed_targets,
    changed_targets_json,
    impact_for,
    impact_json,
    resolve_target,
)
from .scan import document_paths, find_repo_root, is_under, script_paths
from .scope import CHANGED, STAGED, DiffSpec, Scope, open_scopes, parse_range
from .snapshot import GitError
from .urls import UrlPlace, find_urls, judge, judged_to_json, places_to_json
from .urls import with_prefix as url_with_prefix

_HINTS = {
    UNTRACKED: "the file exists; run `git add` for it",
    STALE_POINTER: "the submodule has it; run `git add` for the submodule",
}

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
        if args.command == "check":
            return _cmd_check(
                open_scopes(root, _diff_spec(args), recurse=args.recurse_submodules),
                paths=args.paths,
                scripts=args.scripts,
                external=args.external,
                as_json=args.json,
            )
        spec = _diff_spec(args)
        if args.command == "urls":
            # The limit covers everything from here on, not only the requests.
            deadline = None if args.time_limit is None else time.monotonic() + args.time_limit
            return _cmd_urls(
                open_scopes(root, spec, recurse=args.recurse_submodules),
                paths=args.paths,
                dry_run=args.dry_run,
                deadline=deadline,
                as_json=args.json,
            )
        if args.command == "impact":
            if (args.target is None) == (spec is None):
                raise CliError(
                    "impact needs either a file or one of --changed, --staged and --diff", code=2
                )
            scopes = open_scopes(root, spec, recurse=args.recurse_submodules)
            if args.target is None:
                return _cmd_impact_of_change(scopes, as_json=args.json)
            return _cmd_impact(scopes, args.target, as_json=args.json)
        if args.command == "fix":
            if spec is not None and (spec.kind == STAGED or spec.tip is not None):
                raise CliError(
                    "fix writes to the working tree, so it cannot repair the index or a commit;"
                    " use --changed, or --diff without a right side",
                    code=2,
                )
            return _cmd_fix(
                open_scopes(root, spec)[0],
                apply=args.apply,
                scripts=args.scripts,
                external=args.external,
            )
    except ConfigError as exc:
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
        description="Check local file links and URLs in text files",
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
        help="show the links to and from one file, or the links to what a change touched",
    )
    impact.add_argument(
        "target",
        nargs="?",
        help="any file in the repository: relative path, absolute path, or basename",
    )
    impact.add_argument("--json", action="store_true", help="write the links as JSON")
    _add_diff_flags(
        impact,
        "Instead of TARGET: the files changed, moved or deleted, each with the links to it"
        " from files that are not part of the change. Always exits 0.",
    )
    _add_recurse_flag(impact, "also follow links from and into the submodules that are checked out")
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
    _add_diff_flags(check, "List only the links broken by a change, wherever they are written.")
    _add_recurse_flag(check, "also check the submodules that are checked out")
    urls = sub.add_parser("urls", help="report http(s) URLs in documents that lead nowhere")
    urls.add_argument(
        "paths",
        nargs="*",
        type=Path,
        metavar="PATH",
        help="only check URLs written in these files or directories (default: all)",
    )
    urls.add_argument(
        "--dry-run",
        action="store_true",
        help="list the URLs without using the network",
    )
    urls.add_argument(
        "--time-limit",
        type=_seconds,
        metavar="SECONDS",
        help="stop after this time and report the rest as not verified (default: no limit)",
    )
    urls.add_argument(
        "--json",
        action="store_true",
        help=(
            'write {"findings": [...], "unverified": [...], "checked": N} as JSON;'
            ' with --dry-run {"urls": [...]}'
        ),
    )
    _add_diff_flags(urls, "Only the URLs that no document had before the change.")
    _add_recurse_flag(urls, "also check the submodules that are checked out")
    fix = sub.add_parser(
        "fix",
        help="rewrite unique broken links (dry-run unless --apply)",
    )
    fix.add_argument(
        "--apply",
        action="store_true",
        help="write moved, unique-suffix and git-rename replacements (not git-rename-basename)",
    )
    _add_scripts_flag(fix)
    _add_diff_flags(
        fix,
        "Repair only the links broken by a change, following the moves it made."
        " The change must end in the working tree: --changed, or --diff without B.",
    )
    return parser


def _seconds(text: str) -> float:
    value = float(text)
    if not value > 0:
        raise argparse.ArgumentTypeError(f"must be more than 0: {text}")
    return value


def _add_recurse_flag(parser: argparse.ArgumentParser, text: str) -> None:
    parser.add_argument("--recurse-submodules", action="store_true", help=text)


def _add_diff_flags(parser: argparse.ArgumentParser, description: str) -> None:
    group = parser.add_argument_group(
        "comparing two points in time",
        description,
    ).add_mutually_exclusive_group()
    group.add_argument(
        "--changed",
        action="store_true",
        help="from HEAD to the working tree, including untracked files",
    )
    group.add_argument(
        "--staged",
        action="store_true",
        help="from HEAD to the index: what the next commit would contain",
    )
    group.add_argument(
        "--diff",
        metavar="RANGE",
        help=(
            "A, A..B, or A...B (from the common ancestor); without B, up to the "
            "working tree, not HEAD as in `git diff`"
        ),
    )


def _diff_spec(args: argparse.Namespace) -> DiffSpec | None:
    if args.changed:
        return DiffSpec(CHANGED)
    if args.staged:
        return DiffSpec(STAGED)
    return None if args.diff is None else parse_range(args.diff)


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
    problems = [finding for finding in findings if finding.is_problem]
    listed = [finding for finding in findings if show_external or finding.status != EXTERNAL]
    external = len(findings) - len(listed)
    if external:
        print(
            f"{external} links not checked (in submodules, gitignored or outside the repository);"
            " use --external to list",
            file=sys.stderr,
        )
    return listed, problems


def _find(
    scope: Scope, config: Config, *, scripts: bool, under: Sequence[str] = ("",)
) -> tuple[list[Finding], int]:
    """The links to report, and how many more were broken before the change."""
    found = find_broken_links(scope.after, config, scripts=scripts, under=under)
    new, old = split_new(scope, config, [f for f in found if f.status != EXTERNAL])
    external = [finding for finding in found if finding.status == EXTERNAL]
    kept = external + with_moves(scope, new)
    kept.sort(key=lambda finding: (finding.source, finding.line, finding.raw))
    return kept, len(old)


def _report_earlier(count: int) -> None:
    if count:
        print(
            f"{count} broken link{'' if count == 1 else 's'} already there before the change"
            " (not listed)",
            file=sys.stderr,
        )


def _cmd_check(
    scopes: Sequence[Scope],
    *,
    paths: Sequence[Path],
    scripts: bool,
    external: bool,
    as_json: bool = False,
) -> int:
    configs = [config_of(scope.after) for scope in scopes]
    limits = _limits(scopes, configs, paths, scripts=scripts)
    findings: list[Finding] = []
    earlier = 0
    for scope, config, under in zip(scopes, configs, limits, strict=True):
        found, old = _find(scope, config, scripts=scripts, under=under)
        earlier += old
        findings.extend(with_prefix(finding, scope.prefix) for finding in found)
    external_count = sum(1 for finding in findings if finding.status == EXTERNAL)
    listed, problems = _split_external(findings, show_external=external)
    _report_earlier(earlier)
    if as_json:
        print(json.dumps(findings_to_json(listed, external=external_count), indent=2))
    else:
        _print_findings(listed)
        print(f"{len(problems)} broken link{'' if len(problems) == 1 else 's'}")
    return 0 if not problems else 1


def _cmd_urls(
    scopes: Sequence[Scope],
    *,
    paths: Sequence[Path],
    dry_run: bool,
    deadline: float | None,
    as_json: bool,
) -> int:
    configs = [config_of(scope.after) for scope in scopes]
    limits = _limits(scopes, configs, paths, scripts=False)
    found = [
        (scope, config, find_urls(scope, config, under))
        for scope, config, under in zip(scopes, configs, limits, strict=True)
    ]
    if dry_run:
        _print_urls(
            [
                url_with_prefix(place, scope.prefix)
                for scope, _, places in found
                for place in places
            ],
            as_json=as_json,
        )
        return 0
    judged = judge(found, deadline=deadline)
    broken = [item for item in judged if item[1].status == BROKEN]
    unverified = [item for item in judged if item[1].status == UNVERIFIED]
    if as_json:
        print(json.dumps(judged_to_json(judged), indent=2))
    else:
        _print_judged(broken)
        count = len({place.url for place, _ in broken})
        print(f"{count} broken URL{'' if count == 1 else 's'}")
        _print_judged(unverified, file=sys.stderr)
    _report_unverified(unverified)
    return 1 if broken else 0


def _print_urls(places: Sequence[UrlPlace], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(places_to_json(places), indent=2))
        return
    for place in places:
        print(f"{place.source}:{place.line}: {place.url}")
    count = len({place.url for place in places})
    print(f"{count} URL{'' if count == 1 else 's'} to check")


def _print_judged(
    judged: Sequence[tuple[UrlPlace, Verdict]], *, file: TextIO | None = None
) -> None:
    for place, verdict in judged:
        print(f"{place.source}:{place.line}: {place.url} -> {verdict.reason}", file=file)


def _report_unverified(unverified: Sequence[tuple[UrlPlace, Verdict]]) -> None:
    reasons = Counter({place.url: verdict.reason for place, verdict in unverified}.values())
    if reasons:
        count = reasons.total()
        detail = ", ".join(f"{reason}: {n}" for reason, n in reasons.most_common())
        print(
            f"{count} URL{'' if count == 1 else 's'} could not be verified"
            f" (not counted as broken) - {detail}",
            file=sys.stderr,
        )


def _limits(
    scopes: Sequence[Scope], configs: Sequence[Config], paths: Sequence[Path], *, scripts: bool
) -> list[tuple[str, ...]]:
    """For each repository, the PATH arguments as paths inside it.

    PATH is relative to the current directory, like the arguments of git.
    """
    if not paths:
        return [("",) for _ in scopes]
    root = scopes[0].after.root
    sources: list[list[str]] = []
    for scope, config in zip(scopes, configs, strict=True):
        found = document_paths(scope.after, config)
        if scripts:
            found += script_paths(scope.after, config)
        sources.append(found)
    limits: list[list[str]] = [[] for _ in scopes]
    for path in paths:
        full = path.expanduser().resolve()
        inside = full.is_relative_to(root)
        relative = full.relative_to(root).as_posix() if inside else ""
        relative = "" if relative == "." else relative
        inner = [_path_inside(scope.prefix, relative) for scope in scopes]
        # A commit may have files that are no longer on disk.
        known = inside and any(
            rel is not None and (rel in scope.after.files or rel in scope.after.files.dirs)
            for scope, rel in zip(scopes, inner, strict=True)
        )
        if not known and not full.exists():
            raise CliError(f"no such file or directory: {path}", code=2)
        if not inside:
            raise CliError(f"path is outside the repository: {path}", code=2)
        checked = False
        for limit, rel, found in zip(limits, inner, sources, strict=True):
            if rel is not None:
                limit.append(rel)
                checked = checked or any(is_under(source, (rel,)) for source in found)
        if not checked:
            # Exiting 0 without a word would read as "checked and fine".
            print(f"nothing to check in {path}", file=sys.stderr)
    return [tuple(limit) for limit in limits]


def _path_inside(prefix: str, path: str) -> str | None:
    """``path`` as seen from the repository at ``prefix``; ``None`` if it is elsewhere."""
    if not prefix:
        return path
    if is_under(prefix, (path,)):
        return ""
    return path[len(prefix) + 1 :] if is_under(path, (prefix,)) else None


def _cmd_fix(scope: Scope, *, apply: bool, scripts: bool, external: bool) -> int:
    root = scope.after.root
    found, earlier = _find(scope, config_of(scope.after), scripts=scripts)
    findings, problems = _split_external(found, show_external=external)
    _report_earlier(earlier)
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
        return 0 if not any(f.is_problem for f in remaining) else 1
    return 0 if not problems else 1


def _cmd_impact(scopes: Sequence[Scope], raw_target: str, *, as_json: bool) -> int:
    root = scopes[0].after.root
    configs = [config_of(scope.after) for scope in scopes]
    target = resolve_target(raw_target, root, all_files(scopes), cwd=Path.cwd())
    if target.path is None:
        if target.candidates:
            print("ambiguous path; candidates:", file=sys.stderr)
            for path in target.candidates:
                print(path, file=sys.stderr)
            return 1
        raise CliError(target.error or f"no such file: {raw_target}")
    result = impact_for(all_links(scopes, configs), target.path)
    if as_json:
        print(json.dumps(impact_json(result), indent=2))
        return 0
    _print_impact(result)
    return 0


def _cmd_impact_of_change(scopes: Sequence[Scope], *, as_json: bool) -> int:
    targets = changed_targets(scopes, [config_of(scope.after) for scope in scopes])
    if as_json:
        print(json.dumps(changed_targets_json(targets), indent=2))
    elif targets:
        print("\n\n".join(map(_changed_target_text, targets)))
    else:
        print("(none)")
    # A file that points to a changed one may well be right as it is.
    return 0


def _changed_target_text(target: ChangedTarget) -> str:
    change = target.change if target.moved_to is None else f"moved to {target.moved_to}"
    lines = [f"{target.path} ({change})"]
    lines += [f"  {link.source}:{link.line}: {link.raw}" for link in target.inbound]
    return "\n".join(lines)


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
        elif finding.status in _HINTS:
            reason += f" ({_HINTS[finding.status]})"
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
