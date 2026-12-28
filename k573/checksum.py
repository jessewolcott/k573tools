"""boot/checksum.dat: per-128 KB-block flash checksums. Only the test menu's FLASH ROM CHECK
(FUN_80039a6c) compares them; nothing enforces them at boot or install (the shipped PRO image
already fails 12 blocks). The flash boot shell reads the file from the fixed address 0xFE0000
and starts the same check, but its result code is unreachable and the check is dropped after
one frame. Details and MAME evidence: docs/disc-map.md, "boot/checksum.dat".

File (8 KB): 16-byte header ("C1", onboard block count 0x80, card block count 0xe0),
then 4 bytes per block at 0x10 + index*4: [sum_lo lane0, sum_lo lane1, sum_hi lane0, sum_hi lane1].
index = block for onboard blocks 0..0x7f; (block - 0x380) for card blocks 0x400..0x4df.
A block sum is the 16-bit end-around-carry sum of every other byte (lane 0 = even offsets,
lane 1 = odd) over 0x20000 bytes; block 0 skips its first 0x20 bytes.
The file checks itself: the folded sums of its even and of its odd bytes must both be 1.

The paragraph above (docs/disc-map.md, FUN_* addresses) is about the EXTREME program, in the
DDRShine repo. Other boot shells DO act on these sums: 5thMIX, PLUS and DDR USA stop with
ERROR 177 "Checksum error", 3rdMIX (Asia) and Ver.KOREA with ERROR 147, when a patched image
isn't resealed; Ver.KOREA2's shell doesn't check (DDR5thMixFix docs/installer.md,
DDR3rdMixFix docs/versions.md). cdpaths.reseal_onboard reseals only the onboard entries.

A card block count of 0 in the header: card_blocks() reads it as 0xe0 (DDRShine's behaviour,
the default) or, with zero_is_no_card=True, as no card at all (DDR USA's image; DDR3rdMixFix's
reseal.py and testdisc.py pass it). verify() and regenerate() take the same flag.
"""

BLOCK = 0x20000
ONBOARD_BLOCKS = range(0x00, 0x80)
CARD_BLOCKS = range(0x400, 0x4E0)
SELF_COMP = range(0x1C00, 0x2000)          # spare bytes balancing the file's own check
BLOCK127_COMP = range(0xFEF000, 0xFF0000)  # unused 0xFF padding after the file table


def card_blocks(ck, zero_is_no_card=False) -> range:
    """Card blocks the file covers: the header's card block count (EXTREME 0xe0, MAX2 0x80).
    Returns a range of block numbers from 0x400. A count of 0 is read as 0xe0, or as no card
    (an empty range) with zero_is_no_card=True."""
    n = ck[6] | ck[7] << 8
    if zero_is_no_card:
        return range(0x400, 0x400 + n)
    return range(0x400, 0x400 + (n or 0xE0))


def fold(v: int) -> int:
    """Fold v to 16 bits with end-around carry (ones'-complement style). Returns 0..0xFFFF."""
    while v > 0xFFFF:
        v = (v & 0xFFFF) + (v >> 16)
    return v


def block_sum(img, offset: int, lane: int, skip: int = 0) -> int:
    """Folded sum of one byte lane (0 = even offsets, 1 = odd) of the 128 KB block at `offset`
    in `img`, skipping its first `skip` bytes. Returns the 16-bit value stored in checksum.dat."""
    return fold(sum(img[offset + lane + skip:offset + BLOCK:2]))


def index_of(block: int) -> int:
    """Byte offset (from 0x10) of a block's 4-byte entry: onboard 0..0x7f, card 0x400..0x4df."""
    return block * 4 if block < 0x400 else (block - 0x380) * 4


def _set_entry(ck: bytearray, block: int, lane: int, value: int):
    # entry layout: [lo lane0, lo lane1, hi lane0, hi lane1]
    i = 0x10 + index_of(block)
    ck[i + lane] = value & 0xFF
    ck[i + 2 + lane] = value >> 8


def _get_entry(ck, block, lane):
    i = 0x10 + index_of(block)
    return ck[i + 2 + lane] << 8 | ck[i + lane]


def _balance(buf: bytearray, positions, target_fold: int, base_others: int):
    """Set bytes at `positions` (same lane) so fold(base_others + sum(those)) == target_fold."""
    positions = list(positions)
    for p in positions:
        buf[p] = 0
    need = (target_fold - base_others) % 0xFFFF
    if need == 0 and target_fold != 0:
        need = 0xFFFF if fold(base_others) != target_fold else 0
    for p in positions:
        take = min(255, need)
        buf[p] = take
        need -= take
        if need == 0:
            break
    if need:
        raise ValueError("not enough compensation bytes")


def verify(onboard, card, ck, zero_is_no_card=False) -> list:
    """Compare every onboard block of `onboard` and every card block of `card` with the sums in
    checksum.dat `ck`. Returns the sorted block numbers that don't match (empty list = all good;
    card blocks are numbered from 0x400). zero_is_no_card: as for card_blocks()."""
    bad = []
    for b in ONBOARD_BLOCKS:
        for lane in (0, 1):
            if block_sum(onboard, b * BLOCK, lane, 0x20 if b == 0 else 0) != _get_entry(ck, b, lane):
                bad.append(b)
    for b in card_blocks(ck, zero_is_no_card):
        for lane in (0, 1):
            if block_sum(card, (b - 0x400) * BLOCK, lane) != _get_entry(ck, b, lane):
                bad.append(b)
    return sorted(set(bad))


def self_check(ck) -> bool:
    """True if checksum.dat `ck` passes its own check (folded sums of even and odd bytes both 1)."""
    return fold(sum(ck[0::2])) == 1 and fold(sum(ck[1::2])) == 1


def regenerate(onboard: bytearray, card: bytes, ck_old: bytes, ck_offset: int, comp=BLOCK127_COMP,
               zero_is_no_card=False) -> bytes:
    """Rebuild checksum.dat for the given images, write it into `onboard` at ck_offset
    (the file must be stored uncompressed there), and balance block 0x7f. Returns the file.

    onboard: the 16 MB onboard image (bytearray, changed in place); card: the PC card image;
    ck_old: the current checksum.dat (its header and block 0x7f's stored sums are kept);
    comp: the spare 0xFF bytes in block 0x7f that are changed so that block 0x7f matches its
    old stored sum (block 0x7f holds checksum.dat itself, so its sum can't be stored after the
    fact). DDR3rdMixFix's tools/lib/reseal.py passes 0xFE3C00-0xFE4000, which is free on all five
    3rd-era discs; the default 0xFEF000 area is not free on 3rdMIX (Asia).
    zero_is_no_card: as for card_blocks()."""
    ck = bytearray(ck_old)
    last = ONBOARD_BLOCKS[-1]
    assert last * BLOCK <= ck_offset < (last + 1) * BLOCK, "checksum.dat must be in the last onboard block"
    for b in ONBOARD_BLOCKS:
        if b == last:
            continue
        for lane in (0, 1):
            _set_entry(ck, b, lane, block_sum(onboard, b * BLOCK, lane, 0x20 if b == 0 else 0))
    for b in card_blocks(ck, zero_is_no_card):
        for lane in (0, 1):
            _set_entry(ck, b, lane, block_sum(card, (b - 0x400) * BLOCK, lane))
    # Keep the last block's stored value; we balance the block to it instead.
    # SELF_COMP (the file's own last 1 KB) is set so the file passes self_check().
    targets = [_get_entry(ck, last, lane) for lane in (0, 1)]
    for lane in (0, 1):
        pos = [p for p in SELF_COMP if p % 2 == lane]
        others = sum(ck[p] for p in range(lane, len(ck), 2) if p not in SELF_COMP)
        _balance(ck, pos, 1, others)
    assert self_check(ck)
    onboard[ck_offset:ck_offset + len(ck)] = ck
    for lane in (0, 1):
        base = last * BLOCK
        pos = [p for p in comp if (p - base) % 2 == lane]
        others = sum(onboard[p] for p in range(base + lane, base + BLOCK, 2) if p not in set(pos))
        _balance(onboard, pos, targets[lane], others)
    assert not verify(onboard, card, ck, zero_is_no_card), "checksum regeneration did not verify"
    return bytes(ck)
