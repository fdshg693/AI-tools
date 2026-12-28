import pytest

from azspeech_core import config


def test_missing_key_lists_every_place(isolated):
    _, home = isolated
    with pytest.raises(config.ConfigError) as exc:
        config.load_settings()
    msg = str(exc.value)
    assert "AZURE_SPEECH_KEY" in msg
    assert "未設定" in msg
    assert str(home / "config.toml") in msg
    assert "がありません" in msg
    assert ".azspeech.toml からは key を読みません" in msg


def test_global_config_and_default_output(isolated):
    repo, home = isolated
    (home / "config.toml").write_text('key = "k"\nregion = "SoutheastAsia"\n', encoding="utf-8")
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    s = config.load_settings(sub)
    assert s.key == "k"
    assert s.region == "southeastasia"
    assert s.endpoint is None
    assert s.output_dir == repo.resolve() / "temp" / "azspeech"


def test_env_wins_even_when_empty(isolated, monkeypatch):
    _, home = isolated
    (home / "config.toml").write_text('key = "k"\nregion = "r"\n', encoding="utf-8")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "")
    with pytest.raises(config.ConfigError) as exc:
        config.load_settings()
    assert "空で設定されている" in str(exc.value)


def test_project_config_rejects_key(isolated):
    repo, _ = isolated
    (repo / ".azspeech.toml").write_text('key = "secret"\n', encoding="utf-8")
    with pytest.raises(config.ConfigError, match="書けません"):
        config.load_settings()


def test_project_output_dir_relative_to_its_file(isolated, monkeypatch):
    repo, home = isolated
    (home / "config.toml").write_text(
        'key = "k"\nregion = "r"\noutput_dir = "global-out"\n', encoding="utf-8"
    )
    proj = repo / "proj"
    proj.mkdir()
    (proj / ".azspeech.toml").write_text(
        'output_dir = "audio"\nregion = "eastus"\n', encoding="utf-8"
    )
    inner = proj / "x"
    inner.mkdir()
    s = config.load_settings(inner)
    assert s.output_dir == proj.resolve() / "audio"
    assert s.region == "eastus"


def test_unknown_key_and_wrong_type(isolated):
    _, home = isolated
    path = home / "config.toml"
    path.write_text('kye = "k"\n', encoding="utf-8")
    with pytest.raises(config.ConfigError, match="未知のキー"):
        config.load_settings()
    path.write_text("region = 1\n", encoding="utf-8")
    with pytest.raises(config.ConfigError, match="文字列"):
        config.load_settings()


def test_non_utf8_config_names_the_file(isolated):
    _, home = isolated
    path = home / "config.toml"
    path.write_bytes('region = "東日本"\n'.encode("cp932"))
    with pytest.raises(config.ConfigError, match="を読めません") as exc:
        config.load_settings()
    assert str(path) in str(exc.value)


def test_describe_hides_key(isolated):
    _, home = isolated
    (home / "config.toml").write_text('key = "supersecret"\nregion = "r"\n', encoding="utf-8")
    text = "\n".join(config.describe())
    assert "supersecret" not in text
    assert "設定あり" in text
