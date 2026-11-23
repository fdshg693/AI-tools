import pytest

from azspeech_core import config


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """A fake git repo as cwd, an empty config home, and no azspeech env vars."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    home = tmp_path / "confhome"
    home.mkdir()
    for env in config.SETTINGS.values():
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv(config.CONFIG_HOME_ENV, str(home))
    monkeypatch.chdir(repo)
    return repo, home
