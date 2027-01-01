/* Hardware test mode for the graphical menu (included by menu.c; docs in k573tools README,
 * "Test mode").
 *
 * Reached from the menu's TEST MODE entry, or straight from boot with DIP switch 1 on. Three pages on the left, picked with the 1P menu buttons:
 *   SOUND   hold 2P L / R for the left / right channel (both = stereo); 2P START cycles the tone:
 *           HIGH (a C6-E6-G6 chord, for the top speakers), LOW (a 40 Hz sine, for the subwoofers),
 *           BOTH. A wireframe cabinet shades the speakers being driven.
 *   INPUT   both dance pads with each panel's four sensors, read from the stage the way the
 *           game's I/O check reads them, plus the front panel buttons. 2P START turns the sensor
 *           scan off (plain arrows, as the game sees them in play) and on again.
 *   LIGHTS  2P L / R walks the lamps one at a time on a wireframe cabinet; the last step is ALL ON.
 * Holding 1P START for a second goes back to the menu, with every lamp off and the stage idle.
 *
 * Hardware (Konami System 573 with the digital I/O board, GX894-PWB(B)A):
 *   lamps are bits 12-15 of the board's output registers, active low (0 = lamp on). 0xfa, 0xfc
 *   and 0xfe are on the board's CPLD and work at power-on; 0xe0, 0xe2, 0xe4 and 0xe6 (1P foot
 *   lamps, the stage lines, the bass neon) are on its FPGA, so the FPGA is configured first with
 *   the game's own bitstream (data/fpga/fpga_mp3.bin, put in MENU.BIN by the disc builder),
 *   exactly as the game does it at boot.
 *   The stage protocol, the FPGA upload and their timings follow the game's own routines
 *   (DDR EXTREME, 0x800a6208.. and 0x800bece8..): 1.15 ms steps on root counter 1 (H-blank).
 *   Every wait is bounded and kicks the watchdog. Without the board, or if the upload fails,
 *   the pages say so and use what works (CPLD lamps, plain arrows).
 */

/* The data block's extras (Data.reserved): the TEST MODE, BOOT INSTALLED and VERIFY INSTALLED
 * entries */
#define EXTRAS_MAGIC 0x31525458u  /* "XTR1" */
#define NO_ENTRY 0xffffffffu

typedef struct {
    u32 magic;
    u32 test;       /* menu entry of TEST MODE, or NO_ENTRY */
    u32 font;       /* Image: the 8x8 font atlas (ASCII 32-95) */
    u32 fpga, fpga_len;   /* the digital I/O board's bitstream, or 0 */
    u32 boot;       /* menu entry of BOOT INSTALLED, or NO_ENTRY */
    u32 first;      /* menu entries before the installer table's first (its index = sel - first) */
    u32 verify;     /* menu entry of VERIFY INSTALLED, or NO_ENTRY */
    u32 sums;       /* VERIFY INSTALLED's expected sums (verify.c, VSet), or 0 */
} Extras;

#define IO16(o) (*(volatile u16 *)(0x1f640000 + (o)))
#define SYS_OUT (*(volatile u16 *)0x1f400000)
#define RC1_VAL (*(volatile u32 *)0x1f801110)
#define RC1_MODE (*(volatile u32 *)0x1f801114)

/* ---------------------------------------------------------------- timing */
static int rc_set;
static u32 rc_saved;
static volatile u16 io_dummy[2];

static void io_gap(void)
{
    /* the game puts two RAM writes after each board write */
    io_dummy[0] = 0x5730;
    io_dummy[1] = 0x5730;
}

/* Root counter 1 must count H-blanks (the game's steps are counted in them). The installer's
 * libraries normally leave it so; if not, it is set to H-blank and put back on exit. */
static void rc_setup(void)
{
    u32 a, b, d;
    vsync_wait();
    a = RC1_VAL & 0xffff;
    vsync_wait();
    b = RC1_VAL & 0xffff;
    d = (b - a) & 0xffff;
    rc_set = 0;
    if (d < 200 || d > 340) {
        rc_saved = RC1_MODE & 0x3ff;
        RC1_MODE = 0x0100;           /* clock source H-blank, free run */
        rc_set = 1;
    }
}

static void rc_restore(void)
{
    if (rc_set) RC1_MODE = rc_saved;
    rc_set = 0;
}

/* wait n H-blanks (~64 us each), bounded */
static void wait_h(u32 n)
{
    u32 start = RC1_VAL & 0xffff, guard = 0x200000;
    while (((RC1_VAL - start) & 0xffff) < n) {
        poll_tick();
        if (--guard == 0) break;
    }
}

/* ---------------------------------------------------------------- lamps and stage lines */
enum {  /* lamp ids (LIGHTS order) */
    L_1U, L_1D, L_1L, L_1R, L_2U, L_2D, L_2L, L_2R, L_S1, L_S2,
    L_BLH, L_BLL, L_BRH, L_BRL, L_BASS, L_COUNT
};
static const u8 lamp_reg[L_COUNT] = {0xe2, 0xe2, 0xe2, 0xe2, 0xfe, 0xfe, 0xfe, 0xfe, 0xfa, 0xfa,
                                     0xfc, 0xfc, 0xfc, 0xfc, 0xe6};
static const u8 lamp_bit[L_COUNT] = {12, 13, 14, 15, 12, 13, 14, 15, 14, 15, 15, 14, 13, 12, 12};
static const char *const lamp_name[L_COUNT + 1] = {
    "1P UP", "1P DOWN", "1P LEFT", "1P RIGHT", "2P UP", "2P DOWN", "2P LEFT", "2P RIGHT",
    "1P START", "2P START", "BODY LEFT HIGH", "BODY LEFT LOW", "BODY RIGHT HIGH",
    "BODY RIGHT LOW", "BASS NEON", "ALL ON"};

static int have_board, have_fpga;
static u16 lines[2];   /* stage lines, register bits: 0x1000 DO, 0x2000 CLK */

static void lamps_write(u32 on)
{
    static const u8 regs[5] = {0xe2, 0xe6, 0xfa, 0xfc, 0xfe};
    u16 v[5] = {0xf000, 0xf000, 0xf000, 0xf000, 0xf000};
    int i, r;
    if (!have_board) return;
    for (i = 0; i < L_COUNT; i++)
        if (on & (1u << i))
            for (r = 0; r < 5; r++)
                if (regs[r] == lamp_reg[i]) v[r] &= ~(1u << lamp_bit[i]);
    for (r = 0; r < 5; r++) {
        if (!have_fpga && (regs[r] & 0xf0) == 0xe0) continue;   /* FPGA registers */
        IO16(regs[r]) = v[r];
        io_gap();
    }
}

/* player 0 (the 1P stage, read in JAMMA bits 8-15) uses 0xe4, player 1 uses 0xe0, as the game
 * does; bits 14-15 of these registers stay high */
static void line_set(int p, u16 bit, int v)
{
    if (v) lines[p] |= bit; else lines[p] &= ~bit;
    if (have_fpga) {
        IO16(p ? 0xe0 : 0xe4) = 0xc000 | lines[p];
        io_gap();
    }
}
#define DO 0x1000
#define CLK 0x2000

/* ---------------------------------------------------------------- FPGA */
static int fpga_ready_wait(void)
{
    int k;
    for (k = 0; k < 3; k++) {
        IO16(0xf4) = 0;              /* DAC off while configuring */
        io_gap();
        IO16(0xf6) = 0xf000;
        io_gap();
        wait_h(0x24);
        if (IO16(0xf6) & 0x1000) return 1;
        KICK();
    }
    return 0;
}

static int fpga_upload(const u8 *bs, u32 n)
{
    int tries, k;
    u32 i;
    if ((IO16(0xf6) & 0xc000) != 0x8000) return 0;
    if (!bs || !n) return IO16(0x80) == 0x1234;
    for (tries = 0; tries < 3; tries++) {
        if (!fpga_ready_wait()) return 0;
        for (i = 0; i < n; i++) {
            u32 b = bs[i], j;
            for (j = 0; j < 8; j++, b >>= 1) {
                IO16(0xf8) = (u16)((b & 1) << 15);
                io_gap();
            }
            if ((i & 0x3ff) == 0) { KICK(); poll(); }
        }
        for (k = 0; k < 15; k++) {
            if ((IO16(0xf6) & 0x3000) == 0x3000) break;
            wait_h(0xf);
            KICK();
        }
        if (k < 15) {
            IO16(0xe8) = 0;
            io_gap();
            wait_h(0xf);
            IO16(0xe8) = 0xf000;
            io_gap();
            wait_h(0xf);
            return IO16(0x80) == 0x1234;
        }
        KICK();
    }
    return 0;
}

/* ---------------------------------------------------------------- the stage (GN845-PWB(B))
 * Both players run in lockstep, as in the game: each step drives both stages' lines, then
 * waits 0x12 H-blanks. A transfer: 0xc90 in 13 bits (LSB first, a bit per CLK rise), then
 * (param << 2) | 3 in 18 bits at four phases a bit, then 4 zero bits; retried up to 5 times.
 * Init mode (param 0) checks the stage's echo on JAMMA bits 1-2 and leaves it passing the
 * arrows through; read mode (param 0xdddd) samples the arrows at four points, one sensor each. */
typedef struct {
    int busy, step, retries, result, param, cnt, bits;
    u32 data;
    u32 expect;
    u16 slot[4];
} Stage;
static Stage stg[2];
static int stage_ok[2];
static u32 sensors[2];   /* bit s + 4k: sensor s of panel k (k: up, down, left, right) */

static u32 jamma_byte(int p)
{
    return ((u32)JAMMA >> (p ? 0 : 8)) & 0xff;
}

static int send_plain(int p)
{
    Stage *s = &stg[p];
    int r = -2;
    if ((s->cnt & 1) == 0) {
        line_set(p, CLK, 0);
        line_set(p, DO, s->data & 1);
    } else {
        line_set(p, CLK, 1);
        s->data >>= 1;
        if (--s->bits < 1) r = 0;
    }
    s->cnt++;
    return r;
}

static int send_init(int p)
{
    Stage *s = &stg[p];
    int c = s->cnt, r = -2;
    switch (c & 3) {
    case 0:
        if (c == 0) {
            line_set(p, DO, 1);
            s->cnt = 2;
        } else {
            u32 in = jamma_byte(p);
            if (c < 5 || s->expect == (in & 6)) {
                if (s->bits < 1) r = 0;
                else {
                    s->expect = ((in & 4) ^ 4) | ((s->data & 1) ? 2 : 0);
                    line_set(p, CLK, 0);
                    line_set(p, DO, s->data & 1);
                    s->data >>= 1;
                    s->bits--;
                }
            } else r = -1;
        }
        break;
    case 1: line_set(p, CLK, 1); break;
    case 2: line_set(p, DO, 1); break;
    }
    s->cnt++;
    return r;
}

static int send_read(int p)
{
    Stage *s = &stg[p];
    int c = s->cnt, r = -2;
    switch (c & 3) {
    case 0:
        if (c == 0) {
            line_set(p, DO, 0);
            s->cnt = 2;
        } else {
            if (c > 0x3f) s->slot[((c - 0x40) >> 2) & 3] = (u16)(~jamma_byte(p) & 0xff);
            if (s->bits < 1) r = 0;
            else {
                line_set(p, CLK, 0);
                line_set(p, DO, s->data & 1);
                s->data >>= 1;
                s->bits--;
            }
        }
        break;
    case 1: line_set(p, CLK, 1); break;
    case 2: line_set(p, DO, 0); break;
    }
    s->cnt++;
    return r;
}

static int stage_step(int p, int init)
{
    Stage *s = &stg[p];
    int ret = -2, r = 0;
    if (s->busy == 0) {
        switch (s->step) {
        case 0:
            s->data = 0xc90; s->bits = 13; s->cnt = 0; s->busy = 1; s->step++;
            break;
        case 1:
            s->bits = 18; s->busy = 2; s->cnt = 0; s->data = ((u32)s->param << 2) | 3; s->step++;
            break;
        case 2:
            if (s->result == -1) { s->bits += 4; s->step += 2; }
            else if (s->result == 0) { s->bits = 4; s->step++; }
            s->cnt = 0; s->data = 0; s->busy = 1;
            break;
        case 3:
            ret = 0;
            break;
        case 4:
            if (++s->retries < 5) s->step = 0;
            else ret = -1;
            break;
        }
    }
    if (s->busy == 1) r = send_plain(p);
    else if (s->busy == 2) r = init ? send_init(p) : send_read(p);
    if (r != -2) { s->result = r; s->busy = 0; }
    return ret;
}

/* one transfer to both stages; sets stage_ok[] */
static void stage_run(int param, int init)
{
    int p, i, r[2] = {-2, -2};
    for (p = 0; p < 2; p++) {
        Stage *s = &stg[p];
        s->busy = 0; s->step = 0; s->retries = 0; s->result = -2; s->param = param;
        s->slot[0] = s->slot[1] = s->slot[2] = s->slot[3] = 0;
    }
    for (i = 0; i < 1000; i++) {
        if (r[0] == -2) r[0] = stage_step(0, init);
        if (r[1] == -2) r[1] = stage_step(1, init);
        if (r[0] != -2 && r[1] != -2) break;
        wait_h(0x12);
        if ((i & 7) == 0) KICK();
    }
    for (p = 0; p < 2; p++) {
        line_set(p, CLK, 0);
        line_set(p, DO, 0);
        stage_ok[p] = r[p] == 0;
    }
    KICK();
}

static void stage_scan(void)
{
    static const u8 arrow[4] = {4, 8, 1, 2};    /* up, down, left, right in a player's byte */
    int p, s, k;
    stage_run(0xdddd, 0);
    for (p = 0; p < 2; p++) {
        u32 v = 0;
        if (stage_ok[p])
            for (s = 0; s < 4; s++)
                for (k = 0; k < 4; k++)
                    if (stg[p].slot[(4 - s) & 3] & arrow[k]) v |= 1u << (s + 4 * k);
        sensors[p] = v;
    }
    stage_run(0, 1);     /* back to passing the arrows through */
}

/* ---------------------------------------------------------------- drawing */
static const Image *font;

static void text(int x, int y, const char *s, u32 rgb)
{
    if (!font) return;
    cmd1(0xe1000000 | (2u << 7) | (1u << 9) | (1u << 10) | ((u32)font->vx / 64) |
         ((u32)(font->vy / 256) << 4));
    for (; *s; s++, x += 8) {
        int c = *s;
        u32 w[3];
        if (c >= 'a' && c <= 'z') c -= 32;
        if (c <= 32 || c > 95) continue;
        c -= 32;
        w[0] = 0x74000000 | rgb;
        w[1] = ((u32)(y & 0x7ff) << 16) | (u32)(x & 0x7ff);
        w[2] = ((u32)((font->vy & 255) + (c >> 3) * 8) << 8) | (u32)((font->vx & 63) + (c & 7) * 8);
        cmd(w, 3);
    }
}

static void text_sh(int x, int y, const char *s, u32 rgb)
{
    text(x + 1, y + 1, s, 0x000000);
    text(x, y, s, rgb);
}

static void line(int x0, int y0, int x1, int y1, u32 rgb)
{
    u32 c[3] = {0x40000000 | rgb, ((u32)(y0 & 0x7ff) << 16) | (u32)(x0 & 0x7ff),
                ((u32)(y1 & 0x7ff) << 16) | (u32)(x1 & 0x7ff)};
    cmd(c, 3);
}

static void fill(int x, int y, int w, int h, u32 rgb)
{
    u32 c[3] = {0x60000000 | rgb, ((u32)(y & 0x7ff) << 16) | (u32)(x & 0x7ff), ((u32)h << 16) | (u32)w};
    cmd(c, 3);
}

static void frame(int x, int y, int w, int h, u32 rgb)
{
    line(x, y, x + w - 1, y, rgb);
    line(x + w - 1, y, x + w - 1, y + h - 1, rgb);
    line(x + w - 1, y + h - 1, x, y + h - 1, rgb);
    line(x, y + h - 1, x, y, rgb);
}

/* a part of the wireframe: filled when lit, outlined in yellow when selected */
#define WIRE 0xb4b4b4      /* BGR */
#define LIT 0x40e0ff
#define SEL 0x00f0ff
static void part(int x, int y, int w, int h, int lit, int sel)
{
    if (lit) fill(x, y, w, h, LIT);
    frame(x, y, w, h, sel ? SEL : WIRE);
    if (sel) frame(x - 2, y - 2, w + 4, h + 4, SEL);
}

/* circles as 16-sided polygons: cos and sin of k * 22.5 degrees, times 256 */
static const short ring16[16][2] = {
    {256, 0}, {237, 98}, {181, 181}, {98, 237}, {0, 256}, {-98, 237}, {-181, 181}, {-237, 98},
    {-256, 0}, {-237, -98}, {-181, -181}, {-98, -237}, {0, -256}, {98, -237}, {181, -181}, {237, -98}};

static void circle(int cx, int cy, int r, u32 rgb)
{
    int k;
    for (k = 0; k < 16; k++) {
        int j = (k + 1) & 15;
        line(cx + ring16[k][0] * r / 256, cy + ring16[k][1] * r / 256,
             cx + ring16[j][0] * r / 256, cy + ring16[j][1] * r / 256, rgb);
    }
}

/* the band between radius r0 (0: a disc) and r1, filled */
static void band(int cx, int cy, int r0, int r1, u32 rgb)
{
    int k;
    for (k = 0; k < 16; k++) {
        int j = (k + 1) & 15;
        int ax = cx + ring16[k][0] * r1 / 256, ay = cy + ring16[k][1] * r1 / 256;
        int bx = cx + ring16[j][0] * r1 / 256, by = cy + ring16[j][1] * r1 / 256;
        int cx0 = cx + ring16[k][0] * r0 / 256, cy0 = cy + ring16[k][1] * r0 / 256;
        int dx = cx + ring16[j][0] * r0 / 256, dy = cy + ring16[j][1] * r0 / 256;
        tri(ax, ay, bx, by, cx0, cy0, rgb);
        if (r0) tri(bx, by, dx, dy, cx0, cy0, rgb);
    }
}

/* cabinet elements: lamps L_*, then the speakers */
enum { E_TOP_L = L_COUNT, E_TOP_R, E_SUB_L, E_SUB_R };

/* The cabinet, front view, after the drawing in docs (335 x 585 units, drawn at a third:
 * 112 x 195 pixels at (ox, oy)). Marquee with three boxes a side (body lamp high, top speaker,
 * body lamp low), the monitor, the control panel with each player's L / START / R, and the base
 * with the two woofers (the bass neon is the ring round each) and the coin door. The foot lamps
 * are on the stage (stage_view). lit / sel: masks of element bits. */
#define CW 0xb4b4b4        /* lines */
#define CB 0xe69646        /* the drawing's blue (BGR) */
static void cabinet(int ox, int oy, u32 lit, u32 sel)
{
#define X(v) (ox + (v) / 3)
#define Y(v) (oy + (v) / 3)
#define ON(e) ((lit >> (e)) & 1)
#define SE(e) ((sel >> (e)) & 1)
    /* side boxes: x0, x1 (left side; the right side mirrors at 326 - x), y0, y1, element */
    static const short box[3][4] = {{27, 69, 28, 60}, {14, 69, 77, 107}, {38, 69, 118, 148}};
    static const u8 box_l[3] = {L_BLH, E_TOP_L, L_BLL}, box_r[3] = {L_BRH, E_TOP_R, L_BRL};
    int side, i;
    /* marquee */
    frame(X(72), Y(10), X(254) - X(72) + 1, Y(154) - Y(10) + 1, CW);
    frame(X(78), Y(16), X(248) - X(78) + 1, Y(148) - Y(16) + 1, CB);
    for (side = 0; side < 2; side++)
        for (i = 0; i < 3; i++) {
            int x0 = side ? 326 - box[i][1] : box[i][0], x1 = side ? 326 - box[i][0] : box[i][1];
            int e = side ? box_r[i] : box_l[i];
            int cx = (x0 + x1) / 2, cy = (box[i][2] + box[i][3]) / 2;
            part(X(x0), Y(box[i][2]), X(x1) - X(x0) + 1, Y(box[i][3]) - Y(box[i][2]) + 1, ON(e), SE(e));
            circle(X(cx), Y(cy), 11 / 3 + 1, CB);
            line(side ? X(254) : X(69), Y(cy), side ? X(257) : X(72), Y(cy), CW);
        }
    /* posts, monitor housing (a trapezoid) and screen */
    frame(X(106), Y(154), X(123) - X(106) + 1, Y(177) - Y(154) + 1, CW);
    frame(X(203), Y(154), X(220) - X(203) + 1, Y(177) - Y(154) + 1, CW);
    line(X(73), Y(177), X(252), Y(177), CW);
    line(X(252), Y(177), X(259), Y(326), CW);
    line(X(73), Y(177), X(66), Y(326), CW);
    line(X(81), Y(184), X(244), Y(184), CW);
    line(X(244), Y(184), X(250), Y(318), CW);
    line(X(81), Y(184), X(75), Y(318), CW);
    line(X(75), Y(318), X(250), Y(318), CW);
    frame(X(97), Y(211), X(229) - X(97) + 1, Y(301) - Y(211) + 1, CB);
    /* control panel: L, START, R for each player */
    frame(X(66), Y(326), X(262) - X(66) + 1, Y(362) - Y(326) + 1, CW);
    for (side = 0; side < 2; side++) {
        int bx = side ? 95 : 0, e = side ? L_S2 : L_S1;
        line(X(bx + 99), Y(337), X(bx + 89), Y(344), CB);
        line(X(bx + 89), Y(344), X(bx + 99), Y(351), CB);
        line(X(bx + 99), Y(351), X(bx + 99), Y(337), CB);
        line(X(bx + 133), Y(337), X(bx + 142), Y(344), CB);
        line(X(bx + 142), Y(344), X(bx + 133), Y(351), CB);
        line(X(bx + 133), Y(351), X(bx + 133), Y(337), CB);
        if (ON(e)) fill(X(bx + 109), Y(338), X(bx + 123) - X(bx + 109) + 1, Y(350) - Y(338) + 1, LIT);
        frame(X(bx + 109), Y(338), X(bx + 123) - X(bx + 109) + 1, Y(350) - Y(338) + 1, SE(e) ? SEL : CB);
        if (SE(e)) frame(X(bx + 109) - 2, Y(338) - 2, X(bx + 123) - X(bx + 109) + 5, Y(350) - Y(338) + 5, SEL);
    }
    /* base */
    frame(X(7), Y(362), X(319) - X(7) + 1, Y(567) - Y(362) + 1, CW);
    frame(X(64), Y(362), X(262) - X(64) + 1, Y(382) - Y(362) + 1, CW);
    line(X(7), Y(382), X(319), Y(382), CW);
    line(X(7), Y(525), X(319), Y(525), CW);
    line(X(126), Y(382), X(126), Y(567), CW);
    line(X(201), Y(382), X(201), Y(567), CW);
    for (side = 0; side < 2; side++) {
        int bx = side ? 194 : 0, cx = X(66 + bx);
        int sub = side ? E_SUB_R : E_SUB_L;
        frame(X(14 + bx), Y(389), X(118 + bx) - X(14 + bx) + 1, Y(518) - Y(389) + 1, CW);
        circle(cx, Y(407), 13 / 3 + 1, CW);                     /* tweeter */
        circle(cx, Y(407), 7 / 3 + 1, CW);
        if (ON(L_BASS)) band(cx, Y(470), 35 / 3, 43 / 3 + 1, LIT);   /* the neon ring */
        if (ON(sub)) band(cx, Y(470), 0, 35 / 3, LIT);              /* the woofer */
        circle(cx, Y(470), 43 / 3 + 1, SE(L_BASS) ? SEL : CW);
        circle(cx, Y(470), 35 / 3, SE(sub) ? SEL : CW);
        circle(cx, Y(470), 10 / 3 + 1, CW);
    }
    frame(X(136), Y(392), X(190) - X(136) + 1, Y(455) - Y(392) + 1, CW);   /* coin door */
    frame(X(146), Y(402), 4, 7, CW);
    frame(X(170), Y(402), 4, 7, CW);
    frame(X(151), Y(433), X(176) - X(151) + 1, 5, CW);
    frame(X(136), Y(463), X(190) - X(136) + 1, Y(518) - Y(463) + 1, CW);
    circle(X(163), Y(475), 2, CW);
#undef X
#undef Y
#undef ON
#undef SE
}

/* One pad from above, after the stage drawing in docs: a 3 x 3 grid of c-pixel cells, the arrow
 * panels darker, each with its four sensors as bars along its edges, and the bar behind the pad.
 * Per arrow k (up, down, left, right): pressed (fills blue), lamp (fills yellow), sel (outlined),
 * and sens bits 4k..4k+3 (bars bright). show: draw the sensors as live (else dim). */
#define PAD_CELL 0x262626
#define PAD_PANEL 0x1a1a1a
#define PAD_PRESS 0x6a4020
#define BAR_ON 0xf0b06a
#define BAR_OFF 0x4a3a2a
static void pad_draw(int x, int y, int c, u32 pressed, u32 lamp, u32 sel, u32 sens, int show)
{
    static const signed char pan[4][2] = {{1, 0}, {1, 2}, {0, 1}, {2, 1}};   /* up down left right */
    int i, k, t = c >= 24 ? 3 : 2, in = c / 6;
    for (i = 0; i < 9; i++)
        if (i != 1 && i != 3 && i != 5 && i != 7)
            fill(x + (i % 3) * c, y + (i / 3) * c, c, c, PAD_CELL);
    for (k = 0; k < 4; k++) {
        int px = x + pan[k][0] * c, py = y + pan[k][1] * c;
        u32 sn = (sens >> (4 * k)) & 15, on = show ? BAR_ON : BAR_OFF;
        fill(px, py, c, c, (lamp >> k) & 1 ? LIT : (pressed >> k) & 1 ? PAD_PRESS : PAD_PANEL);
        /* the four sensors, in the order the stage reports them: top, right, bottom, left */
        fill(px + in, py + 2, c - 2 * in, t, show && !(sn & 1) ? BAR_OFF : on);
        fill(px + c - 2 - t, py + in, t, c - 2 * in, show && !(sn & 2) ? BAR_OFF : on);
        fill(px + in, py + c - 2 - t, c - 2 * in, t, show && !(sn & 4) ? BAR_OFF : on);
        fill(px + 2, py + in, t, c - 2 * in, show && !(sn & 8) ? BAR_OFF : on);
    }
    for (i = 0; i <= 3; i++) {
        line(x + i * c, y, x + i * c, y + 3 * c, CW);
        line(x, y + i * c, x + 3 * c, y + i * c, CW);
    }
    for (k = 0; k < 4; k++)
        if ((sel >> k) & 1) frame(x + pan[k][0] * c - 1, y + pan[k][1] * c - 1, c + 3, c + 3, SEL);
    frame(x + c / 6, y + 3 * c + c * 3 / 5, 3 * c - c / 3, c / 6 + 2, CW);
}

/* the foot lamps on both pads (LIGHTS) */
static void stage_view(int ox, int oy, u32 lit, u32 sel)
{
    int p;
    for (p = 0; p < 2; p++) {
        pad_draw(ox, oy + p * 84, 20, 0, (lit >> (p ? L_2U : L_1U)) & 15, (sel >> (p ? L_2U : L_1U)) & 15, 0, 0);
        text(ox + 64, oy + p * 84 + 26, p ? "2P" : "1P", 0x606060);
    }
}

/* ---------------------------------------------------------------- sound */
#define TONE_HIGH 0
#define TONE_LOW 1
#define TONE_BOTH 2
static const char *const tone_name[3] = {"HIGH", "LOW", "BOTH"};
static const u16 test_pitch[4] = {0x0aa2, 0x0d65, 0x0fee, 0x0068};   /* C6 E6 G6, 40 Hz */
static u32 voices_on;

static void test_voices(void)
{
    int v;
    if (!sound_ok) return;
    SPU(0x18c) = 0xf;
    for (v = 0; v < 4; v++) {
        SPU_V(v, 0x0) = 0;
        SPU_V(v, 0x2) = 0;
        SPU_V(v, 0x4) = test_pitch[v];
        SPU_V(v, 0x6) = SND_ADDR >> 3;
        SPU_V(v, 0x8) = 0x000f;          /* fastest attack, full sustain level */
        SPU_V(v, 0xa) = 0x1f08;          /* hold at full; release shift 8 */
        SPU_V(v, 0xe) = SND_ADDR >> 3;
    }
    voices_on = 0;
}

static void test_sound(int tone, int left, int right)
{
    u32 want = 0, v;
    if (!sound_ok) return;
    if (left || right) {
        if (tone != TONE_LOW) want |= 7;
        if (tone != TONE_HIGH) want |= 8;
    }
    for (v = 0; v < 4; v++) {
        u16 vol = v == 3 ? 0x3fff : 0x1400;
        SPU_V(v, 0x0) = (want >> v) & 1 && left ? vol : 0;
        SPU_V(v, 0x2) = (want >> v) & 1 && right ? vol : 0;
    }
    if (want & ~voices_on) SPU(0x188) = (u16)(want & ~voices_on);
    if (voices_on & ~want) SPU(0x18c) = (u16)(voices_on & ~want);
    voices_on = want;
}

/* ---------------------------------------------------------------- the pages */
/* a pad on the INPUT page: arrows from the JAMMA byte (active high here), sensors from the scan */
static void pad_view(int x, int y, u32 arrows, u32 sens, int show)
{
    u32 pressed = ((arrows & 4) ? 1 : 0) | ((arrows & 8) ? 2 : 0) | ((arrows & 1) ? 4 : 0) | ((arrows & 2) ? 8 : 0);
    pad_draw(x, y, 33, pressed, 0, 0, sens, show);
}

static void buttons_view(int x, int y, int p, u32 down)
{
    u32 b = p ? P2(0) : P1(0);
    (void)b;
    text(x, y, "L", down & (p ? P2(J_B2) : P1(J_B2)) ? SEL : 0x404040);
    text(x + 16, y, "R", down & (p ? P2(J_B3) : P1(J_B3)) ? SEL : 0x404040);
    text(x + 32, y, "START", down & (p ? P2(J_START) : P1(J_START)) ? SEL : 0x404040);
}

static void test_leave_page(int page)
{
    if (page == 0) test_sound(TONE_HIGH, 0, 0);
    lamps_write(0);
}

static int test_mode(const Data *D)
{
    const Extras *T = (const Extras *)D->reserved;
    static const char *const pages[3] = {"SOUND", "INPUT", "LIGHTS"};
    int page = 0, buf = 0, tone = TONE_BOTH, lamp = 0, scan = 1, hold = 0, i;
    u32 tick = 0, scans = 0;

    if (!T || T->magic != EXTRAS_MAGIC || !font) return 0;

    /* set up: the counter, the board and its FPGA, the speakers */
    rc_setup();
    have_board = (IO16(0xf6) & 0xc000) == 0x8000;
    have_fpga = have_board && fpga_upload((const u8 *)T->fpga, T->fpga_len);
    KICK();
    lines[0] = lines[1] = 0;
    lamps_write(0);
    for (i = 0; i < 2; i++) line_set(i, CLK, 0), line_set(i, DO, 0);
    test_voices();
    held = ~(u32)JAMMA & J_WATCH;      /* a button held on the way in is not a press */
    for (i = 0; i < 16; i++) downs[i] = 0;

    for (;;) {
        u32 edge, down = ~(u32)JAMMA & 0xffff;
        int y0 = buf ? 240 : 0, left, right;
        poll();
        vsync_wait();
        KICK();
        edge = input_frame();

        /* 1P: pages, and hold START to leave */
        if (held & P1(J_START)) { if (++hold >= 60) break; } else hold = 0;
        if (edge & P1(J_B2 | J_B3)) {
            test_leave_page(page);
            page = (page + ((edge & P1(J_B3)) ? 1 : 2)) % 3;
            if (page == 1 && have_fpga && scan) stage_run(0, 1);
        }
        left = (held & P2(J_B2)) != 0;
        right = (held & P2(J_B3)) != 0;
        if (page == 0) {
            if (edge & P2(J_START)) tone = (tone + 1) % 3;
            test_sound(tone, left, right);
        } else if (page == 1) {
            if (edge & P2(J_START)) scan ^= 1;
            if (have_fpga && scan) { stage_scan(); scans++; }
            else sensors[0] = sensors[1] = 0;
        } else {
            if (edge & P2(J_B2)) lamp = lamp ? lamp - 1 : L_COUNT;
            if (edge & P2(J_B3)) lamp = lamp == L_COUNT ? 0 : lamp + 1;
            lamps_write(lamp == L_COUNT ? (1u << L_COUNT) - 1 : 1u << lamp);
        }

        /* draw */
        cmd1(0xe3000000 | ((u32)y0 << 10));
        cmd1(0xe4000000 | ((u32)(y0 + 239) << 10) | 319);
        cmd1(0xe5000000 | ((u32)y0 << 11));
        {
            u32 c[3] = {0x02180c08, (u32)y0 << 16, (240u << 16) | 320};
            cmd(c, 3);
        }
        text_sh(8, 6, "TEST MODE", 0x80c0ff);
        line(8, 18, 311, 18, 0x806040);
        /* what answered, at the bottom of the left column */
        text(8, 168, "I/O", 0x606060);
        text(48, 168, have_board ? "OK" : "NONE", have_board ? 0x60c060 : 0x4040c0);
        text(8, 180, "FPGA", 0x606060);
        text(48, 180, have_fpga ? "OK" : "NO", have_fpga ? 0x60c060 : 0x4040c0);
        text(8, 192, "SPU", 0x606060);
        text(48, 192, sound_ok ? "OK" : "NO", sound_ok ? 0x60c060 : 0x4040c0);
        for (i = 0; i < 3; i++) {
            int ry = 34 + i * 20;
            if (i == page) {
                fill(6, ry - 4, 76, 16, 0x603010);
                tri(8, ry - 1, 8, ry + 7, 12, ry + 3, 0x30d0ff);
            }
            text_sh(16, ry, pages[i], i == page ? 0x808080 : 0x505050);
        }
        line(86, 24, 86, 214, 0x604020);

        if (page == 0) {
            u32 lit = 0;
            if (left && tone != TONE_LOW) lit |= 1u << E_TOP_L;
            if (right && tone != TONE_LOW) lit |= 1u << E_TOP_R;
            if (left && tone != TONE_HIGH) lit |= 1u << E_SUB_L;
            if (right && tone != TONE_HIGH) lit |= 1u << E_SUB_R;
            text(96, 6, "TONE:", 0x808080);
            text(144, 6, tone_name[tone], SEL);
            cabinet(150, 21, lit, 0);
            text(8, 110, tone == TONE_LOW ? "40 HZ" : "C6 CHORD", 0x606060);
            if (tone == TONE_BOTH) text(8, 122, "+ 40 HZ", 0x606060);
            text(8, 134, tone == TONE_HIGH ? "TOPS" : tone == TONE_LOW ? "SUBS" : "TOPS+SUBS", 0x606060);
        } else if (page == 1) {
            pad_view(96, 24, jamma_byte(0) ^ 0xff, sensors[0], have_fpga && scan);
            pad_view(212, 24, jamma_byte(1) ^ 0xff, sensors[1], have_fpga && scan);
            text(96 + 41, 24 + 45, "1P", 0x808080);
            text(212 + 41, 24 + 45, "2P", 0x808080);
            buttons_view(96 + 14, 156, 0, down);
            buttons_view(212 + 14, 156, 1, down);
            if (!have_fpga) text(96, 170, "SENSORS NEED THE FPGA", 0x4040c0);
            else if (!scan) text(96, 170, "SENSOR SCAN OFF", 0x606060);
            else {
                text(96, 170, stage_ok[0] ? "1P STAGE OK" : "1P NO REPLY", stage_ok[0] ? 0x60c060 : 0x4040c0);
                text(212, 170, stage_ok[1] ? "2P STAGE OK" : "2P NO REPLY", stage_ok[1] ? 0x60c060 : 0x4040c0);
            }
            text(96, 184, "PANEL=ARROW  BARS=SENSORS", 0x606060);
            text(96, 196, "2P START: SCAN ON/OFF", 0x606060);
        } else {
            u32 sel = lamp == L_COUNT ? 0 : 1u << lamp;
            u32 lit = lamp == L_COUNT ? (1u << L_COUNT) - 1 : sel;
            if (!have_fpga) lit &= ~((1u << L_1U) | (1u << L_1D) | (1u << L_1L) | (1u << L_1R) | (1u << L_BASS));
            text(96, 6, lamp_name[lamp], SEL);
            cabinet(100, 21, lit, sel);
            stage_view(226, 30, lit, sel);
            if (!have_fpga && lamp != L_COUNT && (lamp_reg[lamp] & 0xf0) == 0xe0)
                text(8, 110, "NEEDS FPGA", 0x4040c0);
        }

        text(8, 218, page == 0 ? "2P L/R: PLAY  2P START: TONE" : page == 1 ? "STEP ON THE PANELS"
                                                                         : "2P L/R: NEXT LAMP", 0x707070);
        text(8, 228, "1P L/R: PAGE   HOLD 1P START: EXIT", 0x707070);
        if (hold) fill(8, 237, hold * 304 / 60, 2, SEL);
        stat_wait(ST_IDLE | ST_EMPTY);
        if (fail) break;
        GP1 = 0x05000000 | ((u32)y0 << 10);
        buf ^= 1;
        tick++;
    }
    (void)scans;
    (void)tick;
    test_leave_page(page);
    lamps_write(0);
    for (i = 0; i < 2; i++) line_set(i, CLK, 0), line_set(i, DO, 0);
    rc_restore();
    /* release the start button before the menu sees it */
    held = ~(u32)JAMMA & J_WATCH;
    for (i = 0; i < 16; i++) downs[i] = 0;
    return 1;
}
