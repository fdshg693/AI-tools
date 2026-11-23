import base64
import io

import pytest
from PIL import Image

from imagegen_core import config


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """A fake git repo as cwd, an empty config home, and no imagegen env vars."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    home = tmp_path / "confhome"
    home.mkdir()
    for env in config.SETTINGS.values():
        monkeypatch.delenv(env, raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv(config.CONFIG_HOME_ENV, str(home))
    monkeypatch.chdir(repo)
    return repo, home


def _image_bytes(fmt: str = "PNG", size=(64, 36), mode: str = "RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, (200, 30, 30)).save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture
def make_image():
    """``make_image(fmt="PNG", size=(w, h))`` -> encoded bytes."""
    return _image_bytes


@pytest.fixture
def b64():
    return lambda data: base64.b64encode(data).decode("ascii")
