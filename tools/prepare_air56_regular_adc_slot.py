"""Schedule ADC1 bus and temperature conversions between current samples."""
import json
import shutil

import prepare_air56_scalar_ramp50 as base
from prepare_air56_vf_shadow import once

BASE = base.OUT
OUT = BASE.with_name("air56_regular_adc_slot")
PAIR = (2026121203, 2026121204)
RCM = "Src/regular_conversion_manager.c"

GUARD = """/* TIM1 runs at 170 MHz, ADC12 at 42.5 MHz. CH4 PWM2 rises on
 * the up-count. Even the bootstrap compare at ARR-5 leaves the
 * conversions finished by 256 ticks into the down-count.
 * The low bound leaves room for 47.5 + 12.5 ADC clocks and software
 * overhead before bottom, even with an early compare next period. */
enum {
  AIR56_REG_AFTER_APEX = 256U,
  AIR56_REG_BEFORE_BOTTOM = 768U,
  AIR56_REG_RESULT_BUDGET = 512U
};

static bool AIR56_TryStartRegular(ADC_TypeDef *adc)
{
  const bool timed = adc == ADC1 && (TIM1->CR1 & TIM_CR1_CEN);
  const uint32_t started = DWT->CYCCNT;
  const uint32_t top = TIM1->ARR;
  const uint32_t wait_budget = 2U * top;
  if (timed && top <= AIR56_REG_AFTER_APEX + AIR56_REG_BEFORE_BOTTOM)
  {
    return false;
  }
  do
  {
    const uint32_t mask = __get_PRIMASK();
    __disable_irq();
    const uint32_t direction = TIM1->CR1;
    const uint32_t count = TIM1->CNT;
    const bool slot = !timed ||
      ((direction & TIM1->CR1 & TIM_CR1_DIR) &&
       count >= AIR56_REG_BEFORE_BOTTOM && count <= top - AIR56_REG_AFTER_APEX &&
       !(adc->JSQR || ADC2->JSQR));
    if (slot && !(adc->CR & ADC_CR_ADSTART))
    {
      LL_ADC_REG_StartConversion(adc);
      __set_PRIMASK(mask);
      return true;
    }
    __set_PRIMASK(mask);
  } while (timed && DWT->CYCCNT - started < wait_budget);
  return false;
}

"""

REGULAR_START = """  LL_ADC_REG_StartConversion(regConv->regADC);

  while (LL_ADC_IsActiveFlag_EOC(regConv->regADC) == 0U )

  {
    /* wait for end of conversion */
  }"""
REGULAR_BOUNDED = """  if (!AIR56_TryStartRegular(regConv->regADC))
  {
    return UINT16_MAX;
  }
  const uint32_t result_started = DWT->CYCCNT;
  while (!LL_ADC_IsActiveFlag_EOC(regConv->regADC))
  {
    if (DWT->CYCCNT - result_started >= AIR56_REG_RESULT_BUDGET)
    {
      return UINT16_MAX;
    }
  }"""


def record_current_zero(source):
    return once(source, "  air56_trip_record[7] = pwm->PhaseBOffset;",
                """  /* V has separate offsets on ADC1 and ADC2. Record the one used. */
  const uint8_t sector = pwm->_Super.Sector;
  air56_trip_record[7] = (sector == SECTOR_1 || sector == SECTOR_6) ?
      pwm->PhaseBAdc1Offset : pwm->PhaseBOffset;""")


def stage_release(previous, target, previous_pair):
    approved = json.loads((previous/"verification.json").read_text())
    assert approved["pair"] == list(previous_pair) and approved["passed"]
    for name, value in approved["images_sha256"].items():
        assert base.digest(previous/"image"/name) == value
    assert base.digest(previous/base.WEB) == approved["web_hmi_sha256"]
    target.mkdir(exist_ok=False)
    for folder in ("Src", "Inc", "Drivers", "MCSDK_v6.4.2-Full", "STM32CubeIDE",
                   "UNOQ_MOTOR", "libraries", "web_hmi"):
        shutil.copytree(previous/folder, target/folder, ignore=shutil.ignore_patterns("Debug", "Release", "__pycache__"))
    shutil.copyfile(previous/"AIR56B2_profile.json", target/"AIR56B2_profile.json")
    for rule in (previous/"STM32CubeIDE/Debug").rglob("*"):
        if rule.is_file() and (rule.suffix == ".mk" or rule.name in ("makefile", "objects.list")):
            dest = target/rule.relative_to(previous)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(rule.read_text().replace(str(previous), str(target)).replace(previous.as_posix(), target.as_posix()))


def main():
    stage_release(BASE, OUT, base.PAIR)
    rcm = OUT/RCM
    source = once(rcm.read_text(), "uint16_t RCM_ExecRegularConv(RegConv_t *regConv)",
                  GUARD + "uint16_t RCM_ExecRegularConv(RegConv_t *regConv)")
    rcm.write_text(once(source, REGULAR_START, REGULAR_BOUNDED))
    path = OUT/base.TASKS
    source = path.read_text()
    for calculation in ("NTC_CalcAvTemp(&TempSensor_M1, rawValueM1)",
                        "RVBS_CalcAvVbus(&BusVoltageSensor_M1, rawValueM1)"):
        old = f"errMask[bMotor] & {calculation}"
        assert source.count(old) == 2
        source = source.replace(old, f"rawValueM1 == UINT16_MAX ? MC_SW_ERROR : (errMask[bMotor] & {calculation})")
    source = once(source, "CodeReturn |= (BusVoltageFaultsFlag & MC_UNDER_VOLT);",
                  "CodeReturn |= (BusVoltageFaultsFlag & (MC_UNDER_VOLT | MC_SW_ERROR));")
    path.write_text(record_current_zero(source))
    for name in (base.WIRE, base.SKETCH, base.WEB):
        path = OUT/name
        s = path.read_text(encoding="utf-8")
        for old, new in zip(base.PAIR, PAIR):
            s = s.replace(str(old), str(new))
        path.write_text(s, encoding="utf-8")
    base.OUT = OUT
    base.build()


if __name__ == "__main__":
    main()
