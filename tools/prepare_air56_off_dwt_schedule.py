"""Fit the unmasked OFF test into SysTick gaps without relaxing its deadline."""
from prepare_air56_off_dwt_irq import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_off_dwt_schedule")
PAIR = (2026121217, 2026121218)


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    tasks = OUT / base.TASKS
    data = tasks.read_text()
    data = once(data, "enum { AIR56_DWT_CASES = 64, AIR56_DWT_ITERATIONS = 8 };",
                """enum { AIR56_DWT_CASES = 64, AIR56_DWT_ITERATIONS = 8,
       AIR56_DWT_SYSTICK_RESERVE = 26000U };""")
    data = once(data, "static __attribute__((noinline)) void AIR56_OffDwtCase(uint32_t index);",
                "static __attribute__((noinline)) void AIR56_OffDwtIteration(uint32_t index, uint32_t j);")
    data = once(data, "  static uint32_t last_ms;\n  const uint32_t index = air56_off_dwt.cases_done;",
                "  static uint32_t last_ms, iteration;\n  const uint32_t index = air56_off_dwt.cases_done;")
    data = once(data, "  if (now == last_ms ||\n",
                """  /* One iteration fits in the observed foreground gap. Any arrival of
   * an interrupt is still counted in wall-clock time; IRQs remain enabled. */
  if (now == last_ms || SysTick->VAL < AIR56_DWT_SYSTICK_RESERVE ||
      (SCB->ICSR & SCB_ICSR_PENDSTSET_Msk) != 0U ||
""")
    data = once(data, "  AIR56_OffDwtCase(index);",
                """  AIR56_OffDwtIteration(index, iteration);
  if (++iteration == AIR56_DWT_ITERATIONS) { iteration = 0U; }""")
    data = once(data, "static void AIR56_OffDwtCase(uint32_t index)",
                "static void AIR56_OffDwtIteration(uint32_t index, uint32_t j)")
    start = data.index("static void AIR56_OffDwtIteration(uint32_t index, uint32_t j)\n{")
    end = data.index("\n\n\n/**", start)
    body = data[start:end]
    body = once(body, "  foc = (FOCVars_t){0};",
                """  static air56_dwt_irq_case irq_case;
  static uint32_t worst, worst_lso;
  static uint16_t code;
  if (j == 0U)
  {
    irq_case = (air56_dwt_irq_case){ .index = index };
    worst = worst_lso = 0U;
    code = MC_NO_FAULTS;
    foc = (FOCVars_t){0};""")
    init_start = body.index("  id = *pPIDId")
    init_end = body.index("  const int32_t a =", init_start)
    body = body[:init_start] + "".join("  " + line for line in body[init_start:init_end].splitlines(keepends=True)) + "  }\n" + body[init_end:]
    first = body.index("  air56_dwt_irq_case irq_case =", body.index("  const int32_t c ="))
    begin = body.index("    const uint8_t sector =", first)
    tail = "  }\n  if (!worst || worst > AIR56_LSO_FAST_CYCLES || code != MC_NO_FAULTS)"
    finish = body.index(tail, begin)
    loop = "".join(line[2:] if line.startswith("  ") else line
                   for line in body[begin:finish].splitlines(keepends=True))
    body = (body[:first] + loop + "  if (j + 1U != AIR56_DWT_ITERATIONS) { return; }\n" +
            body[finish + len("  }\n"):])
    tasks.write_text(data[:start] + body + data[end:])

    for path in (base.WIRE, base.SKETCH, base.WEB):
        destination = OUT / path
        data = destination.read_text(encoding="utf-8")
        for old_build, new_build in zip(BASE_PAIR, PAIR):
            data = data.replace(str(old_build), str(new_build))
        destination.write_text(data, encoding="utf-8")
    assert base.digest(BASE / "Inc/air56_st_lso_limits.h") == base.digest(OUT / "Inc/air56_st_lso_limits.h")
    base.OUT = OUT
    base.build()


if __name__ == "__main__":
    main()
