"""Zero-dependency ISO/IEC 18004 byte-mode QR code SVG encoder (Versions 1-10, EC-L).

Used as a reliable fallback when the optional ``qrcode`` package is not installed,
ensuring the Android Phone Pairing card always renders a genuinely scannable QR code.
"""

from __future__ import annotations

import base64
from xml.sax.saxutils import escape

# Version 1..10 EC Level L: (total_codewords, ec_codewords_per_block, num_blocks_g1, data_cw_g1, num_blocks_g2, data_cw_g2)
_VERSION_SPECS_L: dict[int, tuple[int, int, int, int, int, int]] = {
    1: (26, 7, 1, 19, 0, 0),
    2: (44, 10, 1, 34, 0, 0),
    3: (70, 15, 1, 55, 0, 0),
    4: (100, 20, 1, 80, 0, 0),
    5: (134, 26, 1, 108, 0, 0),
    6: (172, 18, 2, 68, 0, 0),
    7: (196, 20, 2, 78, 0, 0),
    8: (242, 24, 2, 97, 0, 0),
    9: (292, 30, 2, 116, 0, 0),
    10: (346, 18, 2, 68, 2, 69),
}

# Alignment pattern center coordinates per version (ISO/IEC 18004 Annex E)
_ALIGNMENT_CENTERS: dict[int, list[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

# Format info bits for EC Level L (01) and masks 0..7, BCH(15,5) masked with 101010000010010
_FORMAT_INFO_L: list[int] = [
    0x77C4,  # mask 0
    0x72F3,  # mask 1
    0x7DAA,  # mask 2
    0x789D,  # mask 3
    0x662F,  # mask 4
    0x6318,  # mask 5
    0x6C41,  # mask 6
    0x6976,  # mask 7
]

# Version info 18-bit BCH(18,6) codes for versions 7..10
_VERSION_INFO: dict[int, int] = {
    7: 0x07C94,
    8: 0x085BC,
    9: 0x09A99,
    10: 0x0A4D3,
}

# GF(256) exp/log tables with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D)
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


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        new_poly = [0] * (len(poly) + 1)
        root = _GF_EXP[i]
        for j, coef in enumerate(poly):
            new_poly[j] ^= coef
            new_poly[j + 1] ^= _gf_mul(coef, root)
        poly = new_poly
    return poly


def _rs_encode(data: list[int], ec_count: int) -> list[int]:
    gen = _rs_generator_poly(ec_count)
    buf = list(data) + [0] * ec_count
    for i in range(len(data)):
        factor = buf[i]
        if factor != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], factor)
    return buf[len(data):]


def _choose_version(data_len: int) -> int:
    for version in range(1, 11):
        _, _, g1_blocks, g1_cw, g2_blocks, g2_cw = _VERSION_SPECS_L[version]
        total_data_cw = g1_blocks * g1_cw + g2_blocks * g2_cw
        cc_bits = 8 if version <= 9 else 16
        # 4-bit mode indicator + char count + payload bytes + 0-bit padding overhead
        max_bytes = (total_data_cw * 8 - 4 - cc_bits) // 8
        if data_len <= max_bytes:
            return version
    raise ValueError(f"QR payload too long ({data_len} bytes; max 271 bytes for Versions 1-10 EC-L).")


def _encode_data_codewords(payload_bytes: bytes, version: int) -> list[int]:
    _, _, g1_blocks, g1_cw, g2_blocks, g2_cw = _VERSION_SPECS_L[version]
    total_data_cw = g1_blocks * g1_cw + g2_blocks * g2_cw
    cc_bits = 8 if version <= 9 else 16

    bits: list[int] = []

    def push(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode indicator
    push(len(payload_bytes), cc_bits)
    for b in payload_bytes:
        push(b, 8)

    capacity_bits = total_data_cw * 8
    terminator_len = min(4, capacity_bits - len(bits))
    push(0, terminator_len)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords: list[int] = []
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i : i + 8]:
            byte = (byte << 1) | bit
        codewords.append(byte)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < total_data_cw:
        codewords.append(pad_bytes[pad_idx % 2])
        pad_idx += 1
    return codewords


def _interleave_codewords(data_cw: list[int], version: int) -> list[int]:
    _, ec_cw, g1_blocks, g1_cw, g2_blocks, g2_cw = _VERSION_SPECS_L[version]
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for _ in range(g1_blocks):
        blk = data_cw[pos : pos + g1_cw]
        pos += g1_cw
        blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_cw))
    for _ in range(g2_blocks):
        blk = data_cw[pos : pos + g2_cw]
        pos += g2_cw
        blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_cw))

    result: list[int] = []
    max_data_len = max(len(b) for b in blocks)
    for i in range(max_data_len):
        for blk in blocks:
            if i < len(blk):
                result.append(blk[i])
    for i in range(ec_cw):
        for eb in ec_blocks:
            result.append(eb[i])
    return result


def _mask_condition(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _build_base_matrix(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = 17 + 4 * version
    modules = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_mod(r: int, c: int, val: bool) -> None:
        modules[r][c] = val
        reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    in_outer = dr in (0, 6) or dc in (0, 6)
                    in_inner = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_mod(r, c, in_outer or in_inner)
                else:
                    set_mod(r, c, False)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    centers = _ALIGNMENT_CENTERS[version]
    for cy in centers:
        for cx in centers:
            if reserved[cy][cx]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    set_mod(cy + dr, cx + dc, val)

    # Timing patterns
    for i in range(8, size - 8):
        val = i % 2 == 0
        if not reserved[6][i]:
            set_mod(6, i, val)
        if not reserved[i][6]:
            set_mod(i, 6, val)

    # Dark module
    set_mod(4 * version + 9, 8, True)

    # Reserve format info areas
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
    for i in range(7):
        reserved[size - 1 - i][8] = True

    # Version info for versions >= 7
    if version >= 7:
        v_bits = _VERSION_INFO[version]
        for i in range(18):
            bit = bool((v_bits >> i) & 1)
            r = size - 11 + (i % 3)
            c = i // 3
            set_mod(r, c, bit)
            set_mod(c, r, bit)

    return modules, reserved


def _place_format_info(matrix: list[list[bool]], mask_id: int) -> None:
    size = len(matrix)
    bits = _FORMAT_INFO_L[mask_id]

    def bit_at(idx: int) -> bool:
        return bool((bits >> idx) & 1)

    # Top-left copy
    for i in range(6):
        matrix[8][i] = bit_at(14 - i)
    matrix[8][7] = bit_at(8)
    matrix[8][8] = bit_at(7)
    matrix[7][8] = bit_at(6)
    for i in range(6):
        matrix[5 - i][8] = bit_at(5 - i)

    # Split copy (top-right and bottom-left)
    for i in range(7):
        matrix[size - 1 - i][8] = bit_at(14 - i)
    for i in range(8):
        matrix[8][size - 8 + i] = bit_at(7 - i)


def _penalty_score(matrix: list[list[bool]]) -> int:
    size = len(matrix)
    score = 0

    # Rule 1: consecutive runs >= 5
    for line_iter in (matrix, [[matrix[r][c] for r in range(size)] for c in range(size)]):
        for row in line_iter:
            run = 1
            for i in range(1, size):
                if row[i] == row[i - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run = 1
            if run >= 5:
                score += run - 2

    # Rule 2: 2x2 same-color blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = matrix[r][c]
            if matrix[r][c + 1] == v and matrix[r + 1][c] == v and matrix[r + 1][c + 1] == v:
                score += 3

    # Rule 4: dark module balance
    dark = sum(1 for row in matrix for cell in row if cell)
    pct = (dark * 100) // (size * size)
    score += (abs(pct - 50) // 5) * 10
    return score


def encode_qr_matrix(payload: str) -> list[list[bool]]:
    """Encode a UTF-8 string into a boolean QR module matrix (True = dark module)."""
    payload_bytes = (payload or "").encode("utf-8")
    if not payload_bytes:
        raise ValueError("QR payload must not be empty.")
    version = _choose_version(len(payload_bytes))
    data_cw = _encode_data_codewords(payload_bytes, version)
    stream = _interleave_codewords(data_cw, version)

    data_bits: list[bool] = []
    for cw in stream:
        for shift in range(7, -1, -1):
            data_bits.append(bool((cw >> shift) & 1))

    base_modules, reserved = _build_base_matrix(version)
    size = len(base_modules)

    # Zig-zag placement of data bits
    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        row_range = range(size - 1, -1, -1) if upward else range(size)
        for r in row_range:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    if bit_idx < len(data_bits):
                        base_modules[r][c] = data_bits[bit_idx]
                        bit_idx += 1
        upward = not upward
        col -= 2

    best_matrix: list[list[bool]] | None = None
    best_score = 1 << 30
    for mask_id in range(8):
        cand = [list(row) for row in base_modules]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _mask_condition(mask_id, r, c):
                    cand[r][c] = not cand[r][c]
        _place_format_info(cand, mask_id)
        sc = _penalty_score(cand)
        if sc < best_score:
            best_score = sc
            best_matrix = cand

    assert best_matrix is not None
    return best_matrix


def render_qr_svg(payload: str, *, border: int = 4, dark: str = "#0f172a", light: str = "#ffffff") -> str:
    """Render a scannable SVG QR code string for the given payload."""
    matrix = encode_qr_matrix(payload)
    size = len(matrix)
    vb = size + 2 * border
    paths: list[str] = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                paths.append(f"M{c + border},{r + border}h1v1h-1z")
    d = "".join(paths)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" '
        f'width="100%" height="100%" shape-rendering="crispEdges" role="img" '
        f'aria-label="{escape("JARVIS Pairing QR Code")}">'
        f'<rect width="{vb}" height="{vb}" fill="{escape(light)}"/>'
        f'<path d="{d}" fill="{escape(dark)}"/></svg>'
    )


def build_svg_qr_data_uri(payload: str) -> str:
    """Return a base64 SVG data URI for the encoded QR code."""
    svg = render_qr_svg(payload)
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"
