#!/usr/bin/env python3
"""Run scenarios from CI / cron and fail the build on a regression.  Standard library only.

  export MS_URL=https://marketsim.example  MS_USER=ci  MS_PASSWORD=...        (or --url/--user, --password-file)
  scenario_ci.py --group nightly                       # run a scenario group in order
  scenario_ci.py --scenarios 12,15,19 --target sim-clean --build-label $GIT_SHA
  scenario_ci.py --group nightly --target hub --hub MYHUB --junit out.xml

Exit code: 0 all scenarios passed (or have no baseline yet with --allow-no-baseline), 1 failures, 2 usage/connection error,
3 timeout.  Runs that need a manual hub reset in between are not suitable for unattended use: reset_mode defaults to "none".
"""
import argparse
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from xml.sax.saxutils import quoteattr


class Api:
    def __init__(self, url, insecure=False):
        self.url = url.rstrip("/")
        self.token = None
        self.ctx = ssl._create_unverified_context() if insecure else None

    def call(self, method, path, body=None):
        req = urllib.request.Request(self.url + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {self.token}"} if self.token else {})})
        try:
            with urllib.request.urlopen(req, timeout=60, context=self.ctx) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise SystemExit(_die(2, f"{method} {path} -> HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}"))
        except urllib.error.URLError as e:
            raise SystemExit(_die(2, f"cannot reach {self.url}: {e.reason}"))


def _die(code, msg):
    print(f"scenario_ci: {msg}", file=sys.stderr)
    return code


def junit(path, name, results):
    fails = sum(1 for r in results if r["state"] not in ("pass", "no_baseline"))
    out = [f'<?xml version="1.0" encoding="UTF-8"?>', f'<testsuite name={quoteattr(name)} tests="{len(results)}" failures="{fails}">']
    for r in results:
        out.append(f'  <testcase classname="scenarios" name={quoteattr(r.get("name", "?"))} time="{r.get("seconds") or 0}">')
        if r["state"] not in ("pass", "no_baseline"):
            msg = r.get("error") or f'state={r["state"]} diff_orders={r.get("diff_orders")}'
            out.append(f"    <failure message={quoteattr(str(msg))}/>")
        out.append("  </testcase>")
    out.append("</testsuite>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.getenv("MS_URL"))
    ap.add_argument("--user", default=os.getenv("MS_USER"))
    ap.add_argument("--password-file", help="file holding the password (else MS_PASSWORD)")
    ap.add_argument("--insecure", action="store_true", help="do not verify the TLS certificate")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--group", help="scenario group name")
    g.add_argument("--scenarios", help="comma separated scenario ids, run in this order")
    ap.add_argument("--target", default="sim-clean", help="sim-clean | sim-faulty | hub")
    ap.add_argument("--hub", help="hub name (target hub)")
    ap.add_argument("--build-label", default=os.getenv("GIT_COMMIT", ""))
    ap.add_argument("--reset-mode", default="none")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--junit", help="write JUnit XML here")
    ap.add_argument("--allow-no-baseline", action="store_true", help="a scenario without baseline counts as passed (default: also passed, reported)")
    a = ap.parse_args(argv)
    if not (a.url and a.user):
        return _die(2, "--url and --user (or MS_URL / MS_USER) are required")
    pw = open(a.password_file).read().strip() if a.password_file else os.getenv("MS_PASSWORD")
    if not pw:
        return _die(2, "no password: --password-file or MS_PASSWORD")
    api = Api(a.url, a.insecure)
    api.token = api.call("POST", "/api/auth/login", {"username": a.user, "password": pw})["access_token"]
    opts = {"target": a.target, "hub_name": a.hub, "build_label": a.build_label, "reset_mode": a.reset_mode}
    if a.group:
        gs = [x for x in api.call("GET", "/api/scenarios/groups")["groups"] if x["name"] == a.group]
        if not gs:
            return _die(2, f"no scenario group named {a.group!r}")
        camp = api.call("POST", f"/api/scenarios/groups/{gs[0]['id']}/run", opts)
    else:
        ids = [int(x) for x in a.scenarios.split(",") if x.strip()]
        camp = api.call("POST", "/api/scenarios/campaigns", {"name": f"ci {time.strftime('%Y-%m-%d %H:%M')}", "scenario_ids": ids, **opts})
    cid = camp["id"]
    print(f"campaign {cid} started", flush=True)
    t0, last = time.time(), -1
    while True:
        c = api.call("GET", f"/api/scenarios/campaigns/{cid}")
        done = len(c.get("results") or [])
        if done != last:
            print(f"  {done}/{len(c.get('suite') or [])} scenarios finished", flush=True)
            last = done
        if c["status"] in ("done", "cancelled", "error"):
            break
        if c.get("awaiting_reset"):
            api.call("POST", f"/api/scenarios/campaigns/{cid}/cancel")
            return _die(2, "campaign waits for a manual hub reset; use reset_mode none or a reset hook for unattended runs")
        if time.time() - t0 > a.timeout:
            api.call("POST", f"/api/scenarios/campaigns/{cid}/cancel")
            return _die(3, f"timed out after {a.timeout}s")
        time.sleep(3)
    res = c.get("results") or []
    for r in res:
        print(f"  {r['state']:<12} {r.get('name', '?')}  (diff orders {r.get('diff_orders')}, {r.get('seconds')}s)")
    if a.junit:
        junit(a.junit, a.group or f"campaign {cid}", res)
    bad = [r for r in res if r["state"] not in ("pass", "no_baseline")]
    if c["status"] != "done":
        return _die(1, f"campaign ended as {c['status']}: {c.get('error') or ''}")
    print("PASS" if not bad else f"FAIL: {len(bad)} of {len(res)} scenarios")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
