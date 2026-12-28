/* the graphical menu's loader stub: in PSX.EXE's dead printf jump table, 0x80300a18-0x80300bfc */
OUTPUT_ARCH(mips)
ENTRY(menu_stub)
SECTIONS
{
  . = 0x80300a18;
  .text : { *(.text.entry) *(.text*) *(.rodata*) }
  .params : { *(.params) }
  .data : { *(.data*) *(.sdata*) }
  .bss : { *(.sbss*) *(.bss*) *(COMMON) }
  _end = .;
  /DISCARD/ : { *(.MIPS.*) *(.comment) *(.reginfo) *(.pdr) *(.gnu.attributes) }
}
