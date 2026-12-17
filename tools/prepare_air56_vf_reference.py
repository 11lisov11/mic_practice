"""Use the verified scalar voltage curve and ADC aperture with the current safety interlocks."""
from prepare_air56_dual_v_adc import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_scalar_ramp50 import ROOT, digest
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_vf_reference_release")
PAIR = (2026121211, 2026121212)
REFERENCE = ROOT / "artifacts/live_bench_20261024/current_adc_apex_fix_r1"

PROFILE = """  if (bus >= 250.0f && bus <= 350.0f) {
    float peak = air56_vf_millihz * (AIR56_VF_PHASE_PEAK_V / 5000.0f);
    if (air56_long_scalar) {
      /* Voltage curve of the verified 2509/2510 ACIM_VF run.
       * Keep the current modulation cap and safety/voltage normalization. */
      const float hz = air56_vf_millihz * 0.001f;
      const float slope = 6.28318530718f * 0.5717009f;
      peak = slope * hz;
      if (hz < 10.0f) {
        const float x = hz * 0.1f;
        const float tail = 1.0f - x;
        peak += 8.0f * (20.0f - 5.0f * slope) * x * tail * tail;
      }
    }
    const float counts = peak * (1.7320508076f * 32767.0f) / bus;
    voltage = (int16_t)(counts < AIR56_VF50_MAX_MODULATION ? counts : AIR56_VF50_MAX_MODULATION);
  }
"""


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    tasks = OUT / base.TASKS
    data = tasks.read_text()
    start = data.index("  if (bus >= 250.0f && bus <= 350.0f)", data.index("static void AIR56_VfRamp"))
    end = data.index("  const uint32_t mask = __get_PRIMASK();", start)
    data = data[:start] + PROFILE + data[end:]
    data = once(data, "air56_v_probe_requested = air56_long_scalar && air56_vf_millihz >= 8000U;",
                "air56_v_probe_requested = air56_long_scalar;")
    tasks.write_text(data)

    adc = OUT / "Src/main.c"
    text = adc.read_text()
    old = "sConfigInjected.InjectedSamplingTime = ADC_SAMPLETIME_6CYCLES_5;"
    assert text.count(old) == 2
    adc.write_text(text.replace(old, "sConfigInjected.InjectedSamplingTime = ADC_SAMPLETIME_24CYCLES_5;"))

    pwm = OUT / base.PWM_DRIVER
    text = once(pwm.read_text(), "AIR56_ADC_ACQUIRE_TICKS = 112U", "AIR56_ADC_ACQUIRE_TICKS = 184U")
    text = once(text, "The second rank finishes in 152 timer ticks plus trigger latency,",
                "The two ranks finish in 296 timer ticks plus trigger latency,")
    pwm.write_text(text)

    for path in (base.WIRE, base.SKETCH, base.WEB):
        destination = OUT / path
        text = destination.read_text(encoding="utf-8")
        for old_build, new_build in zip(BASE_PAIR, PAIR):
            text = text.replace(str(old_build), str(new_build))
        destination.write_text(text, encoding="utf-8")
    assert digest(BASE / "Inc/air56_st_lso_limits.h") == digest(OUT / "Inc/air56_st_lso_limits.h")
    base.OUT = OUT
    base.build()


if __name__ == "__main__":
    main()
