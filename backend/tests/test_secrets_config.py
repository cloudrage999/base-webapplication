import os, sys
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import pytest
from config import read_secret, inject_password


def test_file_beats_env_and_strips(tmp_path, monkeypatch):
    f = tmp_path / "s"; f.write_text("fromfile\n")
    monkeypatch.setenv("FOO", "fromenv"); monkeypatch.setenv("FOO_FILE", str(f))
    assert read_secret("FOO") == "fromfile"
    monkeypatch.delenv("FOO_FILE"); assert read_secret("FOO") == "fromenv"


def test_unreadable_file_is_fatal(monkeypatch):
    monkeypatch.setenv("BAR_FILE", "/nonexistent/x")
    with pytest.raises(RuntimeError):
        read_secret("BAR")


@pytest.mark.parametrize("url,pw,want", [
    ("redis://redis:6379/0", "p@ss/w", "redis://:p%40ss%2Fw@redis:6379/0"),
    ("postgresql+asyncpg://postgres@postgres:5432/db", "pw", "postgresql+asyncpg://postgres:pw@postgres:5432/db"),
    ("postgresql+asyncpg://postgres:keep@postgres:5432/db", "pw", "postgresql+asyncpg://postgres:keep@postgres:5432/db"),
    ("redis://redis:6379/0", "", "redis://redis:6379/0"),
])
def test_inject_password(url, pw, want):
    assert inject_password(url, pw) == want
