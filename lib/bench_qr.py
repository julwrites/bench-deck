"""Zero-dependency ISO/IEC 18004 QR Code encoder (Byte mode, ECC Level M, Versions 1-10).

Renders crisp SVG (for the Bench Deck PWA pairing modal) and UTF-8 half-block
art (for terminal display in `bench-web`).
"""
from __future__ import annotations

from typing import Callable

# GF(256) tables with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]

# Version -> (alignment_coords, ecc_per_block, group1_blocks, group1_data, group2_blocks, group2_data)
# ISO/IEC 18004 Table 9 for Error Correction Level M (15% recovery), Versions 1..10 (up to 213 bytes).
_VERSION_SPEC_M: dict[int, tuple[list[int], int, int, int, int, int]] = {
    1: ([], 10, 1, 16, 0, 0),
    2: ([6, 18], 16, 1, 28, 0, 0),
    3: ([6, 22], 26, 1, 44, 0, 0),
    4: ([6, 26], 18, 2, 32, 0, 0),
    5: ([6, 30], 24, 2, 43, 0, 0),
    6: ([6, 34], 16, 4, 27, 0, 0),
    7: ([6, 22, 38], 18, 4, 31, 0, 0),
    8: ([6, 24, 42], 22, 2, 38, 2, 39),
    9: ([6, 26, 46], 22, 3, 36, 2, 37),
    10: ([6, 28, 50], 26, 4, 43, 1, 44),
}

_ECC_FORMAT_M = 0b00

_MASK_FUNCS: list[Callable[[int, int], bool]] = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
    lambda r, c: ((r * c) % 2) + ((r * c) % 3) == 0,
    lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
    lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ecc_len: int) -> list[int]:
    gen = _rs_generator(ecc_len)
    rem = [0] * ecc_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor != 0:
            for i in range(ecc_len):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def format_info_bits(mask: int, ecc_bits: int = _ECC_FORMAT_M) -> int:
    data = (ecc_bits << 3) | (mask & 0x7)
    rem = data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return ((data << 10) | rem) ^ 0x5412


def version_info_bits(version: int) -> int:
    rem = version << 12
    for shift in range(5, -1, -1):
        if rem & (1 << (shift + 12)):
            rem ^= 0x1F25 << shift
    return (version << 12) | rem


def _select_version(payload_len: int) -> int:
    for version in range(1, 11):
        _align, _ecc, g1_b, g1_d, g2_b, g2_d = _VERSION_SPEC_M[version]
        total_data = g1_b * g1_d + g2_b * g2_d
        count_bits = 8 if version <= 9 else 16
        capacity = (total_data * 8 - 4 - count_bits) // 8
        if payload_len <= capacity:
            return version
    raise ValueError(f"Payload too long for QR Versions 1-10 ({payload_len} bytes)")


def _encode_codewords(payload: bytes, version: int) -> list[int]:
    _align, ecc_len, g1_b, g1_d, g2_b, g2_d = _VERSION_SPEC_M[version]
    total_data = g1_b * g1_d + g2_b * g2_d
    count_bits = 8 if version <= 9 else 16

    bits: list[int] = []

    def push_bits(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Byte mode indicator = 0100
    push_bits(0b0100, 4)
    push_bits(len(payload), count_bits)
    for b in payload:
        push_bits(b, 8)

    max_bits = total_data * 8
    terminator = min(4, max_bits - len(bits))
    push_bits(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = [
        sum(bits[i + j] << (7 - j) for j in range(8))
        for i in range(0, len(bits), 8)
    ]
    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(data_bytes) < total_data:
        data_bytes.append(pad_cycle[pad_idx % 2])
        pad_idx += 1

    # Split into RS blocks and compute ECC
    blocks: list[tuple[list[int], list[int]]] = []
    offset = 0
    for count, size in ((g1_b, g1_d), (g2_b, g2_d)):
        for _ in range(count):
            chunk = data_bytes[offset : offset + size]
            offset += size
            blocks.append((chunk, _rs_remainder(chunk, ecc_len)))

    # Interleave data codewords, then ECC codewords
    out: list[int] = []
    max_data = max(len(d) for d, _e in blocks)
    for i in range(max_data):
        for d, _e in blocks:
            if i < len(d):
                out.append(d[i])
    for i in range(ecc_len):
        for _d, e in blocks:
            out.append(e[i])
    return out


def _build_base_matrix(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = 4 * version + 17
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = dark
            is_func[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dark = (
                        dr in (0, 6)
                        or dc in (0, 6)
                        or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                else:
                    dark = False
                set_func(r, c, dark)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Alignment patterns
    coords = _VERSION_SPEC_M[version][0]
    for r0 in coords:
        for c0 in coords:
            if is_func[r0][c0]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_func(r0 + dr, c0 + dc, dark)

    # Reserve format info areas & dark module
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(size - 8, size):
        set_func(8, i, False)
    for i in range(size - 7, size):
        set_func(i, 8, False)
    set_func(size - 8, 8, True)

    # Version info (Versions 7+)
    if version >= 7:
        vbits = version_info_bits(version)
        for i in range(18):
            dark = bool((vbits >> i) & 1)
            set_func(size - 11 + (i % 3), i // 3, dark)
            set_func(i // 3, size - 11 + (i % 3), dark)

    return modules, is_func


def _place_data_bits(
    modules: list[list[bool]],
    is_func: list[list[bool]],
    codewords: list[int],
) -> None:
    size = len(modules)
    bit_stream: list[bool] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bit_stream.append(bool((cw >> shift) & 1))

    idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for c in (col, col - 1):
                if not is_func[row][c]:
                    modules[row][c] = bit_stream[idx] if idx < len(bit_stream) else False
                    idx += 1
        upward = not upward
        col -= 2


def _apply_format_bits(modules: list[list[bool]], mask: int) -> None:
    size = len(modules)
    fbits = format_info_bits(mask)

    def bit(pos: int) -> bool:
        return bool((fbits >> pos) & 1)

    # Copy 1: top-left
    row8_cols = (0, 1, 2, 3, 4, 5, 7, 8)
    for idx, col in enumerate(row8_cols):
        modules[8][col] = bit(14 - idx)
    col8_rows = (7, 5, 4, 3, 2, 1, 0)
    for idx, row in enumerate(col8_rows):
        modules[row][8] = bit(6 - idx)

    # Copy 2: bottom-left + top-right
    for idx in range(7):
        modules[size - 1 - idx][8] = bit(14 - idx)
    modules[size - 8][8] = True
    for idx in range(8):
        modules[8][size - 8 + idx] = bit(7 - idx)


def _penalty_score(modules: list[list[bool]]) -> int:
    size = len(modules)
    score = 0

    # Rule 1: runs of 5+ same color in rows and columns
    for line in modules:
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2

    for c in range(size):
        run = 1
        for r in range(1, size):
            if modules[r][c] == modules[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2

    # Rule 2: 2x2 blocks of same color
    for r in range(size - 1):
        for c in range(size - 1):
            v = modules[r][c]
            if v == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3

    # Rule 3: finder-like 1:1:3:1:1 patterns
    pat1 = (True, False, True, True, True, False, True, False, False, False, False)
    pat2 = (False, False, False, False, True, False, True, True, True, False, True)
    for r in range(size):
        row = modules[r]
        for c in range(size - 10):
            seg = tuple(row[c : c + 11])
            if seg == pat1 or seg == pat2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            seg = tuple(modules[r + k][c] for k in range(11))
            if seg == pat1 or seg == pat2:
                score += 40

    # Rule 4: dark/light balance
    dark_count = sum(1 for row in modules for cell in row if cell)
    total = size * size
    deviation = abs(dark_count * 20 - total * 10) // total
    score += deviation * 10
    return score


def encode_qr(text: str) -> list[list[bool]]:
    """Encode UTF-8 text into a boolean QR module matrix (True = dark module)."""
    payload = text.encode("utf-8")
    version = _select_version(len(payload))
    codewords = _encode_codewords(payload, version)
    base, is_func = _build_base_matrix(version)
    _place_data_bits(base, is_func, codewords)

    size = len(base)
    best_matrix: list[list[bool]] | None = None
    best_score = 10**9

    for mask_id, mask_fn in enumerate(_MASK_FUNCS):
        candidate = [
            [
                (not base[r][c]) if (not is_func[r][c] and mask_fn(r, c)) else base[r][c]
                for c in range(size)
            ]
            for r in range(size)
        ]
        _apply_format_bits(candidate, mask_id)
        score = _penalty_score(candidate)
        if score < best_score:
            best_score = score
            best_matrix = candidate

    assert best_matrix is not None
    return best_matrix


def render_svg(text: str, quiet_zone: int = 4) -> str:
    """Render a high-contrast SVG QR code with a white quiet zone."""
    matrix = encode_qr(text)
    size = len(matrix)
    dim = size + quiet_zone * 2
    path_parts: list[str] = []
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                path_parts.append(f"M{c + quiet_zone},{r + quiet_zone}h1v1h-1z")
    d = "".join(path_parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'shape-rendering="crispEdges" role="img" aria-label="Bench Deck pairing QR code">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<path d="{d}" fill="#000000"/>'
        f"</svg>"
    )


def render_terminal(text: str, quiet_zone: int = 2) -> str:
    """Render a compact UTF-8 half-block QR code for terminal display (light background)."""
    matrix = encode_qr(text)
    size = len(matrix)
    padded: list[list[bool]] = []
    blank = [False] * (size + quiet_zone * 2)
    for _ in range(quiet_zone):
        padded.append(blank)
    for row in matrix:
        padded.append([False] * quiet_zone + row + [False] * quiet_zone)
    for _ in range(quiet_zone):
        padded.append(blank)

    # Invert for dark terminals: dark QR module = space on dark bg? No, explicit ANSI black-on-white!
    lines: list[str] = []
    height = len(padded)
    for r in range(0, height, 2):
        top = padded[r]
        bottom = padded[r + 1] if r + 1 < height else blank
        chars: list[str] = []
        for t, b in zip(top, bottom):
            if t and b:
                chars.append("█")
            elif t and not b:
                chars.append("▀")
            elif not t and b:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("\x1b[30;47m" + "".join(chars) + "\x1b[0m")
    return "\n".join(lines)
