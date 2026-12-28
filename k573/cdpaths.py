"""Point a 573 game's flash image at its own files on a shared installer disc.

The 3rd-era mixes and 5thMIX read their CD data by ISO 9660 path, from plain strings in the
game program (stored uncompressed in the onboard flash image):

  3rdMIX Ver.KOREA2   "/DAT/D0000.DAT" ... "/DAT/D0169.DAT"   one string per file (170)
  DDR USA             "/DAT/D0000.DAT" ... "/DAT/D0060.DAT"   (61), and "/MOV/D30F_8S.SBS"
  5thMIX              "/DAT/" (2: a prefix the program appends names to)

Two games on one disc with the same folder name would read each other's files, so each gets
its own folder (the SuperDisc DVD does the same: Korea2's strings say "/3KV/"). Renames keep
the length, so only bytes inside the strings change.

Two more strings name the images, as the SuperDisc DVD's IN/3KG does too:
  boot shell   "/cdrom/game.dat"  (the shell's CD -> flash install path)  -> "/cdrom/IN/3KG"
  program      "/CARD.DAT"        (test menu: rewrite the PC card from CD)  -> "/IN/3KC"
They aren't used for a normal boot from flash, but keeping them right keeps those paths working.

With the Korea2 image from DDR3RDKV2.ISO, rename DAT->3KV plus these two names gives exactly the
SuperDisc DVD's IN/3KG (checked by makedisc.py selftest).

The merged builds (tools/merge3.py) also read a second folder, "/DA2/D0170.DAT" ... on Korea 2 and
"/DA2/D0184.DAT" ... on PLUS; makedisc renames it to 3KW / 3PM with rename_folder() too.
The checksum helpers at the end reseal checksum.dat (0xFE0000) after these byte changes.

    G = bytearray(open("GAME.DAT", "rb").read())
    rename_folder(G, "DAT", "3KV")            # stock Korea 2: 170
    name_images(G, "IN/3KG", "IN/3KC")        # stock Korea 2: {"game.dat": 1, "/CARD.DAT": 1}
    sorted(literal_paths(G))[:2]              # ["3KV/D0000.DAT", "3KV/D0001.DAT"]

On a merged image the counts double (makedisc prints "/DAT/ -> /3KV/ x340", "/CARD.DAT -> IN/3KC
x2"): the merged program grew and was written to a new place in the flash, and the stale old copy
is still in the now-free sectors. Replacing in both copies is harmless; nothing reads the old one.
"""
import re


def rename_folder(img: bytearray, old: str, new: str) -> int:
    """'/OLD/' -> '/NEW/' everywhere in the image. Returns the count; an image that already
    says '/NEW/' (patched before) counts those and changes nothing."""
    if len(old) != len(new):
        raise ValueError(f"folder names must be the same length: {old} -> {new}")
    a, b = f"/{old}/".encode(), f"/{new}/".encode()
    n = img.count(a)
    if n == 0:
        return -img.count(b)          # negative: already renamed
    img[:] = bytes(img).replace(a, b)
    return n


def _put_name(img: bytearray, pattern: bytes, prefix: bytes, name: str) -> int:
    """Replace NUL-terminated pattern (keeping prefix) with prefix+name, NUL-padded."""
    new = prefix + name.encode()
    if len(new) > len(pattern) - 1:
        raise ValueError(f"{name!r} is too long for {pattern!r}")
    rep = new + b"\0" * (len(pattern) - len(new))
    n = img.count(pattern)
    img[:] = bytes(img).replace(pattern, rep)
    return n


def name_images(img: bytearray, onboard: str, card: str = None) -> dict:
    """onboard/card: disc paths without /cdrom/, e.g. 'IN/3KG'. Returns {string: count}."""
    out = {"game.dat": _put_name(img, b"game.dat\0", b"", onboard)}
    if card:
        out["/CARD.DAT"] = _put_name(img, b"/CARD.DAT\0", b"/", card)
    return out


PATH_RE = re.compile(rb"/([A-Z0-9_]{1,8})/([A-Z0-9_]{1,8}\.[A-Z0-9]{1,3})\0")


# "/DIR/NAME.EXT" + NUL: an 8.3 path one folder deep, as the 3rd-era programs store them
def literal_paths(img: bytes) -> set:
    """Every literal 'DIR/FILE.EXT' CD path in the image (5thMIX builds its names at run time,
    so it has none)."""
    return {f"{m.group(1).decode()}/{m.group(2).decode()}" for m in PATH_RE.finditer(img)}


# ---------------------------------------------------------------- flash checksums
def _checksum():
    """The checksum module, as a package sibling or as a top-level module."""
    try:
        from . import checksum
    except ImportError:             # imported as a top-level module (k573/ itself on sys.path)
        import checksum
    return checksum


CK_OFFSET, CK_SIZE = 0xFE0000, 0x2000   # boot/checksum.dat: "C1" header + per-block sums, 8 KB


def has_checksum(img) -> bool:
    """A self-consistent boot/checksum.dat at 0xFE0000."""
    checksum = _checksum()
    ck = bytes(img[CK_OFFSET:CK_OFFSET + CK_SIZE])
    return ck[:2] == b"C1" and checksum.self_check(ck)


def onboard_sealed(img) -> bool:
    """True if boot/checksum.dat (at 0xFE0000) matches every onboard block. 5thMIX ships sealed
    and its boot shell refuses a mismatch (ERROR 177), as DDR USA's does; Korea2 ships with 3 bad
    blocks and boots."""
    checksum = _checksum()
    ck = bytes(img[CK_OFFSET:CK_OFFSET + CK_SIZE])
    if ck[:2] != b"C1" or not checksum.self_check(ck):
        return False
    return not [b for b in checksum.ONBOARD_BLOCKS for lane in (0, 1)
                if checksum.block_sum(img, b * checksum.BLOCK, lane, 0x20 if b == 0 else 0)
                != checksum._get_entry(ck, b, lane)]


def reseal_onboard(img: bytearray):
    """Recompute the onboard entries of checksum.dat after a patch (card entries unchanged),
    as DDRShine's checksum.regenerate does without the card loop: balance the file's self check
    with its spare bytes and keep block 0x7f's stored sum with the 0xFF padding at 0xFEF000."""
    checksum = _checksum()
    ck = bytearray(img[CK_OFFSET:CK_OFFSET + CK_SIZE])
    last = checksum.ONBOARD_BLOCKS[-1]
    for b in checksum.ONBOARD_BLOCKS:
        if b != last:
            for lane in (0, 1):
                checksum._set_entry(ck, b, lane, checksum.block_sum(img, b * checksum.BLOCK, lane,
                                                                    0x20 if b == 0 else 0))
    targets = [checksum._get_entry(ck, last, lane) for lane in (0, 1)]
    for lane in (0, 1):
        pos = [p for p in checksum.SELF_COMP if p % 2 == lane]
        others = sum(ck[p] for p in range(lane, len(ck), 2) if p not in checksum.SELF_COMP)
        checksum._balance(ck, pos, 1, others)
    img[CK_OFFSET:CK_OFFSET + CK_SIZE] = ck
    base = last * checksum.BLOCK
    for lane in (0, 1):
        pos = [p for p in checksum.BLOCK127_COMP if (p - base) % 2 == lane]
        sp = set(pos)
        others = sum(img[p] for p in range(base + lane, base + checksum.BLOCK, 2) if p not in sp)
        checksum._balance(img, pos, targets[lane], others)
    if not onboard_sealed(img):
        raise ValueError("reseal didn't verify")
