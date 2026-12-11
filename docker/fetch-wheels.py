#!/usr/bin/env python3
"""Fill a wheelhouse with the files pinned in backend/requirements.lock, using THIS machine's network and trust, so that
installs (Docker image build or native venv) need no internet:  pip --no-index --find-links <dir> --require-hashes.

Why: inside `docker build` a TLS-inspecting proxy / mirror breaks pip (self-signed chain, 502 on .metadata files).
This script needs only the simple index and plain file downloads, retries with back-off, resumes partial files and
verifies every sha256, so a flaky mirror costs time, not correctness.

  python3 docker/fetch-wheels.py                       # backend/requirements.lock -> backend/wheels  (CPython 3.11, Docker image)
  python3 docker/fetch-wheels.py --python 3.12 --dest out/wheels      # same pins for another CPython (native install, Ubuntu 24.04)
  python3 docker/fetch-wheels.py --probe               # only test whether the index serves the first pinned file
  PIP_INDEX_URL=https://my-mirror/simple python3 docker/fetch-wheels.py
  python3 docker/fetch-wheels.py --cafile /path/ca.crt # extra trust root (added to the system store)

Transport: `curl` when it exists (it uses the trust that already works on this host -- /etc/ssl/certs, CURL_CA_BUNDLE,
~/.curlrc -- which a virtualenv/pyenv/conda Python often does NOT), else Python's urllib with the system store plus
docker/ca/*.crt|*.pem and --cafile / $PIP_CERT / $SSL_CERT_FILE.   --transport curl|python forces one.
For the pinned CPython (3.11) the exact file is chosen by its sha256 from the lock. For any other --python the file of the
same version that fits that CPython / linux x86_64 / glibc is chosen, and its sha256 is written to SHA256SUMS in --dest
(verified again at install time).
Exit codes: 0 done, 1 some packages failed (retry later), 3 NOT worth retrying (untrusted certificate, or the index
served no file for several packages in a row).
"""
import argparse, glob, hashlib, html.parser, os, re, shutil, ssl, subprocess, sys, tempfile, time
import urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYSTEM_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"
UA = "marketsim-fetch-wheels/2"
PINNED_PY = (3, 11)
MANYLINUX = {"manylinux1": (2, 5), "manylinux2010": (2, 12), "manylinux2014": (2, 17)}


class Fatal(Exception):
    """Retrying cannot help (bad certificate trust, dead index)."""


class NotFound(Exception):
    pass


class Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(); self.links = []
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            d = dict(attrs)
            if d.get("href"):
                self.links.append(d["href"])


def parse_lock(path):
    pins, cur = [], None
    for line in open(path, encoding="utf-8"):
        s = line.split(" #")[0].strip().rstrip("\\").strip() if not line.lstrip().startswith("#") else ""
        if not s:
            continue
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s]+)$", s)
        if m:
            cur = {"name": m.group(1), "version": m.group(2), "hashes": []}; pins.append(cur); continue
        m = re.match(r"^--hash=sha256:([0-9a-f]{64})$", s)
        if m and cur:
            cur["hashes"].append(m.group(1))
    return pins


# ------------------------------------------------------------------ transports
def extra_cas(cafile):
    extra = sorted(glob.glob(os.path.join(ROOT, "docker", "ca", "*.crt")) + glob.glob(os.path.join(ROOT, "docker", "ca", "*.pem")))
    if cafile:
        extra.append(cafile)
    return [f for f in extra if os.path.isfile(f)]


class CurlNet:
    name = "curl"

    def __init__(self, cafile):
        self.bundle = None
        extra = extra_cas(cafile)
        if extra:                              # curl takes ONE bundle: system store + the extras
            fd, self.bundle = tempfile.mkstemp(suffix=".pem"); os.close(fd)
            with open(self.bundle, "wb") as out:
                for f in ([SYSTEM_BUNDLE] if os.path.isfile(SYSTEM_BUNDLE) else []) + extra:
                    out.write(open(f, "rb").read() + b"\n")

    def fetch(self, url, out=None, start=0, timeout=300):
        """-> (http_code, body-bytes-if-no-out). Raises Fatal on certificate trouble, OSError otherwise."""
        cmd = ["curl", "-sS", "-L", "-A", UA, "--connect-timeout", "25", "--max-time", str(timeout), "-w", "%{http_code}"]
        if self.bundle:
            cmd += ["--cacert", self.bundle]
        if out:
            cmd += ["-o", out] + (["-C", str(start)] if start else [])
        else:
            cmd += ["-o", "-"]
        p = subprocess.run(cmd + [url], capture_output=True)
        if p.returncode in (35, 51, 58, 59, 60, 77, 83, 91):
            raise Fatal("curl does not trust the certificate the index presents: " + p.stderr.decode("utf-8", "replace").strip()[:200] + "\n" + HELP_TRUST)
        if p.returncode != 0:
            raise OSError(p.stderr.decode("utf-8", "replace").strip()[:200] or f"curl exit {p.returncode}")
        body = p.stdout
        code = int(body[-3:] or 0)
        return code, (None if out else body[:-3])


class PyNet:
    name = "python"

    def __init__(self, cafile):
        ctx = ssl.create_default_context()
        extra = ([SYSTEM_BUNDLE] if os.path.isfile(SYSTEM_BUNDLE) else []) + extra_cas(cafile)
        for f in extra:
            try:
                ctx.load_verify_locations(f)
            except (ssl.SSLError, OSError) as e:
                print(f"  note: could not load {f}: {e}", file=sys.stderr)
        self.op = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))

    def fetch(self, url, out=None, start=0, timeout=60):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        if start:
            req.add_header("Range", f"bytes={start}-")
        try:
            r = self.op.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            return e.code, (None if out else b"")
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise Fatal("this Python does not trust the certificate the index presents: " + str(reason) + "\n" + HELP_TRUST)
            raise OSError(str(e))
        if out:
            with open(out, "ab" if start and getattr(r, "status", 200) == 206 else "wb") as f:
                shutil.copyfileobj(r, f, 1 << 16)
            return r.status, None
        return r.status, r.read()


HELP_TRUST = ("  Fixes, in order:\n"
              "    1. docker/net-doctor.sh            (finds the CA your host really trusts and copies it into docker/ca/)\n"
              "    2. python3 docker/fetch-wheels.py --transport curl     (curl uses the trust that works on this host)\n"
              "    3. put your proxy's root certificate (PEM) into docker/ca/ or pass --cafile")


def make_net(kind, cafile):
    if kind == "curl" or (kind == "auto" and shutil.which("curl")):
        return CurlNet(cafile)
    return PyNet(cafile)


def get(net, url, tries, out=None, start=0):
    """Retrying GET. 404/401/403 -> NotFound; 5xx and network errors are retried with back-off."""
    last = None
    for i in range(tries):
        try:
            code, body = net.fetch(url, out=out, start=start)
            if code in (200, 206):
                return body if out is None else code
            if code in (401, 403, 404):
                raise NotFound(f"HTTP {code}")
            last = OSError(f"HTTP {code}")
        except Fatal:
            raise
        except NotFound:
            raise
        except OSError as e:
            last = e
        time.sleep(min(2 ** i, 20))
    raise last


# ------------------------------------------------------------- tag selection
def wheel_fields(fn):
    m = re.match(r"^(?P<n>[^-]+)-(?P<v>[^-]+)(?:-(?P<b>\d[^-]*))?-(?P<py>[^-]+)-(?P<abi>[^-]+)-(?P<plat>[^-]+)\.whl$", fn)
    return m.groupdict() if m else None


def wheel_score(fn, py, glibc):
    """None = unusable for CPython `py` on linux x86_64 with this glibc; higher = better."""
    f = wheel_fields(fn)
    if not f:
        return None
    M, m = py
    pys, abis, plats = f["py"].split("."), f["abi"].split("."), f["plat"].split(".")
    plat_ok = False
    for p in plats:
        if p == "any":
            plat_ok = True
        elif p.endswith("x86_64") and p.startswith("manylinux"):
            mm = re.match(r"manylinux_(\d+)_(\d+)_x86_64", p)
            need = (int(mm.group(1)), int(mm.group(2))) if mm else MANYLINUX.get(p.split("_x86_64")[0])
            if need and need <= glibc:
                plat_ok = True
    if not plat_ok:
        return None
    exact = f"cp{M}{m}"
    if exact in pys and (exact in abis or "abi3" in abis):
        return 4 if exact in abis else 3
    for t in pys:
        mm = re.match(r"cp3(\d+)$", t)
        if mm and int(mm.group(1)) <= m and "abi3" in abis:
            return 3
    if any(t in (f"py{M}", f"py{M}{m}", "py3", "py2.py3") for t in pys) or ("py2" in pys and "py3" in pys):
        return 2 if "none" in abis else None
    return None


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def norm(n):
    return re.sub(r"[-_.]+", "_", n).lower()


def find_url(net, index, pin, py, glibc, tries):
    base = f"{index.rstrip('/')}/{pin['name']}/"
    page = get(net, base, tries).decode("utf-8", "replace")
    lp = Links(); lp.feed(page)
    best = None
    for href in lp.links:
        clean = href.split("#")[0]
        fn = urllib.parse.unquote(clean.rsplit("/", 1)[-1])
        sm = re.search(r"#sha256=([0-9a-f]{64})$", href)
        sha = sm.group(1) if sm else None
        if py == PINNED_PY:
            if sha and sha in pin["hashes"]:
                return urllib.parse.urljoin(base, clean), fn, sha
            continue
        f = wheel_fields(fn)
        if not f or norm(f["n"]) != norm(pin["name"]) or f["v"] != pin["version"]:
            continue
        s = wheel_score(fn, py, glibc)
        if s is not None and (best is None or s > best[0]):
            best = (s, urllib.parse.urljoin(base, clean), fn, sha)
    if best:
        return best[1], best[2], best[3]
    raise NotFound("no file with the pinned hash in the index (mirror out of date?)" if py == PINNED_PY
                   else f"no wheel of {pin['name']}=={pin['version']} for CPython {py[0]}.{py[1]} linux x86_64 in the index")


def download(net, url, dest_dir, fn, want_sha, tries):
    part = os.path.join(dest_dir, fn + ".part")
    last = "no attempt made"
    for attempt in range(tries):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        try:
            get(net, url, 2, out=part, start=have)
            got = sha_file(part)
            if want_sha is None or got == want_sha:
                os.replace(part, os.path.join(dest_dir, fn))
                return got
            last = f"sha256 mismatch (got {got[:12]}..., lock says {str(want_sha)[:12]}...) -- a proxy altered the file or the mirror serves another build"
            os.remove(part)               # corrupt or wrong file: start over
        except (OSError, NotFound) as e:
            last = str(e)[:300] or e.__class__.__name__
            time.sleep(min(2 ** attempt, 20))
    raise RuntimeError(f"download kept failing; last error: {last}")


def pip_fallback(a, py):
    """Second transport: the host's own pip (its trust store / proxy settings / mirror config) downloading exactly the locked,
    hash-checked wheels for the target interpreter.  Used when direct downloads keep failing."""
    bundle = SYSTEM_BUNDLE if os.path.isfile(SYSTEM_BUNDLE) else None
    extra = extra_cas(a.cafile)
    if extra:
        fd, bundle = tempfile.mkstemp(suffix=".pem"); os.close(fd)
        with open(bundle, "wb") as out:
            for f in ([SYSTEM_BUNDLE] if os.path.isfile(SYSTEM_BUNDLE) else []) + extra:
                out.write(open(f, "rb").read() + b"\n")
    cmd = [sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--no-deps", "--require-hashes", "-r", a.lock, "-d", a.dest,
           "--python-version", f"{py[0]}.{py[1]}", "--implementation", "cp", "--abi", f"cp{py[0]}{py[1]}", "--abi", "abi3", "--abi", "none",
           "--index-url", a.index, "--retries", "6", "--timeout", "60"]
    for plat in ("manylinux2014_x86_64", "manylinux_2_17_x86_64", "manylinux_2_28_x86_64", "manylinux_2_5_x86_64", "manylinux1_x86_64", "linux_x86_64"):
        cmd += ["--platform", plat]
    if bundle:
        cmd += ["--cert", bundle]
    print("\nFalling back to the host's pip (" + " ".join(cmd[:4]) + " ...)", flush=True)
    r = subprocess.run(cmd)
    if r.returncode != 0:
        print("""
Neither transport got through. What the two errors together mean:
  * curl "HTTP 502" for files + pip "self-signed certificate in certificate chain" = a TLS-inspecting proxy sits between this
    machine and pypi.org / files.pythonhosted.org, and THIS machine does not trust the proxy's root certificate (or the proxy
    refuses file downloads).
  Fix, in this order:
    1. docker/net-doctor.sh --fix           (finds the proxy root CA your browser already trusts and copies it to docker/ca/)
    2. python3 docker/fetch-wheels.py --cafile /path/to/proxy-root.pem     (a PEM your network team can give you)
    3. ask the network team to allow files.pythonhosted.org (the .whl files live there, not on pypi.org), or give you an internal
       mirror:  PIP_INDEX_URL=https://mirror.example/simple python3 docker/fetch-wheels.py
    4. fetch the wheels on any machine WITH open internet:  python3 docker/fetch-wheels.py --dest wheels, then copy backend/wheels/
       here (the install checks every sha256 against requirements.lock, so a copied folder is safe).
Do NOT disable certificate checking.""", flush=True)
        return False
    sums = {}
    for f in os.listdir(a.dest):
        if f.endswith(".whl"):
            sums[f] = sha_file(os.path.join(a.dest, f))
    with open(os.path.join(a.dest, "SHA256SUMS"), "w") as f:
        for fn in sorted(sums):
            f.write(f"{sums[fn]}  {fn}\n")
    print(f"\nwheelhouse ready via pip: {len(sums)} wheels in {a.dest}")
    return True


def main():
    ap = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    ap.add_argument("--lock", default=os.path.join(ROOT, "backend", "requirements.lock"))
    ap.add_argument("--dest", default=os.path.join(ROOT, "backend", "wheels"))
    ap.add_argument("--index", default=os.environ.get("PIP_INDEX_URL", "https://pypi.org/simple"))
    ap.add_argument("--cafile", default=os.environ.get("PIP_CERT") or os.environ.get("SSL_CERT_FILE"))
    ap.add_argument("--tries", type=int, default=6)
    ap.add_argument("--transport", choices=("auto", "curl", "python"), default="auto")
    ap.add_argument("--python", default="3.11", help="CPython the wheels are for (3.11 = the Docker image; use the SERVER's python for a native install)")
    ap.add_argument("--glibc", default="2.28", help="oldest glibc the wheels may need (manylinux_2_28 -> 2.28; Ubuntu 22.04+ has >= 2.35)")
    ap.add_argument("--probe", action="store_true", help="only test that the index serves the first pinned file, then exit")
    a = ap.parse_args()
    py = tuple(int(x) for x in a.python.split(".")[:2])
    glibc = tuple(int(x) for x in a.glibc.split(".")[:2])
    os.makedirs(a.dest, exist_ok=True)
    net = make_net(a.transport, a.cafile)
    pins = parse_lock(a.lock)
    if a.probe:
        return probe(net, a, pins[0], py, glibc)
    print(f"transport: {net.name}   index: {a.index}   CPython {py[0]}.{py[1]}   {len(pins)} packages -> {a.dest}")
    failed, streak, sums = [], 0, {}
    for n, p in enumerate(pins, 1):
        tag = f"[{n}/{len(pins)}] {p['name']}=={p['version']}"
        have = [f for f in os.listdir(a.dest) if f.endswith(".whl") and wheel_fields(f) and norm(wheel_fields(f)["n"]) == norm(p["name"])
                and wheel_fields(f)["v"] == p["version"] and wheel_score(f, py, glibc) is not None]
        done = None
        for f in have:
            h = sha_file(os.path.join(a.dest, f))
            if py != PINNED_PY or h in p["hashes"]:
                done = (f, h); break
        if done:
            print(f"{tag}  already here"); sums[done[0]] = done[1]; streak = 0
            continue
        try:
            url, fn, sha = find_url(net, a.index, p, py, glibc, a.tries)
            h = download(net, url, a.dest, fn, sha if py == PINNED_PY else sha, a.tries)
            sums[fn] = h
            if py == PINNED_PY and h not in p["hashes"]:
                raise RuntimeError("hash differs from the lock")
            print(f"{tag}  downloaded {fn}"); streak = 0
        except Fatal as e:
            print(f"{tag}  FAILED: {e}\n\nStopping: retrying cannot fix this.", file=sys.stderr); sys.exit(3)
        except Exception as e:
            print(f"{tag}  FAILED: {e}", file=sys.stderr); failed.append(p["name"]); streak += 1
            if streak >= 3:
                if pip_fallback(a, py):
                    return 0
                print(f"\n3 packages in a row could not be downloaded: the index is not serving files "
                      f"(HTTP 502/timeouts from a mirror or proxy?). Stopping instead of grinding through {len(pins) - n} more.\n"
                      f"Try again later, use another index (PIP_INDEX_URL=https://<mirror>/simple), or copy the .whl files from a machine\n"
                      f"that can reach PyPI into {a.dest} (existing files are verified and kept).", file=sys.stderr)
                sys.exit(3)
    with open(os.path.join(a.dest, "SHA256SUMS"), "w") as f:
        for fn in sorted(sums):
            f.write(f"{sums[fn]}  {fn}\n")
    if failed:
        if pip_fallback(a, py):
            return 0
        print(f"\n{len(failed)} package(s) failed: {', '.join(failed)}\nRun it again (finished files are kept), or set PIP_INDEX_URL to another mirror.", file=sys.stderr)
        sys.exit(1)
    print(f"\nwheelhouse ready: {len([f for f in os.listdir(a.dest) if f.endswith('.whl')])} wheels in {a.dest}")


def probe(net, a, pin, py, glibc):
    """Real test of what the build needs: the first PINNED file, not an arbitrary old package."""
    print(f"probe: {pin['name']}=={pin['version']} via {net.name} from {a.index}")
    try:
        url, fn, sha = find_url(net, a.index, pin, py, glibc, 3)
    except Fatal as e:
        print(f"  FAIL  certificate: {e}"); return 3
    except (NotFound, OSError) as e:
        print(f"  FAIL  index page: {e}"); return 1
    print(f"  ok    index lists {fn}")
    try:
        code, _ = net.fetch(url, out=os.devnull) if net.name == "curl" else net.fetch(url, out=os.devnull)
    except Fatal as e:
        print(f"  FAIL  certificate: {e}"); return 3
    except OSError as e:
        print(f"  FAIL  file download: {e}"); return 1
    print(("  ok    " if code in (200, 206) else "  FAIL  ") + f"wheel file download: HTTP {code}")
    try:
        mc, _ = net.fetch(url + ".metadata", out=os.devnull)
    except (OSError, Fatal):
        mc = 0
    print(f"  {'ok   ' if mc in (200, 404) else 'note '} .metadata file: HTTP {mc}" +
          ("" if mc in (200, 404) else "  (pip inside docker build needs it; this script does not -> wheelhouse route)"))
    return 0 if code in (200, 206) else 1


if __name__ == "__main__":
    sys.exit(main() or 0)
