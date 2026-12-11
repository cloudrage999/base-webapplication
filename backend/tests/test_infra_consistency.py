"""Guards that keep nginx.conf, docker-compose.yml, placement.py and requirements.txt in sync.
They fail the build when someone edits one side of a contract and forgets the other."""
import os, re, secrets, sys
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "backend", "app"))
import placement as pl

NGINX = open(os.path.join(ROOT, "docker", "nginx.conf"), encoding="utf-8").read()
COMPOSE = yaml.safe_load(open(os.path.join(ROOT, "docker", "docker-compose.yml"), encoding="utf-8"))
SVC = COMPOSE["services"]


def _regex(map_header):
    """Pull the slot-token regex out of an nginx `map` block and translate it to Python syntax."""
    block = NGINX[NGINX.index(map_header):]
    block = block[:block.index("}")]
    m = re.search(r'"~(\^\(\?<\w+>\[1-\d\]\).*?)"\s+slot_', block)
    assert m, f"slot regex not found in {map_header}"
    return re.compile(m.group(1).replace("(?<", "(?P<"))


def test_nginx_slot_regex_accepts_exactly_what_placement_issues():
    for header in ("map $bearer_token $bearer_upstream", "map $arg_ticket$arg_token $ws_upstream"):
        rx = _regex(header)
        for slot in (1, 2, 3, 4):
            tok = pl.make_token(slot, 12345, secrets.token_urlsafe(32))     # same generator auth.py uses
            assert rx.match(tok), (header, tok)
        assert not rx.match(pl.make_token(None, 12345, secrets.token_urlsafe(32)))   # legacy form
        assert not rx.match("9.1.abc")                                               # unknown slot
        assert not rx.match("1.2.3.4.5")                                             # junk


def test_every_compose_backend_has_a_unique_slot_with_a_matching_nginx_upstream():
    backends = {n: s for n, s in SVC.items() if n.startswith("backend_")}
    slots = sorted(int(s["environment"]["BACKEND_SLOT"]) for s in backends.values())
    assert slots == list(range(1, len(backends) + 1))
    for n, s in backends.items():
        slot = s["environment"]["BACKEND_SLOT"]
        assert n == f"backend_{slot}", f"{n} must carry BACKEND_SLOT={n.split('_')[1]}"
        assert re.search(rf"upstream slot_{slot} \{{ server {n}:8000", NGINX), f"nginx has no slot_{slot} -> {n}"
    assert COMPOSE and all(s["environment"]["PLACEMENT_SLOTS"] == ",".join(map(str, slots)) for s in backends.values())
    top = max(slots)
    assert f"[1-{top}]" in NGINX, "nginx slot regex character class must cover every slot"


def test_only_nginx_publishes_host_ports():
    published = {n for n, s in SVC.items() if s.get("ports")}
    assert published == {"nginx"}, f"unexpected published ports on: {published - {'nginx'}}"


def test_redis_is_password_protected_and_never_evicts():
    cmd = SVC["redis"]["command"]
    assert "--requirepass" in cmd and "noeviction" in cmd and "allkeys-lru" not in cmd


def test_no_hardcoded_default_passwords_in_compose():
    import json
    assert "trading123" not in json.dumps(COMPOSE)          # parsed structure: comments excluded


def test_every_service_rotates_logs_and_drops_privileges():
    for name, s in SVC.items():
        assert s.get("logging"), f"{name}: no log rotation"
        assert "no-new-privileges:true" in (s.get("security_opt") or []) or name == "cadvisor", f"{name}: no-new-privileges"


def test_data_network_is_internal_and_data_stores_are_on_it_only():
    assert COMPOSE["networks"]["data"]["internal"] is True
    for n in ("postgres", "redis", "redpanda"):
        assert SVC[n]["networks"] == ["data"], n


def test_access_log_never_records_the_query_string():
    assert "$request_uri" not in re.search(r"log_format routing.*?;", NGINX, re.S).group(0)


def test_metrics_and_docs_are_not_exposed_by_nginx():
    for path in ("= /metrics", "= /openapi.json"):
        assert re.search(rf"location {re.escape(path)}\s*{{ return 404; }}", NGINX), path


def test_requirements_have_no_known_dead_weight():
    lines = [l.split("#")[0].strip().lower() for l in open(os.path.join(ROOT, "backend", "requirements.txt"), encoding="utf-8")]
    lines = [l for l in lines if l]
    assert not any(l.startswith(("python-jose", "aioredis")) for l in lines)
    assert all("==" in l for l in lines), "unpinned requirement"


def test_csp_allows_the_inline_theme_script_by_hash():
    """index.html has one inline script (theme before first paint). CSP script-src 'self' would block it,
    so nginx must carry its exact SHA-256. Edit that script -> this test tells you the new hash."""
    import base64, hashlib
    html = open(os.path.join(ROOT, "frontend-src", "index.html"), encoding="utf-8").read()
    inline = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert len(inline) == 1, "expected exactly one inline script"
    digest = "sha256-" + base64.b64encode(hashlib.sha256(inline[0].encode("utf-8")).digest()).decode()
    assert NGINX.count(f"'{digest}'") == 2, f"nginx CSP (server + location = /) must contain '{digest}'"


# ---- v3: AKHQ / secrets / respd / resources must stay wired together ----------------------------------------
def _read(*p):
    return open(os.path.join(ROOT, *p), encoding="utf-8").read()


def test_akhq_trusts_exactly_nginx_address():
    import re
    compose, akhq, ng = _read("docker", "docker-compose.yml"), _read("docker", "akhq", "application.yml"), _read("docker", "nginx.conf")
    nginx_ip = re.search(r"ipv4_address: (10\.250\.77\.\d+)", compose[compose.index("  nginx:"):]).group(1)
    akhq_ip = re.search(r"ipv4_address: (10\.250\.77\.\d+)", compose[compose.index("  akhq:"):]).group(1)
    assert nginx_ip.replace(".", "\\\\.") in akhq or nginx_ip.replace(".", "\\.") in akhq
    assert nginx_ip in akhq and f"allow {akhq_ip};" in ng and "deny  all;" in ng


def test_every_compose_secret_is_managed_by_secretsctl():
    import re
    compose, ctl = _read("docker", "docker-compose.yml"), _read("docker", "secretsctl.sh")
    declared = set(re.findall(r"^  (\w+):\s+\{ file: \./secrets/\1 \}", compose, re.M))
    assert declared, "no secrets block"
    for s in declared:
        assert s in ctl.split("NAMES=(")[1].split(")")[0], f"{s} not rendered by secretsctl.sh"


def test_no_password_interpolated_into_service_environment():
    compose = _read("docker", "docker-compose.yml")
    for bad in ("POSTGRES_PASSWORD:?", "ENCRYPTION_KEY:?", "postgres:${POSTGRES_PASSWORD"):
        assert bad not in compose


def test_respd_scraped_and_backends_point_at_it():
    compose, prom = _read("docker", "docker-compose.yml"), _read("docker", "monitoring", "prometheus", "prometheus.yml")
    assert "respd:9102" in prom and 'RESPD_ADDR: "respd:7070"' in compose


def test_every_memory_and_cpu_limit_is_resource_managed_or_tiny():
    import re
    compose = _read("docker", "docker-compose.yml")
    for svc in ("redpanda", "postgres", "redis", "backend_1", "nginx", "akhq", "respd", "prometheus", "grafana"):
        blk = compose[compose.index(f"\n  {svc}:"):]
        blk = blk[: blk.find("\n\n  ", 5)]
        assert re.search(r"mem_limit: \$\{", blk) and re.search(r"cpus: \$\{", blk), f"{svc} limits not driven by resourcectl"


def test_nginx_conf_has_no_http_level_keepalive_timeout():
    """The nginx image's own http{} already sets keepalive_timeout; a second one at http level (our file is
    included inside http{}) makes nginx exit with '"keepalive_timeout" directive is duplicate'."""
    import pathlib
    depth, hits = 0, []
    for n, line in enumerate((pathlib.Path(__file__).resolve().parents[2] / "docker" / "nginx.conf").read_text().splitlines(), 1):
        code = line.split("#", 1)[0]
        if depth == 0 and code.strip().startswith("keepalive_timeout"):
            hits.append(n)
        depth += code.count("{") - code.count("}")
    assert not hits, f"http-level keepalive_timeout at nginx.conf line(s) {hits}"


def test_kafka_api_version_stays_within_redpanda_22_3():
    """kafka-python picks Metadata v8 for api_version (2,8): Redpanda v22.3 only serves <= v7 and drops the
    connection. Both kafka-python producers must use the configurable, conservative level."""
    import pathlib, re
    app = pathlib.Path(__file__).resolve().parents[1] / "app"
    for name in ("kafka_manager.py", "kafka_archiver.py"):
        src = (app / name).read_text()
        assert not re.search(r"api_version=\(2,\s*[2-9]", src), f"{name} hardcodes a Kafka api_version above 2.1"
        assert "api_version=" in src and "kafka_api_version()" in src
    from kafka.protocol.broker_api_versions import BROKER_API_VERSIONS
    assert BROKER_API_VERSIONS[(2, 1)][3][1] <= 7      # Metadata


def test_nginx_allows_large_bulk_send_bodies():
    """/api/orders/send_bulk carries every order in one JSON body; the global 1m limit gave HTTP 413 at a few thousand orders."""
    import pathlib, re
    src = (pathlib.Path(__file__).resolve().parents[2] / "docker" / "nginx.conf").read_text()
    m = re.search(r"location = /api/orders/send_bulk \{(.*?)\n    \}", src, re.S)
    assert m, "no dedicated location for /api/orders/send_bulk"
    size = re.search(r"client_max_body_size\s+(\d+)m", m.group(1))
    assert size and int(size.group(1)) >= 100


def test_grafana_edge_addresses_match_nginx_and_grafana():
    import re, yaml, pathlib
    d = pathlib.Path(__file__).resolve().parents[2] / "docker"
    comp = yaml.safe_load((d / "docker-compose.yml").read_text())
    g = comp["services"]["grafana"]["networks"]["grafana-edge"]["ipv4_address"]
    n = comp["services"]["nginx"]["networks"]["grafana-edge"]["ipv4_address"]
    conf = (d / "nginx.conf").read_text()
    assert f"proxy_pass http://{g}:3000" in conf
    env = comp["services"]["grafana"]["environment"]
    env = env if isinstance(env, dict) else dict(e.split("=", 1) for e in env)
    assert env["GF_AUTH_PROXY_WHITELIST"] == n


def test_dashboard_status_uses_infra_helper_not_public_health():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "app" / "routers" / "dashboard.py").read_text()   # split out of main.py
    seg = src[src.index("async def dashboard_status"):]
    assert ("await _infra_status()" in seg or "await _infra_status_shared()" in seg) and "await health()" not in seg


def test_dashboard_infra_checks_are_shared_between_polls(monkeypatch):
    """Every user's Dashboard poll used to run its own Redis ping + Postgres SELECT 1; one result is shared briefly."""
    import asyncio, os, sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
    os.environ.setdefault("ENVIRONMENT", "development")
    import main  # noqa: F401  (the app, as in production)
    from routers import dashboard as M   # the dashboard endpoints were split out of main.py
    calls = []
    async def fake():
        calls.append(1); await asyncio.sleep(0.01)
        return {"database": "connected", "database_latency_ms": 1.0, "redis": "connected", "redis_latency_ms": 0.1, "kafka": "connected"}
    monkeypatch.setattr(M, "_infra_status", fake)
    M._INFRA_CACHE.update(t=0.0, v=None, task=None)

    async def run():
        await asyncio.gather(*[M._infra_status_shared() for _ in range(20)])   # 20 users polling at once
        await M._infra_status_shared()
    asyncio.run(run())
    assert len(calls) == 1
    M._INFRA_CACHE.update(t=0.0, v=None, task=None)


def test_hubd_wiring_is_consistent():
    import yaml, pathlib
    d = pathlib.Path(__file__).resolve().parents[2] / "docker"
    comp = yaml.safe_load((d / "docker-compose.yml").read_text())
    hubd = comp["services"]["hubd"]
    assert "hubd_token" in hubd["secrets"] and "hubd_token" in comp["secrets"]
    assert hubd["environment"]["HUBD_TOKEN_FILE"] == "/run/secrets/hubd_token"
    for n in ("backend_1", "backend_2", "backend_3", "backend_4"):
        svc = comp["services"][n]
        assert svc["environment"]["HUBD_TOKEN_FILE"] == "/run/secrets/hubd_token" and "hubd_token" in svc["secrets"], n
    b1 = comp["services"]["backend_1"]
    assert b1["environment"]["HUBD_TOKEN_FILE"] == "/run/secrets/hubd_token" and "hubd_token" in b1["secrets"]
    assert b1["environment"]["HUBD_URL"].startswith("${HUBD_URL")        # off unless the operator sets it
    assert "marketsim-network" in hubd["networks"]                       # must be able to reach the hubs
    # hubd -> respd push: same network as respd, address wired, respd healthy first
    respd = comp["services"]["respd"]
    assert set(respd["networks"]) & set(hubd["networks"]), "hubd cannot reach respd"
    assert hubd["environment"]["RESPD_ADDR"].endswith("respd:7070}")
    assert "respd" in hubd["depends_on"]
    assert respd["environment"]["RESPD_LISTEN"] == ":7070"
    prom = (d / "monitoring" / "prometheus" / "prometheus.yml").read_text()
    assert 'hubd:9300' in prom
    assert (d.parent / "tools" / "hubd" / "Dockerfile").exists()
