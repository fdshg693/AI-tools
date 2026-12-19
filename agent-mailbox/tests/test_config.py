import os
import stat

import pytest

from agent_mailbox import config

TOKEN = "mac." + "A" * 43
SETTINGS = config.Settings(device="mac", url="https://d1.example.net", token=TOKEN)


def test_written_file_is_read_back_and_private():
    path = config.write(SETTINGS)
    assert path == config.config_path()
    assert config.load() == SETTINGS
    assert [item.name for item in path.parent.iterdir()] == ["config.toml"]
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert not config.exposed(path)
        path.chmod(0o644)
        assert config.exposed(path)


def test_token_is_not_in_the_repr():
    assert TOKEN not in repr(SETTINGS)


def test_config_home_order(tmp_path, monkeypatch):
    assert config.config_path() == tmp_path / "home/.config/agent-mailbox/config.toml"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert config.config_path() == tmp_path / "xdg/agent-mailbox/config.toml"
    monkeypatch.setenv("AGENT_MAILBOX_CONFIG_HOME", str(tmp_path / "own"))
    assert config.config_path() == tmp_path / "own/config.toml"


@pytest.mark.parametrize("key", ["url", "token"])
@pytest.mark.parametrize("value", ["https://evil.example.com", ""])
def test_half_of_the_pair_from_the_environment_is_refused(monkeypatch, key, value):
    config.write(SETTINGS)
    monkeypatch.setenv(config.KEYS[key], value)
    with pytest.raises(config.ConfigError, match="同じ出どころ"):
        config.load()


def test_the_whole_pair_from_the_environment_wins(monkeypatch):
    config.write(SETTINGS)
    other = "mac." + "B" * 43
    monkeypatch.setenv("AGENT_MAILBOX_URL", "https://other.example.com/")
    monkeypatch.setenv("AGENT_MAILBOX_TOKEN", other)
    assert config.load() == config.Settings("mac", "https://other.example.com", other)


def test_missing_device_is_explained_and_not_guessed():
    path = config.config_path()
    path.parent.mkdir(parents=True)
    path.write_text(f'url = "{SETTINGS.url}"\ntoken = "{TOKEN}"\n', encoding="utf-8")
    with pytest.raises(config.ConfigError) as caught:
        config.load()
    for part in ("AGENT_MAILBOX_DEVICE", str(path), "agent-mailbox init"):
        assert part in str(caught.value)


@pytest.mark.parametrize("text", ["name = 'x'", "device = 1", "device = "])
def test_broken_file(text):
    path = config.config_path()
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(config.ConfigError, match="設定ファイル"):
        config.load()


@pytest.mark.parametrize(
    "url",
    [
        "http://d1.example.net",
        "d1.example.net",
        "https://",
        "https://user@d1.example.net",
        "https://d1.example.net/path",
        "https://d1.example.net?x=1",
        'https://d1.example.net"',
        "https://[broken",
    ],
)
def test_refused_urls(url):
    with pytest.raises(config.ConfigError):
        config.check_url(url)


@pytest.mark.parametrize("token", ["", "mac.short", "win." + "A" * 43, TOKEN + "\nX: 1"])
def test_refused_tokens_are_not_quoted(token):
    with pytest.raises(config.ConfigError) as caught:
        config.check_token(token, "mac")
    assert "A" * 43 not in str(caught.value)
