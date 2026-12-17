"""Use direct U sampling in the high-frequency portion of the scalar ramp when safe."""
from prepare_air56_regular_adc_slot import OUT as BASE, PAIR as BASE_PAIR, stage_release
import prepare_air56_scalar_ramp50 as base
from prepare_air56_vf_shadow import once

OUT = BASE.with_name("air56_direct_u")
PAIR = (2026121205, 2026121206)


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    tasks = OUT/base.TASKS
    source = once(tasks.read_text(), "    air56_scalar_bias = air56_long_scalar;",
                  """    /* Compare direct U with the original V/W path at the same strobe.
     * The PWM driver accepts U/V only if both shunts retain their full aperture. */
    PWM_Handle_M1.StartPairRequest = air56_long_scalar && air56_vf_millihz >= 10000U ? 1U : 0U;
    air56_scalar_bias = air56_long_scalar;""")
    source = once(source, "    air56_scalar_bias = (index & 1U) != 0U;",
                  """    air56_scalar_bias = (index & 1U) != 0U;
    pwm.StartPairRequest = air56_scalar_bias ? 1U : 0U;""")
    tasks.write_text(source)
    for name in (base.WIRE, base.SKETCH, base.WEB):
        target = OUT/name
        data = target.read_text(encoding="utf-8")
        for old,new in zip(BASE_PAIR,PAIR):
            data=data.replace(str(old),str(new))
        target.write_text(data,encoding="utf-8")
    base.OUT=OUT
    base.build()


if __name__ == "__main__":
    main()
