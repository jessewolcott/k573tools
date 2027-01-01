/* VERIFY INSTALLED: check the game in the flash against this disc's images (included by menu.c,
 * after boot.c and test.c; docs in k573tools README, "Verify installed").
 *
 * The disc builder stores, for every installer entry, sums of its onboard and PC card images
 * (fancymenu.verify_record; the data block's Extras.sums -> VSet). This reads the onboard flash
 * (16 MB, banks 0-3 of device 0 at 0x1f500000 bits 0-5) and computes the same sums:
 *   per 128 KB block  e = sum(w & 0x00ff00ff), o = sum((w >> 8) & 0x00ff00ff) over its 32-bit
 *                     words (e: even bytes = lane 0 = chips 31x; o: odd bytes = chips 27x),
 *                     stored as fold16(o) << 16 | fold16(e)
 *   per part          a = sum(w), b = sum of the running a (catches data in the wrong place)
 * The installer's machine ID (onboard 0x00-0x17; the first 0x20 bytes are skipped) is the only
 * part of the flash that differs from the image after an install. The entry whose onboard
 * blocks match best is the installed mix; if it has a PC card image, the card in slot 2
 * (device 2, banks 0-7) is read and checked too. Nothing is written to the flash.
 *
 * The result: EMPTY (the start of the onboard flash is erased), MATCH (every block and both
 * part sums agree), or MISMATCH, with what failed: the bad block count of each part, the chips
 * those blocks are on (31M ... 27H, as the installer's own screen names them), or "not a mix on
 * this disc" when fewer than half the onboard blocks match any entry.
 *
 * Reading takes a few seconds on a cabinet: the scan runs while the menu waits for each VBlank
 * (the screen shows a block map filling in and a progress bar), clears the watchdog every
 * 2048 words (8 KB) and samples the buttons every 256 words. 1P START cancels; after the result
 * any 1P button goes back to the menu.
 */
#define VERIFY_MAGIC 0x31594656u   /* "VFY1" */
#define FBLOCK 0x20000u
#define FLASH_ID 0x20u
#define OB_MAX_BLOCKS 128          /* 16 MB onboard */
#define CD_MAX_BLOCKS 256          /* 32 MB PC card */
#define DEV_ONBOARD 0x00
#define DEV_CARD2 0x20             /* PC card slot 2, where the installer writes the card image */
#define SCAN_CHUNK 2048            /* words between watchdog kicks */
/* PC card slot 2's card-detect line (0x1f400004 bit 27; MAME: 1 = no card, the PCMCIA CD# line).
 * Used only to word the message when card blocks don't match (an empty slot reads like erased
 * flash, so the image's unused 0xff blocks still match): the card is read either way. */
#define CARD2_ABSENT() ((*(volatile u32 *)0x1f400004 & 0x08000000u) != 0)

typedef struct { u32 ob_size, cd_size, ob_a, ob_b, cd_a, cd_b; u32 blk[]; } VRec;
typedef struct { u32 magic, count, rec[]; } VSet;

typedef struct {
    u32 dev, size, pos, a, b, e, o, nblk;
    u32 *val;
} Scan;

static u32 vob[OB_MAX_BLOCKS], vcd[CD_MAX_BLOCKS];
static Scan vs;

static u32 fold16(u32 v) { return (v + (v >> 16)) & 0xffff; }
static u32 nblocks(u32 size) { return (size + FBLOCK - 1) / FBLOCK; }

static void scan_begin(u32 dev, u32 size, u32 skip, u32 *val, u32 max_blocks)
{
    if (size > max_blocks * FBLOCK) size = max_blocks * FBLOCK;
    size &= ~3u;
    vs.dev = dev;
    vs.size = size;
    vs.pos = skip < size ? skip : size;
    vs.a = vs.b = vs.e = vs.o = 0;
    vs.nblk = 0;
    vs.val = val;
}

/* read up to `words` words of the part; 1 when it is done. The bank register is set for each
 * run inside one 4 MB window and put back after it (bit 6 and above are kept, as boot.c does). */
static int scan_step(u32 words)
{
    u16 saved = BANK;
    while (words && vs.pos < vs.size) {
        u32 off = vs.pos & 0x3fffff, n = (0x400000 - off) >> 2, k;
        u32 inblk = (FBLOCK - (vs.pos & (FBLOCK - 1))) >> 2, left = (vs.size - vs.pos) >> 2;
        u32 a = vs.a, b = vs.b, e = vs.e, o = vs.o;
        volatile const u32 *p = (volatile const u32 *)(0x1f000000 + off);
        if (n > inblk) n = inblk;
        if (n > left) n = left;
        if (n > words) n = words;
        BANK = (u16)((saved & 0xffc0) | vs.dev | (vs.pos >> 22));
        for (k = 0; k < n; k++) {
            u32 w = p[k];
            e += w & 0x00ff00ffu;
            o += (w >> 8) & 0x00ff00ffu;
            a += w;
            b += a;
            if ((k & 255) == 255) poll();
        }
        BANK = saved;
        vs.a = a; vs.b = b; vs.e = e; vs.o = o;
        vs.pos += n << 2;
        words -= n;
        if ((vs.pos & (FBLOCK - 1)) == 0 || vs.pos >= vs.size) {
            vs.val[vs.nblk++] = fold16(o) << 16 | fold16(e);
            vs.e = vs.o = 0;
        }
        KICK();
    }
    return vs.pos >= vs.size;
}

/* the onboard flash looks erased: its first 2 KB after the ID all 0xff (or all 0) */
static int flash_blank(void)
{
    u16 saved = BANK;
    u32 i, all1 = 0xffffffffu, any = 0;
    BANK = saved & 0xffc0;
    for (i = FLASH_ID; i < FLASH_ID + 0x800; i += 4) {
        u32 w = FLASH32(i);
        all1 &= w;
        any |= w;
    }
    BANK = saved;
    return all1 == 0xffffffffu || any == 0;
}

/* ---------------------------------------------------------------- drawing */
#define V_WHITE 0x808080
#define V_DIM 0x585858
#define V_CYAN 0x806413      /* the menu's cyan, as a texture colour (0x80 = 1.0) */
#define V_YELLOW 0x357980
#define V_PINK 0x441780
#define V_GREEN 0x40c040
#define V_RED 0x3838e0
#define C_UNREAD 0x302424    /* fill colours (BGR) */
#define C_GOOD 0x30b030
#define C_BAD 0x3030d8
#define C_NONE 0x403838

/* text at twice the size: each character a textured quad from the 8x8 font */
static void text_big(int x, int y, const char *s, u32 rgb)
{
    u32 tpage;
    if (!font) return;
    tpage = (2u << 7) | ((u32)font->vx / 64) | ((u32)(font->vy / 256) << 4);
    for (; *s; s++, x += 16) {
        int c = *s;
        u32 u, v, w[9];
        if (c >= 'a' && c <= 'z') c -= 32;
        if (c <= 32 || c > 95) continue;
        c -= 32;
        u = (u32)((font->vx & 63) + (c & 7) * 8);
        v = (u32)((font->vy & 255) + (c >> 3) * 8);
        w[0] = 0x2c000000 | rgb;
        w[1] = ((u32)(y & 0x7ff) << 16) | (u32)(x & 0x7ff);
        w[2] = (v << 8) | u;
        w[3] = ((u32)(y & 0x7ff) << 16) | (u32)((x + 16) & 0x7ff);
        w[4] = (tpage << 16) | (v << 8) | (u + 8);
        w[5] = ((u32)((y + 16) & 0x7ff) << 16) | (u32)(x & 0x7ff);
        w[6] = ((v + 8) << 8) | u;
        w[7] = ((u32)((y + 16) & 0x7ff) << 16) | (u32)((x + 16) & 0x7ff);
        w[8] = ((v + 8) << 8) | (u + 8);
        cmd(w, 9);
    }
}

static char *put_u(char *d, u32 v)
{
    char t[10];
    int n = 0;
    do { t[n++] = (char)('0' + v % 10); v /= 10; } while (v && n < 10);
    while (n) *d++ = t[--n];
    *d = 0;
    return d;
}

static char *put_s(char *d, const char *s)
{
    while (*s) *d++ = *s++;
    *d = 0;
    return d;
}

/* ---------------------------------------------------------------- the check */
#define VR(S, r) ((const VRec *)(S)->rec[r])
enum { V_ONBOARD, V_CARD, V_DONE };
enum { R_NONE, R_EMPTY, R_MATCH, R_MISMATCH };

/* blocks of record R's part that match the scanned values (val, nval of them) */
static u32 count_match(const u32 *want, u32 nwant, const u32 *val, u32 nval)
{
    u32 i, m = 0, n = nwant < nval ? nwant : nval;
    for (i = 0; i < n; i++) m += want[i] == val[i];
    return m;
}

/* -Os: the screen code runs once a frame; the scan loop (scan_step) keeps -O2 */
__attribute__((optimize("Os"))) static int verify_installed(const Data *D, int first)
{
    const Extras *T = (const Extras *)D->reserved;
    const VSet *S;
    const VRec *R = 0;
    int nrec, r, i, buf = 0, phase, best = -1, result = R_NONE, unknown = 0;
    u32 tick = 0, ob_size = 0, cd_size = 0, ob_a = 0, ob_b = 0, cd_nblk = 0;
    u32 ob_bad = 0, cd_bad = 0, chips_bad = 0, ob_scanned = 0, cd_checked = 0, order_bad = 0;
    u32 ob_score[16], tie = 0;
    char line1[48], line2[48], prog[24];

    if (!T || T->magic != EXTRAS_MAGIC || !font || !T->sums) return 0;
    S = (const VSet *)T->sums;
    if (S->magic != VERIFY_MAGIC || S->count == 0 || S->count > 16) return 0;
    nrec = (int)S->count;
    for (r = 0; r < nrec; r++)
        if (VR(S, r)->ob_size > ob_size) ob_size = VR(S, r)->ob_size;
    if (ob_size > OB_MAX_BLOCKS * FBLOCK) ob_size = OB_MAX_BLOCKS * FBLOCK;
    line1[0] = line2[0] = 0;

    held = ~(u32)JAMMA & J_WATCH;      /* the START that chose this entry is not a press */
    for (i = 0; i < 16; i++) downs[i] = 0;

    if (flash_blank()) {
        phase = V_DONE;
        result = R_EMPTY;
        put_s(line1, "NO GAME IN THE FLASH");
        put_s(line2, "INSTALL A MIX FIRST");
    } else {
        phase = V_ONBOARD;
        scan_begin(DEV_ONBOARD, ob_size, FLASH_ID, vob, OB_MAX_BLOCKS);
    }

    for (;;) {
        u32 edge;
        int y0 = buf ? 240 : 0;
        if (phase == V_DONE) {
            vsync_wait();
        } else {
            /* read until the next VBlank (bounded, in case the count stops) */
            u32 v = VCOUNT, k;
            for (k = 0; k < 64; k++) {
                if (scan_step(SCAN_CHUNK)) break;
                if (VCOUNT != v) break;
            }
            if (vs.pos >= vs.size) {
                if (phase == V_ONBOARD) {
                    /* which entry: the most matching onboard blocks; ties are settled by the card */
                    u32 top = 0;
                    ob_scanned = vs.nblk;
                    ob_a = vs.a;
                    ob_b = vs.b;
                    for (r = 0; r < nrec; r++) {
                        R = VR(S, r);
                        ob_score[r] = count_match(R->blk, nblocks(R->ob_size), vob, ob_scanned);
                        if (best < 0 || ob_score[r] > top) { best = r; top = ob_score[r]; }
                    }
                    tie = 0;
                    cd_size = 0;
                    for (r = 0; r < nrec; r++)
                        if (ob_score[r] == top) {
                            tie |= 1u << r;
                            if (VR(S, r)->cd_size > cd_size) cd_size = VR(S, r)->cd_size;
                        }
                    unknown = top * 2 < ob_scanned;
                    if (!unknown && cd_size) {
                        phase = V_CARD;
                        scan_begin(DEV_CARD2, cd_size, 0, vcd, CD_MAX_BLOCKS);
                    } else {
                        phase = V_DONE;
                    }
                } else {
                    u32 topc = 0;
                    int pick = best;
                    cd_nblk = vs.nblk;
                    cd_checked = 1;
                    for (r = 0; r < nrec; r++) {
                        u32 m;
                        R = VR(S, r);
                        if (!(tie & (1u << r)) || !R->cd_size) continue;
                        m = count_match(R->blk + nblocks(R->ob_size), nblocks(R->cd_size), vcd, cd_nblk);
                        if (m > topc) { topc = m; pick = r; }
                    }
                    best = pick;
                    phase = V_DONE;
                }
                if (phase == V_DONE) {
                    /* the verdict, against the chosen entry */
                    R = VR(S, best);
                    if (unknown) {
                        result = R_MISMATCH;
                        put_s(line1, "NOT A MIX ON THIS DISC");
                        put_s(line2, "(OR A BADLY DAMAGED ONE)");
                    } else {
                        u32 nbo = nblocks(R->ob_size), b;
                        ob_bad = 0;
                        for (b = 0; b < nbo; b++) {
                            u32 got = b < ob_scanned ? vob[b] : ~R->blk[b];
                            if (got == R->blk[b]) continue;
                            ob_bad++;
                            if ((got ^ R->blk[b]) & 0xffff) chips_bad |= 1u << (b >> 5);        /* 31x */
                            if ((got ^ R->blk[b]) >> 16) chips_bad |= 16u << (b >> 5);         /* 27x */
                        }
                        if (!ob_bad && R->ob_size == ob_size && (ob_a != R->ob_a || ob_b != R->ob_b))
                            order_bad = 1;
                        cd_bad = 0;
                        if (R->cd_size) {
                            const u32 *want = R->blk + nbo;
                            u32 nbc = nblocks(R->cd_size);
                            for (b = 0; b < nbc; b++)
                                if (b >= cd_nblk || vcd[b] != want[b]) cd_bad++;
                            if (!cd_bad && R->cd_size == vs.size && (vs.a != R->cd_a || vs.b != R->cd_b))
                                order_bad |= 2;
                        }
                        result = (ob_bad || cd_bad || order_bad) ? R_MISMATCH : R_MATCH;
                        {
                            char *d = put_s(line1, "ONBOARD ");
                            if (ob_bad) { d = put_u(d, ob_bad); put_s(d, ob_bad > 1 ? " BAD BLOCKS" : " BAD BLOCK"); }
                            else put_s(d, order_bad & 1 ? "DATA OUT OF PLACE" : "OK");
                            d = put_s(line2, "PC CARD ");
                            if (!R->cd_size) put_s(d, "NOT USED");
                            else if (cd_bad && CARD2_ABSENT()) put_s(d, "NONE IN SLOT 2?");
                            else if (cd_bad == nblocks(R->cd_size)) put_s(d, "NO MATCH: OTHER CARD?");
                            else if (cd_bad) { d = put_u(d, cd_bad); put_s(d, cd_bad > 1 ? " BAD BLOCKS" : " BAD BLOCK"); }
                            else put_s(d, order_bad & 2 ? "DATA OUT OF PLACE" : "OK");
                        }
                    }
                    if (result == R_MATCH) { note_on(0); note_on(1); note_on(2); }
                    else note_on(0);
                }
            }
        }
        KICK();
        edge = input_frame();
        sound_frame();
        if (phase == V_DONE) {
            if (edge & P1(J_START | J_B2 | J_B3)) break;
        } else if (edge & P1(J_START)) {
            break;                                      /* cancel */
        }

        /* draw */
        cmd1(0xe3000000 | ((u32)y0 << 10));
        cmd1(0xe4000000 | ((u32)(y0 + 239) << 10) | 319);
        cmd1(0xe5000000 | ((u32)y0 << 11));
        sunburst(y0, tick);
        sprite((const Image *)D->header, 0, 2, 0x808080);
        shade(8, 28, 304, 192, 0x404040, 2);
        text_sh(16, 32, "VERIFY INSTALLED", V_YELLOW);
        if (phase != V_DONE) {
            text_big(16, 44, "CHECKING", V_WHITE);
        } else if (result == R_EMPTY) {
            text_big(16, 44, "EMPTY", V_YELLOW);
        } else if (result == R_MATCH) {
            text_big(16, 44, "MATCH", V_GREEN);
        } else {
            text_big(16, 44, "MISMATCH", V_RED);
        }
        /* the mix */
        text(16, 66, "MIX", V_DIM);
        if (phase == V_DONE && result != R_EMPTY && !unknown && best >= 0)
            sprite((const Image *)D->entry[first + best][0], 48, 64, 0x808080);
        else
            text(48, 66, phase == V_DONE ? "-" : "?", V_DIM);

        /* onboard: a row of 32 blocks per 4 MB bank, its two chips at the end of the row */
        text(16, 80, "ONBOARD", V_CYAN);
        {
            u32 done = phase == V_ONBOARD ? vs.nblk : ob_scanned;
            u32 nbo = nblocks(ob_size), b;
            const VRec *W = (phase != V_ONBOARD && best >= 0 && !unknown) ? VR(S, best) : 0;
            if (phase == V_ONBOARD) {
                char *d = put_s(prog, "READING ");
                d = put_u(d, (vs.pos >> 10) * 100 / ((vs.size >> 10) ? (vs.size >> 10) : 1));
                put_s(d, "%");
                text(88, 80, prog, V_WHITE);
            } else if (result == R_MATCH || result == R_MISMATCH) {
                text(88, 80, unknown ? "UNKNOWN GAME" : ob_bad ? "BAD BLOCKS" : order_bad & 1 ? "OUT OF PLACE" : "OK",
                     unknown || ob_bad || (order_bad & 1) ? V_RED : V_GREEN);
            }
            for (b = 0; b < nbo; b++) {
                u32 c = C_UNREAD;
                if (b < done) {
                    int ok = 0;
                    if (W) ok = vob[b] == W->blk[b];
                    else for (r = 0; r < nrec && !ok; r++)
                        ok = b < nblocks(VR(S, r)->ob_size) && vob[b] == VR(S, r)->blk[b];
                    c = ok ? C_GOOD : C_BAD;
                }
                fill(16 + (int)(b & 31) * 7, 92 + (int)(b >> 5) * 9, 6, 7, c);
            }
            for (i = 0; i < 4; i++) {
                static const char bankc[4] = {'M', 'L', 'J', 'H'};
                char n31[4] = {'3', '1', bankc[i], 0}, n27[4] = {'2', '7', bankc[i], 0};
                u32 c31 = V_DIM, c27 = V_DIM;
                if (phase == V_DONE && W) {
                    c31 = (chips_bad >> i) & 1 ? V_RED : V_GREEN;
                    c27 = (chips_bad >> (4 + i)) & 1 ? V_RED : V_GREEN;
                }
                text(250, 92 + i * 9, n31, c31);
                text(280, 92 + i * 9, n27, c27);
            }
        }

        /* PC card: up to 8 rows of 32 blocks */
        text(16, 134, "PC CARD", V_CYAN);
        if (phase == V_CARD) {
            char *d = put_s(prog, "READING ");
            d = put_u(d, (vs.pos >> 10) * 100 / ((vs.size >> 10) ? (vs.size >> 10) : 1));
            put_s(d, "%");
            text(88, 134, prog, V_WHITE);
        } else if (phase == V_DONE && (result == R_MATCH || result == R_MISMATCH) && !unknown) {
            R = VR(S, best);
            text(88, 134, !R->cd_size ? "NOT USED" : cd_bad ? "BAD BLOCKS" : order_bad & 2 ? "OUT OF PLACE" : "OK",
                 !R->cd_size ? V_DIM : cd_bad || (order_bad & 2) ? V_RED : V_GREEN);
        }
        if (phase == V_CARD || cd_checked) {
            u32 nbc = phase == V_CARD ? nblocks(vs.size) : cd_nblk, b;
            u32 done = vs.nblk;
            const VRec *W = phase == V_DONE ? VR(S, best) : 0;
            for (b = 0; b < nbc && b < CD_MAX_BLOCKS; b++) {
                u32 c = C_UNREAD;
                if (b < done) {
                    int ok = 0;
                    if (W) ok = W->cd_size && b < nblocks(W->cd_size) && vcd[b] == W->blk[nblocks(W->ob_size) + b];
                    else for (r = 0; r < nrec && !ok; r++) {
                        const VRec *Q = VR(S, r);
                        ok = (tie & (1u << r)) && b < nblocks(Q->cd_size) && vcd[b] == Q->blk[nblocks(Q->ob_size) + b];
                    }
                    c = ok ? C_GOOD : C_BAD;
                }
                fill(16 + (int)(b & 31) * 7, 146 + (int)(b >> 5) * 5, 6, 4, c);
            }
        } else {
            u32 b;
            for (b = 0; b < 32; b++) fill(16 + (int)b * 7, 146, 6, 4, C_NONE);
        }

        /* progress, or what failed */
        if (phase != V_DONE) {
            u32 total = ob_size + cd_size, at = phase == V_ONBOARD ? vs.pos : ob_size + vs.pos;
            int w = (int)((at >> 10) * 288 / ((total >> 10) ? (total >> 10) : 1));
            fill(16, 192, 288, 6, 0x302010);
            fill(16, 192, w, 6, 0x882eff);
            text(16, 204, phase == V_ONBOARD ? "READING THE ONBOARD FLASH" : "READING THE PC CARD", V_DIM);
            text(16, 226, "1P START: CANCEL", V_DIM);
        } else {
            text(16, 190, line1, result == R_MATCH ? V_WHITE : V_PINK);
            text(16, 202, line2, result == R_MATCH ? V_WHITE : V_PINK);
            text(16, 226, "1P START: BACK TO THE MENU", V_YELLOW);
        }
        stat_wait(ST_IDLE | ST_EMPTY);
        if (fail) break;
        GP1 = 0x05000000 | ((u32)y0 << 10);
        buf ^= 1;
        tick++;
    }
    /* release the button before the menu sees it */
    held = ~(u32)JAMMA & J_WATCH;
    for (i = 0; i < 16; i++) downs[i] = 0;
    (void)R;
    return result;
}
