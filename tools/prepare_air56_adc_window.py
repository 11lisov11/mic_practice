"""Build the 1607/1608 pair locally. Does not connect to a controller."""
import json
import shutil
from pathlib import Path
from prepare_air56_break_history import build_images, copy_sources, replace_builds, version_peers
from prepare_air56_tim1_diag import OUT as BASE, PAIR as OLD, ELF as PRIOR, INC, WIRE, UNO, once, digest, fingerprint

PAIR = (2026121607, 2026121608)
OUT = BASE.with_name("air56_adc_window_pc")
ELF = OUT / "image" / PRIOR.name
RCM = "Src/regular_conversion_manager.c"
IRQ = "Src/stm32g4xx_mc_it.c"
PINS = "Inc/air56_pin_evidence.inc"
TASK = "Src/mc_tasks.c"


def files(folder):
    return {**fingerprint(folder), **{n: digest(folder / n) for n in (INC, PINS, IRQ, RCM)}}


def regular(src):
    # No SQR rewrite, DR read or EOC clear before both injected queues
    # are empty and the existing descending-count guard has accepted the slot.
    start = src.index("uint16_t RCM_ExecRegularConv(")
    i = src.index("  LL_ADC_REG_SetSequencerRanks(", start)
    j = src.index("  /* Lower priority", i)
    setup = src[i:j]
    assert setup.count("LL_ADC_") == 5 and "LL_ADC_ClearFlag_EOC" in setup
    src = src[:i] + src[j:]
    src = once(src, "static bool AIR56_TryStartRegular(ADC_TypeDef *adc)\n{",
               """static bool AIR56_TryStartRegular(ADC_TypeDef *adc, uint32_t channel)
{""")
    src = once(src, "AIR56_TryStartRegular(regConv->regADC);",
               "AIR56_TryStartRegular(regConv->regADC, __LL_ADC_DECIMAL_NB_TO_CHANNEL(regConv->channel));")
    src = once(src, "      LL_ADC_REG_StartConversion(adc);",
               """      LL_ADC_REG_SetSequencerRanks(adc, LL_ADC_REG_RANK_1, channel);
      (void)LL_ADC_REG_ReadConversionData12L(adc);
      LL_ADC_ClearFlag_EOC(adc);
      LL_ADC_REG_StartConversion(adc);""")
    return src


def tasks(src):
    # Keep the IRQ stack reserve and all recorder depths. Only the lease
    # diagnostic and the OFF test's private FOC state move into ordinary SRAM.
    src = once(src, '} air56_lease_record __attribute__((section(".air56_cpu_bss")));',
               '} air56_lease_record;')
    src = once(src, "static AIR56_FIXTURE FOCVars_t foc;", "static FOCVars_t foc;")
    src = once(src, '#include "air56_tim1_snapshot.inc"',
               '#include "air56_pin_evidence.inc"\n#include "air56_tim1_snapshot.inc"')
    src = once(src, "  AIR56_Tim1Begin(now);", """  air56_pin_sampling = false;
  AIR56_Tim1Begin(now);
  air56_pins = (air56_pin_record){.magic=0x314E4950U, .epoch=now, .levels={255U,255U}};""")
    src = once(src, "    if (air56_tim1_short && air56_lso_trace.active) { AIR56_Tim1Observe(); }",
               """    if (air56_tim1_short && air56_lso_trace.active) {
      AIR56_Tim1Observe();
      air56_pin_sampling = true;
    }""")
    return once(src, "  const uint32_t air56_begin = DWT->CYCCNT;",
                """  /* The first trip has already been published to MCI and MOE has been
   * removed. Until the supervisor finishes the capture, never publish another
   * voltage vector or replace the last sample with post-trip conversions. */
  if (air56_trip_saved && air56_lso_trace.active)
  {
    LL_TIM_DisableAllOutputs(TIM1);
    return bMotorNbr;
  }
  const uint32_t air56_begin = DWT->CYCCNT;""")


def irq(src):
    src = once(src, "volatile bool air56_adc_frame_busy;",
               "extern void AIR56_PinRead(unsigned apex);\nvolatile bool air56_adc_frame_busy;")
    src = once(src, "  if (!air56_adc_frame_aborted) { TSK_HighFrequencyTask(); }",
               """  if (!air56_adc_frame_aborted) { AIR56_PinRead(1U); }
  if (!air56_adc_frame_aborted) { TSK_HighFrequencyTask(); }""")
    return once(src, "    R3_2_TIMx_UP_IRQHandler(&PWM_Handle_M1);",
                "    R3_2_TIMx_UP_IRQHandler(&PWM_Handle_M1);\n    AIR56_PinRead(0U);")


def wire(src):
    src = replace_builds(src, OLD, PAIR)
    src = once(src, "PAGE_NONE, PAGE_TIM1_DIAG", "PAGE_NONE, PAGE_PIN_EVIDENCE, PAGE_TIM1_DIAG")
    src = once(src, "    if (number <= (air56_lso_trace.rows + 1U) / 2U) return PAGE_CURRENT;",
               """    if (number == 261U && air56_tim1_short && air56_pins.epoch == air56_lso_trace.start_ms)
      return PAGE_PIN_EVIDENCE;
    if (number <= (air56_lso_trace.rows + 1U) / 2U) return PAGE_CURRENT;""")
    return once(src, "        else if (kind == PAGE_TIM1_DIAG)",
                """        else if (kind == PAGE_PIN_EVIDENCE) { memcpy(p + 7, (const void *)&air56_pins, 32); }
        else if (kind == PAGE_TIM1_DIAG)""")


def stage():
    assert {**fingerprint(BASE), INC:digest(BASE/INC)} == json.loads((BASE/"prebuild.json").read_bytes())
    proof = json.loads((BASE/"diag_checks.json").read_bytes())
    assert digest(PRIOR) == proof["images"][PRIOR.name]
    copy_sources(BASE, OUT)
    version_peers(OUT, OLD, PAIR)
    shutil.copyfile(Path(__file__).with_name("air56_pin_evidence.inc"), OUT/PINS)
    for name, fn in ((RCM, regular), (TASK, tasks), (IRQ, irq), (WIRE, wire)):
        path = OUT/name
        path.write_text(fn(path.read_text(encoding="utf-8")),encoding="utf-8")
    panel = OUT/"web_hmi/server.py"
    src = panel.read_text(encoding="utf-8")
    for a,b in (("Uno 1605 и Nucleo 1606","Uno 1607 и Nucleo 1608"),
                ("For the 1605/1606","For the 1607/1608"),(".1605-1606.json",".1607-1608.json")):
        src = once(src,a,b)
    compile(src,str(panel),"exec")
    panel.write_text(src,encoding="utf-8")
    (OUT/"prebuild.json").write_text(json.dumps(files(OUT), indent=2))


if __name__ == "__main__":
    if not __debug__ or OUT.exists():
        raise RuntimeError("Require assertions and a new output directory")
    stage()
    build_images(OUT)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", OUT/"image"/UNO)
    print(PAIR,OUT)
