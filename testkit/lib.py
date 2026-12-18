"""Shared helpers for the test kit: API client against the local backend (KIT_API, default 127.0.0.1:8000)."""
import json, os, urllib.request, urllib.error, time
BASE = os.environ.get('KIT_API', 'http://127.0.0.1:8000')
USER, PW = os.environ.get('KIT_USER', 'admin'), os.environ.get('KIT_PW', 'Test#Admin2026x')
WS = BASE.replace('http', 'ws', 1)                  # the same backend, for WebSocket tests

class Api:
    def __init__(self):
        self.tok = None
    def call(self, method, path, body=None, raw=False):
        req = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={'content-type': 'application/json', **({'authorization': f'Bearer {self.tok}'} if self.tok else {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                b = r.read()
                return b if raw else (json.loads(b) if b else None)
        except urllib.error.HTTPError as e:
            return {'_error': e.code, '_body': e.read().decode()[:300]}
    def login(self):
        r = self.call('POST', '/api/auth/login', {'username': USER, 'password': PW}); self.tok = r['access_token']; return r
