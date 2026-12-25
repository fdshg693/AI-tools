import json

import httpx
import pytest
from PIL import Image

import imagegen_cli
from imagegen_core import plan, providers
from imagegen_core.providers import ProviderError
from imagegen_core.providers.base import GeneratedImage, GenerationResult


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


def test_generate_writes_preview_and_token_estimates(mock_api, capsys):
    repo, _ = mock_api
    code, out, err = run(capsys, "generate", "hills", "--size", "1536x1024", "-o", "h.png")
    assert code == 0, err
    rec = json.loads(out)
    # the mock returns size/16 -> 96x64
    assert (rec["width"], rec["height"]) == (96, 64)
    assert rec["tokens_estimate"] == 4 * 3 and rec["token_tier"] == "high"
    assert rec["preview"] == str((repo / "h.preview.jpg").resolve())
    assert rec["preview_tokens_estimate"] == 12  # never upscaled
    assert "read_warnings" not in rec
    sidecar = json.loads((repo / "h.json").read_text(encoding="utf-8"))
    assert sidecar["preview"] == rec["preview"] and sidecar["options"]["fit"] == "none"
    # rerun without --force is refused because of the preview / image
    code, _, err = run(capsys, "generate", "hills", "-o", "h.png")
    assert code == 1 and "--force" in err


def test_generate_no_preview_and_standard_tier(mock_api, capsys):
    repo, _ = mock_api
    code, out, _ = run(
        capsys, "generate", "x", "-o", "n.png", "--no-preview", "--token-tier", "standard"
    )
    rec = json.loads(out)
    assert code == 0 and "preview" not in rec and rec["token_tier"] == "standard"
    assert not (repo / "n.preview.jpg").exists()


def test_generate_gemini_fit_crop(mock_api, capsys):
    repo, _ = mock_api
    code, out, err = run(
        capsys,
        "generate",
        "fox",
        "--model",
        "gemini-nano-banana-2.1",
        "--size",
        "160x90",
        "--fit",
        "crop",
        "-o",
        "g.jpg",
    )
    assert code == 0, err
    rec = json.loads(out)
    assert (rec["width"], rec["height"]) == (160, 90)
    assert "--fit crop" in err
    with Image.open(repo / "g.jpg") as img:
        assert img.size == (160, 90)


def test_fit_usage_errors(mock_api, capsys):
    code, _, err = run(capsys, "generate", "x", "--fit", "pad")
    assert code == 2 and "--size" in err
    code, _, err = run(capsys, "generate", "x", "--pad-color", "red", "--size", "1024x1024")
    assert code == 2 and "--fit pad" in err
    code, _, err = run(
        capsys,
        "generate",
        "x",
        "--fit",
        "pad",
        "--pad-color",
        "transparent",
        "--size",
        "1024x1024",
        "-o",
        "a.jpg",
    )
    assert code == 2 and "透明" in err


def test_dry_run_reports_tokens(isolated, capsys):
    code, out, err = run(capsys, "generate", "x", "--dry-run", "--size", "3840x2160", "-o", "d.png")
    assert code == 0, err
    rec = json.loads(out)
    assert rec["tokens_estimate"] == 4784 and rec["read_size"] == "2576x1449"
    assert rec["preview_tokens_estimate"] == 448
    assert any("3000px" in w for w in rec["read_warnings"])


@pytest.fixture
def fake_client(isolated, monkeypatch, make_image):
    """A provider client that records how ``generate`` drives it."""
    repo, home = isolated
    (home / "config.toml").write_text(
        'openai_api_key = "sk-o"\ngemini_api_key = "g-k"\n', encoding="utf-8"
    )
    state = {"events": [], "made": [], "cost": 0.5, "basis": "usage", "error": None}

    class Client:
        def generate(self, request):
            state["events"].append("generate")
            state["request"] = request
            if state["error"]:
                raise state["error"]
            image = GeneratedImage(make_image("PNG", (64, 36)), "image/png")
            return GenerationResult([image] * request.n, state["cost"], state["basis"], [], {})

        def close(self):
            state["events"].append("close")

    def make(provider, **kw):
        state["made"].append((provider, kw))
        return Client()

    def version():
        state["events"].append("version")
        return "9.9.9"

    monkeypatch.setattr(imagegen_cli, "make_provider", make)
    monkeypatch.setattr(imagegen_cli, "tool_version", version)
    return repo, state


def estimate(provider="openai", model="gpt-image-2.5-flare", **kw):
    options = plan.Options(prompt="x", provider=provider, model=model, format="png", **kw)
    return plan.build_plan(options).estimate_usd


@pytest.mark.parametrize(("basis", "label"), [("usage", "応答の使用量"), ("table", "寸法ごとの表")])
def test_generate_reports_cost_basis(fake_client, capsys, basis, label):
    _, state = fake_client
    state["basis"] = basis
    code, _, err = run(capsys, "generate", "x", "-o", "a.png")
    assert code == 0, err
    assert err.splitlines()[-1] == f"imagegen: 費用の概算 $0.5000（{label}から計算）"


@pytest.mark.parametrize(("cost", "shown"), [(None, False), (0.0, True)])
def test_generate_cost_line_only_when_cost_known(fake_client, capsys, cost, shown):
    _, state = fake_client
    state["cost"] = cost
    code, out, err = run(capsys, "generate", "x", "-o", "a.png")
    assert code == 0, err
    assert json.loads(out)["cost_usd"] == cost
    assert ("費用の概算" in err) is shown


def test_generate_client_lifecycle(fake_client, capsys):
    repo, state = fake_client
    code, out, err = run(capsys, "generate", "x", "-o", "a.png", "--timeout", "12")
    assert code == 0, err
    # user_agent asks for the version first, the sidecar asks again after close
    assert state["events"] == ["version", "generate", "close", "version"]
    ((provider, kw),) = state["made"]
    assert provider == "openai"
    assert kw["api_key"] == "sk-o"
    assert kw["user_agent"] == "imagegen/9.9.9"
    assert kw["timeout"] == 12
    assert kw["on_retry"] is imagegen_cli.eprint
    sidecar = json.loads((repo / "a.json").read_text(encoding="utf-8"))
    assert sidecar["imagegen_version"] == "9.9.9"
    assert json.loads(out)["sidecar"] == str((repo / "a.json").resolve())


def test_generate_closes_client_on_error(fake_client, capsys):
    repo, state = fake_client
    state["error"] = ProviderError("boom")
    code, out, err = run(capsys, "generate", "x", "-o", "a.png")
    assert code == 1 and out == "" and "boom" in err
    assert state["events"] == ["version", "generate", "close"]
    assert not (repo / "a.png").exists()


def test_generate_human_output(fake_client, capsys):
    repo, _ = fake_client
    code, out, err = run(capsys, "generate", "x", "-o", "a.png", "--human", "--no-preview")
    assert code == 0, err
    assert out.startswith(f"{(repo / 'a.png').resolve()}  64x36  ")


def test_generate_sidecar_options_openai_aspect(fake_client, capsys, make_image):
    repo, state = fake_client
    (repo / "ref.png").write_bytes(make_image("PNG", (64, 36)))
    (repo / "mask.png").write_bytes(make_image("PNG", (64, 36), "RGBA"))
    code, _, err = run(
        capsys,
        "generate",
        "x",
        "--aspect",
        "16:9",
        "--resolution",
        "1k",
        "--ref",
        "ref.png",
        "--mask",
        "mask.png",
        "--background",
        "opaque",
        "--param",
        "moderation=low",
        "-o",
        "a.webp",
        "--compression",
        "80",
    )
    assert code == 0, err
    assert "参照画像 1 枚で編集・1 枚生成します" in err
    assert len(state["request"].refs) == 1 and state["request"].mask is not None
    options = json.loads((repo / "a.json").read_text(encoding="utf-8"))["options"]
    assert list(options.items()) == [
        ("quality", "medium"),
        ("size", None),
        ("aspect", "16:9"),
        ("resolution", "1k"),
        ("background", "opaque"),
        ("compression", 80),
        ("fit", "none"),
        ("pad_color", None),
        ("n", 1),
        ("params", {"moderation": "low"}),
        ("refs", [str((repo / "ref.png").resolve())]),
        ("mask", str((repo / "mask.png").resolve())),
        ("index", 1),
    ]


def test_generate_sidecar_options_gemini_defaults(fake_client, capsys):
    repo, _ = fake_client
    code, _, err = run(capsys, "generate", "x", "--provider", "gemini", "-o", "a.png")
    assert code == 0, err
    options = json.loads((repo / "a.json").read_text(encoding="utf-8"))["options"]
    assert options["aspect"] == "1:1"
    assert options["resolution"] == "1K"
    assert options["quality"] is None
    assert options["refs"] == [] and options["mask"] is None


@pytest.mark.parametrize(
    ("extra", "line"),
    [
        ([], "160x90 に合わせるなら --fit crop（中央で切る）か --fit pad（余白）を付けます"),
        (["--fit", "crop"], "生成後に --fit crop で 160x90 に合わせます"),
    ],
)
def test_generate_fit_notice_order(isolated, capsys, extra, line):
    code, _, err = run(
        capsys,
        "generate",
        "x",
        "--provider",
        "gemini",
        "--size",
        "160x90",
        "--dry-run",
        "-o",
        "a.png",
        *extra,
    )
    assert code == 0, err
    lines = err.splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("imagegen: Gemini は 160x90 を直接作れないため")
    assert lines[1] == f"imagegen: {line}"
    assert lines[2].startswith("imagegen: gemini/gemini-nano-banana-2.1 で 1 枚生成します（")


def test_generate_max_cost_boundary(isolated, capsys):
    exact = estimate(n=2)
    argv = ["generate", "x", "-n", "2", "--dry-run", "-o", "a.png", "--max-cost"]
    code, out, err = run(capsys, *argv, repr(exact))
    assert code == 0, err
    assert len(out.splitlines()) == 2
    assert "2 枚生成します" in err and f"見込み ${exact:.3f}）" in err
    code, out, err = run(capsys, *argv, repr(exact * 0.999))
    assert code == 1 and out == ""
    assert err.index("2 枚生成します") < err.index("上限")


def test_generate_max_cost_from_settings_and_override(isolated, capsys, monkeypatch):
    monkeypatch.setenv("IMAGEGEN_MAX_COST", "0")
    code, _, err = run(capsys, "generate", "x", "--dry-run", "-o", "a.png")
    assert code == 1 and "上限 $0.000" in err
    code, _, err = run(capsys, "generate", "x", "--dry-run", "-o", "a.png", "--max-cost", "100")
    assert code == 0, err


def test_generate_dry_run_human_preview_and_tier(isolated, capsys, monkeypatch):
    monkeypatch.setenv("IMAGEGEN_TOKEN_TIER", "standard")
    base = ["generate", "x", "--dry-run", "--human", "--size", "3840x2160", "-o", "a.png"]
    code, out, err = run(capsys, *base)
    assert code == 0, err
    default = json.loads(out)
    assert default["token_tier"] == "standard" and default["dry_run"] is True
    code, out, _ = run(capsys, *base, "--preview-size", "16", "--token-tier", "high")
    small = json.loads(out)
    assert code == 0 and small["token_tier"] == "high"
    assert small["preview_tokens_estimate"] == 1
    code, out, _ = run(capsys, *base, "--no-preview")
    assert code == 0 and "preview_tokens_estimate" not in json.loads(out)
    code, _, err = run(capsys, *base, "--preview-size", "15")
    assert code == 2 and "--preview-size は 16 以上" in err


def test_generate_overwrite_check_respects_no_sidecar_and_no_preview(fake_client, capsys):
    repo, _ = fake_client
    (repo / "a.json").write_text("old", encoding="utf-8")
    (repo / "a.preview.jpg").write_bytes(b"old")
    code, out, err = run(capsys, "generate", "x", "-o", "a.png", "--no-sidecar", "--no-preview")
    assert code == 0, err
    assert "sidecar" not in json.loads(out)
    assert (repo / "a.json").read_text(encoding="utf-8") == "old"
    assert (repo / "a.preview.jpg").read_bytes() == b"old"


def test_inspect(isolated, capsys, make_image):
    repo, _ = isolated
    (repo / "big.png").write_bytes(make_image("PNG", (3840, 2160)))
    (repo / "logo.svg").write_text("<svg/>", encoding="utf-8")
    code, out, err = run(capsys, "inspect", "big.png", "logo.svg", "--preview")
    assert code == 0, err
    big, svg = (json.loads(line) for line in out.strip().splitlines())
    assert big["tokens_estimate"] == 4784 and big["format"] == "png"
    assert big["preview_size"] == "768x432" and big["preview_tokens_estimate"] == 448
    assert (repo / "big.preview.jpg").is_file()
    assert "SVG" in svg["read_warnings"][0]
    # preview exists now: refused per file without --force, exit 1
    code, out, _ = run(capsys, "inspect", "big.png", "--preview")
    assert code == 1 and "--force" in json.loads(out)["error"]
    code, out, _ = run(capsys, "inspect", "big.png", "--preview", "--force", "--human")
    assert code == 0 and "preview:" in out and "注意:" in out


def test_inspect_missing_and_broken(isolated, capsys):
    repo, _ = isolated
    (repo / "bad.png").write_bytes(b"not an image")
    code, out, _ = run(capsys, "inspect", "nope.png", "bad.png")
    a, b = (json.loads(line) for line in out.strip().splitlines())
    assert code == 1 and "ありません" in a["error"] and "読めません" in b["error"]
