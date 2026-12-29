# k573tools

Shared Konami System 573 disc tools for DDRShine, DDR5thMixFix and DDR3rdMixFix: reading and
writing ISO 9660 images, the SuperDisc installer's menu (text and graphical), the menu's MDEC
background video, flash checksums and the flash file system, the installer-disc builder engine,
and the MAME scripts that test a disc.

There is no Konami data here, and there must never be: no game programs, flash images, disc
images, PSX.EXE, audio, artwork or anything extracted from them. Every tool reads those from the
user's own discs at run time (the using repo's git-ignored `Source/` folder). What is here is
code, the programs we wrote (the menu, `k573/fancymenu/menu.c`, and its loader stub, `stub.c`,
with their builds `menu.bin` and `stub.bin`), and the
Press Start 2P font (SIL Open Font License, `k573/fonts/OFL.txt`).

## Layout

```
k573/                      Python package (Python 3; Pillow and numpy only where noted)
  iso9660.py               minimal ISO 9660 reader/patcher: find a file, read it, replace it in
                           place (Iso(path, readonly=False)); add_files and
                           pad_for_directory_reads for EXTREME-engine discs
  isowrite.py              write a fresh ISO 9660 (level 1) image from a file list (write(),
                           optional dedup=True stores identical files once); tree() lists an image.
                           Names have no ";1" suffix, as on the SuperDisc DVD
  installer.py             the SuperDisc installer's mix menu in PSX.EXE: table(), write_menu(),
                           presses_for(); `installer.py list [EXE]`
  fancymenu.py             the graphical installer menu: pictures (Pillow, numpy), data block;
                           install(exe, data) -> (PSX.EXE, MENU.BIN); set_header();
                           `compile` / `preview`
  fancymenu/menu.c, menu.ld, menu.bin
                           the menu program (MIPS, built with mipsel-none-elf-gcc; the .bin files
                           are prebuilt so no compiler is needed)
  fancymenu/stub.c, stub.ld, stub.bin
                           the 456-byte loader stub inside PSX.EXE that reads MENU.BIN and runs
                           the menu, or the text menu if anything is wrong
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
  gpurules.lua             flag GPU use that MAME accepts but real hardware doesn't: GPUSTAT
                           reads in the middle of a GP0 command, block GPU DMA uploads. Lines
                           marked OURS are in the graphical menu and must stay empty
```

Each module's docstring has the details.

## The graphical menu on a disc

PSX.EXE keeps the SuperDisc DVD's exact size and load address (329,728 bytes at `0x80300000`).
`fancymenu.install` changes two things inside it: the loader stub goes into a dead printf jump
table at `0x80300a18`, and the installer's call to its text menu (`0x8030baec`) calls the stub
instead. The menu program and its pictures are `MENU.BIN` in the disc's root. The stub reads that
file into `0x80220000` with the installer's own `open`/`read`, checks its length, word sum and
magic, and runs it. If any of that fails, it runs Konami's text menu, so the disc always installs.

## Real hardware rules

MAME is more forgiving than a cabinet. It doesn't model the 573 watchdog, and it keeps the GPU's
ready bits set. The first graphical menu passed every MAME test and hung on a real cabinet: it
waited for GPUSTAT bit 26 between a command's words, and the real GPU clears that bit until the
parameters arrive. Code that touches hardware directly (`menu.c`, `stub.c`) follows these rules:

- Send each GP0 command whole after one wait for bit 26 (the FIFO holds 16 words).
- Upload to VRAM by CPU writes in FIFO mode, pacing on bit 25. GPU DMA uploads work only in
  V-Blank.
- Bound every wait, and clear the watchdog during long ones (it resets the machine after about
  350 ms). On a timeout, give up cleanly and fall back to the text menu.
- Check every change in MAME with `gpurules.lua` and `watchdog.lua` loaded (`DDRS_EXTRA_LUA`),
  then on a cabinet. A MAME pass alone doesn't prove anything about hardware.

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
