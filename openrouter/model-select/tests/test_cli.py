import pytest

import model_select.cli as cli
from model_select.cli import _build_record, load_floor

BASE_PRICING = {"prompt": "0.000001", "completion": "0.000002"}


def test_build_record_extracts_provider_from_id():
    model = {
        "id": "openai/gpt-5.5",
        "name": "GPT-5.5",
        "pricing": dict(BASE_PRICING),
        "benchmarks": {"artificial_analysis": {"intelligence_index": 71.5}},
    }
    record = _build_record(model)
    assert record["provider"] == "openai"
    assert record["id"] == "openai/gpt-5.5"
    assert record["intelligence_index"] == 71.5


def test_build_record_keeps_hyphenated_provider_slug():
    model = {
        "id": "z-ai/glm-5",
        "pricing": dict(BASE_PRICING),
        "benchmarks": {"artificial_analysis": {"intelligence_index": 60}},
    }
    assert _build_record(model)["provider"] == "z-ai"


def test_load_floor_uses_default_and_custom_value(tmp_path):
    path = tmp_path / "config.toml"
    assert load_floor(path) == 20
    path.write_text("intelligence_index_floor = 32.5\n")
    assert load_floor(path) == 32.5


@pytest.mark.parametrize("value", ["-1", "true", '"20"', "nan", "inf"])
def test_load_floor_rejects_invalid_values(tmp_path, value):
    path = tmp_path / "config.toml"
    path.write_text(f"intelligence_index_floor = {value}\n")
    with pytest.raises(ValueError, match="intelligence_index_floor"):
        load_floor(path)


def test_main_applies_configured_floor_to_fetch_and_report(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("intelligence_index_floor = 30\n")
    output = tmp_path / "report.html"
    requested = []
    monkeypatch.setattr(cli, "CONFIG_PATH", path)
    monkeypatch.setattr(cli, "OUTPUT_PATH", output)
    monkeypatch.setattr(cli, "fetch_models", lambda floor: requested.append(floor) or [])
    cli.main()
    assert requested == [30]
    assert 'id="threshold-input" min="30" step="any" value="30"' in output.read_text()
