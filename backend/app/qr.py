"""A small QR Code encoder (ISO/IEC 18004): byte mode, error-correction level M, versions 1-20, mask chosen by the standard
penalty rules. Used for the multi-factor enrolment QR (otpauth:// URI), rendered as SVG. No third-party package (the
installation is offline). Verified against an independent decoder in the tests (OpenCV, when available)."""
from typing import List

_ECC_M = [10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26]       # per block, versions 1..20
_BLOCKS_M = [1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16]


def _raw_modules(ver: int) -> int:
    r = (16 * ver + 128) * ver + 64
    if ver >= 2:
        n = ver // 7 + 2
        r -= (25 * n - 10) * n - 55
        if ver >= 7:
            r -= 36
    return r


def _data_codewords(ver: int) -> int:
    return _raw_modules(ver) // 8 - _ECC_M[ver - 1] * _BLOCKS_M[ver - 1]


def _rs_mul(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> List[int]:
    res = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            res[j] = _rs_mul(res[j], root)
            if j + 1 < degree:
                res[j] ^= res[j + 1]
        root = _rs_mul(root, 2)
    return res


def _rs_remainder(data: List[int], div: List[int]) -> List[int]:
    res = [0] * len(div)
    for b in data:
        f = b ^ res.pop(0)
        res.append(0)
        for i, c in enumerate(div):
            res[i] ^= _rs_mul(c, f)
    return res


def _bit(x: int, i: int) -> bool:
    return (x >> i) & 1 != 0


class _Qr:
    def __init__(self, ver: int, codewords: List[int]):
        self.ver, self.size = ver, ver * 4 + 17
        n = self.size
        self.m = [[False] * n for _ in range(n)]
        self.f = [[False] * n for _ in range(n)]
        self._function_patterns()
        self._draw_codewords(self._interleave(codewords))
        best, best_mask = None, 0
        for mask in range(8):                                   # try all masks, keep the lowest penalty
            self._apply_mask(mask)
            self._format_bits(mask)
            p = self._penalty()
            if best is None or p < best:
                best, best_mask = p, mask
            self._apply_mask(mask)                              # undo (XOR)
        self._apply_mask(best_mask)
        self._format_bits(best_mask)

    def _set(self, x, y, dark):
        self.m[y][x] = dark
        self.f[y][x] = True

    def _function_patterns(self):
        n = self.size
        for i in range(n):
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        self._set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = self._align_positions()
        last = len(pos) - 1
        for i, a in enumerate(pos):
            for j, b in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == last) or (i == last and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self._set(a + dx, b + dy, max(abs(dx), abs(dy)) != 1)
        self._format_bits(0)
        if self.ver >= 7:
            rem = self.ver
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = self.ver << 12 | rem
            for i in range(18):
                b = _bit(bits, i)
                a, c = n - 11 + i % 3, i // 3
                self._set(a, c, b)
                self._set(c, a, b)

    def _align_positions(self) -> List[int]:
        if self.ver == 1:
            return []
        num = self.ver // 7 + 2
        step = (self.ver * 8 + num * 3 + 5) // (num * 4 - 4) * 2
        return list(reversed([self.size - 7 - i * step for i in range(num - 1)] + [6]))

    def _format_bits(self, mask: int):
        data = 0 << 3 | mask                                   # level M = 0b00
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        n = self.size
        for i in range(6):
            self._set(8, i, _bit(bits, i))
        self._set(8, 7, _bit(bits, 6))
        self._set(8, 8, _bit(bits, 7))
        self._set(7, 8, _bit(bits, 8))
        for i in range(9, 15):
            self._set(14 - i, 8, _bit(bits, i))
        for i in range(8):
            self._set(n - 1 - i, 8, _bit(bits, i))
        for i in range(8, 15):
            self._set(8, n - 15 + i, _bit(bits, i))
        self._set(8, n - 8, True)

    def _interleave(self, data: List[int]) -> List[int]:
        ver = self.ver
        nblocks, ecclen = _BLOCKS_M[ver - 1], _ECC_M[ver - 1]
        raw = _raw_modules(ver) // 8
        nshort = nblocks - raw % nblocks
        shortlen = raw // nblocks
        div = _rs_divisor(ecclen)
        blocks, k = [], 0
        for i in range(nblocks):
            dat = data[k:k + shortlen - ecclen + (0 if i < nshort else 1)]
            k += len(dat)
            ecc = _rs_remainder(dat, div)
            if i < nshort:
                dat = dat + [0]
            blocks.append(dat + ecc)
        out = []
        for i in range(len(blocks[0])):
            for j, b in enumerate(blocks):
                if i != shortlen - ecclen or j >= nshort:
                    out.append(b[i])
        return out

    def _draw_codewords(self, data: List[int]):
        n, i = self.size, 0
        right = n - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(n):
                for j in range(2):
                    x = right - j
                    up = ((right + 1) & 2) == 0
                    y = n - 1 - vert if up else vert
                    if not self.f[y][x] and i < len(data) * 8:
                        self.m[y][x] = _bit(data[i >> 3], 7 - (i & 7))
                        i += 1
            right -= 2

    def _apply_mask(self, mask: int):
        f = [lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
             lambda x, y: (x // 3 + y // 2) % 2 == 0, lambda x, y: x * y % 2 + x * y % 3 == 0,
             lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0, lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0][mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.f[y][x] and f(x, y):
                    self.m[y][x] = not self.m[y][x]

    def _penalty(self) -> int:
        n, m, p = self.size, self.m, 0
        for rows in (m, [list(c) for c in zip(*m)]):           # N1: runs of 5+ same colour; N3: finder-like patterns
            for row in rows:
                run, prev = 0, None
                for v in row:
                    if v == prev:
                        run += 1
                        if run == 5:
                            p += 3
                        elif run > 5:
                            p += 1
                    else:
                        run, prev = 1, v
                s = "".join("1" if v else "0" for v in row)
                p += 40 * (s.count("10111010000") + s.count("00001011101"))
        for y in range(n - 1):                                 # N2: 2x2 blocks
            for x in range(n - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    p += 3
        dark = sum(v for row in m for v in row)                # N4: dark balance
        p += abs(dark * 20 - n * n * 10) // (n * n) * 10
        return p


def encode(text: str) -> List[List[bool]]:
    data = text.encode("utf-8")
    for ver in range(1, 21):
        cap = _data_codewords(ver)
        cnt_bits = 8 if ver < 10 else 16
        if 4 + cnt_bits + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("text too long for a version 1-20 QR code")
    bits: List[int] = []
    put = lambda val, n: bits.extend((val >> i) & 1 for i in reversed(range(n)))  # noqa: E731
    put(0b0100, 4)
    put(len(data), cnt_bits)
    for b in data:
        put(b, 8)
    put(0, min(4, cap * 8 - len(bits)))
    put(0, (-len(bits)) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(words) < cap:
        words.append(pad)
        pad ^= 0xEC ^ 0x11
    return _Qr(ver, words).m


def svg(text: str, scale: int = 6, border: int = 4, dark: str = "#111827", light: str = "#ffffff") -> str:
    m = encode(text)
    n = len(m) + 2 * border
    path = "".join(f"M{x + border},{y + border}h1v1h-1z" for y, row in enumerate(m) for x, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n * scale}" height="{n * scale}" shape-rendering="crispEdges">'
            f'<rect width="100%" height="100%" fill="{light}"/><path d="{path}" fill="{dark}"/></svg>')
