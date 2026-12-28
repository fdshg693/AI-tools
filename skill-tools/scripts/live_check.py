"""Check that skill-tools installed from GitHub works with the real GitHub as its source.

    uv run --no-project scripts/live_check.py
    uv run --no-project scripts/live_check.py --cli-ref mac --source-ref mac
    uv run --no-project scripts/live_check.py --cli-repository file:///path/to/AI/tools --cli-ref mac

The CLI is installed from the AI-tools repository (``--cli-ref``) and reads the catalogs of the
umbrella repository (``--source-ref``). ``--cli-repository`` with a local clone tries commits that
are not pushed yet (uncommitted changes are not included). Everything is written to a temporary folder that is
removed at the end. Groups of commands that do not depend on each other run at the same time,
each with its own home and project.

Commands run without GITHUB_TOKEN, as they do for a first-time user. When one hits the API rate
limit it runs again with the token (when there is one), and the report says so. A warning that
an archive could not be used is a failure even when the command succeeds.

Exit code: 0 when every check passed, 1 when one failed.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

CLI_REPOSITORY = "https://github.com/fdshg693/AI-tools.git"
ARCHIVE_WARNING = "could not use the archive of"
RATE_LIMITED = "GitHub rate limit exhausted"
COMMAND_TIMEOUT_SECONDS = 180
_ERROR_LINES = 15
# Would change what a first-time user sees, or point outside the temporary folder.
_REMOVED_VARIABLES = ("GITHUB_TOKEN", "OPENROUTER_API_KEY", "CLAUDE_CONFIG_DIR", "CODEX_HOME")


class CheckFailed(Exception):
    """A check did not pass; the message is the reason."""


@dataclass
class Result:
    command: str
    seconds: float
    error: str | None = None
    used_token: bool = False


@dataclass
class Runner:
    """Run commands of one group in its own home and project, and keep their results."""

    executable: Path
    root: Path
    source_ref: str
    token: str | None
    results: list[Result] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.home = self.root / "home"
        self.project = self.root / "project"
        for folder in (self.home, self.project):
            folder.mkdir(parents=True)

    def environment(self) -> dict[str, str]:
        kept = {
            name: value
            for name, value in os.environ.items()
            if name not in _REMOVED_VARIABLES and not name.startswith("SKILL_TOOLS_")
        }
        home = str(self.home)
        return kept | {
            "HOME": home,
            "USERPROFILE": home,
            "APPDATA": str(self.home / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(self.home / "AppData" / "Local"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "PYTHONUTF8": "1",
        }

    def _execute(
        self, arguments: list[str], environment: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [str(self.executable), *arguments],
                cwd=self.project,
                env=environment,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=COMMAND_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CheckFailed(f"no result after {COMMAND_TIMEOUT_SECONDS} seconds") from exc

    def run(
        self,
        *arguments: str,
        source: bool = True,
        check: Callable[[str], None] | None = None,
    ) -> str:
        """Run one command, apply ``check`` to its stdout, and return the stdout."""

        command = [*arguments, *(["--github-ref", self.source_ref] if source else [])]
        result = Result(" ".join(["skill-tools", *command]), 0.0)
        self.results.append(result)
        started = time.monotonic()
        try:
            environment = self.environment()
            done = self._execute(command, environment)
            # Kept apart from the retry: with the token the archive comes from another URL.
            archive_failed = ARCHIVE_WARNING in done.stderr
            if RATE_LIMITED in done.stderr and self.token:
                result.used_token = True
                first = done.stderr
                done = self._execute(command, environment | {"GITHUB_TOKEN": self.token})
                archive_failed = archive_failed or ARCHIVE_WARNING in done.stderr
                if archive_failed:
                    done.stderr = f"{first}\n{done.stderr}"
            if done.returncode != 0:
                raise CheckFailed(f"exit code {done.returncode}\n{_tail(done)}")
            if archive_failed:
                raise CheckFailed(f"an archive could not be used\n{_tail(done)}")
            if check is not None:
                check(done.stdout)
            return done.stdout
        except CheckFailed as exc:
            result.error = str(exc)
            raise
        except (ValueError, KeyError, TypeError) as exc:
            result.error = f"unexpected output: {type(exc).__name__}: {exc}"
            raise CheckFailed(result.error) from exc
        finally:
            result.seconds = time.monotonic() - started


def _tail(done: subprocess.CompletedProcess[str]) -> str:
    lines = (done.stderr.strip() or done.stdout.strip()).splitlines()
    return "\n".join(lines[-_ERROR_LINES:])


def _require(condition: object, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


def _non_empty_list(stdout: str) -> None:
    _require(json.loads(stdout), "the list is empty")


def choose_skill(listing: str) -> str:
    """Return the first skill with a unique name, preferably one of several files."""

    rows = [line.split("\t") for line in listing.splitlines() if line.strip()]
    counts = Counter(row[1] for row in rows)
    unique = [row for row in rows if counts[row[1]] == 1]
    _require(unique, "no skill with a unique name is listed")
    return next((row[1] for row in unique if int(row[2]) > 1), unique[0][1])


def choose_template(templates: list[dict]) -> str:
    """Return the template that brings the most skills and hooks with it."""

    def parts(template: dict) -> int:
        return len(template["bundle"]["skills"]) + len(template["bundle"]["hooks"])

    return max(templates, key=parts)["name"]


def check_skills(runner: Runner) -> None:
    name = choose_skill(runner.run("skills", "list", check=choose_skill))

    def installed(_: str) -> None:
        found = list(runner.project.glob(f"**/{name}/SKILL.md"))
        _require(found, f"{name}/SKILL.md is not in the project")

    runner.run("skills", "install", name, check=installed)
    runner.run("skills", "update", check=installed)


def check_hooks(runner: Runner) -> None:
    listing = runner.run("hooks", "list", "--agent", "claude", "--json", check=_non_empty_list)
    hook = json.loads(listing)[0]
    main = hook["agents"]["claude"]["main"]

    def installed(_: str) -> None:
        settings = runner.project / ".claude" / "settings.json"
        _require(settings.is_file(), ".claude/settings.json was not written")
        _require(main in settings.read_text(encoding="utf-8"), f"{main} is not registered")
        _require(list(runner.project.glob(f"**/{main}")), f"{main} is not in the project")

    runner.run("hooks", "install", "--agent", "claude", hook["id"], check=installed)


def check_templates(runner: Runner) -> None:
    listing = runner.run("templates", "list", "--json", check=_non_empty_list)
    name = choose_template(json.loads(listing))

    def installed(_: str) -> None:
        lock = runner.project / "skill-tools.templates.lock"
        _require(lock.is_file(), "skill-tools.templates.lock was not written")

    runner.run("templates", "install", name, check=installed)
    # The template brings skills and hooks along, so this judges every kind at once.
    runner.run("status", "--exit-code", check=lambda out: _require(out.strip(), "nothing listed"))


def check_tools(runner: Runner) -> None:
    runner.run("tools", "list", "--json", check=_non_empty_list)


def check_index(runner: Runner) -> None:
    def lexical(stdout: str) -> None:
        found = json.loads(stdout)
        _require(found, "the search found nothing")
        _require(found[0]["method"] == "lexical", f"method is {found[0]['method']}")

    runner.run("index", "build")
    runner.run("index", "search", "--query", "skill", "--json", check=lexical)


# One run sends 59 API requests (measured 2026-12-26), and GitHub allows 60 an hour without a
# token. Another command that reads the source would make every run fall back to the token.
GROUPS: dict[str, Callable[[Runner], None]] = {
    "skills": check_skills,
    "hooks": check_hooks,
    "templates": check_templates,
    "tools": check_tools,
    "index": check_index,
}


def run_group(check: Callable[[Runner], None], runner: Runner) -> list[Result]:
    """Run one group up to its first failure."""

    try:
        check(runner)
    except CheckFailed:
        pass  # kept in the results
    except Exception as exc:  # a broken check must reach the report, not end it
        runner.results.append(Result("(check)", 0.0, f"{type(exc).__name__}: {exc}"))
    return runner.results


def install_cli(root: Path, repository: str, ref: str) -> tuple[Path, Result]:
    """Install the CLI the way the README says, without touching the user's tools."""

    requirement = f"git+{repository}@{ref}#subdirectory=skill-tools"
    result = Result(f"uv tool install {requirement}", 0.0)
    binaries = root / "bin"
    executable = binaries / ("skill-tools.exe" if os.name == "nt" else "skill-tools")
    environment = os.environ | {
        "UV_TOOL_DIR": str(root / "tools"),
        "UV_TOOL_BIN_DIR": str(binaries),
    }
    started = time.monotonic()
    try:
        done = subprocess.run(
            [shutil.which("uv") or "uv", "tool", "install", requirement],
            cwd=root,
            env=environment,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
        if done.returncode != 0:
            result.error = f"exit code {done.returncode}\n{_tail(done)}"
        elif not executable.is_file():
            result.error = f"{executable.name} was not installed"
    except subprocess.TimeoutExpired:
        result.error = f"no result after {COMMAND_TIMEOUT_SECONDS} seconds"
    except OSError as exc:
        result.error = f"could not run uv: {exc}"
    result.seconds = time.monotonic() - started
    return executable, result


def render(results: list[Result], cli: str, source_ref: str, version: str) -> str:
    failed = [result for result in results if result.error]
    lines = [
        "# skill-tools live check",
        "",
        f"{'FAILED' if failed else 'Passed'}: {len(results) - len(failed)} of {len(results)} "
        "commands passed. A group stops at its first failure.",
        "",
        f"- CLI: `{cli}` ({version or 'not installed'})",
        f"- Source: the default GitHub source at `{source_ref}`",
    ]
    retried = sum(result.used_token for result in results)
    if retried:
        lines.append(
            f"- The API rate limit was hit: {retried} commands ran again with `GITHUB_TOKEN`, "
            "so they do not show what a user without a token gets."
        )
    lines += ["", "| Result | Command | Seconds | Token |", "| --- | --- | ---: | --- |"]
    for result in results:
        lines.append(
            f"| {'FAILED' if result.error else 'ok'} | `{result.command}` "
            f"| {result.seconds:.1f} | {'yes' if result.used_token else 'no'} |"
        )
    for result in failed:
        lines += ["", f"## `{result.command}`", "", "```text", str(result.error), "```"]
    return "\n".join(lines) + "\n"


def live_check(
    root: Path, cli_repository: str, cli_ref: str, source_ref: str, token: str | None
) -> tuple[bool, str]:
    executable, installed = install_cli(root, cli_repository, cli_ref)
    results = [installed]
    version = ""
    if installed.error is None:
        first = Runner(executable, root / "version", source_ref, token)
        try:
            version = first.run("--version", source=False).strip()
        except CheckFailed:
            pass  # kept in the results
        results += first.results
    if all(result.error is None for result in results):
        with ThreadPoolExecutor(len(GROUPS)) as pool:
            futures = [
                pool.submit(run_group, check, Runner(executable, root / name, source_ref, token))
                for name, check in GROUPS.items()
            ]
            for future in futures:
                results += future.result()
    passed = all(result.error is None for result in results)
    return passed, render(results, f"{cli_repository}@{cli_ref}", source_ref, version)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--cli-repository",
        default=CLI_REPOSITORY,
        help="Git URL to install the CLI from (default: %(default)s)",
    )
    parser.add_argument("--cli-ref", default="main", help="ref of that repository")
    parser.add_argument("--source-ref", default="main", help="ref of the umbrella to read")
    parser.add_argument("--output", type=Path, help="also write the report to this file")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(
        prefix="skill-tools-live-", ignore_cleanup_errors=True
    ) as folder:
        passed, report = live_check(
            Path(folder).resolve(),
            args.cli_repository,
            args.cli_ref,
            args.source_ref,
            os.environ.get("GITHUB_TOKEN") or None,
        )
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    print(report)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
