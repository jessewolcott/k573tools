# k573tools

Shared Konami System 573 disc tools for DDRShine, DDR5thMixFix and DDR3rdMixFix: reading and
writing ISO 9660 images, the SuperDisc installer's menu (text and graphical), the menu's MDEC
background video, flash checksums and the flash file system, the installer-disc builder engine,
and the MAME scripts that test a disc.

> This has not been validated on a real machine yet. Issues are open for testing results.

<p align="center">
  <img src="docs/images/graphical-menu.gif" width="480" alt="The graphical installer menu running in MAME: header, entry list with an animated highlight, banner and info panel over a scrolling arrow background">
  <img src="docs/images/install-confirm.gif" width="320" alt="The menu's INSTALL MIX? confirm screen">
</p>
<p align="center"><sub>The graphical installer menu on a DDRShine SuperDisc, captured in MAME. The header, panels,
font and background are drawn by <code>fancymenu.py</code>; each entry's banner comes from the game the disc
carries, read from the user's own disc at build time.</sub></p>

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
  fancymenu/boot.c, test.c, verify.c
                           BOOT INSTALLED, TEST MODE and VERIFY INSTALLED (included by menu.c)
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
  verify.lua               run the graphical menu's VERIFY INSTALLED on a machine's flash and
                           snapshot it (DDRS_VERIFY_PRESSES, DDRS_BACK_AT, DDRS_CANCEL_AT)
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

```mermaid
flowchart TD
    A[Power on: 573 boot ROM] -->|reads the ISO, finds /PSX.EXE| B[PSX.EXE at 0x80300000<br/>SuperDisc size, 329,728 bytes]
    B --> C[Installer start-up<br/>mounts /cdrom, opens the default image]
    C -->|jal 0x80300a18 at 0x8030baec| D[Loader stub<br/>open + read /cdrom/MENU.BIN]
    D --> E{length, word sum<br/>and FMN1 magic OK?}
    E -->|yes| F[Graphical menu<br/>0x80220000]
    E -->|no| G[Konami's text menu<br/>0x80317c08]
    F -->|a GPU or MDEC wait times out| G
    F -->|START, START| H[Installer copies the chosen entry<br/>and flashes it: Konami's code]
    G -->|START| H
```

```mermaid
flowchart LR
    subgraph disc["Disc root"]
        direction TB
        P["PSX.EXE, QSY.DXD, SSW.BXF, TSV.AXG<br/>(one shared extent)"]
        M["MENU.BIN"]
        I["IN/ flash images, game folders"]
    end
    subgraph ram["RAM while the menu runs"]
        direction TB
        R1["0x80220000 menu program (menu.bin)"]
        R2["0x80230000 data block: pictures, MDEC video, tables"]
        R3["0x80300000 PSX.EXE (installer)<br/>stub at 0x80300a18"]
    end
    P -->|boot ROM| R3
    M -->|stub| R1
    M -->|stub| R2
```

## Boot installed

The first entry of every graphical menu is **BOOT INSTALLED**, and the cursor starts on it. With
DIP switch 4 left on the CD, the cabinet boots the disc, and one press of 1P Start starts
whatever is already in the onboard flash. Nothing is written and there's no confirm screen. The
disc stays in the drive, so the game still finds its CD folder. Code: `fancymenu/boot.c`.

It does what the BIOS does when DIP switch 4 is set to flash (the 700A01 BIOS shell, flash boot
at `0x803c20e0`), and first puts back what the installer and the menu changed. The BIOS boots the
flash straight after power-on and its RAM test: the CD drive untouched, RAM zero, sound and DMA
idle. Here the disc was booted, the installer and the menu ran, and the menu may have sat idle for
a long time. Steps:
1. Select the onboard flash, bank 0: `0x1f500000` bits 4-5 = 0, bits 0-3 = 0 (the register reads
   back; bit 6 is kept).
2. Check `PS-X EXE` at `0x1f000024`, and a CRC-32 of the header's bytes at offsets 0, 1, 2, 4, 8, ...
   below the program size against the word at `0x1f000020`.
3. Sound off: every SPU voice keyed off, every volume 0, reverb/noise/pitch modulation off.
4. CD drive reset: RESET- low on `0x1f560000` bit 0 for 2 frames (the BIOS's `ata_hard_reset`),
   then wait up to 15 s for BSY to clear and 1 s more. A drive that doesn't answer is reported and
   the boot goes on.
5. DMA channels 0-6 stopped, MDEC reset, GPU command buffer reset, GPU IRQ acknowledged and DMA
   request off.
6. EnterCriticalSection, then the installer's own StopCallback (`0x8031ca3c`), which puts the
   kernel's interrupt handlers back before the installer is overwritten; then I_MASK = 0,
   I_STAT acknowledged, DICR cleared, DPCR = `0x07654321` (its reset value).
7. Copy the program from `0x1f000824` to its load address (the game's boot shell, at
   `0x80300000`, over the installer), kicking the watchdog directly (`0x1f5c0000`).
8. Zero the RAM the program doesn't cover from `0x80010000` up to `0x80300000`, as the BIOS leaves
   it (all but the stack and the 256-byte hand-off block below). This includes the menu itself:
   the last stores run from a small trampoline on the stack.
   (The omnimix's moved song select keeps arrays at `0x80229070`-`0x80236a70`, over the menu, and
   expects them zero.)
9. FlushCache (`A(0x44)`) and Exec (`A(0x43)`) with the header. If the program is a Konami boot
   shell that reads `boot.from` (BOOT VER1.7 and VER1.9: 3rdMIX PLUS, 5thMIX, EXTREME and the
   omnimix), it gets argc = 1, argv = `{"boot.from=flash.0"}`.

Step 9 is the fix for "BOOT INSTALLED crashes on omni" (issue #2). The boot shell decides where the
game's files come from by DIP switch 4 unless argv names it. With DIP 4 on the CD it passed
`boot.from=cdrom`, and the game looked for its files in the disc's GAME.DAT/CARD.DAT. The omnimix's
file names aren't on the disc, so it retried at BOOT CHECK forever. A stock mix may load from the
disc that way. The argv makes every mix load from the flash, as a real flash boot does.
3rdMIX KOREA2 (BOOT VER1.3) has no `boot.from` argument: it still picks the CD with DIP 4 on the CD.

Progress is shown on screen. The text lines are: GAME FOUND IN THE FLASH, SOUND OFF,
CD DRIVE: RESET..., then READY or NO ANSWER, then STARTING THE GAME. After that, a coloured
square appears along the bottom of the screen for each step: white (hardware stopped), cyan
(DMA/GPU), yellow (interrupts), green (copy done), magenta (RAM zeroed, jumping). Then the game's
own screen appears. On a cabinet, the last thing seen says where it stopped.

The menu code runs from `0x8022xxxx` and checks that the program misses it, its data and the
stack. The Exec header and argv sit at `0x8022ff00`, just below the data block, and `fancymenu.py
compile` checks that the menu ends before them. If the flash holds no valid program, the menu says
"NO GAME IN THE FLASH" and stays up. The BIOS also tries PC card slots before the onboard flash;
BOOT INSTALLED uses the onboard flash only.

In MAME (`tools/mame/lua/bootinstalled.lua` in DDRShine), the omnimix, EXTREME PRO and 5thMIX
boot from the menu through their own BOOT CHECK and play, and an empty machine shows the message.

## Verify installed

Next to TEST MODE (just above it) is **VERIFY INSTALLED**: it reads the onboard flash, and the PC
card when the mix has one, and checks them against the images on this disc. Nothing is written.
Code: `fancymenu/verify.c`; the expected sums come from the disc builder
(`fancymenu.verify_records`, passed to `data_block(verify=...)`).

The screen shows a block map filling in as it reads (one cell per 128 KB block, a row per 4 MB
bank) and then one of:

| Result | Meaning |
|---|---|
| **MATCH** | The flash holds the mix shown (its title strip), every block of the onboard flash and the PC card matches, and so do the whole-part sums |
| **MISMATCH** | The mix it looks most like, with each part's bad block count and the chips those blocks are on (31M ... 27H, the installer's own names; red cells in the map). "NOT A MIX ON THIS DISC" when fewer than half the onboard blocks match any entry. "NO MATCH: MISSING?" when no card block matches (no card, or a different one) |
| **EMPTY** | The start of the onboard flash is erased (all 0xFF or all 0): nothing installed |

1P Start cancels while it reads; afterwards any 1P button goes back to the menu. MATCH plays the
C-E-G chord on the 2P notes' voices.

What it compares (the same arithmetic in `fancymenu.flash_sums` and `verify.c`), over 32-bit
little-endian words `w`:
- per 128 KB block: `e = sum(w & 0x00ff00ff)`, `o = sum((w >> 8) & 0x00ff00ff)` (mod 2^32), each
  folded to 16 bits as `(s + (s >> 16)) & 0xffff`. `e` covers the even bytes (lane 0, chips 31x),
  `o` the odd bytes (lane 1, chips 27x), so a bad block names its chip, as checksum.dat does.
- per part: `a = sum(w)` and `b` = the sum of the running `a` (a Fletcher-style pair), which
  catches data in the wrong place.
- The onboard image's first 0x20 bytes count as zero: the installer writes its 24-byte machine ID
  there (DDRShine's docs/disc-map.md: the installed flash equals the image apart from that).

The sums take about 1.5 KB per entry (4 bytes a block: 128 for a 16 MB onboard image, 256 for a
32 MB card), taken from the background video's room. Hardware access follows `boot.c`: the
bank register at `0x1f500000` (bits 0-3 bank, bits 4-5 device: 0 onboard, 2 = PC card slot 2,
where the installer writes the card image; bit 6 and up kept, and the register put back after
each run of reads), the 4 MB window at `0x1f000000`, 32-bit reads. PC card slot 2's detect line
(`0x1f400004` bit 27, 1 = empty in MAME) only words the message ("NONE IN SLOT 2?"): an empty
slot reads like erased flash, so the image's unused blocks still match. The scan runs only while the menu would otherwise wait
for VBlank, and clears the watchdog every 8 KB read and samples the buttons every 1 KB.

The disc builders add it by default when the menu has a slot for it (16 entries at most, BOOT
INSTALLED and TEST MODE included, so up to 13 mixes): `discbuild` `build --no-verify` and
`menu_exe(verify=None)`, DDRShine's `builds.make_disc(verify=False)`. The disc's .json records
`menu_verify` and counts it in `menu_extra` (`installer.disc_presses`).

<p align="center">
  <img src="docs/images/verify-installed.png" width="720" alt="VERIFY INSTALLED results in MAME: MATCH, MISMATCH with two bad onboard blocks and one bad card block, MISMATCH with no card in slot 2, MISMATCH for a game not on the disc, and EMPTY">
</p>

In MAME (`mame/lua/verify.lua`, every run with `watchdog.lua` and `gpurules.lua` loaded: no
menu GPU violations, no watchdog gap from the menu): a fresh machine shows EMPTY; each entry
installed by the installer and then booted shows MATCH with its name; a byte flipped in the
nvram of chips 31J and 27M and of the card shows MISMATCH with those two blocks and chips and one
card block; another game's onboard image shows NOT A MIX ON THIS DISC; an empty slot 2 shows
NONE IN SLOT 2?. A full 16 MB + 32 MB check takes about 15 emulated seconds; MAME doesn't time
the flash bus, so a cabinet may be slower. Untested on a cabinet: the read speed, and reading
the PC card through the bank register from the installer rather than the game.

## Test mode

Every graphical menu ends with a **TEST MODE** entry: a hardware check for the cabinet, run
from the disc. Pick it like a mix (it starts at once, without the confirm screen), or switch
**DIP switch 1 on** and the menu starts in it. Holding 1P Start for a second goes back to the
menu. The code is `fancymenu/test.c`, compiled into `menu.bin`.

| Page (1P L/R) | What it does (2P buttons) |
|---|---|
| SOUND | Hold 2P L / R for the left / right channel; both = stereo. 2P Start cycles HIGH (a C6-E6-G6 chord for the top speakers), LOW (a 40 Hz sine for the subwoofers) and BOTH. A wireframe cabinet shades the speakers being driven. |
| INPUT | Both pads. A panel fills when its arrow reads pressed; its four dots are its four sensors, read from the stage as the game's I/O check reads them. Also the front-panel buttons and whether each stage answered. 2P Start turns the sensor scan off and on. |
| LIGHTS | 2P L / R steps through the 15 lamps one at a time on the wireframe cabinet (foot panels, start buttons, the four body lamps, the bass neon), then ALL ON. |

How it drives the hardware, following the game's own routines:
- **The digital I/O board's FPGA** carries the 1P foot lamps, the stage lines and the bass neon
  (`0x1f6400e0..e6`). On entry the menu configures it with the game's bitstream
  (`data/fpga/fpga_mp3.bin`, 41,337 bytes, the same in every mix). The disc builders copy it
  out of an onboard image going on the disc into the data block (`fancymenu.fpga_bitstream`).
  The CPLD lamps (`0xfa`, `0xfc`, `0xfe`) work without it.
- **Sensors** use the stage's serial protocol (`0xc90`, then a read or init command) on both
  stages in lockstep. Steps are 1.15 ms apart on root counter 1. A scan and the re-init after
  it take about 130 ms, so the INPUT page updates about seven times a second.
- **Sound** turns on the amplifier and SPU DAC (`0x1f400000` bits 5 and 7) and plays SPU voices
  0-3. The normal menu now does this too, so the 2P button notes reach the speakers.
- Every wait is bounded and kicks the watchdog. Without a digital I/O board, or if the FPGA
  upload fails, the left column says so and the pages use what works.

In MAME (`tools/mame/lua/testmode.lua` in DDRShine) lamps, sound and arrows behave as expected.
MAME's stage model forces RIGHT (and, while an arrow is held, the echo bits) during any
transfer, so there RIGHT's sensors read as stepped on and a held arrow gives "NO REPLY". The
game's I/O check shows the same in MAME; the real stage is the test.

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
- Read the buttons straight from the JAMMA inputs at `0x1f400008` (16 bits, active low; P1 in
  bits 8-15, P2 in bits 0-7; Button 2, Button 3 and Start are `0x20`, `0x40` and `0x80` in each
  byte). Use that kuseg address, as Konami's code does: MAME maps the 573's I/O only there, and
  the `0xbf400008` mirror reads 0, which looks like every button held.
- Sample the buttons many times per frame (on every GPU command and inside every wait loop), not
  once per frame. A frame that decodes and uploads video by CPU writes can take much longer on a
  cabinet than in MAME, and a tap between two reads is lost. Debounce in software: a press counts
  after a few down samples, a release only after a whole frame with none.
- Seed the button state before the menu loop, so a button already down (or reading as down) at
  start isn't taken as a press.
- Don't call the installer's pad routine (`0x80323210`) with a 4-byte buffer: it stores three
  halfwords (P1, P2, then coin, service and DIP bits).
- The SPU feeds the cabinet speakers. The menu uses voices 0-2 and SPU RAM `0x1000-0x100f` for
  the 2P side's button sounds, bounds every SPU wait (a timeout just means no sound), and puts the
  SPU control and main volume back when it hands over.

What the first menu did, and what the GPU did with it:

```mermaid
sequenceDiagram
    participant M as menu.c (first version)
    participant G as GPU (real hardware)
    M->>G: wait for GPUSTAT bit 26 (idle) ... set
    M->>G: GP0 = 0x64 (sprite command word)
    Note over G: bit 26 cleared: waiting for the parameters
    M->>G: wait for GPUSTAT bit 26 ... never set
    Note over M,G: deadlock: no watchdog kick, so the 573 resets after ~350 ms
```

And now:

```mermaid
sequenceDiagram
    participant M as menu.c (now)
    participant G as GPU (real hardware)
    M->>G: wait for GPUSTAT bit 26 (bounded, kicking the watchdog)
    M->>G: GP0 = command word, then all its parameters
    Note over G: draws, then sets bit 26 again
    M->>G: next command
```

MAME keeps bit 26 set, so both versions pass there. `gpurules.lua` is what tells them apart:
on the first menu it reports about 85,000 mid-command GPUSTAT reads; on the current one, none.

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
