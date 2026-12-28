"""Minimal ISO 9660 reader/patcher: find a file's extent and replace its contents in place.

A file that still fits in its sectors is rewritten in place; a larger one is moved to new
sectors appended at the end of the image (the volume size in the PVD is updated). The
directory record's extent and size fields are updated either way.

    from iso9660 import Iso                      # or: from k573.iso9660 import Iso
    iso = Iso("Source/work/DDR5thMix.iso", readonly=True)
    game = iso.read_file("GAME.DAT")
    iso.close()

Iso opens the image read/write unless readonly=True: don't point a read/write Iso at an original.
add_files and pad_for_directory_reads are for EXTREME-engine discs (DDRShine).
"""
import struct

SECTOR = 2048


class Iso:
    """An ISO 9660 image (2048-byte sectors, no CD-XA). Finds files by path and can replace a
    file's contents (see the module docstring). Opened 'r+b' (the file must be writable even
    for reads) unless readonly=True.
    """
    def __init__(self, path: str, readonly: bool = False):
        """Open `path` and read the primary volume descriptor's root directory record."""
        self.path = path
        self.f = open(path, "rb" if readonly else "r+b")
        pvd = self._read(16, 1)
        assert pvd[1:6] == b"CD001", "not an ISO 9660 image"
        self.root = pvd[156:156 + 34]

    def _read(self, lba, count):
        """`count` raw 2048-byte sectors from `lba`."""
        self.f.seek(lba * SECTOR)
        return self.f.read(count * SECTOR)

    def _records(self, lba, size):
        """Yield (file offset of the record, record bytes) for each record of a directory."""
        data = self._read(lba, (size + SECTOR - 1) // SECTOR)
        pos = 0
        while pos < size:
            ln = data[pos]
            if ln == 0:  # records never span sectors; skip to next sector
                pos = (pos // SECTOR + 1) * SECTOR
                continue
            yield lba * SECTOR + pos, data[pos:pos + ln]
            pos += ln

    def find(self, path: str):
        """Return (record_file_offset, extent_lba, size) for a path like 'IN/8GP'."""
        lba, size = struct.unpack_from("<I", self.root, 2)[0], struct.unpack_from("<I", self.root, 10)[0]
        parts = path.upper().strip("/").split("/")
        for i, part in enumerate(parts):
            for off, rec in self._records(lba, size):
                name = rec[33:33 + rec[32]].decode("ascii", "replace").split(";")[0]
                if name.upper() == part:
                    lba, size = struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]
                    if i == len(parts) - 1:
                        return off, lba, size
                    break
            else:
                raise FileNotFoundError(path)
        raise FileNotFoundError(path)

    def read_file(self, path: str) -> bytes:
        """The bytes of the file at `path` (e.g. 'GAME.DAT' or 'DAT/XXXX.DAT')."""
        _, lba, size = self.find(path)
        return self._read(lba, (size + SECTOR - 1) // SECTOR)[:size]

    def replace(self, path: str, data: bytes):
        """Write `data` as the new contents of `path`: in place if it fits the old sectors,
        else appended at the end. Updates the directory record. Returns the file's LBA.
        """
        rec_off, lba, size = self.find(path)
        capacity = (size + SECTOR - 1) // SECTOR * SECTOR
        if len(data) > capacity:
            self.f.seek(0, 2)
            end = self.f.tell()
            lba = (end + SECTOR - 1) // SECTOR
            capacity = (len(data) + SECTOR - 1) // SECTOR * SECTOR
            self.f.write(b"\0" * (lba * SECTOR - end))
            self._set_volume_size(lba + capacity // SECTOR)
        self.f.seek(lba * SECTOR)
        self.f.write(data + b"\0" * (capacity - len(data)))
        self.f.seek(rec_off + 2)
        self.f.write(struct.pack("<I", lba) + struct.pack(">I", lba))
        self.f.write(struct.pack("<I", len(data)) + struct.pack(">I", len(data)))
        return lba

    def _set_volume_size(self, sectors):
        """Write the volume space size (both byte orders) into the PVD."""
        self.f.seek(16 * SECTOR + 80)
        self.f.write(struct.pack("<I", sectors) + struct.pack(">I", sectors))

    def close(self):
        """Close the image file."""
        self.f.close()


def _both32(v):
    """A u32 in both-endian ISO 9660 form (little-endian then big-endian)."""
    return struct.pack("<I", v) + struct.pack(">I", v)


def _record(name: bytes, lba: int, size: int, template: bytes, is_dir=False) -> bytes:
    """A directory record for `name` copying date/flags-independent fields from `template`."""
    ln = 33 + len(name) + (1 - len(name) % 2)
    r = bytearray(ln)
    r[0] = ln
    r[2:10] = _both32(lba)
    r[10:18] = _both32(size)
    r[18:25] = template[18:25]          # recording date
    r[25] = 2 if is_dir else 0
    r[28:32] = template[28:32]          # volume sequence number
    r[32] = len(name)
    r[33:33 + len(name)] = name
    return bytes(r)


def _iso_key(rec: bytes):
    """Sort key for directory records: '.' and '..' first, then by name without ';1'."""
    name = rec[33:33 + rec[32]]
    if name in (b"\0", b"\1"):
        return (0, name)
    return (1, name.split(b";")[0])


def add_files(iso: "Iso", dir_path: str, files: dict):
    """Add files (name -> bytes, e.g. {'SZ1ABCDE.DAT': data}) to an existing directory.
    Data goes at the end of the image. The directory is rewritten in place when it still fits,
    otherwise moved to the end too, with its parent record and both path tables updated."""
    rec_off, dir_lba, dir_size = iso.find(dir_path)
    old = [rec for _, rec in iso._records(dir_lba, dir_size)]
    existing = {rec[33:33 + rec[32]].split(b";")[0].upper() for rec in old}
    template = old[0]
    # name new files the way the directory's files are named: the SuperDisc DVD has no ";1"
    # versions, and a strict BIOS or driver may compare names exactly
    files_old = [rec for rec in old if rec[33:33 + rec[32]] not in (b"\0", b"\1") and not rec[25] & 2]
    version = b";1" if any(b";" in rec[33:33 + rec[32]] for rec in files_old) else b""
    new_recs = []
    iso.f.seek(0, 2)
    end_lba = (iso.f.tell() + SECTOR - 1) // SECTOR
    for name, data in files.items():
        n = name.upper().encode("ascii")
        if n in existing:
            raise FileExistsError(f"{dir_path}/{name}")
        iso.f.seek(end_lba * SECTOR)
        iso.f.write(data + b"\0" * ((-len(data)) % SECTOR))
        new_recs.append(_record(n + version, end_lba, len(data), template))
        end_lba += (len(data) + SECTOR - 1) // SECTOR
    recs = sorted(old + new_recs, key=_iso_key)
    # serialize: records never cross a sector boundary
    out = bytearray()
    for r in recs:
        if len(out) % SECTOR + len(r) > SECTOR:
            out += b"\0" * ((-len(out)) % SECTOR)
        out += r
    out += b"\0" * ((-len(out)) % SECTOR)
    capacity = (dir_size + SECTOR - 1) // SECTOR * SECTOR
    lba = dir_lba
    if len(out) > capacity:
        lba = end_lba
        end_lba += len(out) // SECTOR
    size = len(out)
    out[2:18] = _both32(lba) + _both32(size)          # "." record
    iso.f.seek(lba * SECTOR)
    iso.f.write(out)
    iso.f.seek(rec_off + 2)                            # our record in the parent
    iso.f.write(_both32(lba) + _both32(size))
    if lba != dir_lba:
        _fix_path_tables(iso, dir_lba, lba)
    iso._set_volume_size(end_lba)


def _fix_path_tables(iso: "Iso", old_lba: int, new_lba: int):
    """Point every path table entry that names directory `old_lba` at `new_lba`."""
    pvd = iso._read(16, 1)
    size = struct.unpack_from("<I", pvd, 132)[0]
    for off, fmt in ((140, "<I"), (144, "<I"), (148, ">I"), (152, ">I")):
        table_lba = struct.unpack_from(fmt, pvd, off)[0]
        if not table_lba:
            continue
        data = bytearray(iso._read(table_lba, (size + SECTOR - 1) // SECTOR)[:size])
        p = 0
        while p < size:
            nl = data[p]
            if nl == 0:
                break
            if struct.unpack_from(fmt, data, p + 2)[0] == old_lba:
                struct.pack_into(fmt, data, p + 2, new_lba)
            p += 8 + nl + (nl & 1)
        iso.f.seek(table_lba * SECTOR)
        iso.f.write(data)


def directories(iso: "Iso"):
    """Every directory as (path, extent_lba, size), the root first."""
    lba, size = struct.unpack_from("<I", iso.root, 2)[0], struct.unpack_from("<I", iso.root, 10)[0]
    out, todo = [], [("", lba, size)]
    while todo:
        path, lba, size = todo.pop(0)
        out.append((path or "/", lba, size))
        for _, rec in iso._records(lba, size):
            n = rec[33:33 + rec[32]]
            if n in (b"\0", b"\1") or not rec[25] & 2:
                continue
            todo.append((f"{path}/{n.decode('ascii', 'replace')}",
                         struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]))
    return out


def pad_for_directory_reads(iso: "Iso", sectors: int) -> int:
    """The EXTREME program reads a fixed number of sectors of every directory (12 stock, 32 with
    DDRShine's tools/patch/filetable.py; the 3rd-era reader takes 4 sectors of a folder). Extend
    the image with zeros so that every such read stays inside it. Returns the number of sectors added."""
    need = max(lba + sectors for _, lba, _ in directories(iso))
    iso.f.seek(0, 2)
    end = (iso.f.tell() + SECTOR - 1) // SECTOR
    if need <= end:
        return 0
    iso.f.seek(end * SECTOR)
    iso.f.write(b"\0" * ((need - end) * SECTOR))
    iso._set_volume_size(need)
    return need - end
