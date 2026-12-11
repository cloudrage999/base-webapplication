"""Shared helpers for the test kit: API client against the local backend (127.0.0.1:8000)."""
import json, urllib.request, urllib.error, time
BASE = 'http://127.0.0.1:8000'
USER, PW = 'admin', 'Test#Admin2026x'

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
