"""A throwaway Postgres for tests: SCN_TEST_DB_URL if set, else a temp cluster from the local PostgreSQL install."""
import glob, os, shutil, socket, subprocess, tempfile, time


def _free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class TempPg:
    def __init__(self):
        self.url = os.environ.get("SCN_TEST_DB_URL")
        self.dir = None
        self.user = None
        if self.url:
            return
        bins = sorted(glob.glob("/usr/lib/postgresql/*/bin"))
        if not bins:
            return
        b = bins[-1]
        self.dir = tempfile.mkdtemp(prefix="scnpg")
        os.chmod(self.dir, 0o755)
        port = _free()
        runas = []
        if os.geteuid() == 0:
            for u in ("postgres", "pgtest"):
                if subprocess.run(["id", u], capture_output=True).returncode == 0:
                    self.user = u
                    break
            if not self.user:
                self.dir = None
                return
            shutil.chown(self.dir, self.user)
            runas = ["su", self.user, "-c"]
        def run(cmd):
            if runas:
                return subprocess.run(runas + [cmd], capture_output=True, text=True)
            return subprocess.run(cmd, shell=True, capture_output=True, text=True)
        data = os.path.join(self.dir, "data")
        r = run(f"{b}/initdb -D {data} -A trust")
        if r.returncode:
            self.dir = None
            return
        r = run(f"{b}/pg_ctl -D {data} -o \"-p {port} -k {self.dir} -c listen_addresses=127.0.0.1 -c fsync=off\" -l {self.dir}/log -w start")
        if r.returncode:
            self.dir = None
            return
        self._stop = lambda: run(f"{b}/pg_ctl -D {data} -m immediate stop")
        run(f"{b}/createdb -h 127.0.0.1 -p {port} scn")
        self.url = f"postgresql+asyncpg://{self.user or 'postgres'}@127.0.0.1:{port}/scn"

    def stop(self):
        if self.dir and hasattr(self, "_stop"):
            self._stop()
            shutil.rmtree(self.dir, ignore_errors=True)
