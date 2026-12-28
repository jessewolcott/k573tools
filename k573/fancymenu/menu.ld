/* the graphical installer menu: one flat image at 0x80220000, below the data block (0x80230000) */
OUTPUT_ARCH(mips)
ENTRY(fancy_menu)
SECTIONS
{
  . = 0x80220000;
  .text : { *(.text.entry) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) *(.sdata*) }
  .bss : { *(.sbss*) *(.bss*) *(COMMON) }
  _end = .;
  /DISCARD/ : { *(.MIPS.*) *(.comment) *(.reginfo) *(.pdr) *(.gnu.attributes) }
}
