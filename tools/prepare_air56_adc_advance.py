"""Advance the paired V/f sample by one microsecond when its guard permits."""
from air56_break_adc_timeline import ADC_ADVANCE_PAIR as PAIR
from prepare_air56_break_dma_entry import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_adc_advance")
ADVANCE_TICKS = 170


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    driver = OUT / base.PWM_DRIVER
    data = driver.read_text()
    data = once(data,
                "enum { AIR56_ADC_APEX_RESERVE = 128U, AIR56_ADC_SETTLE_TICKS = 771U, AIR56_ADC_ACQUIRE_TICKS = 184U };",
                f"""enum {{ AIR56_ADC_APEX_RESERVE = 128U, AIR56_ADC_SETTLE_TICKS = 771U,
       AIR56_ADC_ACQUIRE_TICKS = 184U, AIR56_ADC_ADVANCE_TICKS = {ADVANCE_TICKS}U }};

static inline bool AIR56_ProbeSettled(uint32_t trigger, uint32_t a, uint32_t b, uint32_t c)
{{
  return trigger > a + AIR56_ADC_SETTLE_TICKS &&
         trigger > b + AIR56_ADC_SETTLE_TICKS &&
         trigger > c + AIR56_ADC_SETTLE_TICKS;
}}""")
    data = once(data,
                """      pHdl->Sector = sectors[pair];
      pHandle->ADCTriggerEdge = LL_ADC_INJ_TRIG_EXT_RISING;
      returnValue = R3_2_WriteTIMRegisters(pHdl, (uint16_t)plan.trigger);""",
                """      pHdl->Sector = sectors[pair];
      pHandle->ADCTriggerEdge = LL_ADC_INJ_TRIG_EXT_RISING;
      /* Only move a paired, near-apex strobe. Keep the duty plan and use its
       * original strobe when the earlier one would shorten the settling guard. */
      if (air56_scalar_bias && plan.trigger == latest && latest > AIR56_ADC_ADVANCE_TICKS)
      {
        const uint32_t early = latest - AIR56_ADC_ADVANCE_TICKS;
        if (AIR56_ProbeSettled(early, pHdl->CntPhA, pHdl->CntPhB, pHdl->CntPhC)) {
          plan.trigger = early;
        }
      }
      returnValue = R3_2_WriteTIMRegisters(pHdl, (uint16_t)plan.trigger);""")
    data = once(data,
                """        strobe + AIR56_ADC_APEX_RESERVE == TIMx->ARR &&
        strobe > TIMx->CCR1 + AIR56_ADC_SETTLE_TICKS &&
        strobe > TIMx->CCR2 + AIR56_ADC_SETTLE_TICKS &&
        strobe > TIMx->CCR3 + AIR56_ADC_SETTLE_TICKS;""",
                """        (strobe + AIR56_ADC_APEX_RESERVE == TIMx->ARR ||
         strobe + AIR56_ADC_APEX_RESERVE + AIR56_ADC_ADVANCE_TICKS == TIMx->ARR) &&
        AIR56_ProbeSettled(strobe, TIMx->CCR1, TIMx->CCR2, TIMx->CCR3);""")
    driver.write_text(data)
    for path in (base.WIRE, base.SKETCH, base.WEB):
        destination = OUT / path
        data = destination.read_text(encoding="utf-8")
        for old_build, new_build in zip(BASE_PAIR, PAIR):
            data = data.replace(str(old_build), str(new_build))
        destination.write_text(data, encoding="utf-8")
    for path in (base.TASKS, "Inc/air56_st_lso_limits.h", "Src/main.c", "Src/stm32g4xx_mc_it.c",
                 "Src/regular_conversion_manager.c", "Inc/air56_break_adc_timeline.inc"):
        assert base.digest(BASE / path) == base.digest(OUT / path), path
    base.OUT = OUT
    base.build()


if __name__ == "__main__":
    main()
