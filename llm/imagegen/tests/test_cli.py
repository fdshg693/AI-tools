import json

import httpx
import pytest
from PIL import Image

import imagegen_cli
from imagegen_core import providers


@pytest.fixture
def mock_api(isolated, monkeypatch, make_image, b64):
    """Keys in the global config and a mocked HTTP transport for both providers."""
    repo, home = isolated
    (home / "config.toml").write_text(
        'openai_api_key = "sk-o"\ngemini_api_key = "g-k"\n', encoding="utf-8"
    )
    requests = []

    def handler(request):
        requests.append(request)
        body = json.loads(request.content)
        if request.url.path.endswith("/images/generations"):
            w, h = (int(x) for x in body["size"].split("x"))
            data = make_image(body["output_format"].upper(), (w // 16, h // 16))
            return httpx.Response(
                200,
                json={
                    "data": [{"b64_json": b64(data)} for _ in range(body["n"])],
                    "output_format": body["output_format"],
                    "usage": {"input_tokens": 5, "output_tokens": 400},
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "image", "data": b64(make_image("JPEG", (86, 48)))}],
                    }
                ],
                "usage": {"output_tokens_by_modality": [{"modality": "image", "tokens": 1120}]},
            },
        )

    real = providers.make_provider

    def fake(provider, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(provider, **kw)

    monkeypatch.setattr(imagegen_cli, "make_provider", fake)
    return repo, requests


def run(capsys, *argv):
    code = imagegen_cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_version(capsys):
    code, out, err = run(capsys, "--version")
    assert code == 0 and out.startswith("imagegen ") and out.count("\n") == 1 and err == ""


def test_ai_help(capsys):
    code, out, _ = run(capsys, "--ai-help")
    assert code == 0 and "## imagegen generate" in out and "エージェント向け" in out


def test_models(capsys):
    code, out, _ = run(capsys, "models", "--json")
    rows = json.loads(out)
    assert {r["id"] for r in rows} >= {"gpt-image-2.5-flare", "gemini-nano-banana-2.1"}
    code, out, _ = run(capsys, "models", "--provider", "gemini")
    assert code == 0 and "gpt-image" not in out


def test_generate_openai_writes_image_and_sidecar(mock_api, capsys):
    repo, requests = mock_api
    code, out, err = run(capsys, "generate", "A red fox, flat style", "-o", "slides/fox.webp")
    assert code == 0, err
    record = json.loads(out.strip())
    assert record["path"] == str((repo / "slides/fox.webp").resolve())
    assert record["format"] == "webp"
    assert record["model"] == "gpt-image-2.5-flare"
    assert record["cost_usd"] == pytest.approx((5 * 5 + 400 * 30) / 1e6, abs=1e-5)
    with Image.open(record["path"]) as img:
        assert img.format == "WEBP"
        assert (record["width"], record["height"]) == img.size
    sidecar = json.loads((repo / "slides/fox.json").read_text(encoding="utf-8"))
    assert sidecar["prompt"] == "A red fox, flat style"
    assert sidecar["request"]["quality"] == "medium"
    assert "見込み" in err
    body = json.loads(requests[0].content)
    assert body["output_format"] == "webp"


def test_generate_refuses_overwrite_then_force(mock_api, capsys):
    repo, _ = mock_api
    (repo / "x.png").write_bytes(b"old")
    code, _, err = run(capsys, "generate", "cat", "-o", "x.png")
    assert code == 1 and "--force" in err
    code, _, _ = run(capsys, "generate", "cat", "-o", "x.png", "--force")
    assert code == 0 and (repo / "x.png").read_bytes() != b"old"


def test_generate_default_path_and_n(mock_api, capsys):
    repo, requests = mock_api
    code, out, err = run(capsys, "generate", "Blue sky over hills", "-n", "2", "--quality", "low")
    assert code == 0, err
    lines = [json.loads(line) for line in out.strip().splitlines()]
    assert len(lines) == 2
    for i, rec in enumerate(lines, start=1):
        assert rec["path"].startswith(str((repo / "temp/imagegen").resolve()))
        assert rec["path"].endswith(f"-{i}.png")
        assert "blue-sky-over-hills" in rec["path"]
    assert len(requests) == 1  # OpenAI takes n in one call


def test_generate_gemini_converts_and_reports(mock_api, capsys):
    repo, requests = mock_api
    code, out, err = run(
        capsys,
        "generate",
        "fox",
        "--model",
        "gemini-nano-banana-2.1",
        "--size",
        "1920x1080",
        "-o",
        "g.png",
    )
    assert code == 0, err
    rec = json.loads(out)
    assert rec["provider"] == "gemini" and rec["requested_size"] == "1920x1080"
    assert "16:9" in err and "2K" in err
    with Image.open(repo / "g.png") as img:
        assert img.format == "PNG"
    body = json.loads(requests[0].content)
    assert body["response_format"]["image_size"] == "2K"


def test_usage_errors(mock_api, capsys):
    code, _, err = run(
        capsys, "generate", "x", "--provider", "gemini", "--background", "transparent"
    )
    assert code == 2 and "透過" in err
    code, _, err = run(capsys, "generate", "x", "-o", "a.png", "--format", "jpeg")
    assert code == 2
    code, _, err = run(capsys, "generate", "x", "--model", "dall-e-9")
    assert code == 2 and "未知のモデル" in err
    code, _, err = run(capsys, "generate", "x", "--model", "gpt-image-2", "--provider", "gemini")
    assert code == 2


def test_max_cost_blocks_before_call(mock_api, capsys):
    _, requests = mock_api
    code, _, err = run(capsys, "generate", "x", "--quality", "max", "--max-cost", "0.01")
    assert code == 1 and "上限" in err
    assert requests == []


def test_dry_run_needs_no_key(isolated, capsys):
    code, out, err = run(capsys, "generate", "x", "--dry-run", "-o", "d.png")
    assert code == 0, err
    assert json.loads(out)["dry_run"] is True


def test_missing_key(isolated, capsys):
    code, _, err = run(capsys, "generate", "x", "-o", "d.png")
    assert code == 1 and "OPENAI_API_KEY" in err
