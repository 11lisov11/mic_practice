"""Build the 1509/1510 candidate that rejects expired PWM writes, offline."""
import json

from air56_break_adc_timeline import BREAK_HISTORY_PAIR, PWM_COMMIT_PAIR
from prepare_air56_break_history import OUT as BASE, ROOT, copy_sources, build_images, version_peers, replace_builds
from prepare_air56_scalar_ramp50 import PWM_DRIVER, digest
from prepare_air56_vf_shadow import once

OUT = ROOT / "artifacts/air56_pwm_commit_pc"
IRQ = "Src/stm32g4xx_mc_it.c"
WIRE = "Inc/air56_lso_uno.inc"
ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"


def pwm_source(text):
    start = text.index("__STATIC_INLINE uint16_t R3_2_WriteTIMRegisters(PWMC_Handle_t *pHdl, uint16_t SamplingPoint)\n{")
    end = text.index("\n}\n", start) + len("\n}\n")
    body = text[start:end]
    body = once(body, "  uint16_t Aux;", """  /* TIM1 can abort the ADC epoch before this lower-priority code resumes.
   * Check before touching any preloads, including when UIF has risen but
   * the update handler has not run yet. */
  if (AIR56_PwmWriteExpired(TIMx))
  {
    return MC_DURATION;
  }""")
    cut = body.index("  /* Limit for update event */")
    new = """static inline bool AIR56_PwmWriteExpired(TIM_TypeDef *tim)
{
  extern volatile bool air56_adc_frame_busy, air56_adc_frame_aborted;
  return (tim->CR2 & TIM_CR2_MMS_Msk) != LL_TIM_TRGO_RESET ||
         (air56_adc_frame_busy && (air56_adc_frame_aborted || LL_TIM_IsActiveFlag_UPDATE(tim)));
}

""" + body[:cut] + """  /* Retain the deadline check in case it expired during the writes. */
  return AIR56_PwmWriteExpired(TIMx) ? MC_DURATION : MC_NO_ERROR;
}
"""
    return text[:start] + new + text[end:]


def stage():
    proof = json.loads((BASE / "pc_verification.json").read_bytes())
    assert proof["pair"] == list(BREAK_HISTORY_PAIR)
    assert proof["elf_sha256"] == digest(BASE / "image" / ELF.name)
    assert proof["break_only"]["retention_after_moe_clear"]
    copy_sources(BASE, OUT)
    wire = OUT / WIRE
    wire.write_text(replace_builds(wire.read_text(encoding="utf-8"), BREAK_HISTORY_PAIR, PWM_COMMIT_PAIR),
                    encoding="utf-8")
    irq = OUT / IRQ
    body = irq.read_text(encoding="utf-8")
    for flag in ("busy", "aborted"):
        body = once(body, f"static volatile bool air56_adc_frame_{flag};",
                    f"volatile bool air56_adc_frame_{flag};")
    irq.write_text(body, encoding="utf-8")
    driver = OUT / PWM_DRIVER
    driver.write_text(pwm_source(driver.read_text(encoding="utf-8")), encoding="utf-8")
    version_peers(OUT, BREAK_HISTORY_PAIR, PWM_COMMIT_PAIR)


def main():
    assert __debug__
    stage()
    build_images(OUT)
    print("Built offline", PWM_COMMIT_PAIR)


if __name__ == "__main__":
    main()
