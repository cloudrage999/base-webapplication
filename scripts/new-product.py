#!/usr/bin/env python3
"""Turn a copy of App Base into a new product.

    git clone app-base my-product && cd my-product
    python3 scripts/new-product.py --slug my-product --name "My" --accent "Product" \
        --tagline "What it is for" --icon Rocket

Renames every identity token in tracked text files (containers, volumes, systemd units, metrics,
Grafana dashboards, database, browser storage keys, page title) and sets the brand in
frontend-src/src/app/product.tsx. Safe to run once on a fresh copy; it refuses to run twice.
"""
import argparse
import os
import re
import subprocess
import sys

BINARY = ('.pdf', '.docx', '.png', '.jpg', '.jpeg', '.gif', '.ico', '.woff', '.woff2', '.ttf', '.gz', '.br', '.zip', '.bundle')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--slug', required=True, help='folder and repository name, e.g. delta-studio')
    ap.add_argument('--name', required=True, help='first part of the brand, e.g. Delta')
    ap.add_argument('--accent', default='', help='coloured second part of the brand, e.g. Studio')
    ap.add_argument('--tagline', required=True)
    ap.add_argument('--icon', default='Boxes', help='lucide-react icon name')
    a = ap.parse_args()

    if not re.fullmatch(r'[a-z][a-z0-9]*(-[a-z0-9]+)*', a.slug):
        sys.exit('slug: lower-case letters, digits and single dashes, e.g. delta-studio')
    root = subprocess.check_output(['git', 'rev-parse', '--show-toplevel'], text=True).strip()
    os.chdir(root)
    if not os.path.exists('docker/monitoring/grafana/dashboards/appbase.json'):
        sys.exit('this copy has already been renamed (no appbase dashboard found)')

    words = a.slug.split('-')
    ident = ''.join(words)                                   # deltastudio
    camel = words[0] + ''.join(w.capitalize() for w in words[1:])   # deltaStudio
    pascal = ''.join(w.capitalize() for w in words)          # DeltaStudio
    title = f'{a.name} {a.accent}'.strip()                   # Delta Studio
    pairs = [
        ('App Base', title), ('AppBase', pascal), ('appBase', camel), ('APPBASE', ident.upper()),
        ('app-base', a.slug), ('app_base', a.slug.replace('-', '_')),
        ('app_db', f'{ident}_db'), ('APP_DB', f'{ident.upper()}_DB'), ('Appbase', ident.capitalize()), ('appbase', ident),
        ('app base', title.lower()),
    ]

    changed = 0
    for f in subprocess.check_output(['git', 'ls-files'], text=True).splitlines():
        if f.endswith(BINARY) or f == 'scripts/new-product.py' or not os.path.isfile(f):
            continue
        try:
            with open(f, encoding='utf-8', newline='') as fh:
                s = fh.read()
        except UnicodeDecodeError:
            continue
        t = s
        for old, new in pairs:
            t = t.replace(old, new)
        if t != s:
            with open(f, 'w', encoding='utf-8', newline='') as fh:
                fh.write(t)
            changed += 1

    for f in subprocess.check_output(['git', 'ls-files'], text=True).splitlines():
        base = os.path.basename(f)
        if 'appbase' in base or 'app-base' in base:
            new = os.path.join(os.path.dirname(f), base.replace('appbase', ident).replace('app-base', a.slug))
            subprocess.check_call(['git', 'mv', f, new])

    p = 'frontend-src/src/app/product.tsx'
    s = open(p, encoding='utf-8').read()
    s = re.sub(r"import \{ \w+, type LucideIcon \} from 'lucide-react'", f"import {{ {a.icon}, type LucideIcon }} from 'lucide-react'", s, count=1)
    s = re.sub(r"name: '[^']*', accent: '[^']*',", f"name: {a.name!r}, accent: {a.accent!r},".replace('"', "'"), s, count=1)
    s = re.sub(r"tagline: '[^']*',", "tagline: " + repr(a.tagline).replace('"', "'") + ",", s, count=1)
    s = re.sub(r"icon: \w+ as LucideIcon", f"icon: {a.icon} as LucideIcon", s, count=1)
    open(p, 'w', encoding='utf-8').write(s)

    fix_csp_hash()
    print(f'{title}: {changed} files renamed (slug {a.slug}, id {ident}, database {ident}_db). Review with git status, then commit.')


def fix_csp_hash():
    """nginx allows index.html's one inline script by its SHA-256; renaming changes the script, so update the hash."""
    import base64
    import hashlib
    html = open('frontend-src/index.html', encoding='utf-8').read()
    inline = re.findall(r'<script>(.*?)</script>', html, re.S)
    if len(inline) != 1:
        return
    digest = 'sha256-' + base64.b64encode(hashlib.sha256(inline[0].encode('utf-8')).digest()).decode()
    conf = open('docker/nginx.conf', encoding='utf-8', newline='').read()
    conf = re.sub(r"'sha256-[A-Za-z0-9+/=]+'", f"'{digest}'", conf)
    open('docker/nginx.conf', 'w', encoding='utf-8', newline='').write(conf)


if __name__ == '__main__':
    main()
