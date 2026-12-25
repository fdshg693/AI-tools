from __future__ import annotations

import json
from pathlib import Path

import pytest

from textgraph.cli import main


@pytest.fixture
def linked_repo(git_repo: Path, write) -> Path:
    write(git_repo, "A.md", "See [b](B.md).\n")
    write(git_repo, "C.md", "See [b](./B.md).\n")
    write(git_repo, "B.md", "See [d](D.md) and [gone](./missing.md).\n")
    write(git_repo, "D.md", "leaf\n")
    write(git_repo, "docs/nested/deep.md", "nested\n")
    write(git_repo, "docs-extra.md", "extra\n")
    write(git_repo, "notes/unique-name.md", "unique\n")
    write(git_repo, "pkg/a/SKILL.md", "a\n")
    write(git_repo, "pkg/b/SKILL.md", "b\n")
    return git_repo


def test_impact_inbound_then_outbound_one_hop(
    linked_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert main(["--path", str(linked_repo), "impact", "B.md"]) == 0
    out = capsys.readouterr().out
    inbound_at = out.index("inbound")
    outbound_at = out.index("outbound")
    unresolved_at = out.index("unresolved")
    assert inbound_at < outbound_at < unresolved_at
    inbound = out[inbound_at:outbound_at]
    outbound = out[outbound_at:unresolved_at]
    unresolved = out[unresolved_at:]
    assert "A.md" in inbound
    assert "C.md" in inbound
    assert "D.md" in outbound
    assert "missing.md" in unresolved
    assert "See [b]" not in out
    capsys.readouterr()
    assert main(["--path", str(linked_repo), "impact", "D.md"]) == 0
    d_out = capsys.readouterr().out
    assert "B.md" in d_out
    assert "A.md" not in d_out


def test_impact_accepts_absolute_and_unique_basename(
    linked_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert main(["--path", str(linked_repo), "impact", str(linked_repo / "B.md")]) == 0
    assert "target: B.md" in capsys.readouterr().out
    assert main(["--path", str(linked_repo), "impact", "unique-name.md"]) == 0
    assert "target: notes/unique-name.md" in capsys.readouterr().out


def test_impact_ambiguous_basename_lists_candidates(
    linked_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert main(["--path", str(linked_repo), "impact", "SKILL.md"]) == 1
    err = capsys.readouterr().err
    assert "ambiguous" in err
    assert "pkg/a/SKILL.md" in err
    assert "pkg/b/SKILL.md" in err


def test_impact_json_arrays(linked_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert main(["--path", str(linked_repo), "impact", "B.md", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["target"] == "B.md"
    assert [row["source"] for row in payload["inbound"]] == ["A.md", "C.md"]
    assert payload["outbound"][0]["resolved"] == "D.md"
    assert payload["unresolved"][0]["raw"] == "./missing.md"
    assert "text" not in payload["inbound"][0]


def test_impact_unknown_path_fails(linked_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert main(["--path", str(linked_repo), "impact", "no-such.md"]) == 1
    assert "no such file" in capsys.readouterr().err


def test_impact_accepts_files_that_are_not_documents(
    linked_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(linked_repo, "src/tool.py", "# [x](../A.md)\n")
    write(linked_repo, "config.yaml", "a: 1\n")
    write(linked_repo, "docs/use.md", "[tool](../src/tool.py) [conf](../config.yaml)\n")
    for target in ("src/tool.py", "config.yaml"):
        capsys.readouterr()
        assert main(["--path", str(linked_repo), "impact", target, "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert [row["source"] for row in payload["inbound"]] == ["docs/use.md"]
        assert payload["outbound"] == []


def test_impact_rejects_a_directory(linked_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--path", str(linked_repo), "impact", "notes"]) == 1
    assert "not a file" in capsys.readouterr().err
