"""Self-hosted image captcha: a short code drawn as distorted pen strokes and sent as a PNG, generated and checked on this server.

Why a PNG and not text, arithmetic or SVG: a challenge sent as text ("7 x 3 + 2") is solved by any script in one line, and an
SVG still carries the structure (one group per letter, its strokes as numbers) that a script can match against the letter shapes
without any image recognition (measured: a 15-line parser read 64 % of them). Here the strokes are rasterised into pixels on the
server: each glyph rotated, skewed, scaled and jittered differently every time, crossed by interference curves of the same inks,
with decoy strokes, specks and a wave distortion across the whole picture. Reading it needs real image recognition.
It is not unbreakable (no captcha is); the real brake on guessing stays the escalating lockout in security_utils. What this adds:
every scripted attempt after a failure must also read a picture.

No new dependency (numpy, already used by the backend, plus zlib), no network, works on an air-gapped deployment. The alphabet
leaves out look-alikes (0/O, 1/I/L, 2/Z, 5/S, 8/B, Q).
"""
from __future__ import annotations

import base64
import colorsys
import math
import secrets
import struct
import zlib

import numpy as np
from typing import Dict, List, Sequence, Tuple

ALPHABET = "ACDEFGHJKMNPRTUVWXY34679"
LENGTH = 5
WIDTH, HEIGHT = 220, 76          # CSS size on the login page
SCALE = 2                        # pixels per CSS pixel: sharp on high-density screens

P = Tuple[float, float]
# Each glyph: strokes on a 10 x 14 grid (y down), drawn as smooth pen lines.
GLYPHS: Dict[str, List[List[P]]] = {
    "A": [[(0, 14), (5, 0), (10, 14)], [(2, 9), (8, 9)]],
    "C": [[(10, 2), (7, 0), (3, 0), (0, 3), (0, 11), (3, 14), (7, 14), (10, 12)]],
    "D": [[(0, 0), (0, 14), (6, 14), (10, 10), (10, 4), (6, 0), (0, 0)]],
    "E": [[(10, 0), (0, 0), (0, 14), (10, 14)], [(0, 7), (7, 7)]],
    "F": [[(10, 0), (0, 0), (0, 14)], [(0, 7), (7, 7)]],
    "G": [[(10, 2), (7, 0), (3, 0), (0, 3), (0, 11), (3, 14), (7, 14), (10, 11), (10, 8), (6, 8)]],
    "H": [[(0, 0), (0, 14)], [(10, 0), (10, 14)], [(0, 7), (10, 7)]],
    "J": [[(10, 0), (10, 11), (7, 14), (3, 14), (0, 11)]],
    "K": [[(0, 0), (0, 14)], [(10, 0), (0, 8)], [(3, 6), (10, 14)]],
    "M": [[(0, 14), (0, 0), (5, 8), (10, 0), (10, 14)]],
    "N": [[(0, 14), (0, 0), (10, 14), (10, 0)]],
    "P": [[(0, 14), (0, 0), (7, 0), (10, 3), (10, 5), (7, 8), (0, 8)]],
    "R": [[(0, 14), (0, 0), (7, 0), (10, 3), (10, 5), (7, 8), (0, 8)], [(5, 8), (10, 14)]],
    "T": [[(0, 0), (10, 0)], [(5, 0), (5, 14)]],
    "U": [[(0, 0), (0, 11), (3, 14), (7, 14), (10, 11), (10, 0)]],
    "V": [[(0, 0), (5, 14), (10, 0)]],
    "W": [[(0, 0), (2.5, 14), (5, 5), (7.5, 14), (10, 0)]],
    "X": [[(0, 0), (10, 14)], [(10, 0), (0, 14)]],
    "Y": [[(0, 0), (5, 7), (10, 0)], [(5, 7), (5, 14)]],
    "3": [[(0, 1), (3, 0), (7, 0), (10, 3), (7, 7), (3, 7)], [(7, 7), (10, 10), (7, 14), (3, 14), (0, 13)]],
    "4": [[(8, 14), (8, 0), (0, 10), (10, 10)]],
    "6": [[(9, 1), (6, 0), (3, 0), (0, 4), (0, 11), (3, 14), (7, 14), (10, 11), (10, 9), (7, 7), (3, 7), (0, 9)]],
    "7": [[(0, 0), (10, 0), (4, 14)]],
    "9": [[(10, 5), (7, 7), (3, 7), (0, 5), (0, 3), (3, 0), (7, 0), (10, 3), (10, 10), (7, 14), (3, 14), (1, 13)]],
}
assert set(GLYPHS) == set(ALPHABET)

_rng = secrets.SystemRandom()          # unpredictable: the picture must not be reproducible from a guessed seed


def _u(a: float, b: float) -> float:
    return _rng.uniform(a, b)


def new_code() -> str:
    return "".join(_rng.choice(ALPHABET) for _ in range(LENGTH))


def _quad(p0: P, c: P, p1: P, n: int = 8) -> List[P]:
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * c[0] + t * t * p1[0], (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * c[1] + t * t * p1[1])
            for t in (i / n for i in range(1, n + 1))]


def _pen_line(points: Sequence[P]) -> List[P]:
    """A pen-like polyline through the points: a slight bow on straight strokes, rounded corners elsewhere."""
    if len(points) == 2:
        (x0, y0), (x1, y1) = points
        c = ((x0 + x1) / 2 + _u(-1.5, 1.5), (y0 + y1) / 2 + _u(-1.5, 1.5))
        return [points[0]] + _quad(points[0], c, points[1])
    out = [points[0]]
    cur = points[0]
    for i in range(1, len(points) - 1):
        mid = ((points[i][0] + points[i + 1][0]) / 2, (points[i][1] + points[i + 1][1]) / 2)
        out += _quad(cur, points[i], mid)
        cur = mid
    out.append(points[-1])
    return out


def _rgb(h: float, s: float, l: float) -> np.ndarray:
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360, l, s)
    return np.array([r, g, b]) * 255


class _Canvas:
    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.img = np.zeros((h, w, 3))
        self.yy, self.xx = np.mgrid[0:h, 0:w].astype(np.float64)

    def blend(self, mask: np.ndarray, color: np.ndarray, alpha: float, ya: int, yb: int, xa: int, xb: int) -> None:
        a = (np.clip(mask, 0, 1) * alpha)[..., None]
        part = self.img[ya:yb, xa:xb]
        self.img[ya:yb, xa:xb] = part * (1 - a) + color * a

    def _box(self, x0: float, y0: float, x1: float, y1: float, pad: float):
        return (int(max(0, min(y0, y1) - pad)), int(min(self.h, max(y0, y1) + pad + 1)),
                int(max(0, min(x0, x1) - pad)), int(min(self.w, max(x0, x1) + pad + 1)))

    def stroke(self, pts: Sequence[P], width: float, color: np.ndarray, alpha: float = 1.0) -> None:
        """Anti-aliased thick polyline with round caps and joins (distance to the nearest segment), drawn in its own box."""
        r = width / 2
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        ya, yb, xa, xb = self._box(min(xs), min(ys), max(xs), max(ys), r + 2)
        if ya >= yb or xa >= xb:
            return
        X, Y = self.xx[ya:yb, xa:xb] + .5, self.yy[ya:yb, xa:xb] + .5
        mask = np.zeros(X.shape)
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            sa, sb, sx, sy = self._box(x0, y0, x1, y1, r + 2)
            sa, sb, sx, sy = sa - ya, sb - ya, sx - xa, sy - xa
            if sa >= sb or sx >= sy:
                continue
            Xs, Ys = X[sa:sb, sx:sy], Y[sa:sb, sx:sy]
            dx, dy = x1 - x0, y1 - y0
            L2 = dx * dx + dy * dy or 1e-9
            t = np.clip(((Xs - x0) * dx + (Ys - y0) * dy) / L2, 0, 1)
            d = np.hypot(Xs - (x0 + t * dx), Ys - (y0 + t * dy))
            np.maximum(mask[sa:sb, sx:sy], np.clip(r + .5 - d, 0, 1), out=mask[sa:sb, sx:sy])
        self.blend(mask, color, alpha, ya, yb, xa, xb)

    def disc(self, cx: float, cy: float, r: float, color: np.ndarray, alpha: float) -> None:
        ya, yb, xa, xb = self._box(cx, cy, cx, cy, r + 2)
        if ya >= yb or xa >= xb:
            return
        d = np.hypot(self.xx[ya:yb, xa:xb] + .5 - cx, self.yy[ya:yb, xa:xb] + .5 - cy)
        self.blend(np.clip(r + .5 - d, 0, 1), color, alpha, ya, yb, xa, xb)


def _png(rgb: np.ndarray) -> bytes:
    h, w, _ = rgb.shape
    a = rgb.astype(np.int16)
    a[:, 1:, :] = (a[:, 1:, :] - rgb[:, :-1, :].astype(np.int16)) % 256          # PNG "Sub" filter: smaller files
    a = a.astype(np.uint8)
    raw = b"".join(b"\x01" + a[y].tobytes() for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def render(code: str) -> bytes:
    """The PNG for a code: a different picture on every call, even for the same code."""
    S = SCALE
    W, H = WIDTH * S, HEIGHT * S
    cv = _Canvas(W, H)
    hue = _rng.randrange(360)
    inks = [_rgb(hue + _rng.randrange(-40, 40), _rng.uniform(.55, .80), _rng.uniform(.28, .42)) for _ in range(3)]
    # background: a soft diagonal gradient, faint blobs
    c0, c1 = _rgb(hue + 180, .60, .94), _rgb(hue + 140, .55, .86)
    t = ((cv.xx / W + cv.yy / H) / 2)[..., None]
    cv.img = c0 * (1 - t) + c1 * t
    for _ in range(14):
        cv.disc(_u(0, W), _u(0, H), _u(4, 16) * S, _rgb(_rng.randrange(360), .5, .7), _u(.10, .25))
    # the code: every glyph its own scale, place, rotation, skew, pen width and ink, every point a little tremor
    cell = (WIDTH - 24) / len(code)
    for i, ch in enumerate(code):
        k = _u(2.0, 2.6)
        cx, cy = 12 + cell * i + cell / 2 + _u(-4, 4), HEIGHT / 2 + _u(-6, 6)
        rot, skew = math.radians(_u(-24, 24)), math.tan(math.radians(_u(-14, 14)))
        cr, sr = math.cos(rot), math.sin(rot)
        width, ink = _u(2.4, 3.8) * S, _rng.choice(inks)
        for stroke in GLYPHS[ch]:
            pts = [(x * k + _u(-.9, .9) - 5 * k, y * k + _u(-.9, .9) - 7 * k) for x, y in stroke]
            line = []
            for x, y in _pen_line(pts):
                x = x + y * skew                                       # skew, rotate, place
                line.append(((cx + x * cr - y * sr) * S, (cy + x * sr + y * cr) * S))
            cv.stroke(line, width, ink)
    # interference: curves through the code in the same inks, so strokes cannot be told apart by colour or width alone
    for _ in range(3):
        p0, p3 = (_u(-10, 20), _u(10, HEIGHT - 10)), (_u(200, 230), _u(10, HEIGHT - 10))
        p1, p2 = (_u(40, 90), _u(0, HEIGHT)), (_u(120, 180), _u(0, HEIGHT))
        curve = [(((1 - t) ** 3 * p0[0] + 3 * (1 - t) ** 2 * t * p1[0] + 3 * (1 - t) * t * t * p2[0] + t ** 3 * p3[0]) * S,
                  ((1 - t) ** 3 * p0[1] + 3 * (1 - t) ** 2 * t * p1[1] + 3 * (1 - t) * t * t * p2[1] + t ** 3 * p3[1]) * S)
                 for t in (j / 40 for j in range(41))]
        cv.stroke(curve, _u(1.2, 2.4) * S, _rng.choice(inks), _u(.55, .85))
    # decoys that look like pieces of letters, and specks
    for _ in range(4):
        x, y, a, ln = _u(10, WIDTH - 10), _u(8, HEIGHT - 8), _u(0, math.pi), _u(6, 14)
        cv.stroke([(x * S, y * S), ((x + math.cos(a) * ln) * S, (y + math.sin(a) * ln) * S)], _u(1.6, 2.8) * S, _rng.choice(inks), .7)
    for _ in range(60):
        cv.disc(_u(0, W), _u(0, H), _u(.5, 1.4) * S, _rng.choice(inks), _u(.3, .8))
    # a wave across the whole picture: columns and rows shifted along sine curves
    img = cv.img
    ax, ay = _u(1.5, 3.0) * S, _u(1.0, 2.0) * S
    fx, fy, px, py = _u(.03, .06) / S, _u(.04, .08) / S, _u(0, 6.3), _u(0, 6.3)
    ys = np.clip((cv.yy + ax * np.sin(cv.xx * fx + px)).round().astype(int), 0, H - 1)
    xs = np.clip((cv.xx + ay * np.sin(cv.yy * fy + py)).round().astype(int), 0, W - 1)
    img = img[ys, xs]
    return _png(np.clip(img, 0, 255).astype(np.uint8))


def data_uri(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def normalize(answer: str) -> str:
    """What the person typed, made comparable: letter case and spaces do not matter."""
    return "".join((answer or "").split()).upper()[:16]
