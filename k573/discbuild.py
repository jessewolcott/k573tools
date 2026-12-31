"""Build a SuperDisc-style installer disc: the engine behind each Fix repo's tools/disc/makedisc.py.

The disc holds the SuperDisc installer (PSX.EXE from the user's SuperDisc DVD, under its four
boot names) with our menu, each game's flash images under IN/, and each game's CD folder. The
installer copies the chosen images into the onboard flash and the PC card; the game then runs
from flash and reads its folder from this same disc, which stays in the drive. Each game can read
a folder of its own (cdpaths.py patches the folder name in its program), so games that both
use /DAT/ can share the disc.

The games, presets and banner colours are the using repo's: its tools/disc/makedisc.py defines
GAMES, PRESETS and BANNER_RGB and calls configure() and then main(). (This module isn't called
makedisc so that it can't be mistaken for the repo's makedisc.py on sys.path.)

    import discbuild                       # this module (lib/k573tools/k573 on sys.path)
    discbuild.configure(source=SOURCE, games=GAMES, presets=PRESETS, banner_rgb=BANNER_RGB,
                        dvd_candidates=[...])
    discbuild.main(description=__doc__)

GAMES[id] = dict(title=, engine=, version=,            # menu title and the graphical menu's info
                 onboard=(source iso, path) or a file, card=(source iso, path), a file or None,
                 images=("IN/xG", "IN/xC" or None),    # where the images go on the disc
                 cd=[(source iso, folder there, folder on our disc), ...],
                 extra_cd=("DA2", "3KW"),               # optional: the --cd-extra folder
                 image_patches=[(offset, old, new, why)])   # optional byte patches ("shell_patches"
                                                            # is read too, for older configs)
Source isos are relative to the repo's Source/; a MODE1/2352 .bin is converted to an .iso in
Source/work/ once. PRESETS[name] = dict(games=[ids], volume=ISO volume id, header=menu header).

Command line (the using repo's makedisc.py passes it on):
  build --preset P | --game G ... --out X.iso [--text-menu] [--video V|none] [--no-chd] [--no-verify]
  size  --preset P | --game G ...                      what each game needs, vs CD/DVD sizes
  per-game overrides (repeatable, GAME=VALUE):
  --onboard G=FILE   the 16 MB onboard flash image (GAME.DAT); patched programs go here
  --card G=FILE|none the PC card image (CARD.DAT)
  --cd G=DIR         a folder of CD files that replaces the stock folder (e.g. all songs)
  --cd-add G=DIR     files added to / replacing files in the stock folder
  --cd-extra G=DIR   the game's second folder (GAMES[G]["extra_cd"]: e.g. DA2 read as 3KW)
  --title G=TEXT     the menu title
  --folder G=NAME    the disc folder (3 letters, as long as DAT). Two games may name the same
                     folder if every file name they share holds the same bytes; otherwise the
                     build stops.
Every literal CD path in an onboard image must exist on the disc, or the build stops: that
catches a patched program whose files weren't supplied. Paths in folders that aren't on the
disc at all are only listed as "unplaced_paths" in the report.

What `build` does, in order: read the onboard image, rename the CD folders, apply image_patches,
point "game.dat" and "/CARD.DAT" at the game's IN/ names (cdpaths.name_images), reseal
checksum.dat, write the installer menu into PSX.EXE (installer.write_menu), repoint its default
image (0x80300454, /cdrom/IN/8G -> the first entry's image), add the graphical menu unless
--text-menu (with VERIFY INSTALLED's sums of each entry's images unless --no-verify), store
the EXE under four boot names, write the ISO (identical files stored once), then the CHD
(chdman createcd) and a .json report next to the ISO: the menu, each game's folders and file
counts, the patches made, the number of literal CD paths checked, and which media it
fits (MEDIA).

The SuperDisc PSX.EXE comes from the first of DVD_CANDIDATES that exists (by default
$DDRFIX_SUPERDISC = a DVD image or a PSX.EXE, then Source/superdisc/PSX.EXE; a repo can add
more). chdman.exe comes from $DDRFIX_MAME (default H:\\Github\\mame). The graphical menu needs
Pillow and numpy.

Based on DDRShine's disc builder (DDRShine's tools/builds.py make_disc, docs/superdisc.md).
"""
import argparse
import json
import os
import subprocess
import sys

try:
    from . import cdpaths, installer, isowrite
    from .iso9660 import Iso
except ImportError:                 # imported as a top-level module (k573/ itself on sys.path)
    import cdpaths
    import installer
    import isowrite
    from iso9660 import Iso

# Set by configure(); SOURCE is the using repo's Source/ folder.
SOURCE = None
WORK = None
MAME_DIR = os.environ.get("DDRFIX_MAME", r"H:\Github\mame")
DVD_CANDIDATES = []
BOOT_NAMES = ("PSX.EXE", "QSY.DXD", "SSW.BXF", "TSV.AXG")
DEFAULT_IMAGE = 0x80300454          # the installer's default image path ("/cdrom/IN/8G", 16 bytes);
                                    # opened at start-up, ERROR 113 if missing, so it is repointed

SECTOR = 2048
# capacities in 2048-byte sectors
MEDIA = [("CD-R 74 min (650 MB)", 333000), ("CD-R 80 min (700 MB)", 360000),
         ("CD-R 90 min (800 MB)", 405000), ("CD-R 99 min (870 MB)", 445500),
         ("DVD-R single layer (4.7 GB)", 2295104)]

GAMES = {}
PRESETS = {}
BANNER_RGB = {}


def configure(source, games, presets, banner_rgb=None, dvd_candidates=None, mame_dir=None):
    """Set the using repo's data: source = its Source/ folder; games, presets, banner_rgb as in the
    module docstring; dvd_candidates: where to look for the SuperDisc PSX.EXE (default
    [$DDRFIX_SUPERDISC, SOURCE/superdisc/PSX.EXE]); mame_dir: chdman's folder (default
    $DDRFIX_MAME or H:\\Github\\mame)."""
    global SOURCE, WORK, GAMES, PRESETS, BANNER_RGB, DVD_CANDIDATES, MAME_DIR
    SOURCE = source
    WORK = os.path.join(source, "work")
    GAMES, PRESETS, BANNER_RGB = games, presets, dict(banner_rgb or {})
    DVD_CANDIDATES = list(dvd_candidates) if dvd_candidates is not None else \
        [os.environ.get("DDRFIX_SUPERDISC", ""), os.path.join(source, "superdisc", "PSX.EXE")]
    if mame_dir:
        MAME_DIR = mame_dir


def source_path(rel):
    """Absolute path of a Source/-relative disc image; a .bin (MODE1/2352) is converted to an
    .iso in Source/work first (bin_to_iso)."""
    p = os.path.join(SOURCE, rel)
    if p.lower().endswith(".bin"):
        return bin_to_iso(p)
    return p


def bin_to_iso(path):
    """A MODE1/2352 .bin -> a 2048-byte-sector .iso in Source/work (made once)."""
    out = os.path.join(WORK, os.path.splitext(os.path.basename(path))[0] + ".iso")
    if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(path):
        return out
    os.makedirs(WORK, exist_ok=True)
    n = os.path.getsize(path) // 2352
    with open(path, "rb") as f, open(out + ".part", "wb") as g:
        for i in range(n):
            s = f.read(2352)
            if s[15] != 1:
                raise SystemExit(f"{path}: sector {i} isn't MODE1")
            g.write(s[16:16 + SECTOR])
    os.replace(out + ".part", out)
    return out


def superdisc_exe():
    """The SuperDisc installer program (PSX.EXE bytes) from the first DVD_CANDIDATES entry that
    exists: a PSX.EXE file is read as is, an image has PSX.EXE read out of it. SystemExit if none."""
    for c in DVD_CANDIDATES:
        if not c or not os.path.exists(c):
            continue
        if c.upper().endswith(".EXE"):
            return open(c, "rb").read()
        iso = Iso(c)
        try:
            return iso.read_file("PSX.EXE")
        finally:
            iso.close()
    raise SystemExit("no SuperDisc PSX.EXE: set DDRFIX_SUPERDISC to the DVD image or a PSX.EXE, "
                     "or put PSX.EXE in Source/superdisc/")


def _kv(pairs, games):
    """Parse repeated GAME=VALUE options into {game: value}; SystemExit for an unknown game."""
    out = {}
    for p in pairs or []:
        g, _, v = p.partition("=")
        if g not in games or not v:
            raise SystemExit(f"{p!r}: want GAME=VALUE with GAME one of {', '.join(games)}")
        out[g] = v
    return out


def read_image(spec):
    """(iso rel, path) or a file path -> bytes."""
    if isinstance(spec, tuple):
        iso = Iso(source_path(spec[0]))
        try:
            return iso.read_file(spec[1])
        finally:
            iso.close()
    return open(spec, "rb").read()


def dir_files(d):
    """{NAME (upper case): ("file", absolute path)} for the plain files in folder d."""
    out = {}
    for name in sorted(os.listdir(d)):
        p = os.path.join(d, name)
        if os.path.isfile(p):
            out[name.upper()] = ("file", os.path.abspath(p))
    return out


def plan(game_ids, over):
    """Work out the disc's contents and patch each game's onboard image.

    game_ids: games in menu order (GAMES keys); over: {'onboard', 'card', 'cd', 'cd_add',
    'cd_extra', 'title', 'folder': {game: value}} from the command line.
    Per game: collect its CD folder(s) (stock, or --cd / --cd-add), the --cd-extra second folder,
    rename the folder strings in the program (cdpaths.rename_folder), name the images
    (cdpaths.name_images), reseal checksum.dat if the image has one, and check that every literal
    CD path the program names is on the disc.
    Returns (menu, files, report): menu = [(title, onboard path, card path or None)] for the
    installer; files = {disc path: isowrite source}; report = one dict per game for the .json.
    Raises SystemExit on a missing file, a folder clash or an unexpected image."""
    menu, files, report = [], {}, []
    used_folders = {}
    for gid in game_ids:
        g = dict(GAMES[gid])
        title = over["title"].get(gid, g["title"])
        onboard_spec = over["onboard"].get(gid, g["onboard"])
        card_spec = over["card"].get(gid, g["card"])
        if card_spec == "none":
            card_spec = None
        img_g, img_c = g["images"]
        cd = list(g["cd"])
        if gid in over["folder"]:
            new = over["folder"][gid].upper()
            cd[0] = (cd[0][0], cd[0][1], new)
        r = {"game": gid, "title": title, "onboard": onboard_spec if isinstance(onboard_spec, str) else
             f"{onboard_spec[0]}:{onboard_spec[1]}", "card": None if card_spec is None else
             card_spec if isinstance(card_spec, str) else f"{card_spec[0]}:{card_spec[1]}", "folders": {}}
        # CD folders
        for k, (iso_rel, src_dir, dst_dir) in enumerate(cd):
            shared_with = used_folders.get(dst_dir)
            used_folders.setdefault(dst_dir, gid)
            fl = {}
            if k == 0 and gid in over["cd"]:
                fl = dir_files(over["cd"][gid])
            else:
                iso_path = source_path(iso_rel)
                for p, (lba, size) in isowrite.tree(iso_path).items():
                    if p.startswith(src_dir + "/"):
                        fl[p[len(src_dir) + 1:]] = ("iso", iso_path, lba, size)
            if k == 0 and gid in over["cd_add"]:
                fl.update(dir_files(over["cd_add"][gid]))
            for name, src in fl.items():
                p = f"{dst_dir}/{name}"
                if shared_with and p in files and not same_bytes(files[p], src):
                    # two games may share a folder (--folder usa=3KV) only where their files agree
                    raise SystemExit(f"{gid}: {p} differs from {shared_with}'s file of that name; "
                                     f"give {gid} its own folder")
                files[p] = src
            r["folders"][dst_dir] = len(fl)
        extra = None
        if gid in over.get("cd_extra", {}):
            if "extra_cd" not in g:
                raise SystemExit(f"{gid}: no second CD folder defined for it (GAMES[{gid!r}]['extra_cd'])")
            src_dir, dst_dir = g["extra_cd"]
            if dst_dir in used_folders:
                raise SystemExit(f"{gid}: folder {dst_dir} is already used by {used_folders[dst_dir]}")
            used_folders[dst_dir] = gid
            fl = dir_files(over["cd_extra"][gid])
            for name, src in fl.items():
                files[f"{dst_dir}/{name}"] = src
            r["folders"][dst_dir] = len(fl)
            extra = (src_dir, dst_dir)
        # images: folder renames and image names in the onboard program
        G = bytearray(read_image(onboard_spec))
        was_sealed = cdpaths.onboard_sealed(G)
        notes = []
        for iso_rel, src_dir, dst_dir in cd + ([(None,) + extra] if extra else []):
            if src_dir != dst_dir:
                n = cdpaths.rename_folder(G, src_dir, dst_dir)
                if n == 0:
                    raise SystemExit(f"{gid}: no '/{src_dir}/' or '/{dst_dir}/' in the onboard image")
                notes.append(f"/{src_dir}/ -> /{dst_dir}/ x{abs(n)}" + (" (already)" if n < 0 else ""))
        for off, old, new, why in g.get("image_patches", g.get("shell_patches", [])):
            if G[off:off + len(new)] == new:
                notes.append(why + " (already)")
            elif G[off:off + len(old)] == old:
                G[off:off + len(new)] = new
                notes.append(why)
            else:
                raise SystemExit(f"{gid}: unexpected bytes at 0x{off:x}: {G[off:off + len(old)].hex()}")
        names = cdpaths.name_images(G, img_g, img_c if card_spec else None)
        notes.append(", ".join(f"{k} -> {v} x{n}" for (k, n), v in zip(names.items(), (img_g, img_c)) if n))
        # The flash boot shells of 5thMIX and DDR USA check these sums at every boot (ERROR 177
        # "Checksum error" otherwise, seen in MAME); Korea2's doesn't. Reseal whenever the image
        # has a valid checksum.dat, even one that didn't match its image as it came (USA's
        # game-disc image), so every game boots and FLASH ROM CHECK passes.
        if cdpaths.has_checksum(G) and not cdpaths.onboard_sealed(G):
            cdpaths.reseal_onboard(G)
            notes.append("checksum.dat resealed" + ("" if was_sealed else " (it didn't match as it came)"))
        elif not cdpaths.has_checksum(G):
            notes.append("no checksum.dat at 0xFE0000; left alone")
        r["patches"] = notes
        files[img_g] = ("bytes", bytes(G))
        if card_spec:
            files[img_c] = ("bytes", read_image(card_spec)) if isinstance(card_spec, tuple) else \
                ("file", os.path.abspath(card_spec))
        # the program's literal CD paths must be on the disc
        missing = sorted(p for p in cdpaths.literal_paths(bytes(G)) if p not in files
                         and p.split("/")[0] in used_folders)
        foreign = sorted(p for p in cdpaths.literal_paths(bytes(G)) if p.split("/")[0] not in used_folders)
        if missing:
            raise SystemExit(f"{gid}: the program reads {len(missing)} files that aren't on the disc: "
                             f"{missing[:8]}")
        r["literal_paths"] = len(cdpaths.literal_paths(bytes(G)))
        if foreign:
            r["unplaced_paths"] = foreign[:20]
        menu.append((title, "/cdrom/" + img_g, "/cdrom/" + img_c if card_spec else None))
        report.append(r)
    return menu, files, report


def same_bytes(a, b):
    """True if two isowrite sources hold the same bytes (compared by size, then content key)."""
    if a == b:
        return True
    if _size(a) != _size(b):
        return False
    k = isowrite._content_keys({"a": a, "b": b}, {"a": _size(a), "b": _size(b)})
    return k["a"] == k["b"]


def _size(src):
    """Byte size of an isowrite source: ("iso", path, lba, size), ("file", path) or ("bytes", data)."""
    return src[3] if src[0] == "iso" else os.path.getsize(src[1]) if src[0] == "file" else len(src[1])


def menu_exe(menu, style="graphical", header="DDR FIX", game_ids=(), video=None, fpga=None, verify=None):
    """The installer PSX.EXE with our menu written in.

    menu: [(title, onboard path, card path)]; style: "graphical" or "text"; header: the
    graphical menu's header line; game_ids: for each entry's banner colour and info lines;
    fpga: the FPGA bitstream for the test mode (fancymenu.fpga_bitstream), or None;
    verify: VERIFY INSTALLED's sums, fancymenu.verify_records(menu, files), or None for no
    VERIFY INSTALLED entry.
    video: background video file/folder, "none", or None for the default (cached in
    Source/work/menu-video-<budget>.bin). Returns (the program bytes, MENU.BIN bytes or None)."""
    exe = bytearray(superdisc_exe())
    exe = installer.write_menu(exe, menu)
    # the installer opens its default image (/cdrom/IN/8G) at start-up and stops with ERROR 113
    # if it isn't there; point it at our first entry's image instead
    o = installer._o(DEFAULT_IMAGE)
    if bytes(exe[o:o + 13]) != b"/cdrom/IN/8G\0":
        raise SystemExit(f"unexpected default image path in PSX.EXE: {bytes(exe[o:o + 16])!r}")
    exe[o:o + 16] = menu[0][1].encode().ljust(16, b"\0")
    if style == "graphical":
        try:
            from . import fancymenu, mdecvid
        except ImportError:
            import fancymenu
            import mdecvid
        fancymenu.set_header(header, "INSTALLER")
        ents = []
        for (title, _, _), gid in zip(menu, game_ids):
            g = GAMES[gid]
            ents.append({"title": title, "banner": fancymenu.plain_banner(title, BANNER_RGB.get(gid, (40, 60, 140))),
                         "info": [("engine", g["engine"]), ("ver", g["version"])]})
        table = fancymenu.table_address(exe)
        test = {"fpga": fpga}         # the hardware test mode (fancymenu.data_block)
        room = fancymenu.DATA_MAX - len(fancymenu.data_block(table, ents, None, test, boot=True,
                                                             verify=verify)) - 4096
        vid = None
        # no video: the menu draws the DDR SHINE sunburst itself ("chevrons" = the older
        # generated background as MDEC video)
        if video not in (None, "none", "default"):
            budget = min(room, 600 * 1024)
            cache = os.path.join(WORK, f"menu-video-{budget}.bin")
            if video == "chevrons" and os.path.exists(cache):
                vid = open(cache, "rb").read()
            else:
                frames = mdecvid.default_frames(32) if video == "chevrons" else mdecvid.frames_from(video)
                vid = mdecvid.encode_frames(frames, budget)
                if video == "chevrons":
                    os.makedirs(WORK, exist_ok=True)
                    open(cache, "wb").write(vid)
        exe, menu_file = fancymenu.install(bytes(exe), fancymenu.data_block(table, ents, vid, test, boot=True,
                                                                            verify=verify))
        return exe, menu_file
    return bytes(exe), None


def fancymenu_file_name():
    """The graphical menu's file in the disc's root (fancymenu.MENU_FILE)."""
    try:
        from . import fancymenu
    except ImportError:
        import fancymenu
    return fancymenu.MENU_FILE


def build(out_iso, game_ids, over, style="graphical", chd=True, volume="DDRFIX", header="DDR FIX",
          video=None, verify=True):
    """Build the disc: plan(), the installer under its four boot names, then the ISO (identical
    files stored once), the CHD (chd=True; needs chdman) and the .json.

    out_iso: output path; game_ids, over: as for plan(); style: menu style; volume: ISO volume id;
    header: menu header; video: as for menu_exe(). Returns the dict written to the .json."""
    menu, files, report = plan(game_ids, over)
    fpga = sums = None
    if style == "graphical":
        try:
            from . import fancymenu
        except ImportError:
            import fancymenu
        fpga = fancymenu.fpga_bitstream(src[1] for p, src in files.items()
                                        if p.startswith("IN/") and src[0] == "bytes")
        # VERIFY INSTALLED needs a menu slot: 16 at most with BOOT INSTALLED and TEST MODE
        if verify and len(menu) + 3 <= 16:
            sums = fancymenu.verify_records(menu, files)
    exe, menu_file = menu_exe(menu, style, header, game_ids, video, fpga, sums)
    for n in BOOT_NAMES:
        files[n] = ("bytes", exe)
    if menu_file:
        # the graphical menu, read by the stub in PSX.EXE (fancymenu.py); PSX.EXE keeps the
        # SuperDisc's own size and load address
        files[fancymenu_file_name()] = ("bytes", menu_file)
    if any(c is None for _, _, c in menu):
        # an entry without a card image: the installer then falls back to /cdrom/CARD.DAT
        # (ERROR 151 "File not found" without it); an empty one writes nothing, as on the DVD
        files["CARD.DAT"] = ("bytes", b"")

    def key(p):         # root files, then the game folders, then the images
        top = p.split("/")[0] if "/" in p else ""
        return (0 if not top else 2 if top == "IN" else 1, p)
    ordered = {p: files[p] for p in sorted(files, key=key)}
    os.makedirs(os.path.dirname(os.path.abspath(out_iso)), exist_ok=True)
    sectors = isowrite.write(out_iso + ".part", ordered, volume_id=volume, dedup=True)
    os.replace(out_iso + ".part", out_iso)
    result = {"iso": os.path.abspath(out_iso), "sectors": sectors, "bytes": sectors * SECTOR,
              "menu": [{"title": t, "onboard": g, "card": c} for t, g, c in menu],
              "menu_style": style, "games": report, "fits": fits(sectors)}
    if style == "graphical":      # BOOT INSTALLED first, [VERIFY INSTALLED,] TEST MODE last
        result.update(menu_first=1, menu_extra=3 if sums else 2, menu_verify=bool(sums))   # installer.disc_presses
    if chd:
        out_chd = os.path.splitext(out_iso)[0] + ".chd"
        if os.path.exists(out_chd):
            os.remove(out_chd)
        subprocess.run([os.path.join(MAME_DIR, "chdman.exe"), "createcd", "-i", out_iso, "-o", out_chd],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        result["chd"] = os.path.abspath(out_chd)
    json.dump(result, open(os.path.splitext(out_iso)[0] + ".json", "w"), indent=1)
    return result


def fits(sectors):
    """{media name: True if a disc of this many 2048-byte sectors fits} for each MEDIA entry."""
    return {name: sectors <= cap for name, cap in MEDIA}


def size_report(game_ids, over):
    """Print the space each top-level folder takes and an estimated total against each MEDIA size
    (an estimate: identical files are counted twice here, unlike in the real build)."""
    menu, files, report = plan(game_ids, over)
    exe_sz = 330 * 1024 + 0xE0000      # PSX.EXE plus MENU.BIN (at most 0xE0000 bytes)
    per = {}
    for p, src in files.items():
        top = p.split("/")[0]
        per[top] = per.get(top, 0) + (_size(src) + SECTOR - 1) // SECTOR
    total = sum(per.values()) + (exe_sz + SECTOR - 1) // SECTOR + 400   # + PSX.EXE (shared), dirs, pad
    for k, v in sorted(per.items()):
        print(f"  {k:4} {v * SECTOR / 1e6:8.1f} MB")
    print(f"  total about {total * SECTOR / 1e6:.1f} MB ({total} sectors)")
    for name, cap in MEDIA:
        print(f"    {name:28} {'fits' if total <= cap else 'TOO BIG'} ({(cap - total) * SECTOR / 1e6:+.1f} MB)")


def main(description=None, commands=None):
    """Command line: build or size (see the module docstring), plus the using repo's own
    commands: commands = {name: function() -> bool}, e.g. DDR3rdMixFix's selftest (exit status 0
    if it returns True). description: the --help text (the repo's makedisc.py docstring)."""
    if SOURCE is None:
        raise SystemExit("discbuild: configure() first (the using repo's tools/disc/makedisc.py does)")
    commands = commands or {}
    ap = argparse.ArgumentParser(description=description or __doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "size"):
        b = sub.add_parser(name)
        b.add_argument("--preset", choices=sorted(PRESETS), default=None)
        b.add_argument("--game", action="append", choices=sorted(GAMES), help="games in menu order")
        for opt in ("onboard", "card", "cd", "cd-add", "cd-extra", "title", "folder"):
            b.add_argument("--" + opt, action="append", metavar="GAME=VALUE")
        if name == "build":
            b.add_argument("--out", required=True)
            b.add_argument("--text-menu", action="store_true")
            b.add_argument("--video", help="background video file / PNG folder, or chevrons (default: the DDR SHINE sunburst)")
            b.add_argument("--no-chd", action="store_true")
            b.add_argument("--no-verify", action="store_true",
                           help="leave VERIFY INSTALLED out of the graphical menu")
    for name in commands:
        sub.add_parser(name)
    a = ap.parse_args()
    if a.cmd in commands:
        sys.exit(0 if commands[a.cmd]() else 1)
    preset = PRESETS.get(a.preset or "", {})
    games = a.game or preset.get("games")
    if not games:
        raise SystemExit("give --preset or --game")
    over = {k: _kv(getattr(a, k.replace("-", "_")), games) for k in ("onboard", "card", "cd", "title", "folder")}
    over["cd_add"] = _kv(a.cd_add, games)
    over["cd_extra"] = _kv(a.cd_extra, games)
    if a.cmd == "size":
        size_report(games, over)
        return
    r = build(a.out, games, over, "text" if a.text_menu else "graphical", not a.no_chd,
              preset.get("volume", "DDRFIX"), preset.get("header", "DDR FIX"), a.video, not a.no_verify)
    for i, m in enumerate(r["menu"]):
        print(f"{i:2} {m['title']:28} {m['onboard']} {m['card'] or '-'}")
    for g in r["games"]:
        print(f"   {g['game']}: folders {g['folders']}; {'; '.join(g['patches'])}; "
              f"{g['literal_paths']} literal CD paths, all on the disc")
    print(f"wrote {r['iso']} ({r['bytes'] / 1e6:.1f} MB)" + (f" and {r['chd']}" if r.get("chd") else ""))
    print("fits: " + ", ".join(k for k, v in r["fits"].items() if v))


if __name__ == "__main__":
    main()
