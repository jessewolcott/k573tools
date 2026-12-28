"""Background video for the graphical installer menu: frames as PlayStation MDEC run-length data.

The SuperDisc installer never plays INST.STR (the EXE has no reference to it; its menu is text
on black), so the menu's background is ours. Each frame is stored as the MDEC's own input:
macroblocks of 16x16 pixels (Cr, Cb, Y0..Y3 8x8 blocks), each block a DC halfword
(quant scale << 10 | 10-bit DC) followed by (run << 10 | 10-bit level) halfwords in zigzag order
and 0xFE00. This is what an STR decoder hands the MDEC after undoing the bitstream's VLC
coding, so the menu needs no VLC decoder, only the MDEC (DMA 0 in, DMA 1 out). Macroblocks go
column by column (16 pixels wide, top to bottom), so one column's output is a 16 x H picture in
row order that uploads to VRAM in one go.

Decoding follows the hardware (and MAME's psxmdec): DC = dc * q[0]; AC = level * q[i] * scale / 8;
a JPEG-style IDCT; YCbCr -> RGB with 1.402 / -0.714, -0.343 / 1.772 (1435, -731, -351, 1814 >> 10).

makedisc.py encodes default_frames(32) into at most 600 KB once and caches it as
Source/work/menu-video-<budget>.bin; `--video` takes a video file (needs ffmpeg on PATH) or a
folder of PNGs instead, and `--video none` leaves the background out. DDRShine's builds.py does
the same for its discs.

    python lib/k573tools/k573/mdecvid.py demo OUT.png    # a frame of the default background, round-tripped
    python lib/k573tools/k573/mdecvid.py encode VIDEO|DIR OUT.bin [--seconds 4] [--fps 15]
"""
import os
import struct
import subprocess
import sys
import tempfile

import numpy as np

W, H = 320, 240
ZIGZAG = [0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34,
          27, 20, 13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
          58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63]
# the MPEG-1 intra matrix, in zigzag order (as PsyQ's DecDCTvlc tables use it)
_Q_RAW = [2, 16, 19, 22, 26, 27, 29, 34, 16, 16, 22, 24, 27, 29, 34, 37, 19, 22, 26, 27, 29, 34, 34, 38,
          22, 22, 26, 27, 29, 34, 37, 40, 22, 26, 27, 29, 32, 35, 40, 48, 26, 27, 29, 32, 35, 40, 48, 58,
          26, 27, 29, 34, 38, 46, 56, 69, 27, 29, 35, 38, 46, 56, 69, 83]          # row order
QUANT = [_Q_RAW[ZIGZAG[i]] for i in range(64)]                                      # zigzag order


def cos_table():
    """The MDEC's IDCT table: 64 signed halfwords, c[u][x] = 32768 * a(u) * cos((2x+1) u pi / 16)."""
    t = []
    for u in range(8):
        for x in range(8):
            a = 1 / np.sqrt(2) if u == 0 else 1.0
            t.append(int(round(32768 * a * np.cos((2 * x + 1) * u * np.pi / 16))) & 0xFFFF)
    t = [min(v, 0x7FFF) if v < 0x8000 else v for v in t]
    return t


def tables_blob() -> bytes:
    """Quant tables (luma then chroma, 64 bytes each, zigzag) and the IDCT table (128 bytes)."""
    return bytes(QUANT) + bytes(QUANT) + struct.pack("<64H", *cos_table())


_C = np.array([[(1 / np.sqrt(2) if u == 0 else 1.0) * np.cos((2 * x + 1) * u * np.pi / 16)
                for x in range(8)] for u in range(8)])


def _fdct(b):
    """Forward 8x8 DCT (orthonormal, as JPEG)."""
    return 0.25 * _C @ b @ _C.T


def _idct(F):
    """Inverse 8x8 DCT."""
    return 0.25 * _C.T @ F @ _C


def _block(vals, scale):
    """8x8 samples (-128..127) -> halfwords."""
    F = _fdct(vals).flatten()
    zz = F[ZIGZAG]
    dc = int(np.clip(round(zz[0] / QUANT[0]), -512, 511))
    out = [((scale & 63) << 10) | (dc & 0x3FF)]
    run = 0
    for i in range(1, 64):
        lv = int(np.clip(round(zz[i] * 8 / (QUANT[i] * scale)), -512, 511))
        if lv == 0:
            run += 1
            continue
        out.append(((run & 63) << 10) | (lv & 0x3FF))
        run = 0
    out.append(0xFE00)
    return out


def _ycc(rgb):
    """RGB -> (Y - 128, Cb, Cr) as floats (BT.601)."""
    rgb = rgb.astype(np.float64)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = (b - y) / 1.772
    cr = (r - y) / 1.402
    return y - 128, cb, cr


def encode_frame(rgb, scale):
    """rgb: H x W x 3 uint8 (W, H multiples of 16) -> list of halfwords (whole frame)."""
    h, w = rgb.shape[:2]
    y, cb, cr = _ycc(rgb)
    cb2 = cb.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    cr2 = cr.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    out = []
    for mx in range(w // 16):
        for my in range(h // 16):
            X, Y = mx * 16, my * 16
            out += _block(cr2[Y // 2:Y // 2 + 8, X // 2:X // 2 + 8], scale)
            out += _block(cb2[Y // 2:Y // 2 + 8, X // 2:X // 2 + 8], scale)
            for oy, ox in ((0, 0), (0, 8), (8, 0), (8, 8)):
                out += _block(y[Y + oy:Y + oy + 8, X + ox:X + ox + 8], scale)
    return out


def decode_frame(hw, w=W, h=H):
    """The inverse, as the MDEC computes it -> H x W x 3 uint8 (for checking)."""
    img = np.zeros((h, w, 3), np.uint8)
    pos = 0

    def block():
        """Decode one 8x8 block from the halfword stream and return its samples."""
        nonlocal pos
        F = np.zeros(64)
        p = hw[pos]; pos += 1
        q = p >> 10
        dc = p & 0x3FF
        dc = dc - 1024 if dc & 0x200 else dc
        F[0] = dc * QUANT[0]
        z = 0
        while True:
            p = hw[pos]; pos += 1
            if p == 0xFE00:
                break
            z += (p >> 10) + 1
            lv = p & 0x3FF
            lv = lv - 1024 if lv & 0x200 else lv
            F[ZIGZAG[z]] = int(lv * QUANT[z] * q / 8)
        return _idct(F.reshape(8, 8))
    for mx in range(w // 16):
        for my in range(h // 16):
            cr = block(); cb = block()
            ys = [block() for _ in range(4)]
            Y = np.block([[ys[0], ys[1]], [ys[2], ys[3]]])
            crf = np.kron(cr, np.ones((2, 2))); cbf = np.kron(cb, np.ones((2, 2)))
            r = Y + 1435 / 1024 * crf + 128
            g = Y - 731 / 1024 * crf - 351 / 1024 * cbf + 128
            b = Y + 1814 / 1024 * cbf + 128
            img[my * 16:my * 16 + 16, mx * 16:mx * 16 + 16] = np.clip(np.stack([r, g, b], -1), 0, 255)
    return img


def encode_frames(frames, budget):
    """Encode frames (list of H x W x 3) into one blob of at most budget bytes.

    Blob: u32 count, u32 width, u32 height, then per frame u32 halfword count (even) + halfwords,
    each frame padded to a multiple of 32 words (the DMA block size). Raises if it can't fit."""
    per = budget // max(len(frames), 1) - 8
    blob = bytearray(struct.pack("<III", len(frames), frames[0].shape[1], frames[0].shape[0]))
    for f in frames:
        for scale in (2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 50, 63):
            hw = encode_frame(f, scale)
            n = len(hw) + (-len(hw)) % 64           # 64 halfwords = 32 words
            if n * 2 <= per:
                break
        else:
            raise SystemExit(f"background video: a frame doesn't fit {per} bytes even at the coarsest scale")
        hw += [0xFE00] * (n - len(hw))
        blob += struct.pack("<I", n) + struct.pack(f"<{n}H", *hw)
    return bytes(blob)


def default_frames(n=48):
    """The default background: original art, generated. Diagonal bands of arrow chevrons
    drifting up over a slow purple-to-teal gradient; loops seamlessly over n frames."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float64)
    frames = []
    for k in range(n):
        t = k / n
        base = np.stack([40 + 30 * np.sin(2 * np.pi * (xx / W + t)),
                         20 + 40 * (yy / H),
                         90 + 50 * np.cos(2 * np.pi * (yy / H - t))], -1)
        # chevrons: an up arrow shape repeating every 64 px, moving up one cell per loop
        cy = (yy + 64 * t) % 64
        cx = (xx + 32 * ((yy + 64 * t) // 64 % 2)) % 64
        d = np.abs(cx - 32)
        edge = np.minimum(cy - (d * 0.9 + 8), (d * 0.9 + 22) - cy)        # inside the chevron > 0
        chev = np.clip(edge / 3 + 0.5, 0, 1) * np.clip((24 - d) / 3, 0, 1)   # soft edges compress well
        glow = chev * (0.55 + 0.45 * np.sin(2 * np.pi * (t + xx / W)))
        img = base + glow[..., None] * np.array([110, 150, 120])
        frames.append(np.clip(img, 0, 255).astype(np.uint8))
    return frames


def frames_from(path, seconds=4.0, fps=15):
    """Frames from a video file (via ffmpeg) or a folder of PNGs, scaled to 320 x 240."""
    from PIL import Image
    if os.path.isdir(path):
        names = sorted(f for f in os.listdir(path) if f.lower().endswith(".png"))
        files = [os.path.join(path, f) for f in names][:int(seconds * fps)]
    else:
        tmp = tempfile.mkdtemp(prefix="ddrs_vid_")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", path, "-t", str(seconds),
                        "-vf", f"fps={fps},scale={W}:{H}", os.path.join(tmp, "f%04d.png")], check=True)
        files = sorted(os.path.join(tmp, f) for f in os.listdir(tmp))
    if not files:
        raise SystemExit(f"{path}: no frames")
    return [np.asarray(Image.open(f).convert("RGB").resize((W, H))) for f in files]


def main(argv):
    """`demo OUT.png` round-trips one default frame; `encode VIDEO|DIR OUT.bin` encodes a clip."""
    from PIL import Image
    if argv[:1] == ["demo"]:
        f = default_frames(48)[0]
        hw = encode_frame(f, 4)
        back = decode_frame(hw)
        Image.fromarray(np.concatenate([f, back], 1)).save(argv[1])
        err = np.abs(f.astype(int) - back.astype(int)).mean()
        print(f"{len(hw) * 2} bytes, mean abs error {err:.2f}")
    elif argv[:1] == ["encode"]:
        sec = float(argv[argv.index("--seconds") + 1]) if "--seconds" in argv else 4.0
        fps = int(argv[argv.index("--fps") + 1]) if "--fps" in argv else 15
        blob = encode_frames(frames_from(argv[1], sec, fps), 560 * 1024)
        open(argv[2], "wb").write(blob)
        print(f"{argv[2]}: {len(blob)} bytes")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
