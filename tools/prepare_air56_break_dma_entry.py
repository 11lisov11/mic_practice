"""Extend the first Break capture with EXTI6 and DMA1 Channel 3 state."""
from prepare_air56_break_adc_timeline import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_break_dma_entry")
PAIR = (2026121221, 2026121222)
TIMELINE = "Inc/air56_break_adc_timeline.inc"

RECORD = """typedef struct {
  uint32_t magic, epoch, begin, end, exti_before, exti_after, dma_remaining, dma_isr;
} air56_break_entry;

_Static_assert(sizeof(air56_break_entry) == 32, "capture page");
static air56_break_entry air56_timeline_break_entry;
"""

SNAPSHOT = """  /* Sample only. The TIM1 hardware has already disabled its outputs.
   * Bracket ISR status with two reads to expose a transition during the snapshot. */
  const uint32_t exti_before = EXTI->PR1 & GPIO_PIN_6;
  const uint32_t remaining_before = DMA1_Channel3->CNDTR & UINT16_MAX;
  const uint32_t dma_isr = DMA1->ISR;
  const uint32_t remaining_after = DMA1_Channel3->CNDTR & UINT16_MAX;
  const uint32_t exti_after = EXTI->PR1 & GPIO_PIN_6;
  const uint32_t end = TIM2->CNT;
  air56_timeline_break_entry = (air56_break_entry){
    AIR56_BREAK_ENTRY_MAGIC, air56_timeline_event_page.epoch, air56_timeline_break_irq, end,
    exti_before, exti_after, remaining_before | (remaining_after << 16), dma_isr
  };
"""


def build_staged():
    timeline = OUT / TIMELINE
    data = timeline.read_text()
    data = once(data, "  AIR56_TIMELINE_EVENT_MAGIC = ",
                "  AIR56_BREAK_ENTRY_PAGE = 314U, AIR56_BREAK_ENTRY_MAGIC = 0x31454244U,\n"
                "  AIR56_TIMELINE_EVENT_MAGIC = ")
    data = once(data, "static volatile bool air56_timeline_armed;", RECORD + "static volatile bool air56_timeline_armed;")
    data = once(data, "  air56_timeline_break_seen = false;",
                "  air56_timeline_break_entry.magic = 0U;\n  air56_timeline_break_seen = false;")
    data = once(data, "  __DMB();\n  air56_timeline_break_seen = true;",
                SNAPSHOT + "  __DMB();\n  air56_timeline_break_seen = true;")
    timeline.write_text(data)

    for path in (base.WIRE, base.SKETCH, base.WEB):
        destination = OUT / path
        data = destination.read_text(encoding="utf-8")
        for old_build, new_build in zip(BASE_PAIR, PAIR):
            data = data.replace(str(old_build), str(new_build))
        if path == base.WIRE:
            data = once(data, "PAGE_TL_PREVIOUS, PAGE_V_PROBE,", "PAGE_TL_PREVIOUS, PAGE_TL_BREAK_ENTRY, PAGE_V_PROBE,")
            data = once(data, "        if (number == AIR56_TIMELINE_EVENT) return PAGE_TL_EVENT;",
                        "        if (number == AIR56_TIMELINE_EVENT) return PAGE_TL_EVENT;\n"
                        "        if (number == AIR56_BREAK_ENTRY_PAGE &&\n"
                        "            air56_timeline_break_entry.magic == AIR56_BREAK_ENTRY_MAGIC &&\n"
                        "            air56_timeline_break_entry.epoch == air56_lso_trace.start_ms) return PAGE_TL_BREAK_ENTRY;")
            data = once(data, "        else if (kind == PAGE_TL_LAST)",
                        "        else if (kind == PAGE_TL_BREAK_ENTRY) { memcpy(p + 7, &air56_timeline_break_entry, 32); }\n"
                        "        else if (kind == PAGE_TL_LAST)")
            data = once(data, "i <= AIR56_TIMELINE_PREVIOUS;", "i <= AIR56_BREAK_ENTRY_PAGE;")
            data = once(data, "i <= AIR56_TIMELINE_PREVIOUS - 257U;", "i <= AIR56_BREAK_ENTRY_PAGE - 257U;")
            data = once(data, "page_index <= AIR56_TIMELINE_PREVIOUS", "page_index <= AIR56_BREAK_ENTRY_PAGE")
        elif path == base.SKETCH:
            data = once(once(data, "g_ma_value <= 313U", "g_ma_value <= 314U"), "page>313U", "page>314U")
        else:
            data = once(data, "int(page[2]) <= 313", "int(page[2]) <= 314")
        destination.write_text(data, encoding="utf-8")
    for path in (base.TASKS, "Inc/air56_st_lso_limits.h", "Src/main.c", "Src/stm32g4xx_mc_it.c"):
        assert base.digest(BASE / path) == base.digest(OUT / path), path
    base.OUT = OUT
    base.build()


if __name__ == "__main__":
    stage_release(BASE, OUT, BASE_PAIR)
    build_staged()
