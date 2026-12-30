/* BOOT INSTALLED: start the game already in the onboard flash, as the BIOS does with DIP switch 4
 * set to flash (included by menu.c).
 *
 * The 573 BIOS shell (700A01, its flash boot at 0x803c20e0) does this: select the onboard flash
 * (0x1f500000 bits 4-5 = device 0, bits 0-3 = bank 0), check "PS-X EXE" at 0x1f000024 and a CRC-32
 * of the header's bytes at offsets 0, 1, 2, 4, 8, ... below the program size against the word at
 * 0x1f000020, copy the program from 0x1f000824 to its load address, then: EnterCriticalSection,
 * StopCallback (put the kernel's interrupt handlers back), FlushCache and Exec. This does the same,
 * with the installer's own StopCallback (it uses the same PsyQ libraries). The program is the
 * game's boot shell, loaded at 0x80300000 over the installer; this code runs from 0x8022xxxx, on
 * the installer's stack (checked to be clear of the copy). The disc stays in the drive, so the
 * game still finds its CD folder.
 */
#define BANK (*(volatile u16 *)0x1f500000)
#define FLASH8(o) (*(volatile u8 *)(0x1f000000 + (o)))
#define FLASH32(o) (*(volatile u32 *)(0x1f000000 + (o)))
#define STOP_CALLBACK ((fn_v)0x8031ca3c)   /* the installer's StopCallback() */
/* once the copy starts the installer's watchdog routine is gone: kick it directly */
#define WDOG() (*(volatile u16 *)0x1f5c0000 = 0)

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

/* returns only if there is nothing to boot */
static int boot_installed(void)
{
    u32 i, words, *dst;
    int r = flash_check();
    if (r < 0) return r;
    sound_exit();
    stat_wait(ST_IDLE | ST_EMPTY);
    D_CHCR(0) = 0;
    D_CHCR(1) = 0;
    D_CHCR(2) = 0;
    MDEC1 = 0x80000000;
    GP1 = 0x01000000;                    /* reset the GPU's command buffer */
    GP1 = 0x05000000;
    KICK();
    enter_critical();
    STOP_CALLBACK();                     /* before the installer's code is overwritten */
    BANK = BANK & 0xffc0;
    dst = (u32 *)exec_header[2];
    words = (exec_header[3] + 3) / 4;
    for (i = 0; i < words; i++) {
        dst[i] = FLASH32(0x824 + 4 * i);
        if ((i & 0x3fff) == 0) WDOG();
    }
    WDOG();
    bios_a(0, 0, 0, 0x44);               /* FlushCache */
    bios_a((u32)exec_header, 0, 0, 0x43);  /* Exec: does not come back */
    return -4;
}
