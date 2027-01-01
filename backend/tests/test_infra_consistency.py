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
    text = json.dumps(COMPOSE)                       # comments excluded
    assert "change-me" not in text
    # a secret may be taken from the environment, never given a fallback value: ${X_PASSWORD:-something} would ship one
    assert not re.search(r"\$\{[A-Z0-9_]*(PASSWORD|SECRET|TOKEN)[A-Z0-9_]*:-[^}]+\}", text)


def test_every_service_rotates_logs_and_drops_privileges():
    for name, s in SVC.items():
        assert s.get("logging"), f"{name}: no log rotation"
        assert "no-new-privileges:true" in (s.get("security_opt") or []) or name == "cadvisor", f"{name}: no-new-privileges"


def test_data_network_is_internal_and_data_stores_are_on_it_only():
    assert COMPOSE["networks"]["data"]["internal"] is True
    for n in ("postgres", "redis"):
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
    csp = [c for c in re.findall(r'add_header Content-Security-Policy "([^"]*)"', NGINX) if "'unsafe-inline' 'unsafe-eval'" not in c]   # not AKHQ / Grafana
    assert len(csp) >= 3, "nginx sends the CSP from the server block, location = / and the page at /static/"
    assert all(f"'{digest}'" in c for c in csp), f"every nginx CSP must contain '{digest}'"


# ---- secrets / resources must stay wired together ----------------------------------------
def _read(*p):
    return open(os.path.join(ROOT, *p), encoding="utf-8").read()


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


def test_every_memory_and_cpu_limit_is_resource_managed_or_tiny():
    import re
    compose = _read("docker", "docker-compose.yml")
    for svc in ("postgres", "redis", "backend_1", "nginx", "prometheus", "grafana"):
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


def test_grafana_edge_addresses_match_nginx_and_grafana():
    import yaml, pathlib
    d = pathlib.Path(__file__).resolve().parents[2] / "docker"
    comp = yaml.safe_load((d / "docker-compose.yml").read_text())
    g = comp["services"]["grafana"]["networks"]["grafana-edge"]["ipv4_address"]
    n = comp["services"]["nginx"]["networks"]["grafana-edge"]["ipv4_address"]
    conf = (d / "nginx.conf").read_text()
    assert f"proxy_pass http://{g}:3000" in conf
    env = comp["services"]["grafana"]["environment"]
    env = env if isinstance(env, dict) else dict(e.split("=", 1) for e in env)
    assert env["GF_AUTH_PROXY_WHITELIST"] == n


