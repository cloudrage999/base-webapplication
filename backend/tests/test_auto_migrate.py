import asyncio, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import auto_migrate as am


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    async def fine():
        return True
    monkeypatch.setattr(am, "ensure_columns", fine)


def test_disabled(monkeypatch):
    monkeypatch.setenv("AUTO_MIGRATE", "0")
    assert asyncio.run(am.run_pending()) is True


def test_script_missing_is_reported_not_raised(monkeypatch):
    monkeypatch.delenv("AUTO_MIGRATE", raising=False)
    monkeypatch.setattr(am, "_CANDIDATES", ("/nonexistent/migrate.py",))
    assert asyncio.run(am.run_pending()) is False


def test_runner_result_is_mapped(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTO_MIGRATE", raising=False)
    for rc, want in ((0, True), (1, False)):
        f = tmp_path / f"m{rc}.py"
        f.write_text(f"async def run(args):\n    return {rc}\n")
        monkeypatch.setattr(am, "_CANDIDATES", (str(f),))
        assert asyncio.run(am.run_pending()) is want


def test_runner_exit_and_exception_do_not_propagate(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTO_MIGRATE", raising=False)
    f = tmp_path / "m.py"
    f.write_text("import sys\nasync def run(args):\n    sys.exit('DATABASE_URL is not set')\n")
    monkeypatch.setattr(am, "_CANDIDATES", (str(f),))
    assert asyncio.run(am.run_pending()) is False
    f.write_text("async def run(args):\n    raise RuntimeError('boom')\n")
    assert asyncio.run(am.run_pending()) is False
