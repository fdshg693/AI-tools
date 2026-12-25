import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

import imagegen_cli
from imagegen_core import batch, providers

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "batch.example.yaml"


@pytest.fixture
def api(isolated, monkeypatch, make_image, b64):
    """Keys in the global config; both providers mocked (JSON and multipart)."""
    repo, home = isolated
    (home / "config.toml").write_text(
        'openai_api_key = "sk-o"\ngemini_api_key = "g-k"\n', encoding="utf-8"
    )
    calls = []

    def handler(request):
        path = request.url.path
        if path.endswith("/images/generations"):
            body = json.loads(request.content)
            calls.append(("generations", body["prompt"]))
            fmt = body["output_format"]
        elif path.endswith("/images/edits"):
            calls.append(("edits", request.content))
            fmt = "png"
        else:
            body = json.loads(request.content)
            calls.append(("gemini", body))
            return httpx.Response(
                200,
                json={
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {"type": "image", "data": b64(make_image("JPEG", (86, 48)))}
                            ],
                        }
                    ]
                },
            )
        if "FAIL" in str(calls[-1][1]):
            return httpx.Response(400, json={"error": "bad prompt"})
        return httpx.Response(
            200,
            json={
                "data": [{"b64_json": b64(make_image(fmt.upper(), (80, 45)))}],
                "output_format": fmt,
                "usage": {"input_tokens": 5, "output_tokens": 400},
            },
        )

    real = providers.make_provider

    def fake(provider, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(provider, **kw)

    monkeypatch.setattr(imagegen_cli, "make_provider", fake)
    return repo, calls


def run(capsys, *argv):
    code = imagegen_cli.main(list(argv))
    out, err = capsys.readouterr()
    lines = [json.loads(line) for line in out.strip().splitlines() if line.startswith("{")]
    return code, lines, err


SPEC = """\
style: Flat vector, navy and coral, no text
style_ref: cover
defaults:
  aspect: "16:9"
  quality: low
images:
  - id: cover
    prompt: A lighthouse
    out: img/cover.png
  - id: boat
    prompt: A boat in fog
    out: img/boat.jpg
  - id: icon
    prompt: An icon
    out: img/icon.png
    size: 1024x1024
    aspect: null
    background: transparent
    style_ref: false
"""


def write_spec(repo, text=SPEC, name="deck/spec.yaml"):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_example_spec_parses():
    spec = batch.load_spec(EXAMPLE)
    assert spec.style_ref == "cover" and len(spec.entries) == 5
    icon = spec.get("icon-beam")
    assert icon.options["aspect"] is None and not icon.use_style_ref
    assert spec.get("team").prompt.startswith("Flat vector illustration")


@pytest.mark.parametrize(
    "text, message",
    [
        ("images: []", "images"),
        ("images:\n  - prompt: x\n    out: a.png", "id"),
        ("images:\n  - id: a\n    out: a.png", "prompt"),
        ("images:\n  - id: a\n    prompt: x", "out"),
        ("images:\n  - id: a\n    prompt: x\n    out: a.png\n    colour: red", "知らないキー"),
        ("images:\n  - {id: a, prompt: x, out: a.png}\n  - {id: a, prompt: y, out: b.png}", "重複"),
        ("images:\n  - {id: a, prompt: x, out: a.png}\n  - {id: b, prompt: y, out: a.png}", "同じ"),
        ("style_ref: z\nimages:\n  - {id: a, prompt: x, out: a.png}", "style_ref"),
        ("images:\n  - {id: a, prompt: x, out: a.gif}", "拡張子"),
        ("bad: [", "YAML"),
    ],
)
def test_spec_errors(isolated, capsys, text, message):
    repo, _ = isolated
    code, _, err = run(capsys, "batch", str(write_spec(repo, text)), "--dry-run")
    assert code == 2 and message in err


def test_dry_run_totals_and_needs_no_key(isolated, capsys):
    repo, _ = isolated
    code, lines, err = run(capsys, "batch", str(write_spec(repo)), "--dry-run")
    assert code == 0, err
    *images, total = lines
    assert [r["id"] for r in images] == ["cover", "boat", "icon"]
    assert all(r["status"] == "planned" for r in images)
    assert images[0]["path"] == str((repo / "deck/img/cover.png").resolve())
    boat = images[1]
    assert boat["refs"] == [images[0]["path"]]  # the style reference
    assert images[2]["refs"] == []
    # boat pays the reference input on top of the output estimate
    assert boat["estimate_usd"] > images[0]["estimate_usd"]
    assert total["summary"] and total["planned"] == 3
    assert total["estimate_usd"] == pytest.approx(sum(r["estimate_usd"] for r in images), abs=1e-4)
    assert total["preview_tokens_estimate_total"] == sum(
        r["preview_tokens_estimate"] for r in images
    )


def test_generate_skip_only_and_force(api, capsys):
    repo, calls = api
    spec = write_spec(repo)
    code, lines, err = run(capsys, "batch", str(spec))
    assert code == 0, err
    *images, total = lines
    assert {r["id"]: r["status"] for r in images} == {
        "cover": "generated",
        "boat": "generated",
        "icon": "generated",
    }
    assert total["generated"] == 3 and total["cost_usd"] > 0
    kinds = [c[0] for c in calls]
    assert kinds[0] == "generations" and "edits" in kinds  # cover first, boat edits from it
    assert calls[0][1].startswith("Flat vector, navy and coral, no text\n\nA lighthouse")
    sidecar = json.loads((repo / "deck/img/boat.json").read_text(encoding="utf-8"))
    assert sidecar["batch"]["id"] == "boat" and sidecar["options"]["refs"]
    assert (repo / "deck/img/boat.preview.jpg").is_file()

    calls.clear()
    code, lines, _ = run(capsys, "batch", str(spec))
    assert code == 0 and calls == []
    assert all(r["status"] == "skipped" for r in lines[:-1])
    assert lines[0]["tokens_estimate"] > 0 and lines[0]["reason"] == "up-to-date"

    code, lines, _ = run(capsys, "batch", str(spec), "--only", "icon")
    assert code == 0 and len(calls) == 1
    assert {r["id"]: r["status"] for r in lines[:-1]}["icon"] == "generated"

    # changing the cover prompt regenerates cover and its dependants, not the icon
    calls.clear()
    spec.write_text(SPEC.replace("A lighthouse", "A lighthouse at night"), encoding="utf-8")
    code, lines, _ = run(capsys, "batch", str(spec))
    status = {r["id"]: r["status"] for r in lines[:-1]}
    assert status == {"cover": "generated", "boat": "generated", "icon": "skipped"}

    calls.clear()
    code, lines, _ = run(capsys, "batch", str(spec), "--force")
    assert len(calls) == 3


def test_refuses_foreign_file(api, capsys):
    repo, calls = api
    spec = write_spec(repo)
    (repo / "deck/img").mkdir(parents=True)
    (repo / "deck/img/cover.png").write_bytes(b"mine")
    code, _, err = run(capsys, "batch", str(spec))
    assert code == 1 and "--force" in err and calls == []


def test_max_cost_blocks_whole_batch(api, capsys):
    repo, calls = api
    code, _, err = run(capsys, "batch", str(write_spec(repo)), "--max-cost", "0.001")
    assert code == 1 and "上限" in err and calls == []


def test_failure_is_per_image_and_dependants_skip(api, capsys):
    repo, calls = api
    text = SPEC.replace("A lighthouse", "FAIL lighthouse")
    code, lines, err = run(capsys, "batch", str(write_spec(repo, text)))
    assert code == 1
    status = {r["id"]: r["status"] for r in lines[:-1]}
    assert status == {"cover": "failed", "boat": "failed", "icon": "generated"}
    boat = next(r for r in lines if r.get("id") == "boat")
    assert "style_ref" in boat["error"]
    assert lines[-1]["failed"] == 2


@pytest.mark.parametrize("value, expected", [(0, 2), (1, 0), (8, 0), (9, 2)])
def test_concurrency_bounds(isolated, capsys, value, expected):
    repo, _ = isolated
    spec = str(write_spec(repo))
    code, lines, err = run(capsys, "batch", spec, "--dry-run", "--concurrency", str(value))
    assert code == expected
    if expected == 2:
        assert lines == [] and "--concurrency は 1〜8 にしてください" in err
    else:
        assert len(lines) == 4


@pytest.mark.parametrize("value, expected", [(15, 2), (16, 0)])
def test_batch_preview_size_bounds(isolated, capsys, value, expected):
    repo, _ = isolated
    spec = str(write_spec(repo))
    code, lines, err = run(capsys, "batch", spec, "--dry-run", "--preview-size", str(value))
    assert code == expected
    if expected == 2:
        assert lines == [] and "--preview-size は 16 以上にしてください" in err
    else:
        assert len(lines) == 4


def test_plan_notes_are_printed_with_id(isolated, capsys):
    repo, _ = isolated
    text = "images:\n  - {id: hero, prompt: x, out: a.webp, model: gemini-nano-banana-2.1}\n"
    code, _, err = run(capsys, "batch", str(write_spec(repo, text)), "--dry-run")
    assert code == 0, err
    note = "hero: Gemini は WebP を返せないため、受け取った画像を WebP に変換して書き出します"
    assert f"imagegen: {note}" in err.splitlines()
    assert "1 枚中 1 枚を生成し 0 枚をスキップします（見込み $" in err


def fix_estimates(monkeypatch, value):
    real = batch.plan_spec

    def fake(spec, rs):
        planned = real(spec, rs)
        for item in planned:
            if item.action == "generate":
                item.estimate_usd = value
        return planned

    monkeypatch.setattr(batch, "plan_spec", fake)


def test_dry_run_rounds_estimate_to_five_places(isolated, capsys, monkeypatch):
    repo, _ = isolated
    fix_estimates(monkeypatch, 0.123456789)
    code, lines, err = run(capsys, "batch", str(write_spec(repo)), "--dry-run")
    assert code == 0, err
    assert [r["estimate_usd"] for r in lines[:-1]] == [0.12346] * 3
    assert lines[-1]["estimate_usd"] == 0.37037


@pytest.mark.parametrize("limit, expected", [("0.75", 0), ("0.7499", 1)])
def test_max_cost_boundary_applies_to_dry_run(isolated, capsys, monkeypatch, limit, expected):
    repo, _ = isolated
    fix_estimates(monkeypatch, 0.25)
    spec = str(write_spec(repo))
    code, lines, err = run(capsys, "batch", spec, "--dry-run", "--max-cost", limit)
    assert code == expected
    if expected:
        assert lines == [] and "見込み費用の合計 $0.750 が上限 $0.750 を超える" in err
    else:
        assert len(lines) == 4


def test_dry_run_record_shape_and_skips(isolated, capsys, monkeypatch):
    repo, _ = isolated

    def forbidden(*args, **kwargs):
        raise AssertionError("dry-run must not generate")

    monkeypatch.setattr(imagegen_cli, "make_provider", forbidden)
    monkeypatch.setattr(batch, "execute", forbidden)
    monkeypatch.setattr(imagegen_cli, "tool_version", forbidden)
    spec = str(write_spec(repo))
    code, lines, err = run(capsys, "batch", spec, "--dry-run", "--only", "boat")
    assert code == 0, err
    cover, boat, icon, total = lines
    cover_path = str((repo / "deck/img/cover.png").resolve())
    assert list(cover.items()) == [
        ("id", "cover"),
        ("status", "skipped"),
        ("reason", "--only の対象外（未生成）"),
        ("path", cover_path),
    ]
    assert icon["status"] == "skipped"
    keys = list(boat)
    assert keys[:7] == ["id", "status", "reason", "path", "dry_run", "width", "height"]
    assert keys[-4:] == ["provider", "model", "estimate_usd", "refs"]
    assert (boat["status"], boat["reason"], boat["provider"]) == ("planned", "--only", "openai")
    assert boat["refs"] == [cover_path]
    assert "preview_tokens_estimate" in boat
    assert (total["images"], total["planned"], total["skipped"]) == (3, 1, 2)

    code, lines, err = run(capsys, "batch", spec, "--dry-run", "--no-preview")
    assert code == 0, err
    assert all("preview_tokens_estimate" not in r for r in lines[:-1])
    assert lines[0]["reason"] == "new"


def test_dry_run_flushes_each_line(isolated, monkeypatch):
    repo, _ = isolated

    class Stdout(io.StringIO):
        def __init__(self):
            super().__init__()
            self.flushed = []

        def flush(self):
            self.flushed.append(self.getvalue().count("\n"))

    out = Stdout()
    spec = str(write_spec(repo))
    monkeypatch.setattr("sys.stdout", out)
    assert imagegen_cli.main(["batch", spec, "--dry-run"]) == 0
    assert out.flushed[:4] == [1, 2, 3, 4]


def test_dry_run_emits_each_record_before_building_the_next(isolated, capsys, monkeypatch):
    repo, _ = isolated
    real = imagegen_cli.runner.dry_run_records

    def fail_on_boat(job):
        if job.paths[0].name == "boat.jpg":
            raise OSError("boom")
        return real(job)

    monkeypatch.setattr(imagegen_cli.runner, "dry_run_records", fail_on_boat)
    code, lines, err = run(capsys, "batch", str(write_spec(repo)), "--dry-run")
    assert code == 1 and "boom" in err
    assert [r["id"] for r in lines] == ["cover"]


def test_dry_run_human_output(isolated, capsys, monkeypatch):
    repo, _ = isolated
    fix_estimates(monkeypatch, 0.25)
    spec = str(write_spec(repo))
    assert imagegen_cli.main(["batch", spec, "--dry-run", "--human"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"[cover] planned  {(repo / 'deck/img/cover.png').resolve()}")
    assert out[-1].startswith(
        "合計: 3 枚（生成 0・スキップ 0・失敗 0・予定 3）  見込み $0.7500  縮小版の合計 ≈"
    )


def test_mask_on_gemini_is_usage_error(isolated, capsys):
    repo, _ = isolated
    (repo / "deck").mkdir()
    Image.new("RGB", (8, 8)).save(repo / "deck/src.png")
    text = (
        "images:\n  - id: a\n    prompt: x\n    out: a.png\n"
        "    model: gemini-nano-banana-2.1\n    refs: src.png\n    mask: src.png\n"
    )
    code, _, err = run(capsys, "batch", str(write_spec(repo, text)), "--dry-run")
    assert code == 2 and "マスク" in err


def test_generate_with_ref_uses_edits(api, capsys):
    repo, calls = api
    Image.new("RGB", (64, 64)).save(repo / "src.png")
    code, out, err = run(capsys, "generate", "night version", "--ref", "src.png", "-o", "e.png")
    assert code == 0, err
    assert calls[0][0] == "edits"
    assert "参照画像 1 枚" in err
    sidecar = json.loads((repo / "e.json").read_text(encoding="utf-8"))
    assert sidecar["options"]["refs"] == [str((repo / "src.png").resolve())]
    assert sidecar["request"]["endpoint"] == "images/edits"


def test_generate_mask_on_gemini_errors(api, capsys):
    repo, calls = api
    Image.new("RGB", (64, 64)).save(repo / "src.png")
    code, _, err = run(
        capsys,
        "generate",
        "x",
        "--model",
        "gemini-nano-banana-2.1",
        "--ref",
        "src.png",
        "--mask",
        "src.png",
    )
    assert code == 2 and "プロンプト" in err and calls == []
