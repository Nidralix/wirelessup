"""Pure-Python ISO/IEC 18004 QR encoder (Byte mode, Versions 1-4, EC Level L).

ponytail: Versions 1-4 EC-L are all single-RS-block (max 78 UTF-8 bytes),
which covers every LAN IPv4/hostname URL without multi-block interleaving.
Upgrade path: add RS block-interleaving table if payloads > 78 bytes are ever needed.
"""

# (version, size, data_codewords, ec_codewords, alignment_centers)
_VERSIONS = (
    (1, 21, 19, 7, ()),
    (2, 25, 34, 10, (18,)),
    (3, 29, 55, 15, (22,)),
    (4, 33, 80, 20, (26,)),
)

# Precomputed ISO/IEC 18004 BCH(15,5) ^ 0x5412 format bitstrings for EC-L (01) + masks 0..7
_FORMAT_L = (0x77C4, 0x72F3, 0x7DAA, 0x789D, 0x662F, 0x6318, 0x6C41, 0x6976)

_MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
)


def _gf_mul(a: int, b: int) -> int:
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1D
        b >>= 1
    return res


def _rs_ec(data: list[int], ec_count: int) -> list[int]:
    gen = [1]
    root = 1
    for _ in range(ec_count):
        nxt = [0] * (len(gen) + 1)
        for i, g in enumerate(gen):
            nxt[i] ^= g
            nxt[i + 1] ^= _gf_mul(g, root)
        gen = nxt
        root = _gf_mul(root, 2)
    rem = [0] * ec_count
    for b in data:
        factor = b ^ rem.pop(0)
        rem.append(0)
        if factor:
            for i in range(ec_count):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def _place_format(grid: list[list[bool]], size: int, fmt: int) -> None:
    bits = [(fmt >> (14 - i)) & 1 == 1 for i in range(15)]
    coords_1 = (
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    )
    coords_2 = (
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    )
    for (r, c), bit in zip(coords_1, bits):
        grid[r][c] = bit
    for (r, c), bit in zip(coords_2, bits):
        grid[r][c] = bit


def _penalty(grid: list[list[bool]]) -> int:
    size = len(grid)
    score = 0
    for line in grid:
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
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    dark = sum(cell for row in grid for cell in row)
    ratio_diff = abs(dark * 100 // (size * size) - 50)
    score += (ratio_diff // 5) * 10
    return score


def encode_matrix(text: str) -> list[list[bool]]:
    raw = text.encode("utf-8")
    chosen = None
    for spec in _VERSIONS:
        if len(raw) <= spec[2] - 2:
            chosen = spec
            break
    if chosen is None:
        raise ValueError(f"QR payload too long ({len(raw)} bytes; max 78)")
    _, size, data_cw, ec_cw, aligns = chosen

    # Byte mode indicator (0100) + 8-bit length + UTF-8 bytes
    bits = [0, 1, 0, 0]
    for i in range(7, -1, -1):
        bits.append((len(raw) >> i) & 1)
    for b in raw:
        for i in range(7, -1, -1):
            bits.append((b >> i) & 1)

    cap_bits = data_cw * 8
    bits.extend([0] * min(4, cap_bits - len(bits)))
    while len(bits) % 8:
        bits.append(0)

    cw = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i : i + 8]:
            val = (val << 1) | b
        cw.append(val)
    pad = (0xEC, 0x11)
    idx = 0
    while len(cw) < data_cw:
        cw.append(pad[idx & 1])
        idx += 1
    cw.extend(_rs_ec(cw, ec_cw))
    all_bits = [bool((byte >> i) & 1) for byte in cw for i in range(7, -1, -1)]

    base = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        base[r][c] = val
        func[r][c] = True

    # Finder patterns + separators
    for tr, tc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = tr + dr, tc + dc
                if 0 <= r < size and 0 <= c < size:
                    in_box = 0 <= dr <= 6 and 0 <= dc <= 6
                    dark = in_box and (dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4))
                    set_func(r, c, dark)

    # Timing patterns
    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Alignment pattern (Versions 2-4 have one center at (size-7, size-7))
    for a in aligns:
        for dr in range(-2, 3):
            for dc in range(-2, 3):
                set_func(a + dr, a + dc, max(abs(dr), abs(dc)) != 1)

    # Reserve format info + fixed dark module
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(size - 8, size):
        set_func(8, i, False)
        set_func(i, 8, False)
    set_func(size - 8, 8, True)

    # Place data + EC bits in standard zig-zag order
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    base[r][c] = all_bits[bit_idx] if bit_idx < len(all_bits) else False
                    bit_idx += 1
        upward = not upward
        col -= 2

    # Evaluate all 8 masks and pick lowest penalty
    best_grid = None
    best_score = 10**9
    for mask_id, mask_fn in enumerate(_MASKS):
        cand = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not func[r][c] and mask_fn(r, c):
                    cand[r][c] = not cand[r][c]
        _place_format(cand, size, _FORMAT_L[mask_id])
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand

    return best_grid


def to_svg(text: str, module_px: int = 6) -> str:
    grid = encode_matrix(text)
    size = len(grid)
    quiet = 4
    total = size + quiet * 2
    px = total * module_px
    parts = [
        f"M{c + quiet},{r + quiet}h1v1h-1z"
        for r, row in enumerate(grid)
        for c, cell in enumerate(row)
        if cell
    ]
    path_d = "".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{px}" height="{px}" '
        f'viewBox="0 0 {total} {total}" shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<path d="{path_d}" fill="#000000"/></svg>'
    )


def to_terminal(text: str) -> str:
    grid = encode_matrix(text)
    size = len(grid)
    quiet = 2
    padded = [[False] * (size + quiet * 2) for _ in range(quiet)]
    for row in grid:
        padded.append([False] * quiet + row + [False] * quiet)
    padded.extend([[False] * (size + quiet * 2) for _ in range(quiet)])

    # Render inverted (white background via bright glyphs) so dark terminals scan cleanly
    lines = []
    for r in range(0, len(padded), 2):
        top = padded[r]
        bot = padded[r + 1] if r + 1 < len(padded) else [False] * len(top)
        chars = []
        for t, b in zip(top, bot):
            # False = white module (lit glyph on dark terminal), True = black module (blank)
            if not t and not b:
                chars.append("█")
            elif not t and b:
                chars.append("▀")
            elif t and not b:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return "\n".join(lines)
