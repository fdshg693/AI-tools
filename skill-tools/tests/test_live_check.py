"""The parts of scripts/live_check.py that a run against the real GitHub seldom reaches."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("live_check", ROOT / "scripts" / "live_check.py")
assert _spec is not None and _spec.loader is not None
live_check = importlib.util.module_from_spec(_spec)
sys.modules["live_check"] = live_check  # dataclasses look their module up
_spec.loader.exec_module(live_check)

LIMITED = f"HTTP 403 ({live_check.RATE_LIMITED})"
ARCHIVE = f"warning: {live_check.ARCHIVE_WARNING} o/r (HTTP 503)"


def make_runner(tmp_path: Path, monkeypatch, outcomes, token: str | None = "secret"):
    """A runner whose commands end with ``outcomes`` in turn; also returns the tokens they saw."""

    runner = live_check.Runner(tmp_path / "skill-tools", tmp_path / "group", "main", token)
    tokens: list[str | None] = []
    remaining = iter(outcomes)

    def execute(arguments, environment):
        tokens.append(environment.get("GITHUB_TOKEN"))
        code, stderr = next(remaining)
        return subprocess.CompletedProcess(arguments, code, "out", stderr)

    monkeypatch.setattr(runner, "_execute", execute)
    return runner, tokens


def test_messages_match_the_cli():
    text = (ROOT / "skill_tools" / "source" / "__init__.py").read_text(encoding="utf-8")
    assert live_check.ARCHIVE_WARNING in text
    assert live_check.RATE_LIMITED in text


def test_the_token_is_only_used_after_the_rate_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    runner, tokens = make_runner(tmp_path, monkeypatch, [(0, ""), (3, LIMITED), (0, "")])
    runner.run("skills", "list")
    runner.run("skills", "list")
    assert tokens == [None, None, "secret"]
    assert [result.used_token for result in runner.results] == [False, True]
    report = live_check.render(runner.results, "main", "main", "skill-tools 1")
    assert "1 commands ran again with `GITHUB_TOKEN`" in report


def test_the_rate_limit_without_a_token_fails(tmp_path, monkeypatch):
    runner, tokens = make_runner(tmp_path, monkeypatch, [(3, LIMITED)], token=None)
    with pytest.raises(live_check.CheckFailed, match="exit code 3"):
        runner.run("skills", "list")
    assert tokens == [None]


@pytest.mark.parametrize(
    "outcomes",
    [
        [(0, ARCHIVE)],
        # Reading file by file used up the limit; the token then hides the broken archive.
        [(3, f"{ARCHIVE}\n{LIMITED}"), (0, "")],
    ],
)
def test_an_unusable_archive_fails_even_when_the_command_succeeds(tmp_path, monkeypatch, outcomes):
    runner, _ = make_runner(tmp_path, monkeypatch, outcomes)
    with pytest.raises(live_check.CheckFailed, match="archive could not be used"):
        runner.run("skills", "list")
    assert "HTTP 503" in runner.results[0].error


def test_the_environment_leaves_out_the_users_own(tmp_path, monkeypatch):
    for name in ("GITHUB_TOKEN", "OPENROUTER_API_KEY", "SKILL_TOOLS_HOME", "SKILL_TOOLS_CONFIG"):
        monkeypatch.setenv(name, "mine")
    runner = live_check.Runner(tmp_path / "skill-tools", tmp_path / "group", "main", None)
    environment = runner.environment()
    assert "mine" not in environment.values()
    assert Path(environment["HOME"]).is_relative_to(tmp_path)


def test_a_skill_with_a_unique_name_and_several_files_is_chosen():
    listing = "u/1\tsame\t3\nu/2\tsame\t3\nu/3\tsingle\t1\nu/4\tseveral\t2\n"
    assert live_check.choose_skill(listing) == "several"
    assert live_check.choose_skill("u/3\tsingle\t1\n") == "single"
    with pytest.raises(live_check.CheckFailed):
        live_check.choose_skill("")
