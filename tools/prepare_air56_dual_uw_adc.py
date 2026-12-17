"""Extend the qualified injected ADC window to repeat direct U/W readings."""
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_vf_reference import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_dual_uw_adc")
PAIR = (2026121213, 2026121214)

RECORD = """enum {
  AIR56_V_PROBE_MAGIC = 0x31564D44U, AIR56_V_PROBE_PAGE = 309U,
  AIR56_UW_PROBE_MAGIC = 0x31575544U, AIR56_UW_PROBE_PAGE = 310U
};
volatile bool air56_current_probe_requested;
volatile bool air56_current_probe_frame;

typedef struct {
  uint32_t magic, start_ms, cycles, primary;
  uint16_t adc1, adc2, previous_adc1, previous_adc2, zero_adc1, zero_adc2, trigger;
  uint8_t sector, flags;
} air56_current_probe_record;
_Static_assert(sizeof(air56_current_probe_record) == 32, "one capture page");
static air56_current_probe_record air56_v_probe, air56_uw_probe;

static void AIR56_RecordCurrentProbe(const PWMC_R3_2_Handle_t *pwm, bool trip)
{
  if (!air56_current_probe_frame || !air56_lso_trace.active) { return; }
  const uint8_t sector = pwm->_Super.Sector;
  const bool repeat_uw = sector == SECTOR_2 || sector == SECTOR_3;
  const bool v_first_on_adc1 = sector == SECTOR_1 || sector == SECTOR_6;
  air56_current_probe_record *record = repeat_uw ? &air56_uw_probe : &air56_v_probe;
  const uint32_t magic = repeat_uw ? AIR56_UW_PROBE_MAGIC : AIR56_V_PROBE_MAGIC;
  const bool previous = record->magic == magic;
  const uint16_t adc1 = v_first_on_adc1 ? (uint16_t)air56_trip_raw_pair : (uint16_t)ADC1->JDR2;
  const uint16_t adc2 = (repeat_uw || v_first_on_adc1) ? (uint16_t)ADC2->JDR2 : (uint16_t)(air56_trip_raw_pair >> 16);
  *record = (air56_current_probe_record){
    magic, air56_lso_trace.start_ms, DWT->CYCCNT - air56_lso_trace.start_cycles,
    air56_trip_raw_pair, adc1, adc2,
    previous ? record->adc1 : 0U, previous ? record->adc2 : 0U,
    (uint16_t)(repeat_uw ? pwm->PhaseAOffset : pwm->PhaseBAdc1Offset),
    (uint16_t)(repeat_uw ? pwm->PhaseCOffset : pwm->PhaseBOffset), (uint16_t)TIM1->CCR4,
    sector + 1U, (uint8_t)((previous ? 1U : 0U) | (trip ? 2U : 0U))
  };
}
"""

RANK_2 = """      const bool repeat_uw = sector == SECTOR_2 || sector == SECTOR_3;
      const bool v_first_on_adc1 = sector == SECTOR_1 || sector == SECTOR_6;
      /* Repeat U/W on separate ADCs, or read V on the other ADC one rank later. */
      const uint32_t rank2_adc1 = (repeat_uw || v_first_on_adc1) ? 1U : 7U;
      const uint32_t rank2_adc2 = v_first_on_adc1 ? 7U : 6U;
      first |= ADC_JSQR_JL_0 | (rank2_adc1 << ADC_JSQR_JSQ2_Pos);
      second |= ADC_JSQR_JL_0 | (rank2_adc2 << ADC_JSQR_JSQ2_Pos);"""


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    tasks = OUT / base.TASKS
    data = tasks.read_text()
    start = data.index("enum { AIR56_V_PROBE_MAGIC")
    end = data.index("/* Published only after PWM is disabled", start)
    data = data[:start] + RECORD + "\n" + data[end:]
    data = once(data, "  air56_v_probe.magic = 0;", "  air56_v_probe.magic = 0;\n  air56_uw_probe.magic = 0;")
    data = data.replace("AIR56_RecordVProbe", "AIR56_RecordCurrentProbe").replace("air56_v_probe_requested", "air56_current_probe_requested").replace("air56_v_probe_frame", "air56_current_probe_frame")
    tasks.write_text(data)

    driver = OUT / base.PWM_DRIVER
    data = driver.read_text().replace("air56_v_probe_requested", "air56_current_probe_requested").replace("air56_v_probe_frame", "air56_current_probe_frame")
    data = once(data, "        (sector == SECTOR_1 || sector == SECTOR_4 || sector == SECTOR_5 || sector == SECTOR_6) &&\n", "")
    start = data.index("      /* Measure V on the other ADC")
    boundary = "    }\n    pHandle->pParams_str->ADCDataReg1[sector]->JSQR"
    end = data.index(boundary, start)
    driver.write_text(data[:start] + RANK_2 + "\n" + data[end:])

    for path in (base.WIRE, base.SKETCH, base.WEB):
        destination = OUT / path
        data = destination.read_text(encoding="utf-8")
        for old_build, new_build in zip(BASE_PAIR, PAIR):
            data = data.replace(str(old_build), str(new_build))
        if path == base.WIRE:
            data = once(data, "PAGE_NONE, PAGE_V_PROBE,", "PAGE_NONE, PAGE_V_PROBE, PAGE_UW_PROBE,")
            data = once(data, "    if (number == AIR56_V_PROBE_PAGE",
                        "    if (number == AIR56_UW_PROBE_PAGE && air56_uw_probe.magic == AIR56_UW_PROBE_MAGIC &&\n"
                        "        air56_uw_probe.start_ms == air56_lso_trace.start_ms) return PAGE_UW_PROBE;\n"
                        "    if (number == AIR56_V_PROBE_PAGE")
            data = once(data, "        else if (kind == PAGE_V_PROBE)",
                        "        else if (kind == PAGE_UW_PROBE) { memcpy(p + 7, &air56_uw_probe, 32); }\n"
                        "        else if (kind == PAGE_V_PROBE)")
            data = once(data, "i <= AIR56_V_PROBE_PAGE;", "i <= AIR56_UW_PROBE_PAGE;")
            data = once(data, "i <= AIR56_V_PROBE_PAGE - 257U;", "i <= AIR56_UW_PROBE_PAGE - 257U;")
            data = once(data, "page_index <= AIR56_V_PROBE_PAGE", "page_index <= AIR56_UW_PROBE_PAGE")
        elif path == base.SKETCH:
            data = once(once(data, "g_ma_value <= 309U", "g_ma_value <= 310U"), "page>309U", "page>310U")
        else:
            data = once(data, "int(page[2]) <= 309", "int(page[2]) <= 310")
        destination.write_text(data, encoding="utf-8")
    assert base.digest(BASE / "Inc/air56_st_lso_limits.h") == base.digest(OUT / "Inc/air56_st_lso_limits.h")
    base.OUT = OUT
    base.build()


if __name__ == "__main__":
    main()
