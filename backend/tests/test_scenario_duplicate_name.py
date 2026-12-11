"""Finish recording must not fail with a raw unique-index error when a scenario of that name exists, whatever the index is called."""
import asyncio, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
from scenarios.store import Store, DuplicateScenarioName


class _Eng:
    def __init__(self, exc): self.exc = exc
    def begin(self): raise self.exc


def _try(msg):
    st = Store.__new__(Store); st.engine = _Eng(Exception(msg))
    try:
        asyncio.run(st.create_scenario(1, "u", "n"))
    except DuplicateScenarioName:
        return True
    except Exception:
        return False


def test_old_auto_named_index_is_recognised():
    assert _try('duplicate key value violates unique constraint "scn_scenarios_owner_id_name_key" DETAIL: Key (owner_id, name)=(1, x) already exists. scn_scenarios')
    assert _try('(IntegrityError) duplicate key value violates unique constraint "scn_scenarios_owner_name_unique" scn_scenarios')


def test_other_errors_are_not_swallowed():
    assert not _try("connection refused")
    assert not _try('duplicate key value violates unique constraint "scn_versions_unique"')
