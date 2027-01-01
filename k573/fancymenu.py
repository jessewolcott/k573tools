"""The graphical installer menu: build it, make its pictures, hook it into PSX.EXE.

PSX.EXE keeps the SuperDisc DVD's exact shape (329,728 bytes, loaded at 0x80300000): that is the
EXE known to boot on real cabinets, mod-board BIOSes included, and an EXE 1.2 MB long loaded at
0x80220000 (the earlier design) did not boot on one. The menu therefore lives in its own file in
the disc's root, MENU.BIN, the image of RAM from 0x80220000:

  0x80220000  menu.bin, the menu program (fancymenu/menu.c, built with mipsel-none-elf-gcc)
  0x80230000  the data block: pictures, the background video, the table pointer

PSX.EXE gets two changes, both inside its own bytes: the loader stub (fancymenu/stub.c, 456
bytes) goes into the dead printf jump table at 0x80300a18, and the call to the text menu
(jal 0x80317c08 at 0x8030baec) becomes jal 0x80300a18. RAM 0x80220000-0x802fffff is untouched by
the installer (measured in MAME: zero when the menu shows, unchanged through an install). The
stub reads MENU.BIN there with the installer's own file routines (they kick the watchdog while
the drive works), checks its length, word sum and magic, and jumps to the menu; if anything is
wrong it runs the original text menu, so the disc always has a working installer.

The menu draws, reads the front panel buttons from the JAMMA inputs (debounced; the 2P side's
buttons play notes on the SPU), and when the player confirms it calls the installer's own
entry-copy routine (0x80302010) with the chosen 12-byte table entry, as the text menu does, and
returns. Everything after that is Konami's code. A data block with no entries makes the menu
call the original text menu instead.

Pictures (all 16-bit, 0x0000 transparent) are made here from text and from each mix's title
screen; the background video is MDEC data (mdecvid.py). The header line is HEADER_NAME and
HEADER_SUB ("DDRSHINE", "SUPERDISC INSTALLER" unless set_header() changes them; makedisc sets
e.g. "3RD MIX OMNI" + "INSTALLER"). makedisc uses plain_banner (a striped banner with the
title); DDRShine's builds.py uses title_screen, which needs DDRShine's tools/theme.py (importable
as `theme`, or passed in). The prebuilt fancymenu/menu.bin and stub.bin are in git, so no MIPS
compiler is needed unless menu.c or stub.c changes. The design is documented in DDRShine's
docs/superdisc.md ("The graphical menu"). The menu's "INSTALL MIX?" confirm screen is why MAME
installs of these discs need DDRS_CONFIRM=1 (mame/lua/install.lua).

    exe, menu_file = install(exe, data_block(table_address(exe), entries, video))
    files["PSX.EXE"] = exe; files[MENU_FILE] = menu_file      # (and the other boot names)

    python lib/k573tools/k573/fancymenu.py compile                     rebuild fancymenu/menu.bin
    python lib/k573tools/k573/fancymenu.py preview OUT.png [ENTRY...]  render the menu's pictures

compile builds both menu.bin and stub.bin; it uses DDRSHINE_MIPS_GCC, else <repo>/Source/toolchain/gcc/bin/mipsel-none-elf-gcc, where
<repo> is the repo the library is a submodule of (lib/k573tools/k573 -> ../../..) or
DDRSHINE_SOURCE in place of <repo>/Source.
"""
import os
import struct
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    from . import mdecvid
except ImportError:                 # imported as a top-level module (k573/ itself on sys.path)
    import mdecvid

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "fancymenu")
BIN = os.path.join(SRC, "menu.bin")
STUB_BIN = os.path.join(SRC, "stub.bin")
# the using repo's Source/ (the library sits at <repo>/lib/k573tools/k573)
SOURCE = os.environ.get("DDRSHINE_SOURCE") or os.path.join(HERE, "..", "..", "..", "Source")
TOOLCHAIN = os.environ.get("DDRSHINE_MIPS_GCC") or os.path.join(
    SOURCE, "toolchain", "gcc", "bin", "mipsel-none-elf-gcc")

LOAD = 0x80300000
MENU_ADDR = 0x80220000
DATA_ADDR = 0x80230000
DATA_MAX = LOAD - DATA_ADDR                 # 832 KB for pictures and video
HANDOFF = DATA_ADDR - 0x100                 # BOOT INSTALLED's Exec header and argv (boot.c)
MAGIC = b"FMN1"
CALL_AT = 0x8030baec
TEXT_MENU = 0x80317c08
TABLE_LUI, TABLE_ORI = 0x80317c80, 0x80317c84
# the loader stub's home: the jump table of the printf the text menu was written over
# (0x80300a18-0x80300bfc; no instruction or data word addresses it)
STUB_ADDR, STUB_END = 0x80300a18, 0x80300bfc
STUB_FIRST_WORD = 0x80318238                 # the stock table's first entry
STUB_MARKER = b"STB1"
MENU_FILE = "MENU.BIN"                       # in the disc's root; the stub opens /cdrom/MENU.BIN

# picture sizes and VRAM places (x a multiple of 64; each inside one 256-line band)
TITLE = (128, 12)
BANNER = (144, 64)
INFO = (144, 60)
CONFIRM = (224, 48)
VRAM = {"header": (320, 0), "footer": (320, 24), "titles": (320, 40), "banner": (320, 256),
        "info": (320, 320), "confirm": (320, 384), "font": (320, 440)}
EXTRAS_MAGIC = b"XTR1"
TEST_TITLE = "TEST MODE"
BOOT_TITLE = "BOOT INSTALLED"
VERIFY_TITLE = "VERIFY INSTALLED"
VERIFY_MAGIC = b"VFY1"
FLASH_BLOCK = 0x20000                        # verify sums: one per 128 KB block, as checksum.dat
FLASH_ID = 0x20                              # onboard bytes the installer writes its machine ID into
NO_ENTRY = 0xFFFFFFFF
FPGA_FILE = "data/fpga/fpga_mp3.bin"        # the digital I/O board's FPGA bitstream (in the flash)

# The DDR SHINE look (the 700A01 boot screen's colours): the menu draws a turning purple
# sunburst when there is no background video, a pulsing hot-pink row highlight, a yellow arrow.
HOT = [(0, (255, 243, 107)), (.45, (255, 154, 31)), (1, (255, 46, 136))]   # "DDR": yellow-orange-pink
ICE = [(0, (255, 255, 255)), (.5, (191, 246, 255)), (1, (39, 200, 255))]   # "SHINE": white-cyan
INK = (20, 8, 46)
PINK, CYAN, YELLOW = (255, 46, 136), (39, 200, 255), (255, 243, 107)
HIGHLIGHT_RGB = 0x882eff                     # BGR of PINK (the menu pulses it)
ACCENT_RGB = 0x6bf3ff                        # BGR of YELLOW: the bobbing arrow
ART = os.path.join(os.path.dirname(os.path.abspath(__file__)), "art")   # ddr.png, shine.png (MIT, 700a01)


def jal(target):
    """The MIPS `jal target` instruction word."""
    return 0x0C000000 | ((target >> 2) & 0x03FFFFFF)


def _gcc():
    gcc = TOOLCHAIN + (".exe" if os.name == "nt" else "")
    if not os.path.exists(gcc):
        raise SystemExit(f"no MIPS compiler at {gcc} (DDRShine's docs/superdisc.md, 'Toolchain')")
    return gcc


def _build(src, ld, out):
    """Compile fancymenu/`src` with linker script `ld` into the flat binary `out`."""
    gcc = _gcc()
    elf = out + ".elf"
    subprocess.run([gcc, "-march=r3000", "-mtune=r3000", "-msoft-float", "-mno-abicalls", "-fno-pic",
                    "-G0", "-O2", "-ffreestanding", "-nostdlib", "-fno-builtin", "-Wall",
                    "-T", os.path.join(SRC, ld), "-o", elf, os.path.join(SRC, src), "-lgcc"],
                   check=True)
    subprocess.run([gcc.replace("-gcc", "-objcopy"), "-O", "binary", elf, out], check=True)
    nm = subprocess.run([gcc.replace("-gcc", "-nm"), elf], check=True, capture_output=True, text=True).stdout
    os.remove(elf)
    ends = [int(l.split()[0], 16) & 0xFFFFFFFF for l in nm.splitlines() if l.endswith(" _end")]
    _build.end = ends[0] if ends else None       # the end of .bss (menu.ld's _end)
    return os.path.getsize(out)


def compile_menu(out=BIN, stub_out=STUB_BIN):
    """Build fancymenu/menu.c into the flat binary `out` and fancymenu/stub.c into `stub_out` with
    the MIPS toolchain (DDRSHINE_MIPS_GCC, default Source/toolchain/gcc/bin/mipsel-none-elf-gcc).
    Only needed after changing menu.c or stub.c; the built files are in git. Returns `out`.
    """
    if _build("menu.c", "menu.ld", out) > DATA_ADDR - MENU_ADDR - 0x6000:  # room for its .bss
        raise SystemExit(f"menu.bin is {os.path.getsize(out)} bytes; it must end well before the data block")
    if _build.end and _build.end > HANDOFF:
        raise SystemExit(f"the menu's buffers (.bss) end at {_build.end:#x}, past BOOT INSTALLED's "
                         f"hand-off block ({HANDOFF:#x}, boot.c) below the data block")
    if _build("stub.c", "stub.ld", stub_out) > STUB_END - STUB_ADDR:
        raise SystemExit(f"stub.bin is {os.path.getsize(stub_out)} bytes; the room is {STUB_END - STUB_ADDR}")
    return out


# ---------------------------------------------------------------- pictures
FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "PressStart2P-Regular.ttf")


def _font(size, bold=True):
    """Press Start 2P (SIL OFL, k573/fonts). It is a pixel font drawn on an 8-pixel grid,
    so it is used only at 8 or 16 pixels, where it stays sharp."""
    return ImageFont.truetype(FONT, 16 if size >= 13 else 8)


def to16(im: Image.Image) -> np.ndarray:
    """RGBA -> PlayStation 16-bit; alpha < 128 is 0 (transparent), other pixels set the STP bit
    only when they would be 0x0000 (opaque black)."""
    a = np.asarray(im.convert("RGBA")).astype(np.uint32)
    r, g, b, al = a[..., 0] >> 3, a[..., 1] >> 3, a[..., 2] >> 3, a[..., 3]
    v = r | (g << 5) | (b << 10)
    v = np.where(v == 0, 0x8000, v)
    return np.where(al < 128, 0, v).astype(np.uint16)


def rle(px: np.ndarray) -> bytes:
    """Halfword runs: 0x8000|n, value (n copies) or n, then n literal values."""
    flat = px.flatten().tolist()
    out, i, n = [], 0, len(flat)
    while i < n:
        j = i
        while j < n and flat[j] == flat[i] and j - i < 0x7FFF:
            j += 1
        if j - i >= 3:
            out += [0x8000 | (j - i), flat[i]]
            i = j
            continue
        k = i
        while k < n and k - i < 0x7FFF:
            if k + 2 < n and flat[k] == flat[k + 1] == flat[k + 2]:
                break
            k += 1
        out += [k - i] + flat[i:k]
        i = k
    return struct.pack(f"<{len(out)}H", *out)


def text_strip(text, size, font_px=10, color=(255, 255, 255), align="left", shadow=True):
    """A transparent RGBA picture of `size` with `text` in Press Start 2P, optionally shadowed;
    text that is too wide is drawn full size and squeezed to fit.
    """
    w, h = size
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = _font(font_px)
    px = f.size
    tw = int(d.textlength(text, font=f))
    if tw > w - 2:
        # too long for the strip: draw at full size, then narrow it to fit (a pixel font can't
        # get smaller than 8 pixels and stay readable)
        wide = Image.new("RGBA", (tw + 2, h), (0, 0, 0, 0))
        wd = ImageDraw.Draw(wide)
        y = (h - px) // 2
        if shadow:
            wd.text((1, y + 1), text, font=f, fill=(0, 0, 0, 255))
        wd.text((0, y), text, font=f, fill=color + (255,))
        im.alpha_composite(wide.resize((w - 2, h), Image.BOX), (1, 0))
        return im
    x = 1 if align == "left" else (w - tw) // 2
    y = (h - px) // 2
    if shadow:
        d.text((x + 1, y + 1), text, font=f, fill=(0, 0, 0, 255))
    d.text((x, y), text, font=f, fill=color + (255,))
    return im


HEADER_NAME = "DDRSHINE"
HEADER_SUB = "SUPERDISC INSTALLER"


def set_header(name, sub="INSTALLER"):
    """Set the header text drawn at the top of the menu (name, and the smaller subtitle)."""
    global HEADER_NAME, HEADER_SUB
    HEADER_NAME, HEADER_SUB = name.upper(), sub.upper()


def _ramp(stops, t):
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if t <= b:
            f = max(0, (t - a) / (b - a))
            return tuple(round(x + (y - x) * f) for x, y in zip(ca, cb))
    return stops[-1][1]


def _gradient_text(text, font, stops, outline=INK):
    """Text filled with a top-to-bottom colour ramp, outlined in INK with a drop shadow."""
    d0 = ImageDraw.Draw(Image.new("L", (1, 1)))
    w, h = int(d0.textlength(text, font=font)) + 4, font.size + 4
    mask = Image.new("L", (w, h))
    ImageDraw.Draw(mask).text((1, 1), text, font=font, fill=255)
    fill = Image.new("RGBA", (w, h))
    for y in range(h):
        ImageDraw.Draw(fill).line([(0, y), (w, y)], fill=_ramp(stops, max(0, y - 1) / font.size) + (255,))
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    edge = mask.filter(ImageFilter.MaxFilter(3))
    out.paste(Image.new("RGBA", (w, h), outline + (255,)), (1, 1), edge)
    out.paste(Image.new("RGBA", (w, h), outline + (255,)), (0, 0), edge)
    out.paste(fill, (0, 0), mask)
    return out


def _logo(height):
    """The DDR SHINE logo layers (art/ddr.png over art/shine.png) side by side, `height` tall,
    or None if the art is missing."""
    try:
        ddr = Image.open(os.path.join(ART, "ddr.png")).convert("RGBA")
        shine = Image.open(os.path.join(ART, "shine.png")).convert("RGBA")
    except OSError:
        return None
    ddr = ddr.resize((round(ddr.width * height / ddr.height), height), Image.LANCZOS)
    sh = round(height * .8)
    shine = shine.resize((round(shine.width * sh / shine.height), sh), Image.LANCZOS)
    im = Image.new("RGBA", (ddr.width + shine.width - 2, height), (0, 0, 0, 0))
    im.alpha_composite(ddr, (0, 0))
    im.alpha_composite(shine, (ddr.width - 2, height - sh))
    return im


def header_picture():
    """The 320x24 header picture: the DDR SHINE logo (or HEADER_NAME in its colours when
    set_header() changed it), HEADER_SUB in yellow, and a pink-to-cyan rule."""
    im = Image.new("RGBA", (320, 24), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    logo = _logo(22) if HEADER_NAME.replace(" ", "") == "DDRSHINE" else None
    if logo is None:
        logo = _gradient_text(HEADER_NAME, _font(16), HOT)
    im.alpha_composite(logo, (8, max(0, 21 - logo.height)))
    x = 8 + logo.width + 6
    sub = _gradient_text(HEADER_SUB, _font(8), [(0, YELLOW), (1, (255, 154, 31))])
    im.alpha_composite(sub, (x, 21 - sub.height))
    for i in range(8, 313):
        d.point((i, 22), fill=_ramp([(0, PINK), (1, CYAN)], (i - 8) / 304) + (255,))
    return im


def footer_picture():
    """The 320x16 footer picture with the control hints (worded for every kind of entry)."""
    im = Image.new("RGBA", (320, 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = _font(9)
    for i in range(8, 313):
        d.point((i, 1), fill=_ramp([(0, CYAN), (1, PINK)], (i - 8) / 304) + (255,))
    d.text((11, 6), "1P L/R = SELECT", font=f, fill=INK + (255,))
    d.text((10, 5), "1P L/R = SELECT", font=f, fill=(220, 236, 255, 255))
    s = "1P START = GO"
    x = 310 - d.textlength(s, font=f)
    d.text((x + 1, 6), s, font=f, fill=INK + (255,))
    d.text((x, 5), s, font=f, fill=YELLOW + (255,))
    return im


def confirm_picture():
    """The "INSTALL MIX?" confirmation panel picture (CONFIRM size)."""
    im = Image.new("RGBA", CONFIRM, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # an opaque panel, so the question doesn't sit on top of the menu text
    d.rectangle([0, 0, CONFIRM[0] - 1, CONFIRM[1] - 1], fill=INK + (255,), outline=PINK + (255,))
    d.rectangle([2, 2, CONFIRM[0] - 3, CONFIRM[1] - 3], outline=(46, 20, 104, 255))
    q = _gradient_text("INSTALL MIX?", _font(16), ICE)
    im.alpha_composite(q, (CONFIRM[0] // 2 - q.width // 2, 5))
    s = "START=YES   L/R=BACK"
    d.text((CONFIRM[0] / 2 - d.textlength(s, font=_font(9)) / 2, 29), s, font=_font(9),
           fill=YELLOW + (255,))
    return im


def info_picture(lines):
    """lines: [(label, value)] -> the info panel."""
    im = Image.new("RGBA", INFO, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    lab, val = _font(8, bold=False), _font(10)
    y = 1
    vx = 2 + 6 * 8 + 4
    for label, value in lines[:4]:
        d.text((2, y + 3), label.upper()[:6], font=lab, fill=CYAN + (255,))
        v = str(value).upper()
        while d.textlength(v, font=val) > INFO[0] - vx and len(v) > 4:
            v = v[:-3].rstrip() + "."
        d.text((vx, y + 3), v, font=val, fill=(255, 255, 255, 255))
        y += 15
    return im


def banner_from(picture: Image.Image, title: str):
    """A title screen (any size) -> the 144 x 64 banner: its middle band, scaled, with the menu
    title along the bottom."""
    pic = picture.convert("RGB")
    w, h = pic.size
    bh = int(w * BANNER[1] / BANNER[0])
    top = max(0, min(h - bh, int(h * 0.55 - bh / 2)))
    pic = pic.crop((0, top, w, top + min(bh, h))).resize(BANNER, Image.LANCZOS)
    return _caption(pic, title)


def plain_banner(title: str, rgb=(46, 20, 104)):
    """A 144x64 banner: a sunburst in `rgb` (rays turning round a point under the middle, as on
    the DDR SHINE boot screen) with `title` along the bottom."""
    import math
    g = Image.new("RGB", BANNER, tuple(c // 3 for c in rgb))
    d = ImageDraw.Draw(g)
    cx, cy, r = BANNER[0] / 2, BANNER[1] * .62, 200
    for i in range(12):
        a = i * 2 * math.pi / 12 + .2
        d.polygon([(cx, cy), (cx + r * math.cos(a), cy + r * math.sin(a)),
                   (cx + r * math.cos(a + .22), cy + r * math.sin(a + .22))], fill=rgb)
    return _caption(g, title)


def _caption(pic, title):
    """Add the title band and a white border to a banner picture."""
    pic = pic.convert("RGBA")
    band = Image.new("RGBA", (BANNER[0], 14), (0, 0, 0, 170))
    pic.alpha_composite(band, (0, BANNER[1] - 14))
    pic.alpha_composite(text_strip(title.upper(), (BANNER[0], 14), 10, align="center"), (0, BANNER[1] - 14))
    ImageDraw.Draw(pic).rectangle([0, 0, BANNER[0] - 1, BANNER[1] - 1], outline=PINK + (255,))
    return pic


# ---------------------------------------------------------------- title screens
TITLE_NAMES = ("lang/japa/title_25", "lang/engl/title_25", "lang/japa/title_16", "gpct/demo/title_25",
               "gpct/title/title_25")


def title_screen(mix, theme=None):
    """The title screen picture of a mix reader (superdisc.Mix, or one over a saved build's
    images), or None. The first bound texture whose name is title_xx, largest first.
    theme: DDRShine's tools/theme.py module; by default `import theme` (DDRShine's tools/ on
    sys.path)."""
    if theme is None:
        import theme
    bind = next((b for b in ("data/tex/rembind.bin", "data/all/texbind.bin") if mix.has(b)), None)
    if bind is None:
        return None
    names = [r[6] for r in theme.bind_table(mix.read(bind))]
    cands = [n for n in TITLE_NAMES if n in names] + sorted(
        (n for n in names if "title" in n.split("/")[-1].lower() or "titl" in n.lower()),
        key=lambda n: n not in TITLE_NAMES)
    best = None
    for n in cands:
        path = next((p for p in (f"data/{n}.cmt", f"data/{n}.tim") if mix.has(p)), None)
        if path is None:
            continue
        try:
            t = theme.parse_tim(mix.read(path))
        except Exception:  # noqa: BLE001
            continue
        if t["width"] < 200:
            continue
        if t["bpp"] == 2:
            px = [theme.to_rgba(c) for c in struct.unpack_from(f"<{t['width'] * t['h']}H", t["pix"])]
        else:
            pal0 = theme.palettes(t)[0]
            px = [theme.to_rgba(pal0[i]) for i in theme.indices(t)]
        im = Image.new("RGBA", (t["width"], t["h"]))
        im.putdata(px)
        if best is None or im.size[0] * im.size[1] > best.size[0] * best.size[1]:
            best = im
        if n in TITLE_NAMES:
            break
    return best


# ---------------------------------------------------------------- the data block
class _Blob:
    """A growing byte buffer whose items are word-aligned and addressed from DATA_ADDR."""
    def __init__(self):
        """Start empty."""
        self.b = bytearray()

    def add(self, data: bytes) -> int:
        """Append `data` (after padding to a 4-byte boundary); return its RAM address."""
        while len(self.b) % 4:
            self.b.append(0)
        addr = DATA_ADDR + len(self.b)
        self.b += data
        return addr


def _image(blob, px: np.ndarray, vx, vy, kind=0, mdec=None):
    """Append one picture record (w, h, VRAM x, VRAM y, kind, length, data) and return its address.
    kind 0 = RLE 16-bit pixels, 1 = MDEC data (`mdec` = (w, h, bytes)).
    """
    h, w = px.shape[:2] if mdec is None else (mdec[1], mdec[0])
    data = rle(px) if kind == 0 else mdec[2]
    return blob.add(struct.pack("<HHHHII", w, h, vx, vy, kind, len(data)) + data)


def font_atlas():
    """The test mode's 8x8 font: ASCII 32-95 in Press Start 2P, 8 to a row, white, 64 x 64."""
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = _font(8)
    for c in range(32, 96):
        i = c - 32
        d.text(((i % 8) * 8, (i // 8) * 8), chr(c), font=f, fill=(255, 255, 255, 255))
    return im


def test_entry():
    """The TEST MODE menu entry (title, banner, info)."""
    return {"title": TEST_TITLE, "banner": plain_banner(TEST_TITLE, (130, 30, 60)),
            "info": [("sound", "TOPS / SUBS"), ("input", "PAD SENSORS"), ("lights", "EVERY LAMP"),
                     ("dip", "SW1 = BOOT")]}


def boot_entry():
    """The BOOT INSTALLED menu entry: starts the game already in the onboard flash."""
    return {"title": BOOT_TITLE, "banner": plain_banner(BOOT_TITLE, (20, 90, 110)),
            "info": [("flash", "ONBOARD"), ("does", "NO INSTALL"), ("press", "1P START")]}


def verify_entry():
    """The VERIFY INSTALLED menu entry: checks the flash against this disc's images."""
    return {"title": VERIFY_TITLE, "banner": plain_banner(VERIFY_TITLE, (30, 110, 60)),
            "info": [("reads", "FLASH+CARD"), ("checks", "EVERY BLOCK"), ("writes", "NOTHING"),
                     ("press", "1P START")]}


# ---------------------------------------------------------------- VERIFY INSTALLED sums
def flash_sums(img, skip=0):
    """The sums VERIFY INSTALLED (fancymenu/verify.c) computes over a flash part, from its image.

    The image is read as little-endian 32-bit words w; its first `skip` bytes count as zero
    (FLASH_ID for the onboard image: the installer writes a machine ID there). Per 128 KB block:
    e = sum(w & 0x00ff00ff), o = sum((w >> 8) & 0x00ff00ff) (mod 2**32, so e covers the even
    bytes, lane 0, chips 31x, and o the odd bytes, lane 1, chips 27x), folded to 16 bits each as
    (s + (s >> 16)) & 0xffff; the block's word is o16 << 16 | e16. Over the whole part a
    Fletcher-style pair a = sum(w), b = sum of the running a (mod 2**32) catches moved data.
    Returns (a, b, numpy uint32 array of block words)."""
    if len(img) % 4:
        raise ValueError("a flash image is a whole number of 32-bit words")
    w = np.frombuffer(bytes(img), dtype="<u4").astype(np.uint32)
    if skip:
        w[:skip // 4] = 0
    per = FLASH_BLOCK // 4
    nb = -(-len(w) // per)
    pad = np.zeros(nb * per, np.uint32)
    pad[:len(w)] = w
    blocks = pad.reshape(nb, per)
    e = (blocks & np.uint32(0x00FF00FF)).sum(axis=1, dtype=np.uint32)
    o = ((blocks >> np.uint32(8)) & np.uint32(0x00FF00FF)).sum(axis=1, dtype=np.uint32)

    def lane(v):
        return (v + (v >> np.uint32(16))) & np.uint32(0xFFFF)
    vals = (lane(o) << np.uint32(16)) | lane(e)
    run = np.cumsum(w, dtype=np.uint32)
    a = int(run[-1]) if len(run) else 0
    b = int(run.sum(dtype=np.uint32))
    return a, b, vals.astype("<u4")


def verify_record(onboard, card=None) -> bytes:
    """One installer entry's expected sums for VERIFY INSTALLED, from its images (bytes or
    paths; card None for an entry without a PC card image): onboard size, card size, the two
    parts' (a, b) and then the onboard and card block words (flash_sums)."""
    if isinstance(onboard, str):
        onboard = open(onboard, "rb").read()
    if isinstance(card, str):
        card = open(card, "rb").read()
    oa, ob, ov = flash_sums(onboard, FLASH_ID)
    if len(onboard) > 0x1000000:
        raise ValueError("an onboard flash image is at most 16 MB")
    if card:
        if len(card) > 0x4000000:
            raise ValueError("a PC card image is at most 64 MB")
        ca, cb, cv = flash_sums(card)
    else:
        ca, cb, cv = 0, 0, np.zeros(0, "<u4")
    return struct.pack("<6I", len(onboard), len(card or b""), oa, ob, ca, cb) + ov.tobytes() + cv.tobytes()


def source_bytes(src) -> bytes:
    """The bytes of an isowrite source: ("bytes", data), ("file", path) or ("iso", path, lba,
    size), as disc builders keep their file lists."""
    if src[0] == "bytes":
        return bytes(src[1])
    if src[0] == "file":
        return open(src[1], "rb").read()
    if src[0] == "iso":
        with open(src[1], "rb") as f:
            f.seek(src[2] * 2048)
            return f.read(src[3])
    raise ValueError(f"not a finished file source: {src[0]!r}")


def verify_records(menu, files) -> list:
    """verify_record() for each entry of an installer menu [(title, "/cdrom/IN/xG", "/cdrom/IN/xC"
    or None)], reading the images from a disc builder's file list {disc path: isowrite source}
    (with every image already in its final form). Images shared by entries are summed once."""
    seen, out = {}, []
    for _, g, c in menu:
        key = (g, c)
        if key not in seen:
            gb = source_bytes(files[g.replace("/cdrom/", "", 1)])
            cb = source_bytes(files[c.replace("/cdrom/", "", 1)]) if c else None
            seen[key] = verify_record(gb, cb)
        out.append(seen[key])
    return out


def fpga_bitstream(images):
    """The FPGA bitstream (FPGA_FILE) from the first of `images` (onboard flash images: bytes or
    paths) that has it stored plainly, or None. Every DDR mix with the digital I/O board ships
    the same file; the test mode needs it to drive the FPGA's lamps and the stage."""
    try:
        from . import ddrfs
    except ImportError:
        import ddrfs
    for img in images:
        try:
            fs = ddrfs.FlashFS(img, b"")
            e = fs.entry(FPGA_FILE)
            if e and e[1] == 0 and e[2] == 0 and 10000 < e[3] < 200000:
                return fs.raw(FPGA_FILE)
        except Exception:  # noqa: BLE001  (a card image or anything else without the table)
            continue
    return None


def data_block(table_addr, entries, video=None, test=None, boot=False, verify=None):
    """entries: [{"title": str, "banner": PIL image (BANNER), "info": [(label, value)]}], the
    installer table's entries in order. video: mdecvid.encode_frames blob or None.
    boot: add BOOT INSTALLED as the first entry, selected at start (boots the game in the flash).
    verify: None for no VERIFY INSTALLED, else [verify_record(...)] with one record per entry of
    `entries`: adds VERIFY INSTALLED before TEST MODE (checks the flash against the records).
    test: None for no test mode, else {"fpga": bitstream bytes or None}: adds TEST MODE as the
    last entry (the hardware test mode; also entered at boot with DIP switch 1 on).
    -> bytes placed at DATA_ADDR."""
    if verify is not None and len(verify) != len(entries):
        raise SystemExit(f"verify: {len(verify)} records for {len(entries)} menu entries")
    entries = ([boot_entry()] if boot else []) + list(entries) + ([verify_entry()] if verify is not None else []) \
        + ([test_entry()] if test is not None else [])
    if not 1 <= len(entries) <= 16:
        raise SystemExit("the graphical menu takes 1-16 entries (BOOT INSTALLED, VERIFY INSTALLED and "
                         "TEST MODE included)")
    blob = _Blob()
    blob.add(b"\0" * (12 * 4 + 16 * 12))     # the header, filled in below
    tables = blob.add(mdecvid.tables_blob())
    header = _image(blob, to16(header_picture()), *VRAM["header"])
    footer = _image(blob, to16(footer_picture()), *VRAM["footer"])
    confirm = _image(blob, to16(confirm_picture()), *VRAM["confirm"])
    ents = []
    for i, e in enumerate(entries):
        tx, ty = VRAM["titles"]
        t = _image(blob, to16(text_strip(e["title"].upper(), TITLE, 10)), tx, ty + TITLE[1] * i)
        bpx = np.asarray(e["banner"].convert("RGB"))
        hw = mdecvid.encode_frame(bpx, 2)
        hw += [0xFE00] * ((-len(hw)) % 64)
        b = _image(blob, None, *VRAM["banner"], kind=1,
                   mdec=(BANNER[0], BANNER[1], struct.pack(f"<{len(hw)}H", *hw)))
        inf = _image(blob, to16(info_picture(e["info"])), *VRAM["info"])
        ents.append((t, b, inf))
    vid = blob.add(video) if video else 0
    extras = 0
    if test is not None or boot or verify is not None:
        font = _image(blob, to16(font_atlas()), *VRAM["font"])
        fpga = (test or {}).get("fpga") or b""
        fp = blob.add(fpga) if fpga else 0
        sums = 0
        if verify is not None:
            # VFY1, count, then each entry's record address (identical records stored once)
            addrs, stored = [], {}
            for rec in verify:
                if rec not in stored:
                    stored[rec] = blob.add(rec)
                addrs.append(stored[rec])
            sums = blob.add(VERIFY_MAGIC + struct.pack(f"<{len(addrs) + 1}I", len(addrs), *addrs))
        n_test = 1 if test is not None else 0
        extras = blob.add(EXTRAS_MAGIC + struct.pack(
            "<8I", len(entries) - 1 if test is not None else NO_ENTRY, font, fp, len(fpga),
            0 if boot else NO_ENTRY, 1 if boot else 0,
            len(entries) - 1 - n_test if verify is not None else NO_ENTRY, sums))
    if len(blob.b) > DATA_MAX:
        raise SystemExit(f"menu data is {len(blob.b)} bytes; the room is {DATA_MAX} "
                         f"(use a shorter background video)")
    head = MAGIC + struct.pack("<11I", len(entries), table_addr, 0, header, footer, confirm, vid, tables,
                               HIGHLIGHT_RGB, ACCENT_RGB, extras)
    for k in range(16):
        head += struct.pack("<3I", *(ents[k] if k < len(ents) else (0, 0, 0)))
    blob.b[:len(head)] = head
    return bytes(blob.b)


# ---------------------------------------------------------------- the EXE
def _o(a):
    """File offset in PSX.EXE of RAM address `a` (load 0x80300000, 0x800-byte header)."""
    return a - LOAD + 0x800


def table_address(exe) -> int:
    """The installer's menu table address, from its lui/ori pair at 0x80317c80."""
    hi = struct.unpack_from("<I", exe, _o(TABLE_LUI))[0] & 0xFFFF
    lo = struct.unpack_from("<I", exe, _o(TABLE_ORI))[0] & 0xFFFF
    return (hi << 16) | lo


def menu_file(data: bytes, menu_bin: bytes = None) -> bytes:
    """MENU.BIN: the image of RAM 0x80220000.. (the menu program, then the data block at
    0x80230000), padded to whole 2048-byte sectors."""
    menu_bin = menu_bin or open(BIN, "rb").read()
    if len(menu_bin) > DATA_ADDR - MENU_ADDR:
        raise SystemExit("menu.bin runs into the data block")
    if len(data) > DATA_MAX or data[:4] != MAGIC:
        raise SystemExit("not a menu data block (data_block()), or too big")
    img = bytearray(DATA_ADDR - MENU_ADDR)
    img[:len(menu_bin)] = menu_bin
    img += data
    img += b"\0" * ((-len(img)) % 2048)
    return bytes(img)


def word_sum(b: bytes) -> int:
    """The stub's check: the 32-bit sum of the little-endian words of `b`."""
    return sum(struct.unpack(f"<{len(b) // 4}I", b[:len(b) // 4 * 4])) & 0xFFFFFFFF


def install(exe: bytes, data: bytes, menu_bin: bytes = None, stub_bin: bytes = None):
    """A menu-table EXE (installer.write_menu) and a data block -> (PSX.EXE, MENU.BIN bytes).

    The EXE keeps its size, header and load address; only the stub's 456 bytes at 0x80300a18 and
    the menu call at 0x8030baec change. MENU.BIN goes in the disc's root as MENU_FILE."""
    stub = bytearray(stub_bin or open(STUB_BIN, "rb").read())
    if exe[:8] != b"PS-X EXE":
        raise SystemExit("not a PS-X EXE")
    t_addr = struct.unpack_from("<I", exe, 0x18)[0]
    if t_addr != LOAD:
        raise SystemExit(f"PSX.EXE loads at {t_addr:#x}, not {LOAD:#x}")
    call = struct.unpack_from("<I", exe, _o(CALL_AT))[0]
    if call != jal(TEXT_MENU):
        raise SystemExit(f"unexpected word {call:#010x} at {CALL_AT:#x} (want jal {TEXT_MENU:#x}; "
                         "already has a graphical menu?)")
    if struct.unpack_from("<I", exe, _o(STUB_ADDR))[0] != STUB_FIRST_WORD:
        raise SystemExit(f"PSX.EXE's dead jump table at {STUB_ADDR:#x} isn't the SuperDisc's")
    if len(stub) > STUB_END - STUB_ADDR:
        raise SystemExit("stub.bin doesn't fit")
    image = menu_file(data, menu_bin)
    p = stub.find(STUB_MARKER)
    if p < 0 or p % 4:
        raise SystemExit("stub.bin has no parameter block")
    struct.pack_into("<II", stub, p + 4, len(image), word_sum(image))
    path = ("/cdrom/" + MENU_FILE).encode() + b"\0"
    stub[p + 12:p + 12 + len(path)] = path
    out = bytearray(exe)
    out[_o(STUB_ADDR):_o(STUB_ADDR) + len(stub)] = stub
    struct.pack_into("<I", out, _o(CALL_AT), jal(STUB_ADDR))
    assert len(out) == len(exe) and out[:0x800] == exe[:0x800]
    return bytes(out), image


def is_fancy(exe) -> bool:
    """True if the EXE's menu call goes to the loader stub (has the graphical menu)."""
    return struct.unpack_from("<I", exe, _o(CALL_AT))[0] == jal(STUB_ADDR)


def main(argv):
    """`compile` rebuilds menu.bin; `preview OUT.png [TITLE...]` renders a mock-up of the menu."""
    if argv[:1] == ["compile"]:
        print(compile_menu(), os.path.getsize(BIN), "bytes")
    elif argv[:1] == ["preview"]:
        ents = [{"title": t, "banner": plain_banner(t), "info": [("engine", "EXTREME"), ("songs", 240)]}
                for t in (argv[2:] or ["EXTREME OMNI", "DDR MAX 2"])]
        sheet = Image.new("RGBA", (320, 240), (30, 20, 60, 255))
        sheet.alpha_composite(header_picture(), (0, 2))
        for i, e in enumerate(ents):
            sheet.alpha_composite(text_strip(e["title"].upper(), TITLE, 10), (18, 40 + 22 * i))
        sheet.alpha_composite(ents[0]["banner"], (166, 32))
        sheet.alpha_composite(info_picture(ents[0]["info"]), (166, 102))
        sheet.alpha_composite(footer_picture(), (0, 224))
        sheet.resize((640, 480), Image.NEAREST).save(argv[1])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
