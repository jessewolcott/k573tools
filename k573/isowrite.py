"""Write a fresh ISO 9660 (level 1) image from a file list; list an existing image's files.

A disc builder (DDRShine's tools/builds.py disc, the Fix repos' makedisc) assembles a new disc
from pieces of other images (the SuperDisc DVD, game discs, saved builds' discs) and new files,
so it can create folders, which the in-place patcher (iso9660.py) can't. Files are copied in
1 MB chunks, never held whole.

source kinds:  ("iso", image path, lba, size)   ("file", path)   ("bytes", data)

File names are written without the ";1" version suffix, as on the SuperDisc DVD (the disc known
to boot on real cabinets): the stock BIOS finds PSX.EXE either way, but a BIOS that compares
names exactly may not.

Layout written: system area (16 sectors of zeros), PVD at sector 16 (system id "PLAYSTATION",
the volume id given), terminator at 17, little- then big-endian path tables from 18, the
directories, then the files in the order given, then `pad_sectors` (64) of zeros.

dedup=True stores files with identical bytes once, with every directory record pointing at the
one extent (makedisc uses it: Korea2 and PLUS share many byte-identical audio files, so the omni
disc is much smaller than the two single-game discs together). The default is dedup=False.

    sectors = write("omni.iso", files, volume_id="DDR3OMNI", dedup=True)
    tree("omni.iso")            # {"DIR/FILE": (lba, size)}
"""
import os
import struct
import time

try:
    from .iso9660 import Iso, SECTOR
except ImportError:                 # imported as a top-level module (k573/ itself on sys.path)
    from iso9660 import Iso, SECTOR

CHUNK = 1 << 20


def tree(iso_path: str) -> dict:
    """{"DIR/FILE": (lba, size)} for every file of an image (names without ;1)."""
    iso = Iso(iso_path)
    out = {}

    def walk(lba, size, prefix):
        for _, rec in iso._records(lba, size):
            n = rec[32]
            ident = rec[33:33 + n]
            if ident in (b"\0", b"\1"):
                continue
            name = ident.decode("ascii").split(";")[0]
            elba, esize = struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]
            if rec[25] & 2:
                walk(elba, esize, prefix + name + "/")
            else:
                out[prefix + name] = (elba, esize)

    walk(struct.unpack_from("<I", iso.root, 2)[0], struct.unpack_from("<I", iso.root, 10)[0], "")
    iso.close()
    return out


def _b16(v):
    """16-bit value in both byte orders (ISO 9660 'both-endian')."""
    return struct.pack("<H", v) + struct.pack(">H", v)


def _b32(v):
    """32-bit value in both byte orders."""
    return struct.pack("<I", v) + struct.pack(">I", v)


def _date7():
    """The current UTC time as a 7-byte directory-record date."""
    t = time.gmtime()
    return bytes([t.tm_year - 1900, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec, 0])


def _rec(ident: bytes, lba: int, size: int, is_dir: bool) -> bytes:
    """One directory record (ident b"\\0" = ".", b"\\1" = "..", else NAME.EXT or a folder name,
    with no ";1" version, as on the SuperDisc DVD), padded to an even length."""
    n = 33 + len(ident)
    n += n & 1
    r = bytearray(n)
    r[0] = n
    r[2:10] = _b32(lba)
    r[10:18] = _b32(size)
    r[18:25] = _date7()
    r[25] = 2 if is_dir else 0
    r[28:32] = _b16(1)
    r[32] = len(ident)
    r[33:33 + len(ident)] = ident
    return bytes(r)


def _dir_bytes(recs):
    """Directory extent from records; a record never crosses a sector boundary, so each
    sector is zero-padded before the record that wouldn't fit."""
    out, cur = bytearray(), bytearray()
    for r in recs:
        if len(cur) + len(r) > SECTOR:
            out += cur + b"\0" * (SECTOR - len(cur))
            cur = bytearray()
        cur += r
    out += cur + b"\0" * (SECTOR - len(cur))
    return bytes(out)


def _check_name(part, is_dir):
    """Raise ValueError unless `part` is an ISO 9660 level 1 name (8.3 files, 8-character
    folders, A-Z 0-9 _)."""
    stem, _, ext = part.partition(".")
    ok = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
    if is_dir:
        good = 1 <= len(part) <= 8 and set(part) <= ok
    else:
        good = 1 <= len(stem) <= 8 and len(ext) <= 3 and set(stem) <= ok and set(ext) <= ok
    if not good:
        raise ValueError(f"isowrite: {part!r} isn't an ISO 9660 level 1 name")


def _content_keys(files, sizes):
    """{path: (size, md5)} for every source; equal keys hold equal bytes. A source read twice
    (the same ISO extent or file) is hashed once."""
    import hashlib
    out, cache = {}, {}
    for p, src in files.items():
        ident = (src[0], src[1], src[2]) if src[0] == "iso" else (src[0], os.path.abspath(src[1])) \
            if src[0] == "file" else None
        if ident is not None and ident in cache:
            out[p] = cache[ident]
            continue
        h = hashlib.md5()
        if src[0] == "bytes":
            h.update(src[1])
        else:
            with open(src[1], "rb") as g:
                if src[0] == "iso":
                    g.seek(src[2] * SECTOR)
                left = sizes[p]
                while left:
                    b = g.read(min(CHUNK, left))
                    if not b:
                        raise IOError(f"isowrite: {p}: source ended early")
                    h.update(b)
                    left -= len(b)
        out[p] = (sizes[p], h.hexdigest())
        if ident is not None:
            cache[ident] = out[p]
    return out


def write(out_path: str, files: dict, volume_id="DDRSHINE", pad_sectors=64, progress=None, dedup=False):
    """Write a new ISO 9660 image to out_path.

    files: {"DIR/NAME.EXT": source}, source as in the module docstring. Directories come from the
    paths; files are laid out in the dict's order (makedisc puts root files first, then the game
    folders, then IN/). volume_id: the volume name (32 characters max); pad_sectors: zero
    sectors added at the end. Returns the image size in sectors.
    dedup: files with identical bytes are stored once; their directory records share the extent."""
    dirs = {"": {"dirs": set(), "files": []}}
    for path in files:
        parts = path.upper().split("/")
        for k, part in enumerate(parts):
            _check_name(part, k < len(parts) - 1)
        for k in range(1, len(parts)):
            parent, d = "/".join(parts[:k - 1]), "/".join(parts[:k])
            dirs.setdefault(d, {"dirs": set(), "files": []})
            dirs[parent]["dirs"].add(d)
        dirs["/".join(parts[:-1])]["files"].append(path)
    # path table order: by level, then parent number, then name
    order = [""]
    i = 0
    while i < len(order):
        order += sorted(dirs[order[i]]["dirs"], key=lambda d: d.rsplit("/", 1)[-1])
        i += 1
    number = {d: k + 1 for k, d in enumerate(order)}

    def size_of(src):
        return src[3] if src[0] == "iso" else os.path.getsize(src[1]) if src[0] == "file" else len(src[1])

    sizes = {p: size_of(s) for p, s in files.items()}

    def pt(big):
        out = bytearray()
        for d in order:
            name = d.rsplit("/", 1)[-1].encode() if d else b"\0"
            parent = number[d.rsplit("/", 1)[0]] if "/" in d else 1
            e = bytes([len(name), 0]) + (struct.pack(">I", 0) if big else struct.pack("<I", 0)) + \
                (struct.pack(">H", parent) if big else struct.pack("<H", parent)) + name
            out += e + (b"\0" if len(name) & 1 else b"")
        return out

    pt_size = len(pt(False))
    pt_sectors = (pt_size + SECTOR - 1) // SECTOR
    lba = 18 + 2 * pt_sectors
    dir_lba, dir_size = {}, {}

    def entries(d):
        subs = sorted(dirs[d]["dirs"], key=lambda x: x.rsplit("/", 1)[-1])
        fls = sorted(dirs[d]["files"], key=lambda x: x.upper().rsplit("/", 1)[-1])
        named = [(s.rsplit("/", 1)[-1].encode(), s, True) for s in subs] + \
                [(f.upper().rsplit("/", 1)[-1].encode(), f, False) for f in fls]
        return sorted(named, key=lambda x: x[0])

    for d in order:                                      # sizes don't depend on LBAs
        recs = [_rec(b"\0", 0, 0, True), _rec(b"\1", 0, 0, True)] + \
               [_rec(i, 0, 0, isd) for i, _, isd in entries(d)]
        dir_size[d] = len(_dir_bytes(recs))
        dir_lba[d] = lba
        lba += dir_size[d] // SECTOR
    file_lba = {}
    keys = _content_keys(files, sizes) if dedup else {}
    first = {}                                           # content key -> the path that holds it
    for p in files:
        k = keys.get(p)
        if k is not None and k in first:
            file_lba[p] = file_lba[first[k]]
            continue
        if k is not None:
            first[k] = p
        file_lba[p] = lba
        lba += (sizes[p] + SECTOR - 1) // SECTOR
    shared = {p for p in files if keys.get(p) is not None and first[keys[p]] != p}
    total = lba + pad_sectors

    with open(out_path, "wb") as f:
        f.truncate(total * SECTOR)
        pvd = bytearray(SECTOR)
        pvd[0] = 1
        pvd[1:6] = b"CD001"
        pvd[6] = 1
        pvd[8:40] = b"PLAYSTATION".ljust(32)
        pvd[40:72] = volume_id.encode().ljust(32)
        pvd[80:88] = _b32(total)
        pvd[120:124] = _b16(1)
        pvd[124:128] = _b16(1)
        pvd[128:132] = _b16(SECTOR)
        pvd[132:140] = _b32(pt_size)
        struct.pack_into("<I", pvd, 140, 18)
        struct.pack_into(">I", pvd, 148, 18 + pt_sectors)
        pvd[156:190] = _rec(b"\0", dir_lba[""], dir_size[""], True)
        for o, n in ((190, 128), (318, 128), (446, 128), (574, 128), (702, 37), (739, 37), (776, 37)):
            pvd[o:o + n] = b" " * n
        stamp = time.strftime("%Y%m%d%H%M%S00", time.gmtime()).encode() + b"\0"
        pvd[813:830] = stamp
        pvd[830:847] = stamp
        pvd[847:864] = b"0" * 16 + b"\0"
        pvd[864:881] = b"0" * 16 + b"\0"
        pvd[881] = 1
        f.seek(16 * SECTOR)
        f.write(pvd)
        f.write(bytes([255]) + b"CD001" + bytes([1]) + b"\0" * (SECTOR - 7))

        def fill_pt(big):
            out = bytearray()
            for d in order:
                name = d.rsplit("/", 1)[-1].encode() if d else b"\0"
                parent = number[d.rsplit("/", 1)[0]] if "/" in d else 1
                out += bytes([len(name), 0]) + struct.pack(">I" if big else "<I", dir_lba[d]) + \
                    struct.pack(">H" if big else "<H", parent) + name + (b"\0" if len(name) & 1 else b"")
            return out

        f.seek(18 * SECTOR)
        f.write(fill_pt(False))
        f.seek((18 + pt_sectors) * SECTOR)
        f.write(fill_pt(True))
        for d in order:
            parent = d.rsplit("/", 1)[0] if "/" in d else ""
            recs = [_rec(b"\0", dir_lba[d], dir_size[d], True),
                    _rec(b"\1", dir_lba[parent], dir_size[parent], True)]
            for ident, p, isd in entries(d):
                recs.append(_rec(ident, dir_lba[p], dir_size[p], True) if isd else
                            _rec(ident, file_lba[p], sizes[p], False))
            f.seek(dir_lba[d] * SECTOR)
            f.write(_dir_bytes(recs))
        handles = {}
        done = 0
        for p, src in files.items():
            if p in shared:
                continue
            f.seek(file_lba[p] * SECTOR)
            if src[0] == "bytes":
                f.write(src[1])
            else:
                if src[0] == "iso":
                    g = handles.get(src[1]) or handles.setdefault(src[1], open(src[1], "rb"))
                    g.seek(src[2] * SECTOR)
                    left = src[3]
                else:
                    g = open(src[1], "rb")
                    left = sizes[p]
                while left:
                    b = g.read(min(CHUNK, left))
                    if not b:
                        raise IOError(f"isowrite: {p}: source ended early")
                    f.write(b)
                    left -= len(b)
                if src[0] == "file":
                    g.close()
            done += sizes[p]
            if progress:
                progress(done, sum(sizes.values()))
        for g in handles.values():
            g.close()
    return total
