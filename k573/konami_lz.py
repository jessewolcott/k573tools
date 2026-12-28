"""Konami's LZ compression, used by files in the 573 flash file system (flags & 0xff == 1).

DDRShine and DDR3rdMixFix read flash files with it (ddrfs.FlashFS.read() decompresses with it);
DDRShine also writes with compress(). The 3rd-era programs use the same format as EXTREME.

Format: a control byte, then 8 tokens, one per control bit (LSB first). Bit 0: one literal
byte. Bit 1: a byte b selects the token:
  b < 0x80          long copy, length (b >> 2) + 3, distance ((b & 3) << 8) | next byte
  0x80 <= b < 0xC0  short copy, length ((b >> 4) & 3) + 2, distance (b & 0x0F) + 1
  0xC0 <= b < 0xFF  literal run of (b & 0x3F) + 8 bytes
  0xFF              end of data
A copy from before the start of the output reads zeros.

    from konami_lz import decompress           # or: from k573.konami_lz import decompress
    mdb = decompress(raw_bytes)
"""


def decompress(data, lenient=False):
    """Port of the game's LZ decoder (FUN_8002aa60 in the DDR Extreme main program; the
    3rd-era programs use the same format). data: compressed bytes. Returns the decoded bytes.

    lenient: a stream that runs out before its 0xFF end marker returns what it decoded instead of
    raising (bootleg recompressions; the TIM header says how much of the output is real)."""
    return _partial(data) if lenient else _decode(data)


def _partial(data):
    """decompress(lenient=True): what _decode got to before the data ran out."""
    out = bytearray()
    try:
        _decode(data, out)
    except IndexError:
        pass
    return bytes(out)


def _decode(data, out=None):
    """The decoder; appends to `out` (a new bytearray if None) and returns it as bytes."""
    out = bytearray() if out is None else out
    i = 0; n = len(data)
    while i < n:
        ctrl = data[i]; i += 1
        for _ in range(8):
            if not (ctrl & 1):
                out.append(data[i]); i += 1
            else:
                b = data[i]; i += 1
                if not (b & 0x80):
                    dist = ((b & 3) << 8) | data[i]; i += 1
                    length = (b >> 2) + 3
                elif not (b & 0x40):
                    dist = (b & 0x0F) + 1
                    length = ((b >> 4) & 3) + 2
                else:
                    if b == 0xFF:
                        return bytes(out)
                    length = (b & 0x3F) + 8
                    out += data[i:i + length]; i += length
                    ctrl >>= 1           # a literal run uses up its control bit here
                    continue
                for _ in range(length):
                    p = len(out) - dist
                    out.append(out[p] if p >= 0 else 0)
            ctrl >>= 1
    return bytes(out)


def compress(data: bytes) -> bytes:
    """Greedy LZ encoder producing the format decompress() (and the game) reads.

    Tokens: long copy (len 3-34, dist 1-1023), short copy (len 2-5, dist 1-16),
    literal run (8-70 bytes), single literal; terminated by a flagged 0xFF.
    """
    n = len(data)
    out = bytearray()
    ctrl_pos = -1
    nbits = 8
    heads = {}
    prev = [-1] * n

    def flag(bit):
        nonlocal ctrl_pos, nbits
        if nbits == 8:
            ctrl_pos = len(out)
            out.append(0)
            nbits = 0
        if bit:
            out[ctrl_pos] |= 1 << nbits
        nbits += 1

    def insert(p):
        if p + 2 < n:
            k = data[p:p + 3]
            prev[p] = heads.get(k, -1)
            heads[k] = p

    def best_match(p):
        best_len, best_dist = 0, 0
        if p + 2 < n:
            cand = heads.get(data[p:p + 3], -1)
            tries = 64
            while cand >= 0 and tries:
                dist = p - cand
                if dist > 1023:
                    break
                limit = min(34, n - p)
                ln = 0
                while ln < limit and data[cand + ln] == data[p + ln]:
                    ln += 1
                if ln > best_len:
                    best_len, best_dist = ln, dist
                    if ln == limit:
                        break
                cand = prev[cand]
                tries -= 1
        # short copy: len 2-5, dist 1-16
        for dist in range(1, min(16, p) + 1):
            ln = 0
            while ln < 5 and p + ln < n and data[p - dist + ln] == data[p + ln]:
                ln += 1
            if ln >= 2 and ln > best_len and ln <= 5:
                best_len, best_dist = ln, dist
        return best_len, best_dist

    p = 0
    lits = bytearray()

    def flush_literals():
        nonlocal lits
        i = 0
        while len(lits) - i >= 8:
            run = min(70, len(lits) - i)
            flag(1)
            out.append(0xC0 | (run - 8))
            out.extend(lits[i:i + run])
            i += run
        for b in lits[i:]:
            flag(0)
            out.append(b)
        lits = bytearray()

    while p < n:
        ln, dist = best_match(p)
        if ln >= 3 or (ln == 2 and dist <= 16):
            flush_literals()
            if dist <= 16 and ln <= 5:
                flag(1)
                out.append(0x80 | ((ln - 2) << 4) | (dist - 1))
            else:
                flag(1)
                out.append(((ln - 3) << 2) | (dist >> 8))
                out.append(dist & 0xFF)
            for q in range(p, p + ln):
                insert(q)
            p += ln
        else:
            lits.append(data[p])
            insert(p)
            p += 1
    flush_literals()
    flag(1)
    out.append(0xFF)
    return bytes(out)
