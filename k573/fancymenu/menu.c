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
 * keeps its font at x >= 640), the MDEC for the background video, and the installer's own
 * VSync, pad and watchdog routines.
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
#define VSYNC ((fn_i)0x80319254)        /* VSync(0) */
#define KICK ((fn_v)0x80315898)         /* watchdog */
#define PAD ((fn_p)0x80323210)          /* reads the buttons into *arg */
#define SELECT ((fn_p)0x80302010)       /* copies the chosen table entry */
#define TEXT_MENU ((fn_ii)0x80317c08)   /* the original text menu */

#define B_PREV 0x20
#define B_NEXT 0x40
#define B_START 0x80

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

static int stat_wait(u32 mask)
{
    u32 n = SPIN;
    while ((GPUSTAT & mask) != mask) {
        if ((n & 0xffff) == 0) KICK();       /* a long wait must not let the watchdog bite */
        if (--n == 0) { fail = 1; return 0; }
    }
    return 1;
}

static void dma_wait(int c)
{
    u32 n = SPIN * 4;
    while (D_CHCR(c) & (1u << 24)) {
        if ((n & 0xffff) == 0) KICK();
        if (--n == 0) { fail = 1; D_CHCR(c) = 0; return; }
    }
}

/* one GP0 command of n words (at most 16, the FIFO's size), sent when the GPU is idle */
static void cmd(const u32 *w, int n)
{
    int i;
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

static const signed char wave[16] = {0, 1, 2, 3, 3, 3, 2, 1, 0, -1, -2, -3, -3, -3, -2, -1};

__attribute__((section(".text.entry"))) int fancy_menu(int a0, int a1)
{
    const Data *D = (const Data *)DATA_ADDR;
    const Video *V;
    const u32 *frame = 0;
    u32 prev = 0, tick = 0, vf = 0;
    int n, sel = 0, confirm = 0, buf = 0, i, pitch, top;
    const u32 *table;

    if (D->magic != MAGIC || D->count == 0 || D->count > 16)
        return TEXT_MENU(a0, a1);
    n = (int)D->count;
    table = (const u32 *)D->table;
    V = (const Video *)D->video;

    /* let the installer's own GPU work finish before taking the GPU over */
    fail = 0;
    dma_wait(2);
    stat_wait(ST_IDLE | ST_EMPTY);
    DPCR |= 0x88;                             /* MDEC in/out DMA (the GPU is fed by the CPU) */
    mdec_init((const u8 *)D->tables);
    image_put((const Image *)D->header);
    image_put((const Image *)D->footer);
    image_put((const Image *)D->confirm);
    for (i = 0; i < n; i++)
        image_put((const Image *)D->entry[i][0]);
    image_put((const Image *)D->entry[0][1]);
    image_put((const Image *)D->entry[0][2]);
    if (fail) goto give_up;

    /* buttons already down when the menu starts (or reading as down) are not presses */
    PAD(&prev);

    pitch = n <= 8 ? 22 : n <= 12 ? 16 : 12;
    top = 30 + (192 - pitch * n) / 2;
    if (top < 30) top = 30;

    for (;;) {
        u32 pad = 0, edge;
        int changed = 0, y0 = buf ? 240 : 0;
        VSYNC(0);
        KICK();
        PAD(&pad);
        edge = pad & ~prev;
        prev = pad;
        if (confirm) {
            if (edge & B_START) break;
            if (edge & (B_PREV | B_NEXT)) confirm = 0;
        } else {
            if (edge & B_PREV) { sel = sel ? sel - 1 : n - 1; changed = 1; }
            if (edge & B_NEXT) { sel = sel + 1 == n ? 0 : sel + 1; changed = 1; }
            if (edge & B_START) confirm = 1;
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
            if (!frame || (tick & 3) == 0) {
                const u32 *f = (const u32 *)(V + 1);
                u32 k;
                for (k = 0; k < vf; k++) f += 1 + f[0] / 2;
                frame = f;
                vf = vf + 1 == V->nframes ? 0 : vf + 1;
            }
            mdec_picture((const u16 *)(frame + 1), frame[0], 0, y0, 320, 240);
        } else {
            u32 c[3] = {0x02201020, (u32)y0 << 16, (240u << 16) | 320};
            cmd(c, 3);
        }

        sprite((const Image *)D->header, 0, 2, 0x808080);
        shade(4, 26, 150, 196, 0x303030, 2);
        shade(160, 26, 156, 196, 0x303030, 2);
        {
            int ry = top + sel * pitch + (pitch - 12) / 2 - 1;
            u32 g = 0x40 + (u32)(wave[(tick >> 1) & 15] + 3) * 8;
            shade(6, ry - 1, 146, 15, (g << 16) | (g << 8) | (D->highlight_rgb & 0xff), 1);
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
        stat_wait(ST_IDLE | ST_EMPTY);
        if (fail) goto give_up;
        GP1 = 0x05000000 | ((u32)y0 << 10);   /* show it from the next frame */
        buf ^= 1;
        tick++;
    }

    /* leave the screen to the installer: its frame routine resets both buffers */
    stat_wait(ST_IDLE | ST_EMPTY);
    SELECT((void *)(table + 3 * sel));
    KICK();
    return 0;

give_up:
    /* a GPU or MDEC wait timed out: stop our DMA, reset the MDEC, show the top buffer and run
     * Konami's text menu, which sets the screen up again itself */
    D_CHCR(0) = 0;
    D_CHCR(1) = 0;
    MDEC1 = 0x80000000;
    GP1 = 0x04000000;
    GP1 = 0x05000000;
    KICK();
    return TEXT_MENU(a0, a1);
}
