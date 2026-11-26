"""QR 코드 만들기 (11/20). 시연용 응답 주소를 화면에 띄우려고 둔다. 외부 패키지 없이 표준(ISO/IEC 18004)대로 만든다.

바이트 모드, 오류 정정 M, 버전 1~10(주소 213바이트까지). 마스크는 벌점(연속, 2×2 덩어리, 밝기 균형)이 가장 작은 것.
"""

from __future__ import annotations

# 오류 정정 M의 버전별 블록당 정정 코드워드 수와 블록 수 (버전 1~10)
_ECC_PER_BLOCK_M = (None, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26)
_BLOCKS_M = (None, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5)
_FORMAT_M = 0                     # 형식 정보의 오류 정정 수준 비트 (L=1, M=0, Q=3, H=2)
MAX_VERSION = 10

_MASKS = (
    lambda x, y: (x + y) % 2,
    lambda x, y: y % 2,
    lambda x, y: x % 3,
    lambda x, y: (x + y) % 3,
    lambda x, y: (x // 3 + y // 2) % 2,
    lambda x, y: x * y % 2 + x * y % 3,
    lambda x, y: (x * y % 2 + x * y % 3) % 2,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2,
)


def _raw_modules(ver: int) -> int:
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        k = ver // 7 + 2
        n -= (25 * k - 10) * k - 55
        if ver >= 7:
            n -= 36
    return n


def _data_codewords(ver: int) -> int:
    return _raw_modules(ver) // 8 - _ECC_PER_BLOCK_M[ver] * _BLOCKS_M[ver]


def _align_positions(ver: int) -> list[int]:
    if ver == 1:
        return []
    k = ver // 7 + 2
    size = ver * 4 + 17
    step = (ver * 8 + k * 3 + 5) // (k * 4 - 4) * 2
    return sorted([size - 7 - i * step for i in range(k - 1)] + [6])


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    res = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            res[j] = _gf_mul(res[j], root)
            if j + 1 < degree:
                res[j] ^= res[j + 1]
        root = _gf_mul(root, 0x02)
    return res


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    res = [0] * len(divisor)
    for b in data:
        factor = b ^ res.pop(0)
        res.append(0)
        for i, coef in enumerate(divisor):
            res[i] ^= _gf_mul(coef, factor)
    return res


def _encode_data(payload: bytes) -> tuple[int, list[int]]:
    for ver in range(1, MAX_VERSION + 1):
        count_bits = 8 if ver <= 9 else 16
        cap = _data_codewords(ver) * 8
        if 4 + count_bits + 8 * len(payload) <= cap:
            break
    else:
        raise ValueError(f"QR로 만들기에 너무 긴 주소입니다 ({len(payload)}바이트, 버전 {MAX_VERSION} 상한)")
    bits: list[int] = []

    def put(val: int, n: int) -> None:
        bits.extend((val >> i) & 1 for i in reversed(range(n)))

    put(0b0100, 4)
    put(len(payload), count_bits)
    for b in payload:
        put(b, 8)
    put(0, min(4, cap - len(bits)))
    put(0, (-len(bits)) % 8)
    pad = 0xEC
    while len(bits) < cap:
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    return ver, [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]


def _interleave(ver: int, data: list[int]) -> list[int]:
    nblocks, ecclen = _BLOCKS_M[ver], _ECC_PER_BLOCK_M[ver]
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
        for j, blk in enumerate(blocks):
            if i != shortlen - ecclen or j >= nshort:
                out.append(blk[i])
    return out


class _Grid:
    def __init__(self, ver: int):
        self.ver, self.size = ver, ver * 4 + 17
        self.m = [[False] * self.size for _ in range(self.size)]
        self.f = [[False] * self.size for _ in range(self.size)]

    def set_f(self, x: int, y: int, dark: bool) -> None:
        self.m[y][x], self.f[y][x] = dark, True

    def functions(self) -> None:
        n = self.size
        for i in range(n):
            self.set_f(6, i, i % 2 == 0)
            self.set_f(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        self.set_f(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = _align_positions(self.ver)
        last = len(pos) - 1
        for i, ax in enumerate(pos):
            for j, ay in enumerate(pos):
                if (i, j) in ((0, 0), (0, last), (last, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set_f(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self.format_bits(0)
        if self.ver >= 7:
            rem = self.ver
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = self.ver << 12 | rem
            for i in range(18):
                b = (bits >> i) & 1 == 1
                a, c = n - 11 + i % 3, i // 3
                self.set_f(a, c, b)
                self.set_f(c, a, b)

    def format_bits(self, mask: int) -> None:
        n = self.size
        data = _FORMAT_M << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412

        def bit(i: int) -> bool:
            return (bits >> i) & 1 == 1

        for i in range(6):
            self.set_f(8, i, bit(i))
        self.set_f(8, 7, bit(6))
        self.set_f(8, 8, bit(7))
        self.set_f(7, 8, bit(8))
        for i in range(9, 15):
            self.set_f(14 - i, 8, bit(i))
        for i in range(8):
            self.set_f(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_f(8, n - 15 + i, bit(i))
        self.set_f(8, n - 8, True)

    def codewords(self, data: list[int]) -> None:
        n, i = self.size, 0
        for right in range(n - 1, 0, -2):
            if right <= 6:
                right -= 1
            for vert in range(n):
                for j in range(2):
                    x = right - j
                    up = (right + 1) & 2 == 0
                    y = n - 1 - vert if up else vert
                    if not self.f[y][x] and i < len(data) * 8:
                        self.m[y][x] = (data[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1

    def apply_mask(self, mask: int) -> None:
        fn = _MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.f[y][x] and fn(x, y) == 0:
                    self.m[y][x] = not self.m[y][x]

    def penalty(self) -> int:
        n, m, score = self.size, self.m, 0
        for line in [m[y] for y in range(n)] + [[m[y][x] for y in range(n)] for x in range(n)]:
            run, prev = 0, None
            for v in line:
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run, prev = 1, v
            if run >= 5:
                score += run - 2
        for y in range(n - 1):
            for x in range(n - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(v for row in m for v in row)
        score += abs(dark * 20 - n * n * 10) // (n * n) * 10
        return score


def matrix(text: str) -> list[list[bool]]:
    """글을 QR 모듈 행렬로 (True가 검은 칸). 테두리 여백은 넣지 않는다."""
    ver, data = _encode_data(text.encode("utf-8"))
    g = _Grid(ver)
    g.functions()
    g.codewords(_interleave(ver, data))
    best, best_mask = None, 0
    for mask in range(8):
        g.apply_mask(mask)
        g.format_bits(mask)
        p = g.penalty()
        if best is None or p < best:
            best, best_mask = p, mask
        g.apply_mask(mask)
    g.apply_mask(best_mask)
    g.format_bits(best_mask)
    return g.m


def svg(text: str, scale: int = 6, border: int = 4) -> str:
    m = matrix(text)
    n = len(m) + border * 2
    rects = "".join(f'<rect x="{x + border}" y="{y + border}" width="1" height="1"/>'
                    for y, row in enumerate(m) for x, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n * scale}" height="{n * scale}" '
            f'shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/><g fill="#000">{rects}</g></svg>')


def png(text: str, scale: int = 8, border: int = 4) -> bytes:
    """Pillow로 그린 PNG (python-pptx와 함께 깔려 있음)."""
    import io

    from PIL import Image

    m = matrix(text)
    n = len(m) + border * 2
    img = Image.new("1", (n, n), 1)
    px = img.load()
    for y, row in enumerate(m):
        for x, v in enumerate(row):
            if v:
                px[x + border, y + border] = 0
    img = img.resize((n * scale, n * scale), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
