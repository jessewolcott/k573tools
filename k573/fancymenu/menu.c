/* Graphical menu for the SuperDisc installer (docs/superdisc.md, "The graphical menu").
 *
 * Built with mipsel-none-elf-gcc into a flat binary linked at MENU_ADDR. k573/fancymenu.py
 * places it, with a data block at DATA_ADDR, in front of PSX.EXE's original code, and points the
 * installer's call to its text menu (jal 0x80317c08 at 0x8030baec) here instead. The menu ends
 * the way the text menu ends: it calls the installer's own entry-copy routine with the chosen
 * table entry, kicks the watchdog and returns. Installing is the installer's unchanged code.
 *
 * It follows the real GPU's rules, which MAME doesn't enforce (see "Real-hardware rules" below).
 *
 * It uses only VRAM x 320..639 for its pictures (the installer draws at x 0..319, y 0..479 and
 * keeps its font at x >= 640), the MDEC for the background video, the installer's VBlank count and
 * watchdog routines, the JAMMA inputs read directly (debounced here), and SPU voices 0-2 for the
 * 2P side's sounds (SPU RAM 0x1000-0x100f; voices 0-3 in the test mode).
 *
 * The data block's extras (Data.reserved -> Extras) add entries that aren't installs:
 * BOOT INSTALLED (boot.c; first, and selected at start, so one press of Start boots the game in
 * the flash), VERIFY INSTALLED (verify.c; before TEST MODE: checks the flash against the disc's
 * images) and TEST MODE (test.c; last, and entered at once when DIP switch 1 is on).
 */
typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;

#define DATA_ADDR 0x80230000u
#define MAGIC 0x314e4d46u /* "FMN1" */

#define R32(a) (*(volatile u32 *)(a))
#define GP0 R32(0xbf801810)
#define GP1 R32(0xbf801814)
#define GPUSTAT R32(0xbf801814)
#define MDEC0 R32(0xbf801820)
#define MDEC1 R32(0xbf801824)
#define DPCR R32(0xbf8010f0)
#define D_MADR(c) R32(0xbf801080 + 16 * (c))
#define D_BCR(c) R32(0xbf801084 + 16 * (c))
#define D_CHCR(c) R32(0xbf801088 + 16 * (c))

/* the installer's routines (PS-X EXE at 0x80300000) */
typedef void (*fn_v)(void);
typedef int (*fn_i)(int);
typedef void (*fn_p)(void *);
typedef int (*fn_ii)(int, int);
/* The installer's VBlank count, bumped by its interrupt handler (0x8031d15c); its PsyQ VSync
 * (0x8031c6c8) waits on this too. (0x80319254, once used here as VSync, is DrawSync: it does
 * not wait for the frame.) */
#define VCOUNT (*(volatile u32 *)0x8034efec)
#define KICK ((fn_v)0x80315898)         /* watchdog */
#define SELECT ((fn_p)0x80302010)       /* copies the chosen table entry */
#define TEXT_MENU ((fn_ii)0x80317c08)   /* the original text menu */

/* JAMMA inputs (System 573 0x1f400008, 16 bits, active low): P1 in bits 8-15, P2 in bits 0-7.
 * Front panel buttons in each player's byte: Button 2 (menu left), Button 3 (menu right), Start.
 * The menu reads them itself: the installer's pad routine (0x80323210) stores three halfwords,
 * and a 4-byte buffer for it lets the third (coin/service/DIP bits) land on the next variable. */
/* The installer reads it at 0x1f400008 (kuseg, which the R3000 passes straight through), so
 * this does too: MAME maps the 573's own I/O only there, and its 0xbf400008 mirror reads 0. */
#define JAMMA (*(volatile u16 *)0x1f400008)
#define J_B2 0x20
#define J_B3 0x40
#define J_START 0x80
#define J_WATCH ((J_B2 | J_B3 | J_START) * 0x0101)   /* both players */
#define P1(b) ((u32)(b) << 8)
#define P2(b) ((u32)(b))

typedef struct {
    u16 w, h, vx, vy;
    u32 kind; /* 0: 16-bit pixels, run-length coded; 1: MDEC macroblocks */
    u32 nbytes;
    u16 data[];
} Image;

typedef struct {
    u32 magic, count, table, flags;
    u32 header, footer, confirm, video, tables, highlight_rgb, accent_rgb, reserved;
    u32 entry[16][3]; /* title strip, banner, info panel */
} Data;

typedef struct { u32 nframes, w, h; } Video;

static u32 stage[160 * 64 / 2 + 64];   /* banner output; also a video column (1920 words) */

/* Real-hardware rules (psx-spx, GPU "Ready Bits"; MAME models none of them):
 * - GPUSTAT bit 26 is set only when the GPU wants a NEW command. After a command word it is
 *   cleared until the parameters arrive, so it is waited for once per command, never between a
 *   command's words (that deadlocked the first version on a cabinet).
 * - GPU DMA uploads to VRAM work only during V-Blank, so pictures go up by CPU writes in FIFO
 *   mode (GP1(04h)=1), pacing on bit 25 ("FIFO not full").
 * - Every wait is bounded. A timeout sets `fail`, and the menu hands over to the text menu, so a
 *   misbehaving GPU or MDEC gives Konami's menu instead of a hang and a watchdog reset. */
#define ST_FIFO (1u << 25)    /* FIFO not full (with GP1(04h)=1) */
#define ST_IDLE (1u << 26)    /* ready for a command word */
#define ST_EMPTY (1u << 28)   /* write FIFO empty */
#define SPIN 0x400000u

static int fail;

/* Buttons, debounced without a timer (the installer's timers are left alone). The port is sampled
 * many times per frame: on every GPU command and every 64 turns of a wait loop, so a short tap is
 * caught however long a frame takes to draw. Once per frame (input_frame) a button counts as
 * pressed after PRESS_SAMPLES down samples, and as released only after a whole frame (at least one
 * VSync, ~17 ms) without one, so contact bounce gives one press. A button already down when the
 * menu starts is not a press. */
#define PRESS_SAMPLES 3
static u8 downs[16];
static u32 held, ticks;

static void poll(void)
{
    u32 d = ~(u32)JAMMA & J_WATCH;
    int b;
    for (b = 0; d; b++, d >>= 1)
        if ((d & 1) && downs[b] < 255) downs[b]++;
}

static void poll_tick(void)
{
    if ((++ticks & 63) == 0) poll();
}

static u32 input_frame(void)
{
    u32 press = 0, m;
    int b;
    poll();
    for (b = 0; b < 16; b++) {
        m = 1u << b;
        if (!(J_WATCH & m)) continue;
        if (held & m) {
            if (downs[b] == 0) held &= ~m;
        } else if (downs[b] >= PRESS_SAMPLES) {
            held |= m;
            press |= m;
        }
        downs[b] = 0;
    }
    return press;
}

static int stat_wait(u32 mask)
{
    u32 n = SPIN;
    while ((GPUSTAT & mask) != mask) {
        poll_tick();
        if ((n & 0xffff) == 0) KICK();       /* a long wait must not let the watchdog bite */
        if (--n == 0) { fail = 1; return 0; }
    }
    return 1;
}

/* wait for the next VBlank: the count changing, bounded (~30 ms, about two frames) so a stopped
 * count can't hang the menu */
static void vsync_wait(void)
{
    u32 v = VCOUNT, n = 0x10000;
    while (VCOUNT == v && --n) {
        poll_tick();
        if ((n & 0x3fff) == 0) KICK();
    }
}

static void dma_wait(int c)
{
    u32 n = SPIN * 4;
    while (D_CHCR(c) & (1u << 24)) {
        poll_tick();
        if ((n & 0xffff) == 0) KICK();
        if (--n == 0) { fail = 1; D_CHCR(c) = 0; return; }
    }
}

/* one GP0 command of n words (at most 16, the FIFO's size), sent when the GPU is idle */
static void cmd(const u32 *w, int n)
{
    int i;
    poll();
    if (fail || !stat_wait(ST_IDLE)) return;
    for (i = 0; i < n; i++) GP0 = w[i];
}

static void cmd1(u32 a) { cmd(&a, 1); }

/* upload w x h 16-bit pixels to VRAM (x, y) by CPU writes */
static void vram_put(int x, int y, int w, int h, const void *src)
{
    const u32 *p = (const u32 *)src;
    u32 words = ((u32)w * h + 1) / 2, i;
    if (fail || !stat_wait(ST_IDLE | ST_EMPTY)) return;
    GP1 = 0x04000001;                         /* DMA direction "FIFO": bit 25 = FIFO not full */
    {
        u32 c[4] = {0x01000000, 0xa0000000, ((u32)y << 16) | (u32)x, ((u32)h << 16) | (u32)w};
        cmd(c, 4);
    }
    for (i = 0; i < words && !fail; i++) {
        if ((i & 255) == 0) poll();
        if (!stat_wait(ST_FIFO)) break;
        GP0 = p[i];
    }
    stat_wait(ST_IDLE | ST_EMPTY);
}

static void mdec_send(const void *src, u32 words)
{
    D_MADR(0) = (u32)src;
    D_BCR(0) = ((words / 32) << 16) | 32;
    D_CHCR(0) = 0x01000201;
}

static void mdec_recv(void *dst, u32 words)
{
    D_MADR(1) = (u32)dst;
    D_BCR(1) = ((words / 32) << 16) | 32;
    D_CHCR(1) = 0x01000200;
    dma_wait(1);
}

static void mdec_init(const u8 *tables)
{
    MDEC1 = 0x80000000;
    MDEC1 = 0x60000000;
    MDEC0 = 0x40000001;
    mdec_send(tables, 32);
    dma_wait(0);
    MDEC0 = 0x60000000;
    mdec_send(tables + 128, 32);
    dma_wait(0);
}

/* decode MDEC data of a w x h picture and upload it column by column to (x, y) */
static void mdec_picture(const u16 *hw, u32 nhalf, int x, int y, int w, int h)
{
    int col;
    u32 colwords = 16u * h / 2;
    if (fail) return;
    MDEC0 = 0x38000000 | ((nhalf / 2) & 0xffff);
    mdec_send(hw, nhalf / 2);
    for (col = 0; col < w / 16 && !fail; col++) {
        mdec_recv(stage, colwords);
        vram_put(x + col * 16, y, 16, h, stage);
    }
    dma_wait(0);
}

static void rle_put(const Image *im)
{
    /* decode into stage in strips that fit, upload each strip */
    const u16 *s = im->data;
    u16 *d = (u16 *)stage;
    int rows_per = (int)(sizeof(stage) / 2 / im->w) & ~1;
    int y = 0, n = 0, total = im->w * im->h, done = 0;
    u16 runv = 0;
    int run = 0, lit = 0;
    while (done < total) {
        int strip = im->h - y < rows_per ? im->h - y : rows_per;
        int want = strip * im->w, k = 0;
        while (k < want) {
            if (!run && !lit) {
                u16 t = *s++;
                if (t & 0x8000) { run = t & 0x7fff; runv = *s++; }
                else lit = t;
            }
            if (run) { d[k++] = runv; run--; }
            else { d[k++] = *s++; lit--; }
        }
        vram_put(im->vx, im->vy + y, im->w, strip, d);
        y += strip; done += want; n++;
    }
}

static void image_put(const Image *im)
{
    if (!im) return;
    if (im->kind == 1) mdec_picture(im->data, im->nbytes / 2, im->vx, im->vy, im->w, im->h);
    else rle_put(im);
}

/* a sprite of a VRAM picture (vx multiple of 64), in 64-pixel-wide pieces */
static void sprite(const Image *im, int x, int y, u32 rgb)
{
    int off;
    if (!im) return;
    for (off = 0; off < im->w; off += 64) {
        int w = im->w - off < 64 ? im->w - off : 64;
        int tx = im->vx + off, ty = im->vy & ~255;
        u32 c[4] = {0x64000000 | rgb, ((u32)(y & 0x7ff) << 16) | (u32)((x + off) & 0x7ff),
                    ((u32)(im->vy & 255) << 8), ((u32)im->h << 16) | (u32)w};
        cmd1(0xe1000000 | (2u << 7) | (1u << 9) | (1u << 10) | ((u32)tx / 64) | ((u32)(ty / 256) << 4));
        cmd(c, 4);
    }
}

/* a semi-transparent rectangle: mode 0 = average, 1 = add, 2 = subtract */
static void shade(int x, int y, int w, int h, u32 rgb, int mode)
{
    u32 c[3] = {0x62000000 | rgb, ((u32)y << 16) | (u32)x, ((u32)h << 16) | (u32)w};
    cmd1(0xe1000000 | ((u32)mode << 5) | (1u << 9) | (1u << 10));
    cmd(c, 3);
}

static void tri(int x0, int y0, int x1, int y1, int x2, int y2, u32 rgb)
{
    u32 c[4] = {0x20000000 | rgb, ((u32)(y0 & 0x7ff) << 16) | (u32)(x0 & 0x7ff),
                ((u32)(y1 & 0x7ff) << 16) | (u32)(x1 & 0x7ff), ((u32)(y2 & 0x7ff) << 16) | (u32)(x2 & 0x7ff)};
    cmd(c, 4);
}

/* Sounds for the 2P side's front panel buttons, on SPU voices 0-2. The sample is one 16-byte
 * PS-ADPCM block: one cycle of a sine (28 samples, filter 0, shift 1), flagged loop start + loop
 * end + repeat so it plays until key off. The ADSR gives a fast attack and a decay to a quiet
 * sustain; each note is keyed off after NOTE_FRAMES frames. Every SPU wait is bounded: if one
 * times out the menu just stays silent. The SPU control and main volume are put back on exit. */
#define SPU(o) (*(volatile u16 *)(0xbf801c00 + (o)))
#define SPU_V(v, o) SPU((v) * 16 + (o))
#define SPU_CNT 0x1aa
#define SPU_STAT 0x1ae
#define SND_ADDR 0x1000u                 /* SPU RAM byte address of the sample */
#define NOTE_FRAMES 10
static const u16 sine_block[8] = {0x0701, 0x4320, 0x7765, 0x4567, 0xe023, 0xabcd, 0xa999, 0xedcb};
static const u16 note_pitch[3] = {0x0aa2, 0x0d65, 0x0fee};   /* C6, E6, G6 */
static int sound_ok;
static void menu_voices(void);
static u16 saved_cnt, saved_vl, saved_vr;
static u8 note_left[3];

static int spu_wait(u32 mask, u32 want)
{
    u32 n = SPIN / 16;
    while ((SPU(SPU_STAT) & mask) != want) {
        if ((n & 0xffff) == 0) KICK();
        if (--n == 0) return 0;
    }
    return 1;
}

static void sound_init(void)
{
    int i;
    saved_cnt = SPU(SPU_CNT);
    saved_vl = SPU(0x180);
    saved_vr = SPU(0x182);
    SPU(0x18c) = 7;                              /* key off voices 0-2 */
    SPU(SPU_CNT) = 0xc000;                       /* SPU on, unmuted, no transfer */
    if (!spu_wait(0x3f, 0)) return;
    SPU(0x180) = 0x3fff;                         /* main volume */
    SPU(0x182) = 0x3fff;
    SPU(0x190) &= ~7;                            /* voices 0-2: no pitch modulation, */
    SPU(0x194) &= ~7;                            /* no noise, no reverb */
    SPU(0x198) &= ~7;
    SPU(0x1ac) = 0x0004;                         /* normal transfer */
    SPU(0x1a6) = SND_ADDR >> 3;
    for (i = 0; i < 8; i++) SPU(0x1a8) = sine_block[i];
    SPU(SPU_CNT) = 0xc010;                       /* manual write */
    if (!spu_wait(0x3f, 0x10) || !spu_wait(0x400, 0)) return;
    SPU(SPU_CNT) = 0xc000;
    if (!spu_wait(0x3f, 0)) return;
    /* amplifier and SPU DAC on (0x1f400000 bits 5 and 7; bit 8 keeps the JVS MCU out of reset),
     * as the game does; the other bits are kept (the game reads this register back too) */
    *(volatile u16 *)0x1f400000 = (u16)((*(volatile u16 *)0x1f400000 & 0xff1f) | 0x01a0);
    sound_ok = 1;
    menu_voices();
}

static void menu_voices(void)
{
    int v;
    if (!sound_ok) return;
    SPU(0x18c) = 0xf;
    for (v = 0; v < 3; v++) {
        SPU_V(v, 0x0) = 0x2000;                  /* volume left, right */
        SPU_V(v, 0x2) = 0x2000;
        SPU_V(v, 0x4) = note_pitch[v];
        SPU_V(v, 0x6) = SND_ADDR >> 3;           /* start */
        SPU_V(v, 0x8) = 0x00a4;                  /* attack fastest; decay shift 10; sustain level 4 */
        SPU_V(v, 0xa) = 0xcd0c;                  /* sustain exponential down, shift 13; release shift 12 */
        SPU_V(v, 0xe) = SND_ADDR >> 3;           /* repeat */
        note_left[v] = 0;
    }
}

static void note_on(int v)
{
    if (!sound_ok) return;
    SPU(0x188) = 1u << v;
    note_left[v] = NOTE_FRAMES;
}

static void sound_frame(void)
{
    int v;
    for (v = 0; v < 3; v++)
        if (note_left[v] && --note_left[v] == 0) SPU(0x18c) = 1u << v;
}

static void sound_exit(void)
{
    if (!sound_ok) return;
    SPU(0x18c) = 0xf;
    SPU(0x180) = saved_vl;
    SPU(0x182) = saved_vr;
    SPU(SPU_CNT) = saved_cnt;
    sound_ok = 0;
}

#include "test.c"
#include "boot.c"

/* The default background (no video in the data block): the DDR SHINE sunburst of the 700A01
 * boot screen (github.com/jessewolcott/700a01, boot-art/ddrshine/anim.c): 12 Gouraud-shaded rays
 * turning round (160, 135) on dark blue, pulsing gently at 120 BPM. */
#define COL_BG 0x20040b         /* BGR: 0b0420 */
#define COL_RAY_IN 0x68142e     /* 2e1468 */
#define COL_RAY_OUT 0x3f0a1a    /* 1a0a3f */
static const short qsin[65] = {0,101,201,301,401,501,601,700,799,897,995,1092,1189,1285,1380,1474,1567,1660,1751,1842,1931,2019,2106,2191,2276,2359,2440,2520,2598,2675,2751,2824,2896,2967,3035,3102,3166,3229,3290,3349,3406,3461,3513,3564,3612,3659,3703,3745,3784,3822,3857,3889,3920,3948,3973,3996,4017,4036,4052,4065,4076,4085,4091,4095,4096};

static int sin_(int a)
{
    int i = (a >> 8) & 255, q = i >> 6, j = i & 63;
    int v = (q & 1) ? qsin[64 - j] : qsin[j];
    return (q & 2) ? -v : v;
}

static u32 scale_rgb(u32 c, int k)
{
    u32 r = (c & 0xff) * k >> 8, g = ((c >> 8) & 0xff) * k >> 8, b = ((c >> 16) & 0xff) * k >> 8;
    if (r > 255) r = 255;
    if (g > 255) g = 255;
    if (b > 255) b = 255;
    return r | (g << 8) | (b << 16);
}

static void sunburst(int y0, u32 tick)
{
    int i, beat = (int)(tick % 30), glow;
    u32 in, out;
    beat = beat < 10 ? 10 - beat : 0;
    glow = 256 + beat * 10;
    in = scale_rgb(COL_RAY_IN, glow);
    out = scale_rgb(COL_RAY_OUT, glow);
    {
        u32 c[3] = {0x02000000 | COL_BG, (u32)y0 << 16, (240u << 16) | 320};
        cmd(c, 3);
    }
    for (i = 0; i < 12; i++) {
        int a = (int)(tick * 90) + i * 65536 / 12, b = a + 2300;
        int x1 = 160 + (sin_(a + 16384) * 225 >> 12), y1 = 135 + (sin_(a) * 225 >> 12);
        int x2 = 160 + (sin_(b + 16384) * 225 >> 12), y2 = 135 + (sin_(b) * 225 >> 12);
        u32 c[6] = {0x30000000 | in, (135u << 16) | 160,
                    out, ((u32)(y1 & 0x7ff) << 16) | (u32)(x1 & 0x7ff),
                    out, ((u32)(y2 & 0x7ff) << 16) | (u32)(x2 & 0x7ff)};
        cmd(c, 6);
    }
}

#include "verify.c"

static const signed char wave[16] = {0, 1, 2, 3, 3, 3, 2, 1, 0, -1, -2, -3, -3, -3, -2, -1};

__attribute__((section(".text.entry"))) int fancy_menu(int a0, int a1)
{
    const Data *D = (const Data *)DATA_ADDR;
    const Video *V;
    const u32 *vframe = 0;
    u32 tick = 0, vf = 0;
    int n, sel = 0, confirm = 0, buf = 0, i, pitch, top, test_at = -1, boot_at = -1, first = 0;
    int verify_at = -1;
    int message = 0;
    const u32 *table;
    const Extras *T;

    if (D->magic != MAGIC || D->count == 0 || D->count > 16)
        return TEXT_MENU(a0, a1);
    n = (int)D->count;
    table = (const u32 *)D->table;
    V = (const Video *)D->video;
    T = (const Extras *)D->reserved;
    font = 0;
    if (T && T->magic == EXTRAS_MAGIC) {
        if (T->test < D->count) test_at = (int)T->test;
        if (T->boot < D->count) boot_at = (int)T->boot;
        if (T->first < D->count) first = (int)T->first;
        if (T->verify < D->count && T->sums) verify_at = (int)T->verify;
        font = (const Image *)T->font;
    }
    if (boot_at >= 0) sel = boot_at;

    /* let the installer's own GPU work finish before taking the GPU over */
    fail = 0;
    dma_wait(2);
    stat_wait(ST_IDLE | ST_EMPTY);
    DPCR |= 0x88;                             /* MDEC in/out DMA (the GPU is fed by the CPU) */
    mdec_init((const u8 *)D->tables);
    image_put((const Image *)D->header);
    image_put((const Image *)D->footer);
    image_put((const Image *)D->confirm);
    if (font) image_put(font);
    for (i = 0; i < n; i++)
        image_put((const Image *)D->entry[i][0]);
    image_put((const Image *)D->entry[sel][1]);
    image_put((const Image *)D->entry[sel][2]);
    if (fail) goto give_up;

    /* buttons already down when the menu starts (or reading as down) are not presses */
    held = ~(u32)JAMMA & J_WATCH;
    for (i = 0; i < 16; i++) downs[i] = 0;      /* samples taken while the pictures loaded */
    sound_init();

    /* DIP switch 1 on (0x1f400004 bit 0 low): straight into the test mode */
    if ((*(volatile u16 *)0x1f400004 & 1) == 0 && test_at >= 0) {
        test_mode(D);
        menu_voices();
        if (fail) goto give_up;
        sel = test_at;
        image_put((const Image *)D->entry[sel][1]);
        image_put((const Image *)D->entry[sel][2]);
    }

    pitch = n <= 8 ? 22 : n <= 12 ? 16 : 12;
    top = 30 + (192 - pitch * n) / 2;
    if (top < 30) top = 30;

    for (;;) {
        u32 edge;
        int changed = 0, y0 = buf ? 240 : 0;
        poll();
        vsync_wait();
        KICK();
        edge = input_frame();
        sound_frame();
        if (edge & P2(J_B2)) note_on(0);
        if (edge & P2(J_B3)) note_on(1);
        if (edge & P2(J_START)) note_on(2);
        if (confirm) {
            if (edge & P1(J_START)) break;
            if (edge & P1(J_B2 | J_B3)) confirm = 0;
        } else {
            if (edge & P1(J_B2)) { sel = sel ? sel - 1 : n - 1; changed = 1; }
            if (edge & P1(J_B3)) { sel = sel + 1 == n ? 0 : sel + 1; changed = 1; }
            if ((edge & P1(J_START)) && sel == boot_at) {
                boot_installed();            /* comes back only if the flash has no game */
                message = 150;
            } else if ((edge & P1(J_START)) && sel == verify_at) {
                verify_installed(D, first);
                if (fail) goto give_up;
            } else if ((edge & P1(J_START)) && sel == test_at) {
                test_mode(D);
                menu_voices();
                if (fail) goto give_up;
            } else if (edge & P1(J_START)) confirm = 1;
        }
        if (changed) {
            image_put((const Image *)D->entry[sel][1]);
            image_put((const Image *)D->entry[sel][2]);
        }

        /* draw into the buffer not on screen */
        cmd1(0xe3000000 | ((u32)y0 << 10));
        cmd1(0xe4000000 | ((u32)(y0 + 239) << 10) | 319);
        cmd1(0xe5000000 | ((u32)y0 << 11));
        if (V && V->nframes) {
            if (!vframe || (tick & 3) == 0) {
                const u32 *f = (const u32 *)(V + 1);
                u32 k;
                for (k = 0; k < vf; k++) f += 1 + f[0] / 2;
                vframe = f;
                vf = vf + 1 == V->nframes ? 0 : vf + 1;
            }
            mdec_picture((const u16 *)(vframe + 1), vframe[0], 0, y0, 320, 240);
        } else {
            sunburst(y0, tick);
        }

        sprite((const Image *)D->header, 0, 2, 0x808080);
        shade(4, 26, 150, 196, 0x303030, 2);
        shade(160, 26, 156, 196, 0x303030, 2);
        {
            int ry = top + sel * pitch + (pitch - 12) / 2 - 1;
            u32 g = 0x40 + (u32)(wave[(tick >> 1) & 15] + 3) * 8;
            shade(6, ry - 1, 146, 15, scale_rgb(D->highlight_rgb, (int)g * 2), 1);   /* pulsing */
            tri(8 + wave[tick & 15] / 2, ry + 2, 8 + wave[tick & 15] / 2, ry + 12,
                14 + wave[tick & 15] / 2, ry + 7, D->accent_rgb);
        }
        for (i = 0; i < n; i++) {
            int ry = top + i * pitch + (pitch - 12) / 2;
            sprite((const Image *)D->entry[i][0], 18, ry, i == sel ? 0x808080 : 0x585858);
        }
        sprite((const Image *)D->entry[sel][1], 166, 32 + wave[(tick >> 2) & 15] / 3, 0x808080);
        sprite((const Image *)D->entry[sel][2], 166, 102, 0x808080);
        sprite((const Image *)D->footer, 0, 224, 0x808080);
        if (confirm) {
            const Image *c = (const Image *)D->confirm;
            shade(0, 0, 320, 240, 0x505050, 2);
            if (c) {
                shade(160 - c->w / 2 - 6, 96 - 6, c->w + 12, c->h + 12, 0x202020, 2);
                sprite(c, 160 - c->w / 2, 96, 0x808080);
            }
        }
        if (message) {
            message--;
            fill(52, 100, 216, 36, 0x301408);
            frame(52, 100, 216, 36, 0x4040c0);
            text_sh(60, 106, "NO GAME IN THE FLASH", 0x8080ff);
            text(60, 120, "INSTALL A MIX FIRST", 0x808080);
        }
        stat_wait(ST_IDLE | ST_EMPTY);
        if (fail) goto give_up;
        GP1 = 0x05000000 | ((u32)y0 << 10);   /* show it from the next frame */
        buf ^= 1;
        tick++;
    }

    /* leave the screen to the installer: its frame routine resets both buffers */
    sound_exit();
    stat_wait(ST_IDLE | ST_EMPTY);
    SELECT((void *)(table + 3 * (sel - first)));
    KICK();
    return 0;

give_up:
    /* a GPU or MDEC wait timed out: stop our DMA, reset the MDEC, show the top buffer and run
     * Konami's text menu, which sets the screen up again itself */
    sound_exit();
    D_CHCR(0) = 0;
    D_CHCR(1) = 0;
    MDEC1 = 0x80000000;
    GP1 = 0x04000000;
    GP1 = 0x05000000;
    KICK();
    return TEXT_MENU(a0, a1);
}
