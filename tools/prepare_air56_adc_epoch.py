"""Keep a validated injected sample owned by its PWM epoch until consumed."""
from prepare_air56_regular_adc_slot import OUT as BASE, PAIR as BASE_PAIR, stage_release
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_adc_epoch")
PAIR = (2026121207, 2026121208)
IRQ = "Src/stm32g4xx_mc_it.c"


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    path = OUT/IRQ
    data = path.read_text()
    data = once(data, "void ADC1_2_IRQHandler(void);", """/* Only the injected handler claims a frame. TIM1 can abort it but
 * cannot enqueue a new pair until the current frame has retired. */
static volatile bool air56_adc_frame_busy;
static volatile bool air56_adc_frame_aborted;
void ADC1_2_IRQHandler(void);""")
    data = once(data, "  ADC1->ISR = AIR56_ADC_PAIR_CLEAR;\n  ADC2->ISR = AIR56_ADC_PAIR_CLEAR;\n  __set_PRIMASK(mask);",
                """  air56_adc_frame_aborted = false;
  air56_adc_frame_busy = complete && still_ready;
  ADC1->ISR = AIR56_ADC_PAIR_CLEAR;
  ADC2->ISR = AIR56_ADC_PAIR_CLEAR;
  __set_PRIMASK(mask);""")
    data = once(data, """  TSK_HighFrequencyTask();
  if (DWT->CYCCNT - began > AIR56_LSO_FAST_CYCLES)""",
                """  if (!air56_adc_frame_aborted) { TSK_HighFrequencyTask(); }
  const bool aborted = air56_adc_frame_aborted;
  air56_adc_frame_busy = false;
  if (!aborted && DWT->CYCCNT - began > AIR56_LSO_FAST_CYCLES)""")
    data = once(data, """    /* These flags, if still set, are from the previous timer epoch. */
    if ((status1 | status2) & AIR56_ADC_PAIR_FLAGS)
    {
        const bool stopped = AIR56_AdcPairFault(status1, status2, 2U);
        ADC1->ISR = AIR56_ADC_PAIR_CLEAR;
        ADC2->ISR = AIR56_ADC_PAIR_CLEAR;
        if (stopped) { return; }
    }""",
                """    /* A claimed frame remains live even after its JEOS flags are clear. */
    if (air56_adc_frame_busy)
    {
        air56_adc_frame_aborted = true;
        (void)AIR56_AdcPairFault(status1, status2, 2U);
        return;
    }
    /* Reject pending contexts on either converter before the SDK handler.
     * The SDK wait only checks ADC1 and has no deadline. */
    if (ADC1->JSQR || ADC2->JSQR)
    {
        (void)AIR56_AdcPairFault(status1, status2, 2U);
        return;
    }
    if ((status1 | status2) & AIR56_ADC_PAIR_FLAGS)
    {
        const bool stopped = AIR56_AdcPairFault(status1, status2, 2U);
        ADC1->ISR = AIR56_ADC_PAIR_CLEAR;
        ADC2->ISR = AIR56_ADC_PAIR_CLEAR;
        if (stopped) { return; }
    }""")
    path.write_text(data)
    for name in (base.WIRE, base.SKETCH, base.WEB):
        target=OUT/name
        data=target.read_text(encoding="utf-8")
        for old,new in zip(BASE_PAIR,PAIR):
            data=data.replace(str(old),str(new))
        target.write_text(data,encoding="utf-8")
    base.OUT=OUT
    base.build()


if __name__=="__main__":
    main()
