"""Disaster-recovery drill: run the REAL docker/backup/backup.sh against a real Postgres and a real Redis, then prove
that what it wrote is encrypted, tamper-evident, and restorable into a brand-new database / Redis."""
import glob, gzip, os, re, shutil, socket, subprocess, tempfile, time
import pytest
from pg_helper import TempPg

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "..", "docker", "backup", "backup.sh")
_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url or not shutil.which("redis-server") or not shutil.which("openssl"),
                                reason="needs PostgreSQL, redis-server and openssl")
import atexit
atexit.register(_pg.stop)
PASS = "drill-passphrase-Z9!x"


def _free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _pg_parts():
    m = re.match(r"postgresql\+asyncpg://([^@]+)@([^:]+):(\d+)/(\w+)", _pg.url)
    return m.group(1), m.group(2), m.group(3), m.group(4)


@pytest.fixture(scope="module")
def world():
    user, host, port, db = _pg_parts()
    rport = _free(); rdir = tempfile.mkdtemp(prefix="drillredis")
    rp = subprocess.Popen(["redis-server", "--port", str(rport), "--dir", rdir, "--save", "", "--appendonly", "no"],
                          stdout=subprocess.DEVNULL)
    for _ in range(50):
        if subprocess.run(["redis-cli", "-p", str(rport), "ping"], capture_output=True).stdout.strip() == b"PONG":
            break
        time.sleep(0.1)
    w = tempfile.mkdtemp(prefix="drillw")
    os.makedirs(f"{w}/cfg/secrets"); os.makedirs(f"{w}/cfg/certs"); os.makedirs(f"{w}/out")
    open(f"{w}/cfg/.env", "w").write("ENCRYPTION_KEY=the-master-key\nBACKUP_PASSPHRASE=" + PASS + "\nFOO=bar\n")
    open(f"{w}/cfg/secrets/backup_passphrase", "w").write(PASS)
    open(f"{w}/cfg/secrets/encryption_key", "w").write("the-master-key")
    open(f"{w}/cfg/certs/server.crt", "w").write("CERT")
    os.makedirs(f"{w}/graf"); open(f"{w}/graf/grafana.db", "w").write("grafana-state")
    open(f"{w}/pgpass", "w").write("x"); open(f"{w}/pass", "w").write(PASS)
    env = dict(os.environ, BACKUP_OUT=f"{w}/out", BACKUP_PG_HOST=host, BACKUP_PG_USER=user, BACKUP_PG_DB=db, BACKUP_PG_PORT=port,
               BACKUP_REDIS_HOST="127.0.0.1", BACKUP_REDIS_PORT=str(rport), BACKUP_CFG_DIR=f"{w}/cfg", BACKUP_GRAFANA_DIR=f"{w}/graf",
               BACKUP_PG_PASSWORD_FILE=f"{w}/pgpass", BACKUP_REDIS_PASSWORD_FILE=f"{w}/none", BACKUP_PASSPHRASE_FILE=f"{w}/pass")
    psql = lambda sql, d=db: subprocess.run(["psql", "-h", host, "-p", port, "-U", user, "-d", d, "-Atc", sql], capture_output=True, text=True, check=True).stdout.strip()
    psql("DROP TABLE IF EXISTS drill_orders; CREATE TABLE drill_orders(id serial primary key, body text); "
         "INSERT INTO drill_orders(body) SELECT 'order-' || g FROM generate_series(1,500) g;")
    subprocess.run(["redis-cli", "-p", str(rport), "set", "session:alice", "token-abc"], check=True, capture_output=True)
    yield dict(w=w, env=env, host=host, user=user, port=port, db=db, rport=rport, rdir=rdir, psql=psql)
    rp.terminate()
    shutil.rmtree(w, ignore_errors=True); shutil.rmtree(rdir, ignore_errors=True)


def run(world, *args, env=None):
    return subprocess.run(["sh", SCRIPT, *args], env=env or world["env"], capture_output=True, text=True, timeout=300)


def _set(world):
    ds = sorted(glob.glob(f"{world['w']}/out/recent/*/"))
    return ds[-1]


def test_backup_creates_encrypted_set_with_everything(world):
    r = run(world, "once", "recent")
    assert r.returncode == 0, r.stdout + r.stderr
    d = _set(world)
    names = os.listdir(d)
    for prefix in ("pg-", "redis-", "config-", "grafana-"):
        assert any(n.startswith(prefix) and n.endswith(".enc") for n in names), (prefix, names)
    assert "MANIFEST" in names and "MANIFEST.hmac" in names
    assert not any(n.endswith((".dump", ".rdb", ".rdb.gz", ".tgz", ".part")) for n in names)
    assert os.path.exists(f"{world['w']}/out/RESTORE.txt")
    assert glob.glob(f"{world['w']}/out/daily/*/pg-*.enc")          # the first set of the day is also the daily one
    for f in glob.glob(d + "*.enc"):                                  # no plaintext signature inside
        head = open(f, "rb").read(64)
        assert b"PGDMP" not in head and b"REDIS" not in head and b"\x1f\x8b" not in head[:2]


def _dec(world, path):
    return subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-pass", f"file:{world['w']}/pass", "-in", path],
                          capture_output=True).stdout


def test_config_archive_has_keys_but_not_the_passphrase(world):
    d = _set(world)
    cfg = glob.glob(d + "config-*.enc")[0]
    tgz = _dec(world, cfg)
    t = subprocess.run(["tar", "-tzf", "-"], input=tgz, capture_output=True).stdout.decode()
    assert "secrets/encryption_key" in t and "./env" in t
    assert "backup_passphrase" not in t
    envtxt = subprocess.run(["tar", "-xzOf", "-", "./env"], input=tgz, capture_output=True).stdout.decode()
    assert "ENCRYPTION_KEY=the-master-key" in envtxt and PASS not in envtxt


def test_verify_passes_then_detects_tampering_and_wrong_passphrase(world):
    d = _set(world)
    r = run(world, "verify", d)
    assert r.returncode == 0, r.stdout
    assert "ok      MANIFEST signature" in r.stdout
    bad = dict(world["env"]); open(f"{world['w']}/wrong", "w").write("not-the-passphrase"); bad["BACKUP_PASSPHRASE_FILE"] = f"{world['w']}/wrong"
    assert run(world, "verify", d, env=bad).returncode != 0
    f = glob.glob(d + "pg-*.enc")[0]
    orig = open(f, "rb").read()
    open(f, "wb").write(orig[:-1] + bytes([orig[-1] ^ 1]))
    r = run(world, "verify", d)
    assert r.returncode != 0 and "CORRUPT" in r.stdout
    open(f, "wb").write(orig)
    assert run(world, "verify", d).returncode == 0


def test_postgres_and_redis_really_restore_into_fresh_instances(world):
    d = _set(world)
    dump = _dec(world, glob.glob(d + "pg-*.enc")[0])
    assert dump[:5] == b"PGDMP"
    p = f"{world['w']}/restored.dump"; open(p, "wb").write(dump)
    h, u, port = world["host"], world["user"], world["port"]
    subprocess.run(["dropdb", "-h", h, "-p", port, "-U", u, "--if-exists", "drill_restore"], check=True)
    subprocess.run(["createdb", "-h", h, "-p", port, "-U", u, "drill_restore"], check=True)
    subprocess.run(["pg_restore", "-h", h, "-p", port, "-U", u, "-d", "drill_restore", "--no-owner", p], check=True)
    n = world["psql"]("SELECT count(*) FROM drill_orders", "drill_restore")
    assert n == "500"
    # Redis: decrypt + gunzip, start a NEW redis with that RDB, read the key back
    rdb = gzip.decompress(_dec(world, glob.glob(d + "redis-*.enc")[0]))
    rd = tempfile.mkdtemp(prefix="drillrestore"); open(f"{rd}/dump.rdb", "wb").write(rdb)
    port2 = _free()
    rp = subprocess.Popen(["redis-server", "--port", str(port2), "--dir", rd, "--dbfilename", "dump.rdb", "--appendonly", "no"], stdout=subprocess.DEVNULL)
    try:
        for _ in range(50):
            if subprocess.run(["redis-cli", "-p", str(port2), "ping"], capture_output=True).stdout.strip() == b"PONG":
                break
            time.sleep(0.1)
        assert subprocess.run(["redis-cli", "-p", str(port2), "get", "session:alice"], capture_output=True, text=True).stdout.strip() == "token-abc"
    finally:
        rp.terminate(); shutil.rmtree(rd, ignore_errors=True)
    subprocess.run(["dropdb", "-h", h, "-p", port, "-U", u, "drill_restore"])


def test_without_a_passphrase_the_backup_is_refused_not_left_in_plaintext(world):
    env = dict(world["env"], BACKUP_PASSPHRASE_FILE=f"{world['w']}/missing", BACKUP_OUT=f"{world['w']}/out2")
    r = run(world, "once", "manual", env=env)
    assert r.returncode != 0
    assert not glob.glob(f"{world['w']}/out2/**/*.dump", recursive=True)
    assert not glob.glob(f"{world['w']}/out2/**/*.rdb*", recursive=True)


def test_rotation_keeps_only_the_newest_recent_sets(world):
    env = dict(world["env"], BACKUP_RECENT_KEEP="2")
    for _ in range(4):
        time.sleep(1.1)          # sets are named by HHMMSS
        assert run(world, "once", "recent", env=env).returncode == 0
    assert len(glob.glob(f"{world['w']}/out/recent/*/pg-*.enc")) == 2
    assert glob.glob(f"{world['w']}/out/daily/*/pg-*.enc")           # daily copy is untouched by recent rotation
