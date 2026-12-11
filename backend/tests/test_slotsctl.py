"""slotsctl.py: one number -> compose / nginx / prometheus / override stay consistent for any N."""
import importlib.util, pathlib, re, shutil, secrets
import yaml

D = pathlib.Path(__file__).resolve().parents[2] / "docker"
spec = importlib.util.spec_from_file_location("slotsctl", D / "slotsctl.py")
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)


def _copy(tmp_path):
    for rel in sc.FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(D / rel, tmp_path / rel)
    return tmp_path


def test_generation_is_idempotent_for_the_checked_in_n(tmp_path):
    root = _copy(tmp_path)
    n = sc.current_n(root)
    sc.set_slots(n, root)
    for rel in sc.FILES:
        assert (root / rel).read_text() == (D / rel).read_text(), rel


def test_any_n_gives_consistent_files(tmp_path):
    import placement as pl
    root = _copy(tmp_path)
    for n in (2, 5, 8, 12, 16, 32):
        sc.set_slots(n, root)
        comp = yaml.safe_load((root / "docker-compose.yml").read_text())
        backends = {k: v for k, v in comp["services"].items() if k.startswith("backend_")}
        assert sorted(int(v["environment"]["BACKEND_SLOT"]) for v in backends.values()) == list(range(1, n + 1))
        assert all(v["environment"]["PLACEMENT_SLOTS"] == ",".join(map(str, range(1, n + 1))) for v in backends.values())
        deps = comp["services"]["nginx"]["depends_on"]
        assert all(f"backend_{i}" in deps for i in range(1, n + 1))
        pg = [c for c in comp["services"]["postgres"]["command"] if str(c).startswith("max_connections=")][0]
        assert int(pg.split("=")[1]) >= n * 10 + 40
        ng = (root / "nginx.conf").read_text()
        for i in range(1, n + 1):
            assert f"upstream slot_{i} {{ server backend_{i}:8000" in ng
        assert f"upstream slot_{n + 1} " not in ng
        rx = re.search(r'"~\^\(\?<s>(.*?)\)\\\.\\d\+', ng).group(1)
        for i in range(1, n + 1):
            assert re.match(rf"^{rx}$", str(i)), (n, rx, i)
            assert re.match(rf"^{rx}\.\d+\.", pl.make_token(i, 7, secrets.token_urlsafe(8)))
        assert not re.match(rf"^{rx}$", str(n + 1)) and not re.match(rf"^{rx}$", "0")
        prom = yaml.safe_load((root / "monitoring/prometheus/prometheus.yml").read_text())
        tg = [t for j in prom["scrape_configs"] if j["job_name"] == "backend" for c in j["static_configs"] for t in c["targets"]]
        assert tg == [f"backend_{i}:8000" for i in range(1, n + 1)]


def test_autoscale_decision():
    busy = {1: {"sessions": 9, "lag_ms": 5}, 2: {"sessions": 8, "lag_ms": 5}}
    assert sc.decide(2, busy)[0] == 3
    assert sc.decide(32, busy)[0] == 32                                   # ceiling
    lag = {1: {"sessions": 1, "lag_ms": 200}, 2: {"sessions": 0, "lag_ms": 1}}
    assert sc.decide(2, lag)[0] == 3                                      # one lagging loop is enough
    idle = {i: {"sessions": 0, "lag_ms": 1} for i in range(1, 5)}
    assert sc.decide(4, idle)[0] == 3 and sc.decide(2, {1: {"sessions": 0, "lag_ms": 0}, 2: {"sessions": 0, "lag_ms": 0}})[0] == 2
    assert sc.decide(4, {1: None, 2: None})[0] == 4                       # no heartbeats -> never act


def test_recommend_rules():
    assert sc.recommend(2, 8192) == 2 and sc.recommend(16, 64000) == 14 and sc.recommend(64, 512000) == 32
    assert sc.recommend(16, 16384) == 6


def test_recommend_never_below_shipped_count_unless_ram_forces_it():
    assert sc.recommend(4, 16384) == 4 and sc.recommend(3, 16384) == 4          # cores alone never shrink the shipped 4
    assert sc.recommend(8, 32768) == 6 and sc.recommend(8, 8192) == 2          # RAM still limits


def test_policy_plan(tmp_path):
    assert sc.plan("auto", 4, 6) == (6, "auto: sized for this host")
    assert sc.plan("keep", 4, 6)[0] == 4
    assert sc.plan("9", 4, 6)[0] == 9
    import pytest
    with pytest.raises(SystemExit): sc.plan("1", 4, 6)
    with pytest.raises(SystemExit): sc.plan("many", 4, 6)
    (tmp_path / ".env").write_text("A=1\nSLOTS=7\n")
    assert sc.read_policy(tmp_path) == "7"


def test_sync_command_rewrites_a_copy(tmp_path, monkeypatch, capsys):
    import shutil
    for f in ("docker-compose.yml", "nginx.conf"):
        shutil.copy(sc.HERE / f, tmp_path / f)
    (tmp_path / "monitoring/prometheus").mkdir(parents=True)
    shutil.copy(sc.HERE / "monitoring/prometheus/prometheus.yml", tmp_path / "monitoring/prometheus/prometheus.yml")
    monkeypatch.setattr(sc, "HERE", tmp_path)
    monkeypatch.setattr(sc, "host_cores", lambda: 8); monkeypatch.setattr(sc, "host_ram_mb", lambda: 32768)
    monkeypatch.delenv("SLOTS", raising=False)
    sc.main(["sync"])
    assert "4 -> 6" in capsys.readouterr().out and sc.current_n(tmp_path) == 6        # no override file on this server: skipped
    sc.main(["sync"])
    assert "backend slots: 6 (" in capsys.readouterr().out                           # idempotent


def test_monitoring_capacity_rule_matches_slotsctl():
    import capacity
    for cores, ram in ((2, 8192), (4, 16384), (8, 32768), (16, 16384), (16, 64000), (64, 512000)):
        assert capacity.recommend(cores, ram) == sc.recommend(cores, ram)
