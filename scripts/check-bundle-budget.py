#!/usr/bin/env python3
"""Fail if the first-load JavaScript grows past its budget (gzip KB). Run after `vite build`:  python3 scripts/check-bundle-budget.py
Initial load = the entry chunk + every chunk it imports statically (modulepreload).  The 3D engine, scenes and tabs are lazy and are NOT counted."""
import gzip, os, re, sys
D = os.path.join(os.path.dirname(__file__), "..", "frontend-src", "dist")
BUDGET_INITIAL_KB = int(os.environ.get("BUDGET_INITIAL_KB", "260"))   # measured 2026-11: ~236 KB gz
BUDGET_ENTRY_KB = int(os.environ.get("BUDGET_ENTRY_KB", "165"))        # measured 2026-11: 150 KB gz
html = open(os.path.join(D, "index.html"), encoding="utf-8").read()
gz = lambda rel: len(gzip.compress(open(os.path.join(D, rel.lstrip("/").removeprefix("static/")), "rb").read(), 6)) / 1024
entry = re.search(r'<script[^>]+type="module"[^>]+src="([^"]+)"', html).group(1)
pre = re.findall(r'<link rel="modulepreload"[^>]+href="([^"]+)"', html)
sizes = {f: gz(f) for f in [entry, *pre]}
total, e = sum(sizes.values()), sizes[entry]
for f, s in sorted(sizes.items(), key=lambda x: -x[1]): print(f"  {s:6.1f} KB gz  {os.path.basename(f)}")
print(f"initial JS {total:.0f} KB gz (budget {BUDGET_INITIAL_KB}), entry {e:.0f} KB gz (budget {BUDGET_ENTRY_KB})")
sys.exit(1 if total > BUDGET_INITIAL_KB or e > BUDGET_ENTRY_KB else 0)
