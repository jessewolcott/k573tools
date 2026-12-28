# k573tools

Shared Konami System 573 disc tools for DDRShine, DDR5thMixFix and DDR3rdMixFix: reading and
writing ISO 9660 images, the SuperDisc installer's menu (text and graphical), the menu's MDEC
background video, flash checksums and the flash file system, the installer-disc builder engine,
and the MAME scripts that test a disc.

There is no Konami data here, and there must never be: no game programs, flash images, disc
images, PSX.EXE, audio, artwork or anything extracted from them. Every tool reads those from the
user's own discs at run time (the using repo's git-ignored `Source/` folder). What is here is
code, the menu program we wrote (`k573/fancymenu/menu.c` and its build, `menu.bin`), and the
Press Start 2P font (SIL Open Font License, `k573/fonts/OFL.txt`).

## Layout

```
k573/                      Python package (Python 3; Pillow and numpy only where noted)
  iso9660.py               minimal ISO 9660 reader/patcher: find a file, read it, replace it in
                           place (Iso(path, readonly=False)); add_files and
                           pad_for_directory_reads for EXTREME-engine discs
  isowrite.py              write a fresh ISO 9660 (level 1) image from a file list (write(),
                           optional dedup=True stores identical files once); tree() lists an image
  installer.py             the SuperDisc installer's mix menu in PSX.EXE: table(), write_menu(),
                           presses_for(); `installer.py list [EXE]`
  fancymenu.py             the graphical installer menu: pictures (Pillow, numpy), data block,
                           install() into PSX.EXE; set_header(); `compile` / `preview`
  fancymenu/menu.c, menu.ld, menu.bin
                           the menu program (MIPS, built with mipsel-none-elf-gcc; menu.bin is
                           prebuilt so no compiler is needed)
  fonts/                   Press Start 2P + OFL.txt (used by fancymenu)
  mdecvid.py               the menu's background video as PlayStation MDEC data (numpy;
                           ffmpeg for video files)
  checksum.py              boot/checksum.dat: per-128 KB-block flash checksums (verify,
                           regenerate; zero_is_no_card for images whose card count is 0)
  cdpaths.py               point a game's flash image at its own CD folder and IN/ image names on
                           a shared installer disc; onboard checksum reseal
  discbuild.py             the installer-disc builder engine (plan, build, size); each Fix repo's
                           tools/disc/makedisc.py holds its GAMES/PRESETS and calls configure()
                           and main()
  disctest.py              install a disc's menu entry in MAME, boot it from flash, drive it,
                           contact sheets; each Fix repo's tools/disc/mametest.py runs main()
  ddrfs.py                 read the 573 flash file system (FlashFS, khash, crypt, TABLE_START)
  konami_lz.py             Konami's LZ (decompress, with lenient=; compress)
  k573mp3.py               the digital I/O board's MP3 encryption (decrypt, decrypt_fast)
mame/lua/
  install.lua              drive the SuperDisc installer menu in MAME (DDRS_MIX_PRESSES,
                           DDRS_CONFIRM, DDRS_STOP, DDRS_EXTRA_LUA)
  boot.lua                 boot an installed game from flash and play a key sequence (DDRFIX_SEQ,
                           DDRFIX_STOP, DDRFIX_EVERY, DDRFIX_TEST_HOLD); used by disctest.py
  watchdog.lua             log gaps between 573 watchdog kicks longer than the hardware allows
                           (load with DDRS_EXTRA_LUA under install.lua)
```

Each module's docstring has the details.

## Using it from a repo

Add it as a git submodule at `lib/k573tools`:

```
git submodule add <url> lib/k573tools
git submodule update --init          # after a fresh clone of the using repo
```

Then put the package folder on `sys.path` before importing. The three repos keep their bare
imports (`import isowrite`, `from iso9660 import Iso`), so they add `lib/k573tools/k573`:

```python
sys.path.insert(0, os.path.join(REPO, "lib", "k573tools", "k573"))   # REPO = the repo's root
import isowrite
from iso9660 import Iso
```

New code can use the package form instead, with `lib/k573tools` on the path:

```python
sys.path.insert(0, os.path.join(REPO, "lib", "k573tools"))
from k573 import isowrite
```

Use one form per process: the two forms load separate copies of a module (and of module state
such as fancymenu's header text).

Paths the library works out by itself assume the submodule sits at `<repo>/lib/k573tools`:
fancymenu's MIPS toolchain (`<repo>/Source/toolchain/gcc`, or `DDRSHINE_MIPS_GCC`) and
`installer.py list`'s default DVD image (`<repo>/Source/clarity-with-stage2-dvd.iso`, or
`DDRSHINE_SOURCE`). The disc builder takes the repo's `Source/` from `discbuild.configure()`.

Environment: `DDRFIX_MAME` (MAME folder with chdman.exe and ksys573.exe, default
`H:\Github\mame`), `DDRFIX_SUPERDISC` (the SuperDisc DVD image or its PSX.EXE),
`DDRFIX_MAME_TIMEOUT`, `DDRSHINE_SOURCE`, `DDRSHINE_MIPS_GCC`.

## Changing it

The library is shared: a change here changes all three repos' builds once they move their
submodule pointer. Keep function names and signatures that a repo calls; add options as keyword
parameters whose default keeps the old behaviour, and keep repo-specific data (games, presets,
paths into a repo's `Source/`) in the repo.
