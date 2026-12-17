"""Record the same V sense node on both ADCs in qualified scalar PWM windows."""
from prepare_air56_adc_epoch import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_dual_v_adc")
PAIR = (2026121209, 2026121210)
PAGE = 309

RECORD = """enum { AIR56_V_PROBE_MAGIC = 0x31564D44U, AIR56_V_PROBE_PAGE = 309U };
volatile bool air56_v_probe_requested;
volatile bool air56_v_probe_frame;

typedef struct {
  uint32_t magic, start_ms, cycles, primary;
  uint16_t v_adc1, v_adc2, previous_v_adc1, previous_v_adc2, zero_adc1, zero_adc2, trigger;
  uint8_t sector, flags;
} air56_v_probe_record;
_Static_assert(sizeof(air56_v_probe_record) == 32, "one capture page");
static air56_v_probe_record air56_v_probe;

static void AIR56_RecordVProbe(const PWMC_R3_2_Handle_t *pwm, bool trip)
{
  if (!air56_v_probe_frame || !air56_lso_trace.active) { return; }
  const bool previous = air56_v_probe.magic == AIR56_V_PROBE_MAGIC;
  const bool v_first_on_adc1 = pwm->_Super.Sector == SECTOR_1 || pwm->_Super.Sector == SECTOR_6;
  air56_v_probe = (air56_v_probe_record){
    AIR56_V_PROBE_MAGIC, air56_lso_trace.start_ms, DWT->CYCCNT - air56_lso_trace.start_cycles,
    air56_trip_raw_pair,
    v_first_on_adc1 ? (uint16_t)air56_trip_raw_pair : (uint16_t)ADC1->JDR2,
    v_first_on_adc1 ? (uint16_t)ADC2->JDR2 : (uint16_t)(air56_trip_raw_pair >> 16),
    previous ? air56_v_probe.v_adc1 : 0U, previous ? air56_v_probe.v_adc2 : 0U,
    (uint16_t)pwm->PhaseBAdc1Offset, (uint16_t)pwm->PhaseBOffset, (uint16_t)TIM1->CCR4,
    pwm->_Super.Sector + 1U, (uint8_t)((previous ? 1U : 0U) | (trip ? 2U : 0U))
  };
}
"""

ROUTING = """    const uint8_t sector = pHandle->_Super.Sector;
    uint32_t first = pHandle->pParams_str->ADCConfig1[sector] | (uint32_t)pHandle->ADCTriggerEdge;
    uint32_t second = pHandle->pParams_str->ADCConfig2[sector] | (uint32_t)pHandle->ADCTriggerEdge;
    extern volatile bool air56_v_probe_requested, air56_v_probe_frame;
    const uint32_t strobe = TIMx->CCR4;
    /* After all three dead-time/settling guards, at the validated near-apex
     * strobe. The second rank finishes in 152 timer ticks plus trigger latency,
     * with at least 2*128+771 ticks before the first following compare edge. */
    air56_v_probe_frame = air56_v_probe_requested &&
        (sector == SECTOR_1 || sector == SECTOR_4 || sector == SECTOR_5 || sector == SECTOR_6) &&
        pHandle->ADCTriggerEdge == LL_ADC_INJ_TRIG_EXT_RISING &&
        strobe + AIR56_ADC_APEX_RESERVE == TIMx->ARR &&
        strobe > TIMx->CCR1 + AIR56_ADC_SETTLE_TICKS &&
        strobe > TIMx->CCR2 + AIR56_ADC_SETTLE_TICKS &&
        strobe > TIMx->CCR3 + AIR56_ADC_SETTLE_TICKS;
    if (air56_v_probe_frame)
    {
      /* Measure V on the other ADC one rank later. Never sample the same
       * physical input simultaneously on both sample-and-hold circuits. */
      const bool v_first_on_adc1 = sector == SECTOR_1 || sector == SECTOR_6;
      first |= ADC_JSQR_JL_0 | ((v_first_on_adc1 ? 1U : 7U) << ADC_JSQR_JSQ2_Pos);
      second |= ADC_JSQR_JL_0 | ((v_first_on_adc1 ? 7U : 6U) << ADC_JSQR_JSQ2_Pos);
    }
    pHandle->pParams_str->ADCDataReg1[sector]->JSQR = first;
    pHandle->pParams_str->ADCDataReg2[sector]->JSQR = second;"""


def main():
    stage_release(BASE,OUT,BASE_PAIR)
    file=OUT/base.TASKS
    data=once(file.read_text(),"#include \"air56_trip_history.inc\"","#include \"air56_trip_history.inc\"\n"+RECORD)
    data=once(data,"  air56_history.written = 0;","  air56_history.written = 0;\n  air56_v_probe.magic = 0;\n  air56_v_probe_requested = false;\n  air56_v_probe_frame = false;")
    data=once(data,"  air56_lso_trace.active = 0;\n  air56_trace_window(",
              "  air56_v_probe_requested = false;\n  air56_lso_trace.active = 0;\n  air56_trace_window(")
    # On a trip, retain the duplicate only after the original output shutdown.
    data=once(data,"  AIR56_RecordHistory(*measured,",
              "  if (air56_v_probe_frame) { AIR56_RecordVProbe(pwm, true); }\n  AIR56_RecordHistory(*measured,")
    data=once(data,"  if (air56_lso_trace.active && !air56_trip_saved) { AIR56_RecordHistory(measured,",
              "  if (air56_v_probe_frame) { AIR56_RecordVProbe(&PWM_Handle_M1, false); }\n"
              "  if (air56_lso_trace.active && !air56_trip_saved) { AIR56_RecordHistory(measured,")
    data=once(data,"    air56_scalar_bias = air56_long_scalar;",
              "    air56_v_probe_requested = air56_long_scalar && air56_vf_millihz >= 8000U;\n    air56_scalar_bias = air56_long_scalar;")
    file.write_text(data)
    driver=OUT/base.PWM_DRIVER
    data=once(driver.read_text(),"""    pHandle->pParams_str->ADCDataReg1[pHandle->_Super.Sector]->JSQR = pHandle->pParams_str->ADCConfig1[pHandle->_Super.Sector] | (uint32_t) pHandle->ADCTriggerEdge;
    pHandle->pParams_str->ADCDataReg2[pHandle->_Super.Sector]->JSQR = pHandle->pParams_str->ADCConfig2[pHandle->_Super.Sector] | (uint32_t) pHandle->ADCTriggerEdge;""",ROUTING)
    driver.write_text(data)
    for path in (base.WIRE,base.SKETCH,base.WEB):
        file=OUT/path
        data=file.read_text(encoding="utf-8")
        for old,new in zip(BASE_PAIR,PAIR):
            data=data.replace(str(old),str(new))
        if path==base.WIRE:
            data=once(data,"PAGE_NONE, PAGE_HISTORY","PAGE_NONE, PAGE_V_PROBE, PAGE_HISTORY")
            data=once(data,"    if (air56_trip_saved && number >= AIR56_HISTORY_FIRST_PAGE",
                      "    if (number == AIR56_V_PROBE_PAGE && air56_v_probe.magic == AIR56_V_PROBE_MAGIC &&\n"
                      "        air56_v_probe.start_ms == air56_lso_trace.start_ms) return PAGE_V_PROBE;\n"
                      "    if (air56_trip_saved && number >= AIR56_HISTORY_FIRST_PAGE")
            data=data.replace("AIR56_HISTORY_LAST_PAGE","AIR56_V_PROBE_PAGE")
            data=once(data,"        else if (kind == PAGE_HISTORY) {",
                      "        else if (kind == PAGE_V_PROBE) { memcpy(p + 7, &air56_v_probe, 32); }\n"
                      "        else if (kind == PAGE_HISTORY) {")
        elif path==base.SKETCH:
            data=once(once(data,"g_ma_value <= 308U",f"g_ma_value <= {PAGE}U"),"page>308U",f"page>{PAGE}U")
        else:
            data=once(data,"int(page[2]) <= 308",f"int(page[2]) <= {PAGE}")
        file.write_text(data,encoding="utf-8")
    base.OUT=OUT
    base.build()


if __name__=="__main__":
    main()
