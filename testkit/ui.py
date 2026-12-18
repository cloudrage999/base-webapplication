"""Playwright helpers: a logged-in page on the dev server, console/network error capture, screenshots."""
import os, sys, time, json
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', '/opt/pw-browsers')
from playwright.sync_api import sync_playwright
URL = os.environ.get('KIT_UI') or os.environ.get('UI_URL', 'http://127.0.0.1:5173/static/')
USER, PW = os.environ.get('KIT_USER', 'admin'), os.environ.get('KIT_PW', 'Test#Admin2026x')

class Session:
    def __enter__(self):
        self.p = sync_playwright().start()
        self.b = self.p.chromium.launch(args=['--no-sandbox'])
        self.ctx = self.b.new_context(viewport={'width': 1600, 'height': 950})
        self.page = self.ctx.new_page()
        self.errors, self.failed = [], []
        self.page.on('console', lambda m: self.errors.append(f'{m.type}: {m.text[:200]}') if m.type in ('error',) else None)
        self.page.on('pageerror', lambda e: self.errors.append(f'pageerror: {str(e)[:200]}'))
        self.page.on('response', lambda r: self.failed.append(f'{r.status} {r.url[-90:]}') if r.status >= 400 else None)
        return self
    def __exit__(self, *a):
        self.b.close(); self.p.stop()
    def login(self):
        pg = self.page; pg.goto(URL); pg.wait_for_timeout(1500)
        pg.fill('input[autocomplete="username"], input[name="username"], #username', USER)
        pg.fill('input[type="password"]', PW)
        pg.keyboard.press('Enter'); pg.wait_for_timeout(2500)
        return pg
    def shot(self, name):
        path = f'/tmp/shots/{name}.png'; os.makedirs('/tmp/shots', exist_ok=True); self.page.screenshot(path=path); return path
