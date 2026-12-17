"""Build the detached SRAM-only Saleae fixture, specific to the installed 1608."""
from pathlib import Path
import subprocess as sp
from elftools.elf.elffile import ELFFile
from prepare_air56_adc_window import OUT as PC, ELF, digest
from air56_release_guard import require

OUT=PC.parent/"air56_saleae_ramp_1608"
BIN=OUT/"detached.bin"
START=0x20001800
IMAGE="e0c6f6b8f46c1c961f136698b70087332336106b5e577d71c1284857d669fd88"


def build(*, detached=False, sd_check=False):
    dest=OUT.parent/"air56_sd_compare_1608" if sd_check else OUT
    return build_in(dest, dest/"detached.bin", detached, sd_check)


def build_in(OUT, BIN, detached, sd_check):
    require(digest(ELF)=="eb553eca977e3cbd6703ad7f3e7ff6adf0156195b9d7b6396039916b7ddf9d86"
            and digest(ELF.with_suffix(".bin"))==IMAGE, "Wrong Nucleo build")
    OUT.mkdir(exist_ok=True)
    gcc,=Path("C:/ST/STM32CubeIDE_2.2.0/STM32CubeIDE/plugins").glob("*gnu-tools-for-stm32.14.3*/tools/bin/arm-none-eabi-gcc.exe")
    with ELF.open("rb") as file:
        symbols={s.name:s["st_value"] for s in ELFFile(file).get_section_by_name(".symtab").iter_symbols()}
    for k,v in dict(_sidata=0x080120b0,_edata=0x2000073c,_siccmram=0x080001d8,
                    _eccmram=0x100020f0,_estack=0x20005800,PWM_Handle_M1=0x2000017c,
                    uwTick=0x2000508c,htim1=0x200008b0).items():
        require(symbols[k]==v,k)
    def fragment(name,start):
        src=(PC/"Src"/name).read_text(encoding="utf-8")
        i=src.index(start+"\n{")
        return src[i:src.index("\n}",i)+2]
    template=Path(__file__).with_name("air56_detached_1608.c.in").read_text(encoding="utf-8")
    src=template.replace("@TIM1_INIT@",fragment("main.c","static void MX_TIM1_Init(void)")).replace(
        "@VF_VOLTAGE@",fragment("mc_tasks.c","static inline alphabeta_t AIR56_VfVoltage(int16_t angle, int16_t voltage)"))
    (OUT/"detached.c").write_text(src,encoding="utf-8")
    exports="""SystemClock_Config HAL_Init HAL_IncTick HAL_TIM_Base_Init HAL_TIM_PWM_Init
        HAL_TIM_SlaveConfigSynchro HAL_TIMEx_MasterConfigSynchronization HAL_TIMEx_ConfigBreakInput
        HAL_TIM_PWM_ConfigChannel HAL_TIMEx_ConfigBreakDeadTime HAL_TIM_MspPostInit
        MCM_Rev_Park_Generic PWMC_SetPhaseVoltage PWM_Handle_M1 SystemCoreClock htim1 uwTick memset""".split()
    ld="""ENTRY(entry)
MEMORY { SRAM (rwx) : ORIGIN = 0x20001800, LENGTH = 8K }
SECTIONS {
 .text : { KEEP(*(.entry)) . = ALIGN(512); KEEP(*(.vectors)) *(.text*) *(.rodata*) } > SRAM
 .data : { *(.data*) } > SRAM
 .bss : { *(.bss*) } > SRAM
 /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) }
}
"""
    for name in exports:
        ld+=f"{name} = {hex(symbols[name])};\n"
    (OUT/"ram.ld").write_text(ld)
    includes=(PC/"build_make.log").read_text(encoding="utf-8").splitlines()[0].split()
    options=[x for x in includes if x.startswith(("-D","-I","-mcpu","-mfpu","-mfloat","-mthumb","-std"))]
    if detached:
        options.append("-DDETACHED_MEASURE")
    if sd_check:
        options.append("-DSD_CAPTURE")
    sp.run([gcc,*options,"-Os","-ffreestanding","-nostdlib","-fno-builtin","-Wall","-Werror",
            "-T",OUT/"ram.ld",OUT/"detached.c","-lc","-lgcc","-o",OUT/"detached.elf"],cwd=PC/"STM32CubeIDE/Debug",check=True)
    sp.run([gcc.with_name("arm-none-eabi-objcopy.exe"),"-O","binary","detached.elf",BIN],cwd=OUT,check=True)
    with (OUT/"disassembly.txt").open("w") as out:
        sp.run([gcc.with_name("arm-none-eabi-objdump.exe"),"-d","detached.elf"],cwd=OUT,stdout=out,check=True)
    require(512<BIN.stat().st_size<=8192,"SRAM size")
    print(BIN,BIN.stat().st_size,digest(BIN))


if __name__=="__main__":
    build()
