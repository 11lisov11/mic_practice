"""Prepare four physical ADC zeroes and synchronized startup evidence for AIR56."""
import json
import shutil
from hashlib import sha256
from pathlib import Path

from prepare_air56_foc_start_window import NEW as OLD, OUT as BASE, ROOT
from prepare_air56_vf_comparison import replace

OUT = BASE.with_name("air56_adc_zero")
NEW = (2026112333, 2026112334)
DRIVER = Path("MCSDK_v6.4.2-Full/MotorControl/MCSDK/MCLib/G4xx")
FOC_RUN = BASE.parent / "foc_2332_5hz_20261127_181726_030873"
VF_RUN = BASE.parent / "vf_2328_5hz_20261127_134054_780844"


def change_driver(s):
    s = replace(s, "    pHandle->PhaseAOffset = 0U;", """    pHdl->offsetCalibStatus = false;
    pHandle->PhaseBAdc1Offset = 0U;
    pHandle->PhaseAOffset = 0U;""")
    s = replace(s, "    /* Offset calibration for C phase */", """    const bool complete_ab = pHandle->PolarizationCounter == NB_CONVERSIONS;
    /* Offset calibration for C phase */""")
    s = replace(s, "      /* Phase C is read from SECTOR_1, second value */", """      /* PC1/V is simultaneously sampled by ADC1 in this sector. */
      pHandle->PhaseBAdc1Offset += pHandle->pParams_str->ADCDataReg1[SECTOR_1]->JDR1;
      /* Phase C is read from SECTOR_1, second value */""")
    s = replace(s, "    pHandle->_Super.offsetCalibStatus = true;", """    pHandle->PhaseBAdc1Offset /= NB_CONVERSIONS;
    pHandle->_Super.offsetCalibStatus = complete_ab &&
        pHandle->PolarizationCounter == NB_CONVERSIONS && !pHandle->_Super.SWerror;""")
    # Preserve the legacy three-channel offset API. The bench always recalibrates
    # before drive, including when the generic API has restored old coefficients.
    s = replace(s, "    pHandle->PhaseCOffset = (uint32_t)offsets->phaseCOffset;",
                "    pHandle->PhaseCOffset = (uint32_t)offsets->phaseCOffset;\n"
                "    pHandle->PhaseBAdc1Offset = pHandle->PhaseBOffset;")
    for old in ("(pHandle->PhaseBOffset) - (int32_t)(ADCDataReg1)",
                "pHandle->PhaseBOffset) - ((int32_t)ADCDataReg1)"):
        assert old in s
        s = s.replace(old, old.replace("PhaseBOffset", "PhaseBAdc1Offset"))
    return replace(s, "      pHdl->Sector = sectors[plan.pair];", """      uint8_t pair = plan.pair;
      extern volatile bool air56_check_vw;
      if (air56_check_vw)
      {
        air56_check_vw = false;
        if (pair == 0U && mic_current_window_safe(2U, pHdl->CntPhA, pHdl->CntPhB, pHdl->CntPhC,
                plan.trigger, AIR56_ADC_SETTLE_TICKS, AIR56_ADC_ACQUIRE_TICKS))
        {
          pair = 2U; /* One V/W conversion at the same legal trigger and duties. */
        }
      }
      pHdl->Sector = sectors[pair];""")


CHECK_CAL = "if (!AIR56_OffsetsReady()) { break; }"

SNAPSHOT = """
typedef struct {
  uint32_t magic, start_ms, raw;
  uint16_t ccr[4], zero[2], ccer, bdtr;
  uint8_t sector, present;
  int16_t vd;
} air56_axis_sample;
_Static_assert(sizeof(air56_axis_sample) == 32, "one startup page");
static air56_axis_sample air56_axis[3];
static uint32_t air56_plateau_index;
volatile bool air56_check_vw;

/* Read the completed sample and its programmed compares before publishing the
 * next voltage. These registers describe timer commands, not terminal voltages. */
static inline void AIR56_RecordAxis(air56_axis_sample *row, const PWMC_R3_2_Handle_t *pwm,
                                    uint32_t raw, int16_t vd)
{
  const TIM_TypeDef *timer = pwm->pParams_str->TIMx;
  const uint8_t sector = pwm->_Super.Sector;
  row->raw = raw;
  row->ccr[0] = timer->CCR1; row->ccr[1] = timer->CCR2;
  row->ccr[2] = timer->CCR3; row->ccr[3] = timer->CCR4;
  row->ccer = timer->CCER; row->bdtr = timer->BDTR;
  row->zero[0] = (sector == SECTOR_1 || sector == SECTOR_6) ? pwm->PhaseBAdc1Offset : pwm->PhaseAOffset;
  row->zero[1] = (sector == SECTOR_4 || sector == SECTOR_5) ? pwm->PhaseBOffset : pwm->PhaseCOffset;
  row->vd = vd;
  row->sector = sector + 1U;
  row->present = 1U;
}
"""


def change_tasks(s):
    # These two paths both invoke the actual polarization callback before enabling low sides.
    old = "R3_2_TurnOnLowSides(pwmcHandle[M1],M1_CHARGE_BOOT_CAP_DUTY_CYCLES);"
    assert s.count(old) == 2
    s = "\n".join(line.replace(old, CHECK_CAL + "\n" + line) if old in line else line
                  for line in s.split("\n"))
    s = replace(s, "__weak void TSK_MediumFrequencyTaskM1(void)\n{", """static bool AIR56_OffsetsReady(void)
{
  if (pwmcHandle[M1]->offsetCalibStatus) { return true; }
  LL_TIM_DisableAllOutputs(TIM1);
  MCI_FaultProcessing(&Mci[M1], MC_SW_ERROR, 0U);
  Mci[M1].DirectCommand = MCI_NO_COMMAND;
  air56_run_started = false;
  if (air56_lso_trace.active)
  {
    if (!air56_lso_trace.first_fault) { air56_lso_trace.first_fault = MC_SW_ERROR; }
    air56_capture_finish(AIR56_END_FAULT, HAL_GetTick());
  }
  return false;
}

__weak void TSK_MediumFrequencyTaskM1(void)
{""")
    s = replace(s, "static void air56_capture_begin(uint32_t now)", SNAPSHOT + "\nstatic void air56_capture_begin(uint32_t now)")
    s = replace(s, "  air56_lso_trace.start_ms = now;", """  air56_axis[0] = (air56_axis_sample){ .magic = 0x31535841U, .start_ms = now };
  air56_axis[1] = air56_axis[0];
  air56_axis[2] = air56_axis[0];
  air56_check_vw = false;
  air56_lso_trace.start_ms = now;""")
    s = replace(s, "  const alphabeta_t applied = AIR56_CurrentVoltage(measured, angle,", """  if (magnetizing && air56_lso_trace.active)
  {
    const int16_t previous_vd = FOCVars[M1].Vqd.d;
    if (!air56_axis[0].present && previous_vd == 0)
    {
      AIR56_RecordAxis(&air56_axis[0], &PWM_Handle_M1, air56_trip_raw_pair, previous_vd);
    }
    if (!air56_axis[1].present && previous_vd >= AIR56_FLUX_VOLTAGE_COUNTS(AIR56_NO_RESPONSE_V) &&
        air56_step_window.no_response_cap_checks >= 2U)
    {
      AIR56_RecordAxis(&air56_axis[1], &PWM_Handle_M1, air56_trip_raw_pair, previous_vd);
      air56_plateau_index = air56_lso_trace.injected_samples;
      air56_check_vw = air56_axis[1].sector == SECTOR_5 + 1U;
    }
    else if (air56_axis[1].present && !air56_axis[2].present &&
             air56_lso_trace.injected_samples - air56_plateau_index == 1U &&
             PWM_Handle_M1._Super.Sector == SECTOR_1)
    {
      AIR56_RecordAxis(&air56_axis[2], &PWM_Handle_M1, air56_trip_raw_pair, previous_vd);
    }
  }
  const alphabeta_t applied = AIR56_CurrentVoltage(measured, angle,""")
    s = replace(s, "pwm.PhaseAOffset = pwm.PhaseBOffset = pwm.PhaseCOffset = 32768U;",
                "pwm.PhaseBAdc1Offset = pwm.PhaseAOffset = pwm.PhaseBOffset = pwm.PhaseCOffset = 32768U;")
    s = replace(s, "    AIR56_AccumulateStart(&test_window, foc.Iqd);", """    AIR56_AccumulateStart(&test_window, foc.Iqd);
    air56_axis_sample test_axis;
    AIR56_RecordAxis(&test_axis, &pwm, air56_trip_raw_pair, foc.Vqd.d);
    __asm volatile ("" : : "m" (test_axis) : "memory");""")
    return s


def change_supervisor(s):
    s = replace(s, "MCI_ExecSpeedRamp(&Mci[M1], 50, 1000);",
                "MCI_ExecSpeedRamp(&Mci[M1], 50, 1500);")
    s = replace(s, "    const bool average_page", """    const bool axis_page = air56_page >= 267U && air56_page <= 269U &&
        air56_axis[0].magic == 0x31535841U && air56_axis[0].start_ms == air56_lso_trace.start_ms;
    const bool average_page""")
    s = replace(s, "(average_page || adc_pair_page", "(axis_page || average_page || adc_pair_page")
    s = replace(s, "        if (average_page)", """        if (axis_page)
        {
            memcpy(p + 7, &air56_axis[air56_page - 267U], sizeof(air56_axis_sample));
        }
        else if (average_page)""")
    return replace(s, "page_index <= 266U", "page_index <= 269U")


def write_sources():
    changes = {
        DRIVER / "Src/r3_2_g4xx_pwm_curr_fdbk.c": change_driver,
        DRIVER / "Inc/r3_2_g4xx_pwm_curr_fdbk.h": lambda s: replace(s, "  pR3_2_Params_t pParams_str;",
            "  pR3_2_Params_t pParams_str;\n  uint32_t PhaseBAdc1Offset; /* PC1 when sampled by ADC1 */"),
        "Src/mc_tasks.c": change_tasks,
        "Inc/air56_lso_uno.inc": change_supervisor,
        "UNOQ_MOTOR/UNOQ_MOTOR.ino": lambda s: replace(replace(s, "g_ma_value <= 266U", "g_ma_value <= 269U"),
                                                         "page>266U", "page>269U"),
        "web_hmi/server.py": lambda s: replace(s, "int(page[2]) <= 266", "int(page[2]) <= 269"),
    }
    for name, transform in changes.items():
        file = OUT / name
        text = transform((BASE / name).read_text(encoding="utf8"))
        for old, new in zip(OLD, NEW):
            text = text.replace(str(old), str(new))
        file.write_text(text, encoding="utf8")


def main():
    manifest = json.loads((BASE / "verification.json").read_text())
    for name, digest in manifest["images_sha256"].items():
        assert sha256((BASE / "image" / name).read_bytes()).hexdigest() == digest
    saved = json.loads((BASE / "preserved_inputs_sha256.json").read_text())
    for folder in (FOC_RUN, VF_RUN, BASE / "hardware_install_r1"):
        for file in folder.rglob("*"):
            if file.is_file():
                saved[file.relative_to(ROOT).as_posix()] = sha256(file.read_bytes()).hexdigest()
    OUT.mkdir()
    for name in ("Src", "Inc", "STM32CubeIDE", "MCSDK_v6.4.2-Full", "Drivers", "UNOQ_MOTOR", "libraries", "web_hmi"):
        shutil.copytree(BASE / name, OUT / name, ignore=shutil.ignore_patterns("Debug", "Release", "__pycache__"))
    shutil.copyfile(BASE / "AIR56B2_profile.json", OUT / "AIR56B2_profile.json")
    write_sources()
    (OUT / "preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
