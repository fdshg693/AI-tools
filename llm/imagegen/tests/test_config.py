import pytest

from imagegen_core import config


def test_defaults(isolated):
    repo, _ = isolated
    s = config.load_settings()
    assert s.provider == "openai"
    assert s.openai_model == "gpt-image-2.5-flare"
    assert s.gemini_model == "gemini-nano-banana-2.1"
    assert s.quality == "medium"
    assert s.output_dir == repo.resolve() / "temp/imagegen"
    assert s.max_cost is None


def test_precedence_env_project_global(isolated, monkeypatch):
    repo, home = isolated
    (home / "config.toml").write_text('provider = "gemini"\nquality = "low"\n', encoding="utf-8")
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    (repo / ".imagegen.toml").write_text(
        'quality = "high"\noutput_dir = "imgs"\n', encoding="utf-8"
    )
    monkeypatch.chdir(sub)
    s = config.load_settings()
    assert s.provider == "gemini"  # global
    assert s.quality == "high"  # project beats global
    assert s.output_dir == repo.resolve() / "imgs"  # relative to the project file
    monkeypatch.setenv("IMAGEGEN_QUALITY", "max")
    assert config.load_settings().quality == "max"


def test_key_in_project_rejected(isolated):
    repo, _ = isolated
    (repo / ".imagegen.toml").write_text('openai_api_key = "sk"\n', encoding="utf-8")
    with pytest.raises(config.ConfigError, match="書けません"):
        config.load_settings()


def test_unknown_key_and_type(isolated):
    _, home = isolated
    (home / "config.toml").write_text('nope = "x"\n', encoding="utf-8")
    with pytest.raises(config.ConfigError, match="未知のキー"):
        config.load_settings()
    (home / "config.toml").write_text("max_cost = 1\n", encoding="utf-8")
    with pytest.raises(config.ConfigError, match="文字列"):
        config.load_settings()


def test_bad_provider_and_max_cost(isolated, monkeypatch):
    monkeypatch.setenv("IMAGEGEN_PROVIDER", "dalle")
    with pytest.raises(config.ConfigError, match="provider"):
        config.load_settings()
    monkeypatch.delenv("IMAGEGEN_PROVIDER")
    monkeypatch.setenv("IMAGEGEN_MAX_COST", "abc")
    with pytest.raises(config.ConfigError, match="max_cost"):
        config.load_settings()
    monkeypatch.setenv("IMAGEGEN_MAX_COST", "0.5")
    assert config.load_settings().max_cost == 0.5


def test_api_key_missing_message(isolated, monkeypatch):
    _, home = isolated
    s = config.load_settings()
    with pytest.raises(config.ConfigError) as err:
        config.api_key("gemini", s)
    msg = str(err.value)
    assert "GEMINI_API_KEY" in msg and "未設定" in msg
    assert str(home / "config.toml") in msg
    monkeypatch.setenv("GEMINI_API_KEY", "")
    with pytest.raises(config.ConfigError, match="空で設定"):
        config.api_key("gemini", config.load_settings())


def test_api_key_from_global(isolated):
    _, home = isolated
    (home / "config.toml").write_text('openai_api_key = "sk-test"\n', encoding="utf-8")
    assert config.api_key("openai", config.load_settings()) == "sk-test"


def test_describe_hides_secrets(isolated, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    text = "\n".join(config.describe())
    assert "sk-secret" not in text
    assert "(設定あり、値は表示しない)" in text
    assert "env:OPENAI_API_KEY" in text
