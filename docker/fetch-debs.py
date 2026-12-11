#!/usr/bin/env python3
"""Download the OS packages the backend image needs (ca-certificates curl libaio1 unzip + whatever they depend on and the base
image does not already have) with THIS machine's network, so `docker build` needs no apt access:

  python3 docker/fetch-debs.py                      # -> backend/debs/*.deb  (Dockerfile installs them with dpkg when present)
  DEBIAN_MIRRORS="https://mirror.example/debian,https://other/debian" python3 docker/fetch-debs.py
  SECURITY_MIRRORS="https://security.debian.org/debian-security" ...

Why: inside `docker build` apt talks plain HTTP (port 80) to deb.debian.org; many networks block that or only allow HTTPS
through a proxy the build does not use. The host usually can reach a mirror over HTTPS (curl/proxy settings of this shell).

What it does: reads the package list that python:3.11-slim-bookworm already has (docker run, no network), downloads the
Debian package indexes over HTTPS from the first mirror that answers, resolves the dependency closure of the wanted
packages, downloads each .deb and checks its sha256 against the index. When `gpgv` and the Debian archive keyring exist on
this host the index is also verified through InRelease (otherwise TLS to the mirror is the only protection; a warning says so).
Exit codes: 0 done, 1 failed (retry or set DEBIAN_MIRRORS).
"""
import gzip, hashlib, lzma, os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST = os.path.join(ROOT, "backend", "debs")
BASE = os.environ.get("BASE_IMAGE", "python:3.11-slim-bookworm")
SUITE = os.environ.get("DEBIAN_SUITE", "bookworm")
WANT = os.environ.get("DEB_PACKAGES", "ca-certificates curl libaio1 unzip").split()
MIRRORS = [m.strip().rstrip("/") for m in os.environ.get("DEBIAN_MIRRORS", "").split(",") if m.strip()] + [
    "https://deb.debian.org/debian", "https://ftp.debian.org/debian", "https://mirrors.kernel.org/debian",
    "https://ftp.de.debian.org/debian", "https://mirror.arvancloud.ir/debian", "https://mirrors.pardisco.co/debian"]
SEC_MIRRORS = [m.strip().rstrip("/") for m in os.environ.get("SECURITY_MIRRORS", "").split(",") if m.strip()] + [
    "https://security.debian.org/debian-security", "https://deb.debian.org/debian-security"]
KEYRING = "/usr/share/keyrings/debian-archive-keyring.gpg"


def say(*a): print(*a, flush=True)


def curl(url, out, tries=3, timeout=60, what=""):
    """Download with a visible progress line; a connection that stalls (under 2 KB/s for 25 s) is cut early instead of waiting for the full timeout."""
    for t in range(tries):
        say("  ..    %sdownloading %s (try %d/%d)" % (what + " - " if what else "", url.split("//", 1)[-1][:90], t + 1, tries))
        r = subprocess.run(["curl", "-fsSL", "--connect-timeout", "15", "--speed-limit", "2048", "--speed-time", "25", "-m", str(timeout), "-o", out, url], capture_output=True, text=True)
        if r.returncode == 0:
            try: say("  ..    got %d KB" % (os.path.getsize(out) // 1024))
            except OSError: pass
            return True
        say("  ..    failed (curl exit %d%s)" % (r.returncode, ": " + r.stderr.strip()[:100] if r.stderr.strip() else ""))
        time.sleep(1 + t)
    return False


# ---- Debian version comparison (policy 5.6.12) ---------------------------------------------------------------------
def _order(c):
    if c == "~": return -1
    if c.isdigit(): return 0
    if c.isalpha(): return ord(c)
    return ord(c) + 256


def _cmp_part(a, b):
    while a or b:
        i = 0
        while (i < len(a) and not a[i].isdigit()) or (i < len(b) and not b[i].isdigit()):
            ac = _order(a[i]) if i < len(a) and not a[i].isdigit() else 0
            bc = _order(b[i]) if i < len(b) and not b[i].isdigit() else 0
            if ac != bc: return -1 if ac < bc else 1
            i += 1
        a, b = a[i:], b[i:]
        i = 0
        while i < len(a) and a[i].isdigit(): i += 1
        j = 0
        while j < len(b) and b[j].isdigit(): j += 1
        x, y = int(a[:i] or 0), int(b[:j] or 0)
        if x != y: return -1 if x < y else 1
        a, b = a[i:], b[j:]
    return 0


def _split(v):
    epoch = 0
    if ":" in v: e, v = v.split(":", 1); epoch = int(e)
    rev = "0"
    if "-" in v: v, rev = v.rsplit("-", 1)
    return epoch, v, rev


def vcmp(a, b):
    ea, ua, ra = _split(a); eb, ub, rb = _split(b)
    if ea != eb: return -1 if ea < eb else 1
    return _cmp_part(ua, ub) or _cmp_part(ra, rb)


def satisfies(ver, op, want):
    c = vcmp(ver, want)
    return {"<<": c < 0, "<": c <= 0, "<=": c <= 0, "=": c == 0, ">=": c >= 0, ">": c >= 0, ">>": c > 0}[op]


# ---- index parsing / dependency resolution ---------------------------------------------------------------------------
def parse_packages(text):
    out = []
    for block in text.split("\n\n"):
        d, key = {}, None
        for line in block.split("\n"):
            if line[:1] in " \t" and key: d[key] += "\n" + line
            elif ":" in line: key, v = line.split(":", 1); d[key] = v.strip()
        if "Package" in d and "Version" in d: out.append(d)
    return out


def clauses(field):
    for part in (field or "").split(","):
        alts = []
        for alt in part.split("|"):
            m = re.match(r"\s*([^\s(:]+)(?::\w+)?\s*(?:\((<<|<=|=|>=|>>|<|>)\s*([^)]+)\))?", alt)
            if m: alts.append((m.group(1), m.group(2), (m.group(3) or "").strip()))
        if alts: yield alts


def resolve(want, installed, provided, index):
    """installed: {name: version}; provided: names provided by installed packages; index: {name: [stanza]} -> {name: stanza}"""
    best = {n: max(v, key=lambda s: _Key(s["Version"])) for n, v in index.items()}
    chosen, queue, notes = {}, list(want), []
    ok_now = lambda n, op, v: n in installed and (not op or satisfies(installed[n], op, v))
    def pick(n, op, v):
        cands = [s for s in index.get(n, []) if not op or satisfies(s["Version"], op, v)]
        return max(cands, key=lambda s: _Key(s["Version"])) if cands else None
    while queue:
        name = queue.pop()
        if name in chosen: continue
        st = pick(name, None, "")
        if not st: raise SystemExit("package %s is not in the Debian index (suite/mirror wrong?)" % name)
        chosen[name] = st
        for alts in clauses(st.get("Pre-Depends", "") + ("," if st.get("Pre-Depends") and st.get("Depends") else "") + st.get("Depends", "")):
            if any(ok_now(n, op, v) or (not op and n in provided) for n, op, v in alts): continue
            if any(n in chosen and (not op or satisfies(chosen[n]["Version"], op, v)) for n, op, v in alts): continue
            for n, op, v in alts:
                s = pick(n, op, v)
                if s:
                    if n in installed and vcmp(s["Version"], installed[n]) <= 0: continue
                    queue.append(n); break
            else:
                notes.append("%s: dependency %s not resolvable (virtual or already provided), ignored" % (name, " | ".join(a[0] for a in alts)))
    return chosen, notes


class _Key:
    def __init__(self, v): self.v = v
    def __lt__(self, o): return vcmp(self.v, o.v) < 0


def installed_in_image():
    r = subprocess.run(["docker", "run", "--rm", "--entrypoint", "dpkg-query", BASE, "-W", "-f", "${Package}\t${Version}\t${Provides}\t${Architecture}\n"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        say("  !!   cannot read the package list of %s (%s); downloading the full closure instead" % (BASE, r.stderr.strip()[:120]))
        return {}, set(), "amd64"
    inst, prov, arch = {}, set(), "amd64"
    for line in r.stdout.splitlines():
        p = line.split("\t")
        if len(p) >= 2:
            inst[p[0]] = p[1]
            for x in (p[2].split(",") if len(p) > 2 else []): prov.add(x.strip().split(" ")[0])
            if len(p) > 3 and p[3] not in ("all", ""): arch = p[3]
    return inst, prov, arch


def fetch_index(base, suite, comp, arch, tmp):
    """Returns (packages text or None). Verifies through InRelease when gpgv + keyring are present."""
    rel = os.path.join(tmp, "InRelease")
    if not curl("%s/dists/%s/InRelease" % (base, suite), rel, tries=2, timeout=40): return None
    sums = None
    if shutil.which("gpgv") and os.path.exists(KEYRING):
        v = subprocess.run(["gpgv", "--keyring", KEYRING, "--output", rel + ".txt", rel], capture_output=True, text=True)
        if v.returncode != 0:
            say("  FAIL  signature of %s/dists/%s/InRelease did not verify; not using this mirror" % (base, suite)); return None
        sums = open(rel + ".txt").read()
    else:
        sums = open(rel, errors="replace").read()
        say("  ..    gpgv/keyring missing on this host: %s trusted by TLS only" % base) if suite == SUITE else None
    for ext, op in (("xz", lzma.open), ("gz", gzip.open)):
        rel_path = "%s/binary-%s/Packages.%s" % (comp, arch, ext)
        f = os.path.join(tmp, "Packages." + ext)
        if not curl("%s/dists/%s/%s" % (base, suite, rel_path), f, tries=2, timeout=180, what="package list (several MB, can take a few minutes on a slow proxy)"): continue
        m = re.search(r"^ ([0-9a-f]{64}) +\d+ %s$" % re.escape(rel_path), sums, re.M)
        if m and hashlib.sha256(open(f, "rb").read()).hexdigest() != m.group(1):
            say("  FAIL  %s does not match its signed checksum" % rel_path); continue
        with op(f, "rt", errors="replace") as fh: return fh.read()
    return None


def main():
    if not shutil.which("curl"): say("curl is required on this host"); return 1
    os.makedirs(DEST, exist_ok=True)
    inst, prov, arch = installed_in_image()
    say("==> OS packages for the backend image (%s, %s): %s" % (SUITE, arch, " ".join(WANT)))
    index, srcs = {}, {}
    tmp = tempfile.mkdtemp()
    try:
        plan = [("main", MIRRORS, SUITE, "main"), ("updates", MIRRORS, SUITE + "-updates", "main"), ("security", SEC_MIRRORS, SUITE + "-security", "main")]
        used = {}
        for label, mirrors, suite, comp in plan:
            txt = None
            for m in mirrors:
                d = os.path.join(tmp, label); os.makedirs(d, exist_ok=True)
                txt = fetch_index(m, suite, comp, arch, d)
                if txt: used[label] = m; break
            if not txt:
                if label == "main": say("  FAIL  no Debian mirror answered over HTTPS from this machine. Set DEBIAN_MIRRORS=https://<a mirror you can reach>/debian and run again."); return 1
                say("  ..    %s index not available (skipped)" % suite); continue
            say("  ok    %s index from %s" % (suite, used[label]))
            for s in parse_packages(txt):
                if s.get("Architecture") in (arch, "all"):
                    index.setdefault(s["Package"], []).append(s); srcs[id(s)] = used[label]
        chosen, notes = resolve(WANT, inst, prov, index)
        for n in notes: say("  ..   ", n)
        keep = set()
        for name, s in sorted(chosen.items()):
            fn = os.path.basename(s["Filename"]); keep.add(fn); dest = os.path.join(DEST, fn)
            if os.path.exists(dest) and hashlib.sha256(open(dest, "rb").read()).hexdigest() == s["SHA256"]:
                say("  have  %s %s" % (name, s["Version"])); continue
            base = srcs[id(s)]
            if not curl("%s/%s" % (base, s["Filename"]), dest + ".part", tries=4, timeout=300): say("  FAIL  download %s" % fn); return 1
            if hashlib.sha256(open(dest + ".part", "rb").read()).hexdigest() != s["SHA256"]: os.remove(dest + ".part"); say("  FAIL  checksum %s" % fn); return 1
            os.replace(dest + ".part", dest); say("  got   %s %s" % (name, s["Version"]))
        for f in os.listdir(DEST):
            if f.endswith(".deb") and f not in keep: os.remove(os.path.join(DEST, f))
        say("==> %d packages in backend/debs (the Dockerfile installs them with dpkg, no apt access needed)" % len(keep))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
