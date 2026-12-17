ENTRY(probe_main)
MEMORY { SRAM (rwx) : ORIGIN = 0x20000000, LENGTH = 16K }
SECTIONS {
  .vectors : { KEEP(*(.vectors)) } > SRAM
  .text : { *(.text*) *(.rodata*) } > SRAM
  .data : { *(.data*) } > SRAM
  .bss (NOLOAD) : { *(.bss*) *(COMMON) } > SRAM
  stack_top = ORIGIN(SRAM) + LENGTH(SRAM);
  ASSERT(. + 1024 < stack_top, "no stack space")
}
