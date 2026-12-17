"""Build a V/f capture with SD, Break and both ADC ranks on the TIM2 clock."""
import shutil

from prepare_air56_off_dwt_schedule import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_break_adc_timeline")
PAIR = (2026121219, 2026121220)


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    shutil.copyfile(base.ROOT / "tools/air56_break_adc_timeline.inc", OUT / "Inc/air56_break_adc_timeline.inc")
    tasks = OUT / base.TASKS
    data = tasks.read_text()
    data = once(data, "/* Published only after PWM is disabled; CLEAR leaves this record intact. */",
                '#include "air56_break_adc_timeline.inc"\n\n'
                '/* Published only after PWM is disabled; CLEAR leaves this record intact. */')
    data = once(data, "  if (air56_current_probe_frame) { AIR56_RecordCurrentProbe(pwm, true); }",
                "  AIR56_TimelineRecordAdc(pwm->_Super.Sector, true);\n"
                "  if (air56_current_probe_frame) { AIR56_RecordCurrentProbe(pwm, true); }")
    data = once(data, "  if (air56_current_probe_frame) { AIR56_RecordCurrentProbe(&PWM_Handle_M1, false); }",
                "  AIR56_TimelineRecordAdc(PWM_Handle_M1._Super.Sector, false);\n"
                "  if (air56_current_probe_frame) { AIR56_RecordCurrentProbe(&PWM_Handle_M1, false); }")
    data = once(data, "  air56_lso_trace.magic = AIR56_TRACE_MAGIC;\n  __DMB();",
                "  air56_lso_trace.magic = AIR56_TRACE_MAGIC;\n  AIR56_TimelineBegin(now);\n  __DMB();")
    tasks.write_text(data)

    irq = OUT / "Src/stm32g4xx_mc_it.c"
    data = once(irq.read_text(), "void TIMx_BRK_M1_IRQHandler(void);",
                "void TIMx_BRK_M1_IRQHandler(void);\nextern void AIR56_TimelineObserveBreak(uint32_t sr);")
    irq.write_text(once(data, "    LL_TIM_ClearFlag_BRK(TIM1);",
                        "    AIR56_TimelineObserveBreak(TIM1->SR);\n    LL_TIM_ClearFlag_BRK(TIM1);"))

    for path in (base.WIRE, base.SKETCH, base.WEB):
        destination = OUT / path
        data = destination.read_text(encoding="utf-8")
        for old_build, new_build in zip(BASE_PAIR, PAIR):
            data = data.replace(str(old_build), str(new_build))
        if path == base.WIRE:
            data = once(data, "PAGE_NONE, PAGE_V_PROBE,",
                        "PAGE_NONE, PAGE_TL_EVENT, PAGE_TL_LAST, PAGE_TL_PREVIOUS, PAGE_V_PROBE,")
            data = once(data, "    if (number == AIR56_UW_PROBE_PAGE",
                        "    if (air56_timeline_event_page.magic == AIR56_TIMELINE_EVENT_MAGIC &&\n"
                        "        air56_timeline_event_page.epoch == air56_lso_trace.start_ms) {\n"
                        "        if (number == AIR56_TIMELINE_EVENT) return PAGE_TL_EVENT;\n"
                        "        if (number == AIR56_TIMELINE_LAST && air56_timeline_last.magic) return PAGE_TL_LAST;\n"
                        "        if (number == AIR56_TIMELINE_PREVIOUS && air56_timeline_previous.magic) return PAGE_TL_PREVIOUS;\n"
                        "    }\n"
                        "    if (number == AIR56_UW_PROBE_PAGE")
            data = once(data, "        else if (kind == PAGE_UW_PROBE)",
                        "        else if (kind == PAGE_TL_EVENT) { memcpy(p + 7, &air56_timeline_event_page, 32); }\n"
                        "        else if (kind == PAGE_TL_LAST) { memcpy(p + 7, &air56_timeline_last, 32); }\n"
                        "        else if (kind == PAGE_TL_PREVIOUS) { memcpy(p + 7, &air56_timeline_previous, 32); }\n"
                        "        else if (kind == PAGE_UW_PROBE)")
            data = once(data, "i <= AIR56_UW_PROBE_PAGE;", "i <= AIR56_TIMELINE_PREVIOUS;")
            data = once(data, "i <= AIR56_UW_PROBE_PAGE - 257U;", "i <= AIR56_TIMELINE_PREVIOUS - 257U;")
            data = once(data, "page_index <= AIR56_UW_PROBE_PAGE", "page_index <= AIR56_TIMELINE_PREVIOUS")
            data = once(data, "static bool air56_all_pages_exported(void)\n{",
                        "static bool air56_all_pages_exported(void)\n{\n    if (air56_timeline_armed) return false;")
            data = once(data, "air56_lso_trace.reason && (air56_page == 290U || kind != PAGE_NONE)",
                        "!air56_timeline_armed && air56_lso_trace.reason && (air56_page == 290U || kind != PAGE_NONE)")
            data = once(data, "static void AIR56_UnoService(void)\n{\n    const uint32_t now = HAL_GetTick();",
                        "static void AIR56_UnoService(void)\n{\n    const uint32_t now = HAL_GetTick();\n"
                        "    AIR56_TimelineFinalize(now);")
        elif path == base.SKETCH:
            data = once(once(data, "g_ma_value <= 310U", "g_ma_value <= 313U"), "page>310U", "page>313U")
        else:
            data = once(data, "int(page[2]) <= 310", "int(page[2]) <= 313")
        destination.write_text(data, encoding="utf-8")
    assert base.digest(BASE / "Inc/air56_st_lso_limits.h") == base.digest(OUT / "Inc/air56_st_lso_limits.h")
    base.OUT = OUT
    base.build()


if __name__ == "__main__":
    main()
