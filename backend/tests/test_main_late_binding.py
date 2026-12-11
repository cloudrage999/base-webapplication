"""Modules reach runtime objects owned by main.py through `_main.<name>` (a late-bound proxy). A name that main.py does not
define only fails when that code path runs -- in production, on the first response from the hub. An "unused import" cleanup
once removed `_scn_evidence` that way and every hub response crashed. This test resolves every `_main.<name>` statically."""
import ast, glob, os, sys

APP = os.path.join(os.path.dirname(__file__), "..", "app")
sys.path.insert(0, APP)
os.environ.setdefault("JWT_SECRET", "x")
os.environ.setdefault("ENVIRONMENT", "development")


def _main_names():
    tree = ast.parse(open(os.path.join(APP, "main.py"), encoding="utf-8-sig").read())
    names = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): names.add(n.name)
        elif isinstance(n, ast.Import): names |= {(a.asname or a.name).split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom): names |= {a.asname or a.name for a in n.names}
        elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                names |= {x.id for x in ast.walk(t) if isinstance(x, ast.Name)}
    return names


def test_every_main_attribute_used_by_other_modules_exists():
    defined, missing = _main_names(), []
    for f in glob.glob(os.path.join(APP, "**", "*.py"), recursive=True):
        if os.path.basename(f) == "main.py": continue
        src = open(f, encoding="utf-8-sig").read()
        if 'sys.modules["main"]' not in src: continue
        for n in ast.walk(ast.parse(src)):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "_main" and n.attr not in defined:
                missing.append("%s: _main.%s" % (os.path.relpath(f, APP), n.attr))
    assert not missing, "main.py does not define: " + ", ".join(sorted(set(missing)))


def test_every_internal_attribute_reference_resolves():
    """`import x` / `from pkg import mod` of an internal module followed by `x.name` must find `name` (catches names an import
    cleanup removed, which otherwise fail only when that code path runs)."""
    import importlib
    mods = {}
    for f in glob.glob(os.path.join(APP, "**", "*.py"), recursive=True):
        rel = os.path.relpath(f, APP)[:-3].replace(os.sep, ".")
        if rel.endswith("__init__") or rel.startswith("tests"): continue
        try: mods[rel] = importlib.import_module(rel)
        except Exception: continue                      # optional dependency missing in this environment
    bad = set()
    for f in glob.glob(os.path.join(APP, "**", "*.py"), recursive=True):
        tree = ast.parse(open(f, encoding="utf-8-sig").read()); alias = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                alias.update({a.asname or a.name: a.name for a in n.names if a.name in mods})
            elif isinstance(n, ast.ImportFrom) and n.module:
                for a in n.names:
                    if n.module + "." + a.name in mods: alias[a.asname or a.name] = n.module + "." + a.name
                    elif n.module in mods and not hasattr(mods[n.module], a.name): bad.add("%s: from %s import %s" % (os.path.relpath(f, APP), n.module, a.name))
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in alias and not hasattr(mods[alias[n.value.id]], n.attr):
                bad.add("%s: %s.%s" % (os.path.relpath(f, APP), alias[n.value.id], n.attr))
    assert not bad, sorted(bad)
