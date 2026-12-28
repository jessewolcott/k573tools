"""MP3 encryption used by the System 573 digital I/O board (DAT/*.DAT on the disc).

Ported from MAME's k573fpga_device::decrypt_default (src/mame/konami/k573fpga.cpp,
BSD-3-Clause, copyright-holders: windyfairy and the MAME project).

Keys come from data/mp3/mp3_tab.bin: 24-byte entries, bytes 0-1 key1 (LE),
2-3 key2 (LE), 4 key3, 5.. file name, byte 15 source (0 = CD /DAT/, 1 = flash data/mp3/enc/).

On the 3rd-era games the keys are not in mp3_tab.bin: they sit in the program's own audio
table, {path pointer, key, key2} per CD file (DDR3rdMixFix's tools/lib/audiotab.py).

    mp3 = decrypt_fast(open("D0170.DAT", "rb").read(), k1, k2, k3)
"""


def _bit(v, n):
    return (v >> n) & 1


def _bitswap16(v, *bits):
    r = 0
    for b in bits:
        r = (r << 1) | ((v >> b) & 1)
    return r


def _common(data, key):
    data = _bitswap16(
        data,
        15 - _bit(key, 15), 14 + _bit(key, 15), 13 - _bit(key, 13), 12 + _bit(key, 13),
        11 - _bit(key, 11), 10 + _bit(key, 11), 9 - _bit(key, 9), 8 + _bit(key, 9),
        7 - _bit(key, 7), 6 + _bit(key, 7), 5 - _bit(key, 5), 4 + _bit(key, 5),
        3 - _bit(key, 3), 2 + _bit(key, 3), 1 - _bit(key, 1), 0 + _bit(key, 1))
    return data ^ (key & 0x5555)


def decrypt(buf: bytes, k1: int, k2: int, k3: int) -> bytes:
    """Decrypt `buf` word by word, as MAME does (slow; decrypt_fast gives the same bytes).
    k1, k2: 16-bit keys; k3: 8-bit key. Returns the plain MP3 bytes (an odd last byte is dropped)."""
    out = bytearray()
    for i in range(len(buf) // 2):
        w = buf[2 * i] | (buf[2 * i + 1] << 8)
        dk = _bitswap16(k1 ^ k2, 15, 13, 14, 12, 11, 10, 9, 7, 8, 6, 5, 4, 3, 1, 2, 0)
        w = _common(w, dk)
        w ^= _bitswap16(k3 & 0xFF, 7, 0, 6, 1, 5, 2, 4, 3, 3, 4, 2, 5, 1, 6, 0, 7)
        if _bit(k1, 14) ^ _bit(k1, 15):
            k2 = ((k2 << 1) | (k2 >> 15)) & 0xFFFF
        k1 = (k1 & 0x8000) | ((k1 << 1) & 0x7FFE) | ((k1 >> 14) & 1)
        k3 = (k3 + 1) & 0xFF
        out += bytes(((w >> 8) & 0xFF, w & 0xFF))
    return bytes(out)


def keys_from_entry(entry: bytes):
    """(k1, k2, k3) from a 24-byte mp3_tab.bin entry."""
    return entry[0] | entry[1] << 8, entry[2] | entry[3] << 8, entry[4]


# ---- fast whole-buffer version -------------------------------------------------------------
# Per word the cipher is: swap bit pairs (2j+1, 2j) where key bit 2j+1 is set, XOR a key value,
# then emit high byte first. The key stream doesn't depend on the data and repeats with a period
# dividing lcm(15 * 16, 256) = 3840 words, so whole files are processed as one big integer.
_PERIOD = 3840


def _keystream(k1, k2, k3, n):
    """n words of key stream as two byte strings: the pair-swap mask and the XOR value."""
    swap = bytearray()
    xor = bytearray()
    for _ in range(n):
        dk = _bitswap16(k1 ^ k2, 15, 13, 14, 12, 11, 10, 9, 7, 8, 6, 5, 4, 3, 1, 2, 0)
        m = dk & 0xAAAA
        m |= m >> 1
        x = (dk & 0x5555) ^ _bitswap16(k3 & 0xFF, 7, 0, 6, 1, 5, 2, 4, 3, 3, 4, 2, 5, 1, 6, 0, 7)
        swap += m.to_bytes(2, "little")
        xor += x.to_bytes(2, "little")
        if _bit(k1, 14) ^ _bit(k1, 15):
            k2 = ((k2 << 1) | (k2 >> 15)) & 0xFFFF
        k1 = (k1 & 0x8000) | ((k1 << 1) & 0x7FFE) | ((k1 >> 14) & 1)
        k3 = (k3 + 1) & 0xFF
    return swap, xor


def _masks(nbytes, k1, k2, k3):
    """Big-integer masks for a whole buffer of nbytes: swap mask, XOR, low/high bit of each pair,
    low/high byte of each word."""
    swap, xor = _keystream(k1, k2, k3, _PERIOD)
    reps = nbytes // len(swap) + 1
    M = int.from_bytes((swap * reps)[:nbytes], "little")
    X = int.from_bytes((xor * reps)[:nbytes], "little")
    lo = int.from_bytes(b"\x55" * nbytes, "little")
    b0 = int.from_bytes(b"\xff\x00" * (nbytes // 2), "little")
    return M, X, lo, lo << 1, b0, b0 << 8


def _pairswap(W, M, lo, hi):
    """Swap the two bits of each pair of W where mask M is set."""
    S = ((W >> 1) & lo) | ((W << 1) & hi)
    return (W & ~M) | (S & M)


def decrypt_fast(buf: bytes, k1: int, k2: int, k3: int) -> bytes:
    """Same result as decrypt(), on the whole buffer at once. Returns the plain MP3 bytes."""
    n = len(buf) & ~1
    M, X, lo, hi, b0, b1 = _masks(n, k1, k2, k3)
    R = _pairswap(int.from_bytes(buf[:n], "little"), M, lo, hi) ^ X
    R = ((R >> 8) & b0) | ((R << 8) & b1)
    return R.to_bytes(n, "little")


def encrypt(buf: bytes, k1: int, k2: int, k3: int) -> bytes:
    """Inverse of decrypt: plain MP3 bytes -> what the 573 digital I/O board expects."""
    if len(buf) & 1:
        buf += b"\0"
    n = len(buf)
    M, X, lo, hi, b0, b1 = _masks(n, k1, k2, k3)
    W = int.from_bytes(buf, "little")
    W = ((W >> 8) & b0) | ((W << 8) & b1)
    return _pairswap(W ^ X, M, lo, hi).to_bytes(n, "little")
