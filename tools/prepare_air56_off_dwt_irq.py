"""Attribute OFF-test timing overruns while keeping the complete elapsed-time gate."""
from prepare_air56_dual_uw_adc import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_off_dwt_irq")
PAIR = (2026121215, 2026121216)
HEADER = """#ifndef AIR56_OFF_DWT_IRQ_H
#define AIR56_OFF_DWT_IRQ_H

#include <stdbool.h>
#include <stdint.h>

extern volatile bool air56_dwt_irq_active;
extern volatile uint32_t air56_dwt_systick_cycles;
extern volatile uint32_t air56_dwt_scheduler_cycles;
extern volatile uint32_t air56_dwt_safety_cycles;

#endif
"""

PROFILER = """/* Attribution is sampled during the synthetic OFF cases only. The original
 * deadline uses full wall-clock cycles, including any interrupt work. */
volatile bool air56_dwt_irq_active;
volatile uint32_t air56_dwt_systick_cycles, air56_dwt_scheduler_cycles, air56_dwt_safety_cycles;
typedef struct {
  uint32_t index, iteration, path, total, systick, scheduler, safety;
} air56_dwt_irq_case;
enum { AIR56_DWT_IRQ_CAPACITY = 8U };
static volatile struct {
  uint32_t magic, written, omitted;
  air56_dwt_irq_case rows[AIR56_DWT_IRQ_CAPACITY];
} air56_off_irq_trace = { .magic = 0x31514944U };

static inline uint32_t AIR56_DwtProbeStart(void)
{
  air56_dwt_systick_cycles = 0U;
  air56_dwt_scheduler_cycles = 0U;
  air56_dwt_safety_cycles = 0U;
  air56_dwt_irq_active = true;
  return DWT->CYCCNT;
}

static __attribute__((noinline)) void AIR56_DwtProbeEnd(air56_dwt_irq_case *worst,
    uint32_t total, uint32_t iteration, uint32_t path)
{
  air56_dwt_irq_active = false;
  if (total > worst->total)
  {
    worst->iteration = iteration;
    worst->path = path;
    worst->total = total;
    worst->systick = air56_dwt_systick_cycles;
    worst->scheduler = air56_dwt_scheduler_cycles;
    worst->safety = air56_dwt_safety_cycles;
  }
}

"""


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    (OUT / "Inc/air56_off_dwt_irq.h").write_text(HEADER)
    tasks = OUT / base.TASKS
    data = once(tasks.read_text(), "/* USER CODE BEGIN Includes */",
                '#include "air56_off_dwt_irq.h"\n/* USER CODE BEGIN Includes */')
    old = """    /* ** Medium Frequency Tasks ** */
    MC_Scheduler();

    /* Safety task is run after Medium Frequency task so that
     * it can overcome actions they initiated if needed. */
    TSK_SafetyTask();"""
    data = once(data, old, """    const bool profiling = air56_dwt_irq_active;
    const uint32_t before_scheduler = profiling ? DWT->CYCCNT : 0U;
    MC_Scheduler();
    const uint32_t before_safety = profiling ? DWT->CYCCNT : 0U;
    /* The safety task must be able to override medium-frequency actions. */
    TSK_SafetyTask();
    if (profiling)
    {
      air56_dwt_scheduler_cycles += before_safety - before_scheduler;
      air56_dwt_safety_cycles += DWT->CYCCNT - before_safety;
    }""")
    data = once(data, "enum { AIR56_DWT_CASES = 64,", PROFILER + "enum { AIR56_DWT_CASES = 64,")
    start = data.index("static void AIR56_OffDwtCase(uint32_t index)\n{")
    end = data.index("  air56_off_dwt.cases_done = index + 1U;", start)
    body = data[start:end]
    body = once(body, "  uint32_t worst = 0, worst_lso = 0;",
                "  air56_dwt_irq_case irq_case = { .index = index };\n  uint32_t worst = 0, worst_lso = 0;")
    for path, begin, cycles in ((1, "begin", "cycles"), (2, "vf_begin", "vf_cycles"),
                                (3, "start_begin", "start_cycles")):
        body = once(body, f"const uint32_t {begin} = DWT->CYCCNT;",
                    f"const uint32_t {begin} = AIR56_DwtProbeStart();")
        line = f"    const uint32_t {cycles} = DWT->CYCCNT - {begin};"
        body = once(body, line, line + f"\n    AIR56_DwtProbeEnd(&irq_case, {cycles}, j, {path}U);")
    body = once(body, "  air56_off_dwt.cycles[index] = worst;",
                """  if (worst > AIR56_LSO_FAST_CYCLES)
  {
    const uint32_t slot = air56_off_irq_trace.written;
    if (slot < AIR56_DWT_IRQ_CAPACITY)
    {
      air56_off_irq_trace.rows[slot] = irq_case;
      air56_off_irq_trace.written = slot + 1U;
    }
    else { ++air56_off_irq_trace.omitted; }
  }
  air56_off_dwt.cycles[index] = worst;""")
    tasks.write_text(data[:start] + body + data[end:])

    it = OUT / "Src/stm32g4xx_mc_it.c"
    data = once(it.read_text(), "/* USER CODE BEGIN Includes */",
                '#include "air56_off_dwt_irq.h"\n/* USER CODE BEGIN Includes */')
    data = once(data, "void SysTick_Handler(void)\n{",
                """void SysTick_Handler(void)
{
  const bool profiling = air56_dwt_irq_active;
  const uint32_t entered = profiling ? DWT->CYCCNT : 0U;""")
    data = once(data, "  /* USER CODE BEGIN SysTick_IRQn 2 */",
                """  if (profiling) { air56_dwt_systick_cycles += DWT->CYCCNT - entered; }
  /* USER CODE BEGIN SysTick_IRQn 2 */""")
    it.write_text(data)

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
