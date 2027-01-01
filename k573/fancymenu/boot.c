/* BOOT INSTALLED: start the game already in the onboard flash, as the BIOS does with DIP switch 4
 * set to flash (included by menu.c).
 *
 * The 573 BIOS (700A01: select_boot_device 0x803c25c4, try_boot_flash 0x803c20e0,
 * exec_loaded_program 0x803c1fb8) does this with DIP switch 4 set to flash: select the onboard
 * flash (0x1f500000 bits 4-5 = device 0, bits 0-3 = bank 0), check "PS-X EXE" at 0x1f000024 and
 * a CRC-32 of the header's bytes at offsets 0, 1, 2, 4, 8, ... below the program size against the
 * word at 0x1f000020, copy the program from 0x1f000824 to its load address, then
 * EnterCriticalSection, SpuQuit, ResetGraph(1), PadStop, StopCallback, FlushCache, Exec. It never
 * touches the CD drive on that path: the game gets a drive fresh from power-on.
 *
 * Here the game starts after the BIOS booted the disc and the installer and this menu ran, so the
 * machine is put back as close to that state as it can be (docs: k573tools README, "Boot
 * installed"):
 *   1. sound: every SPU voice keyed off, every volume 0, the SPU on with nothing else enabled
 *   2. the CD drive: a hardware reset on 0x1f560000 (the reset the BIOS gives it before it boots
 *      a disc, ata_hard_reset 0x803cb69c), then a bounded wait for BSY to clear and a second to
 *      settle, so the game meets a drive that has just come out of reset, not one the installer
 *      used (or one that spun down while the menu sat idle)
 *   3. DMA channels 0-6 stopped, the MDEC reset, the GPU's command buffer reset, its IRQ
 *      acknowledged and its DMA request off
 *   4. EnterCriticalSection and the installer's own StopCallback (0x8031ca3c: interrupts masked
 *      and acknowledged, DMA enables off, the kernel's exception exit back), then interrupt
 *      mask/status, DICR and DPCR written to their reset values
 *   5. the copy (the game's boot shell, at 0x80300000 over the installer), then RAM the game's
 *      program doesn't cover zeroed (below this menu, and the menu's picture block), as the BIOS
 *      leaves it after its RAM test
 *   6. FlushCache (A(0x44)) and Exec (A(0x43)) with the header, from a small trampoline that
 *      zeroes this menu's own RAM first; when the program is a Konami boot shell that reads
 *      "boot.from" (BOOT VER1.7/1.9), argc = 1 and argv = {"boot.from=flash.0"}
 * Step 6's argv is the fix for issue #2: the boot shell picks where the game's files come from by
 * DIP switch 4 unless argv names it, so with DIP 4 on the CD it told the game boot.from=cdrom and
 * the game looked up its own file names in the disc's GAME.DAT/CARD.DAT forever (BOOT CHECK hang;
 * the omnimix's names are not on the disc). Shells without the "boot.from" key (3rdMIX KOREA2,
 * BOOT VER1.3) get argc = 0 as from the BIOS and still pick the CD.
 * Root counters are left as they are: the BIOS's libraries leave counter 1 counting H-blanks and
 * games time short waits with it (the CD drive's reset among them); the installer leaves it so too.
 *
 * Steps 1-2 run with the installer's interrupts still on and print on screen as they go. After
 * that the installer is gone and every step draws a coloured block along the bottom of the screen
 * (checkpoints for the cabinet: white, cyan, yellow, green, magenta, then the game's own screen).
 * Every wait is bounded and kicks the watchdog (directly once the installer is overwritten). The
 * disc stays in the drive, so the game still finds its CD folder.
 */
#define BANK (*(volatile u16 *)0x1f500000)
#define FLASH8(o) (*(volatile u8 *)(0x1f000000 + (o)))
#define FLASH32(o) (*(volatile u32 *)(0x1f000000 + (o)))
#define STOP_CALLBACK ((fn_v)0x8031ca3c)   /* the installer's StopCallback() */
/* once the copy starts the installer's watchdog routine is gone: kick it directly */
#define WDOG() (*(volatile u16 *)0x1f5c0000 = 0)

/* the CD drive (ATA on EXP1: CS0 registers at 0x1f480000 + 2 * reg, CS1 at 0x1f4c0000; the
 * drive's RESET- line is bit 0 of 0x1f560000, 0 = in reset; MAME ksys573.cpp, the BIOS and the
 * game's own reset routine) */
#define ATA_STATUS (*(volatile u8 *)0x1f48000e)
#define ATA_RESET (*(volatile u16 *)0x1f560000)
#define ATA_BSY 0x80

/* interrupt and DMA control (psx-spx "Interrupts", "DMA Channels") */
#define I_STAT R32(0xbf801070)
#define I_MASK R32(0xbf801074)
#define DICR R32(0xbf8010f4)
#define DPCR_RESET 0x07654321u

/* BIOS calls: A(fn)(a0, a1, a2) and EnterCriticalSection (syscall 1) */
int bios_a(u32 a0, u32 a1, u32 a2, u32 fn);
void enter_critical(void);
__asm__(".text\n.set push\n.set noreorder\n"
        ".global bios_a\nbios_a:\n\tli $t2, 0xa0\n\tjr $t2\n\tmove $t1, $a3\n"
        ".global enter_critical\nenter_critical:\n\tli $a0, 1\n\tsyscall\n\tjr $ra\n\tnop\n"
        ".set pop\n");

static u32 crc32_byte(u32 c, u32 b)
{
    int k;
    c ^= b & 0xff;
    for (k = 0; k < 8; k++) c = (c >> 1) ^ (0xedb88320u & -(c & 1));
    return c;
}

static u32 exec_header[16];   /* the PS-X EXE header from pc0 on, for Exec */

/* 0: there is a bootable program in the onboard flash (exec_header filled in); < 0: none */
static int flash_check(void)
{
    static const char magic[8] = {'P', 'S', '-', 'X', ' ', 'E', 'X', 'E'};
    u32 c = 0xffffffffu, k, size, addr, sp;
    u16 saved = BANK;
    int i;
    BANK = saved & 0xffc0;               /* onboard flash, bank 0 */
    for (i = 0; i < 8; i++)
        if (FLASH8(0x24 + i) != (u8)magic[i]) { BANK = saved; return -1; }
    for (i = 0; i < 15; i++) exec_header[i] = FLASH32(0x34 + 4 * i);
    size = exec_header[3];
    addr = exec_header[2];
    c = crc32_byte(c, FLASH8(0x24));
    for (k = 1; k < size; k <<= 1) c = crc32_byte(c, FLASH8(0x24 + k));
    if (~c != FLASH32(0x20)) { BANK = saved; return -2; }
    /* the program must fit in the first bank and miss this code, its data and our stack */
    __asm__ volatile("move %0, $sp" : "=r"(sp));
    if (size == 0 || size > 0x400000 - 0x824 || addr < 0x80010000u || addr + size > 0x80400000u ||
        (addr < 0x80300000u && addr + size > 0x80220000u) || (addr < sp + 0x100 && addr + size > sp - 0x2000)) {
        BANK = saved;
        return -3;
    }
    BANK = saved;
    return 0;
}

/* ---------------------------------------------------------------- the progress screen */
#define BL_MAX 10
static const char *bl_text[BL_MAX];
static u32 bl_rgb[BL_MAX];
static int bl_n;

static void boot_screen(void)
{
    int i;
    fail = 0;
    cmd1(0xe3000000);                              /* draw into the top buffer */
    cmd1(0xe4000000 | (239u << 10) | 319);
    cmd1(0xe5000000);
    fill(0, 0, 320, 240, 0x200808);
    text_sh(16, 16, "BOOT INSTALLED", 0x80c0ff);
    for (i = 0; i < bl_n; i++) text(16, 40 + 14 * i, bl_text[i], bl_rgb[i]);
    stat_wait(ST_IDLE | ST_EMPTY);
    GP1 = 0x05000000;                              /* and show it */
}

static int boot_line(const char *s, u32 rgb)
{
    if (bl_n < BL_MAX) { bl_text[bl_n] = s; bl_rgb[bl_n] = rgb; bl_n++; }
    boot_screen();
    return bl_n - 1;
}

/* n frames on the installer's VBlank count (each wait bounded), kicking the watchdog */
static void frames(u32 n)
{
    while (n--) {
        vsync_wait();
        KICK();
    }
}

/* A checkpoint block after the installer is gone: a GP0(02h) fill (it ignores the drawing area)
 * in both buffers, with its own bounded waits and direct watchdog kicks. */
static void mark(int k, u32 rgb)
{
    int b;
    for (b = 0; b < 2; b++) {
        u32 n = SPIN;
        while (!(GPUSTAT & ST_IDLE) && --n)
            if ((n & 0xffff) == 0) WDOG();
        if (!n) return;
        GP0 = 0x02000000 | rgb;
        GP0 = ((u32)(208 + 240 * b) << 16) | (u32)(16 + 32 * k);
        GP0 = (16u << 16) | 16;
    }
    WDOG();
}

/* ---------------------------------------------------------------- putting the machine back */
static void spu_quiet(void)
{
    u32 n;
    SPU(0x18c) = 0xffff;                 /* key off every voice */
    SPU(0x18e) = 0x00ff;
    SPU(0x180) = 0;                      /* main, reverb, CD and external volumes */
    SPU(0x182) = 0;
    SPU(0x184) = 0;
    SPU(0x186) = 0;
    SPU(0x1b0) = 0;
    SPU(0x1b2) = 0;
    SPU(0x1b4) = 0;
    SPU(0x1b6) = 0;
    SPU(0x190) = 0;                      /* no pitch modulation, noise or reverb on any voice */
    SPU(0x192) = 0;
    SPU(0x194) = 0;
    SPU(0x196) = 0;
    SPU(0x198) = 0;
    SPU(0x19a) = 0;
    SPU(SPU_CNT) = 0xc000;               /* on, unmuted; no transfer, reverb, IRQ, CD or external in */
    for (n = SPIN / 16; (SPU(SPU_STAT) & 0x3f) != 0 && --n;)
        if ((n & 0xffff) == 0) KICK();
}

/* the CD drive: hardware reset, then up to ~15 s for BSY to clear. 1: answered, 0: didn't */
static int cd_reset(void)
{
    u32 f;
    ATA_RESET = 0;
    frames(2);                           /* the BIOS holds it 32 H-blanks (2 ms); this ~33 ms */
    ATA_RESET = 1;
    frames(2);
    for (f = 0; f < 900; f++) {
        u8 s = ATA_STATUS;               /* (reading Status also clears a pending drive IRQ) */
        if (!(s & ATA_BSY) && s != 0x7f) return 1;
        frames(1);
    }
    return 0;
}

/* zero RAM [a, b), kicking the watchdog directly */
static void ram_fill0(u32 a, u32 b)
{
    volatile u32 *p = (volatile u32 *)a;
    u32 i, words = b > a ? (b - a) / 4 : 0;
    for (i = 0; i < words; i++) {
        p[i] = 0;
        if ((i & 0x3fff) == 0) WDOG();
    }
    WDOG();
}

/* the same, but never our own stack (sp - 16 KB .. sp + 1 KB) */
static void ram_zero(u32 a, u32 b)
{
    u32 sp, lo, hi;
    __asm__ volatile("move %0, $sp" : "=r"(sp));
    lo = (sp - 0x4000) & ~3u;
    hi = (sp + 0x400) & ~3u;
    if (b <= lo || a >= hi) { ram_fill0(a, b); return; }
    if (a < lo) ram_fill0(a, lo);
    if (b > hi) ram_fill0(hi, b);
}

/* The hand-off: the last 256 bytes below the data block (past the menu's .bss; fancymenu.py
 * checks) hold the Exec header and the argument list through the jump, while the rest of the
 * menu's own RAM is zeroed by a trampoline copied to the stack. */
#define HANDOFF 0x8022ff00u
#define HO_HDR ((u32 *)HANDOFF)                  /* 16 words: the Exec header (Exec writes 0x28..) */
#define HO_ARGV ((u32 *)(HANDOFF + 0x48))        /* argv[-2], argv[-1] = 0, argv[0], argv[1] = 0 */
#define HO_STR ((char *)(HANDOFF + 0x60))
#define HO_ARGV0 (HANDOFF + 0x50)

/* The boot shells of the later mixes (EXTREME's, "BOOT VER1.9") decide where the game came from
 * by DIP switch 4 unless a loader says so in argv: with DIP 4 on the CD they pass
 * boot.from=cdrom to the game, which then reads its files from the disc's GAME.DAT/CARD.DAT
 * instead of the flash (what this menu saw: an omnimix stuck at BOOT CHECK looking up stock
 * names). Their main(argc, argv) takes "boot.from=flash.0" (the onboard flash; see
 * Source/agents/bootinst notes: getenv 0x80304d30, the check at 0x8030b618). Shells without the
 * key get argc 0 as from the BIOS. */
static const char from_key[] = "boot.from";
static const char from_arg[] = "boot.from=flash.0";

static int shell_takes_boot_from(u32 addr, u32 size)
{
    const u8 *p = (const u8 *)addr;
    u32 i, k, n = size < 0x4000 ? size : 0x4000;   /* the key sits in the shell's first strings */
    for (i = 0; i + sizeof(from_key) <= n; i++) {
        for (k = 0; k < sizeof(from_key); k++)       /* including the NUL: "boot.from" itself */
            if (p[i + k] != (u8)from_key[k]) break;
        if (k == sizeof(from_key)) return 1;
    }
    return 0;
}

/* zero [a0, a1) and [a2, a3) kicking the watchdog, then FlushCache and
 * Exec(HO_HDR, argc = word at HANDOFF + 0x40, argv = HO_ARGV0); position-independent, run from a copy on the stack */
void boot_tramp(u32 a0, u32 a1, u32 a2, u32 a3);
void boot_tramp_end(void);
__asm__(".text\n.set push\n.set noreorder\n.set noat\n"
        ".global boot_tramp\nboot_tramp:\n"
        "\tlui $t3, 0x1f5c\n"
        "1:\tbeq $a0, $a1, 2f\n\tnop\n"
        "\tsw $zero, 0($a0)\n\tsh $zero, 0($t3)\n\tb 1b\n\taddiu $a0, $a0, 4\n"
        "2:\tbeq $a2, $a3, 3f\n\tnop\n"
        "\tsw $zero, 0($a2)\n\tsh $zero, 0($t3)\n\tb 2b\n\taddiu $a2, $a2, 4\n"
        "3:\tli $t2, 0xa0\n\tjalr $t2\n\tli $t1, 0x44\n"
        "\tlui $a0, 0x8022\n\tori $a0, $a0, 0xff00\n"
        "\tlui $a1, 0x8023\n\tlw $a1, -192($a1)\n\tnop\n"
        "\tlui $a2, 0x8022\n\tori $a2, $a2, 0xff50\n"
        "\tli $t2, 0xa0\n\tjalr $t2\n\tli $t1, 0x43\n"
        "4:\tb 4b\n\tnop\n"
        ".global boot_tramp_end\nboot_tramp_end:\n"
        ".set pop\n");

static void boot_jump(u32 argc)
{
    u32 buf[40], n = ((u32)boot_tramp_end - (u32)boot_tramp) / 4, i;
    const u32 *src = (const u32 *)boot_tramp;
    void (*go)(u32, u32, u32, u32) = (void (*)(u32, u32, u32, u32))buf;
    if (n > 40) n = 40;
    for (i = 0; i < n; i++) buf[i] = src[i];
    *(volatile u32 *)(HANDOFF + 0x40) = argc;
    bios_a(0, 0, 0, 0x44);               /* FlushCache: the copy is code now */
    go(0x80220000u, HANDOFF, HANDOFF + 0x100, DATA_ADDR);
}

/* returns only if there is nothing to boot */
static int boot_installed(void)
{
    u32 i, words, *dst, a, end, from_flag;
    int r = flash_check();
    if (r < 0) return r;
    bl_n = 0;
    boot_line("GAME FOUND IN THE FLASH", 0x808080);
    sound_exit();
    spu_quiet();
    boot_line("SOUND OFF", 0x808080);
    r = boot_line("CD DRIVE: RESET...", 0x80ffff);
    if (cd_reset()) {
        bl_text[r] = "CD DRIVE: RESET, READY";
        bl_rgb[r] = 0x80ff80;
        boot_screen();
        frames(60);                      /* a second to settle, as after power-on */
    } else {
        bl_text[r] = "CD DRIVE: NO ANSWER (GOING ON)";
        bl_rgb[r] = 0x4040ff;
    }
    boot_line("STARTING THE GAME", 0xffffff);
    boot_screen();                       /* waits for the GPU to finish */
    mark(0, 0xffffff);                   /* white: drawing done */

    for (i = 0; i <= 6; i++) D_CHCR(i) = 0;
    MDEC1 = 0x80000000;
    GP1 = 0x01000000;                    /* reset the GPU's command buffer, */
    GP1 = 0x02000000;                    /* acknowledge its IRQ, */
    GP1 = 0x04000000;                    /* no DMA requests */
    mark(1, 0xffff00);                   /* cyan: DMA stopped */
    KICK();
    enter_critical();
    STOP_CALLBACK();                     /* before the installer's code is overwritten */
    I_MASK = 0;
    I_STAT = 0;
    DICR = 0x7f000000;                   /* IRQ enables off, flags acknowledged: 0 */
    DPCR = DPCR_RESET;
    mark(2, 0x00ffff);                   /* yellow: interrupts off (the installer is done) */

    BANK = BANK & 0xffc0;
    dst = (u32 *)exec_header[2];
    words = (exec_header[3] + 3) / 4;
    for (i = 0; i < words; i++) {
        dst[i] = FLASH32(0x824 + 4 * i);
        if ((i & 0x3fff) == 0) WDOG();
    }
    mark(3, 0x00ff00);                   /* green: the game's program copied */
    from_flag = shell_takes_boot_from(exec_header[2], exec_header[3]);

    /* RAM the program doesn't cover, below this menu and in its picture block */
    a = exec_header[2];
    end = a + words * 4;
    if (a > 0x80010000u) ram_zero(0x80010000u, a < 0x80220000u ? a : 0x80220000u);
    if (end < 0x80220000u) ram_zero(end, 0x80220000u);
    ram_zero(DATA_ADDR, 0x80300000u);
    I_STAT = 0;

    /* the hand-off block, then the trampoline zeroes the menu's own RAM and starts the game */
    for (i = 0; i < 16; i++) HO_HDR[i] = exec_header[i];
    for (i = 0; i < sizeof(from_arg); i++) HO_STR[i] = from_arg[i];
    HO_ARGV[0] = 0;
    HO_ARGV[1] = 0;
    HO_ARGV[2] = (u32)HO_STR;
    HO_ARGV[3] = 0;
    mark(4, 0xff00ff);                   /* magenta: about to start it */
    boot_jump(from_flag);                /* does not come back */
    return -4;
}
