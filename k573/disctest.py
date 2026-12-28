"""Test an installer disc in MAME: install menu entry N on a fresh machine, power-cycle with
DIP 4 on and TEST held, boot the game from flash with the disc still in, drive it, take
screenshots and make contact sheets. Each Fix repo's tools/disc/mametest.py runs main() with its
own --help text. (This module isn't called mametest so that it can't be mistaken for a repo's
mametest.py on sys.path.)

    python tools/disc/mametest.py --chd Source/out/DDR5thMixFix.chd --entry 0 \\
        --out Source/runs/disc-5th [--seq "60:C,62:S,70:S"] [--stop 200] [--every 10]

Needs DDRShine's `ddrshine` MAME machine (DDRShine's tools/mame/README.md: System 573,
digital I/O, 32 MB card in slot 2, no cassette) at DDRFIX_MAME (default H:/Github/mame).
OUT/install/  snapshots of the menu and the install (inst_*.png), install_sheet.png
OUT/boot/     snapshots of the boot (*.png), boot_sheet.png
OUT/install.log, boot.log  MAME's console output; OUT/run.json  what was run; OUT/nvram/  the flash
Based on DDRShine's `ddrshine.py test` (DDRShine's tools/ddrshine.py cmd_test). The Lua scripts
are this library's mame/lua/install.lua and boot.lua.

Options: --entry N (menu entry), --seq "T:KEYS,..." (emulated seconds from power-on and keys
pressed together for 0.2 s: S Start, C coin, L D U R pad, A B X P1 buttons 1/2/3, s snapshot
only; on 5thMIX's wheel X = forward and B = back, the pad arrows don't scroll), --stop
(emulated seconds, default 200), --every (snapshot interval, default 10), --test-hold (seconds
TEST is held at power-on, default 8), --skip-install (boot the flash already in OUT/nvram;
otherwise OUT is wiped first). It sets DDRS_CONFIRM=1 by itself when the disc's menu is
graphical.

Environment: DDRFIX_MAME (MAME folder), DDRFIX_MAME_TIMEOUT (seconds per MAME run, default 3600).
The disc's .json report must sit next to the .chd (makedisc.py writes it).
MAME prints "hd6473644h.18e NOT FOUND" and "digital-id.bin WRONG CHECKSUMS" in both logs; both
are expected on the ddrshine machine.
"""
import argparse
import json
import os
import shutil
import subprocess

try:
    from . import installer
except ImportError:                 # imported as a top-level module (k573/ itself on sys.path)
    import installer

HERE = os.path.dirname(os.path.abspath(__file__))
MAME_DIR = os.environ.get("DDRFIX_MAME", r"H:\Github\mame")
LUA = os.path.normpath(os.path.join(HERE, "..", "mame", "lua"))
TIMEOUT = int(os.environ.get("DDRFIX_MAME_TIMEOUT", "3600"))


def sheet(folder, prefix, out, cols=4):
    """Paste every PNG in `folder` whose name starts with `prefix` (in numeric order) into a
    grid of 320x240 tiles, `cols` across, and save it as `out`. Returns `out`, or None if there
    were no snapshots. Needs Pillow.
    """
    from PIL import Image
    shots = sorted((f for f in os.listdir(folder) if f.startswith(prefix) and f.endswith(".png")),
                   key=lambda f: (len(f), f))
    if not shots:
        return None
    ims = [Image.open(os.path.join(folder, f)).convert("RGB") for f in shots]
    w, h = 320, 240
    s = Image.new("RGB", (w * cols, h * ((len(ims) + cols - 1) // cols)))
    for i, im in enumerate(ims):
        s.paste(im.resize((w, h)), ((i % cols) * w, (i // cols) * h))
    s.save(out)
    return out


def run(chd, entry, out, seq, stop, every, test_hold=8, skip_install=False):
    """Install menu `entry` of the disc `chd` on a fresh machine (unless skip_install), then boot
    it from flash with TEST held `test_hold` s and play the DDRFIX_SEQ input sequence `seq` until
    `stop` emulated seconds, a snapshot every `every` s. Writes logs, snapshots, contact sheets
    and run.json under `out`. Reads the disc's .json report (next to the .chd) for the menu.
    """
    out, chd = os.path.abspath(out), os.path.abspath(chd)
    meta = json.load(open(os.path.splitext(chd)[0] + ".json"))
    nv = os.path.join(out, "nvram")
    mame = [os.path.join(MAME_DIR, "ksys573.exe"), "ddrshine", "-cdrom", chd, "-nvram_directory", nv,
            "-video", "none", "-nothrottle", "-sound", "none", "-skip_gameinfo"]
    if not skip_install:
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out)
        snaps = os.path.join(out, "install")
        # install.lua: wait for the menu, step to the entry, Start (and Start again on the
        # graphical menu's "INSTALL MIX?"), then let the install run until 900 emulated seconds
        env = dict(os.environ, DDRS_STOP="900",
                   DDRS_MIX_PRESSES=str(installer.presses_for(entry, len(meta["menu"]))))
        if meta.get("menu_style") == "graphical":
            env["DDRS_CONFIRM"] = "1"
        r = subprocess.run(mame + ["-snapshot_directory", snaps, "-snapname", "inst_%i",
                                   "-autoboot_script", os.path.join(LUA, "install.lua")],
                           cwd=MAME_DIR, env=env, capture_output=True, text=True, timeout=TIMEOUT)
        open(os.path.join(out, "install.log"), "w").write(r.stdout + r.stderr)
        print("install", meta["menu"][entry]["title"], "rc", r.returncode,
              sheet(snaps, "inst_", os.path.join(out, "install_sheet.png")))
    snaps = os.path.join(out, "boot")
    shutil.rmtree(snaps, ignore_errors=True)
    env = dict(os.environ, DDRFIX_SEQ=seq or "", DDRFIX_STOP=str(stop), DDRFIX_EVERY=str(every),
               DDRFIX_TEST_HOLD=str(test_hold))
    r = subprocess.run(mame + ["-snapshot_directory", snaps, "-snapname", "%i",
                               "-autoboot_script", os.path.join(LUA, "boot.lua")],
                       cwd=MAME_DIR, env=env, capture_output=True, text=True, timeout=TIMEOUT)
    open(os.path.join(out, "boot.log"), "w").write(r.stdout + r.stderr)
    print("boot rc", r.returncode, sheet(snaps, "", os.path.join(out, "boot_sheet.png")))
    json.dump({"chd": chd, "entry": entry, "menu": meta["menu"][entry], "seq": seq, "stop": stop},
              open(os.path.join(out, "run.json"), "w"), indent=1)


def main(description=None):
    """Command-line entry point (see the module docstring); description: the --help text."""
    ap = argparse.ArgumentParser(description=description or __doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chd", required=True)
    ap.add_argument("--entry", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seq", default="")
    ap.add_argument("--stop", type=float, default=200)
    ap.add_argument("--every", type=float, default=10)
    ap.add_argument("--test-hold", type=float, default=8)
    ap.add_argument("--skip-install", action="store_true", help="boot the flash already in OUT/nvram")
    a = ap.parse_args()
    run(a.chd, a.entry, a.out, a.seq, a.stop, a.every, a.test_hold, a.skip_install)


if __name__ == "__main__":
    main()
