/* Loader stub for the graphical installer menu (k573/fancymenu.py, "the stub").
 *
 * PSX.EXE keeps the SuperDisc's own shape: 329,728 bytes loaded at 0x80300000, the shape known
 * to boot on real cabinets (mod-board BIOSes included). The menu program and its pictures do
 * not ride in the EXE; they are a separate file on the disc (MENU.BIN, the image of RAM
 * 0x80220000..), which this stub reads when the installer wants its menu.
 *
 * The stub sits at 0x80300a18, in the 484-byte jump table of the printf the text menu was
 * written over (nothing addresses it). The installer's call to the text menu (jal 0x80317c08
 * at 0x8030baec) becomes jal to here. The stub:
 *   1. opens /cdrom/MENU.BIN with the installer's own file layer ("/cdrom" is mounted by then),
 *   2. reads it into 0x80220000 in 64 KB pieces; the installer's read waits for the drive by
 *      calling its watchdog routine, and the stub kicks it again after every piece,
 *   3. checks the length, a 32-bit word sum and the data block's "FMN1" magic,
 *   4. flushes the instruction cache and jumps to the menu (0x80220000),
 * and if any step fails it runs the original text menu instead, so a missing or bad MENU.BIN
 * still gives a working installer. Built by `fancymenu.py compile` into stub.bin (in git);
 * fancymenu.py fills in the parameter block (marker "STB1") for each disc.
 */
typedef unsigned int u32;

typedef int (*fn_open)(const char *, int);
typedef int (*fn_read)(int, void *, int);
typedef int (*fn_close)(int);
typedef void (*fn_v)(void);
typedef int (*fn_ii)(int, int);

#define OPEN ((fn_open)0x80306ac4)    /* open(path, 0) -> fd, < 0 on failure */
#define READ ((fn_read)0x80306c84)    /* read(fd, buf, n) -> bytes, blocking, kicks the watchdog */
#define CLOSE ((fn_close)0x80306be4)  /* close(fd) */
#define KICK ((fn_v)0x80315898)       /* the installer's watchdog kick */
#define TEXT_MENU ((fn_ii)0x80317c08) /* the original text menu */
#define MENU ((fn_ii)0x80220000)      /* the graphical menu, once loaded */
#define LOAD ((u32 *)0x80220000)
#define DATA_MAGIC (*(volatile u32 *)0x80230000)
#define FMN1 0x314e4d46u
#define PIECE 0x10000

struct params {
    u32 marker;     /* "STB1", found by fancymenu.py */
    u32 size;       /* bytes to read (a multiple of 2048) */
    u32 sum;        /* 32-bit sum of the words read */
    char path[20];  /* "/cdrom/MENU.BIN" */
};

__attribute__((section(".params"))) volatile struct params P = {0x31425453u, 0, 0, "/cdrom/MENU.BIN"};

static void flush_cache(void)
{
    /* BIOS A(0x44) FlushCache */
    __asm__ volatile(".set push\n\t.set noreorder\n\tli $t2, 0xa0\n\tjalr $t2\n\tli $t1, 0x44\n\t.set pop"
                     ::: "t0", "t1", "t2", "t3", "v0", "v1", "a0", "a1", "a2", "a3", "ra", "memory");
}

static int load(void)
{
    u32 size = P.size, done = 0, sum = 0, i;
    int fd;
    if (size == 0 || size > 0x80300000u - 0x80220000u)
        return 0;
    fd = OPEN((const char *)P.path, 0);
    if (fd < 0)
        return 0;
    while (done < size) {
        u32 n = size - done;
        int r;
        if (n > PIECE)
            n = PIECE;
        r = READ(fd, (char *)LOAD + done, (int)n);
        KICK();
        if (r <= 0)
            break;
        done += (u32)r;
    }
    CLOSE(fd);
    if (done != size)
        return 0;
    for (i = 0; i < size / 4; i++)
        sum += LOAD[i];
    KICK();
    return sum == P.sum && DATA_MAGIC == FMN1;
}

__attribute__((section(".text.entry"))) int menu_stub(int a0, int a1)
{
    if (load()) {
        flush_cache();
        return MENU(a0, a1);
    }
    return TEXT_MENU(a0, a1);
}
