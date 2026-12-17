"""Reproducible, offline startup interlock build for the AIR56 stand."""
import json
import re
import shutil

from air56_break_adc_timeline import START_GUARD_PAIR as PAIR
from prepare_air56_break_history import copy_sources, build_images, version_peers, replace_builds
from prepare_air56_pwm_commit import OUT as BASE, PWM_COMMIT_PAIR as OLD, PWM_DRIVER, ROOT, IRQ, WIRE, digest, once
from prepare_air56_timing_pair import UNO, PAIR as SERVICE_PAIR
from prepare_air56_calibration_frames import OUT as UI

OUT = ROOT / "artifacts/air56_start_guard_pc"
ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"


def driver(text):
    text = once(text, "__weak void R3_2_CurrentReadingPolarization(PWMC_Handle_t *pHdl)",
                """extern bool AIR56_EnableOutputs(TIM_TypeDef *tim);
static volatile uint8_t air56_queued_sector = UINT8_MAX;

__weak void R3_2_CurrentReadingPolarization(PWMC_Handle_t *pHdl)""")
    text = once(text, "    const uint8_t sector = pHandle->_Super.Sector;",
                """    const uint8_t sector = pHandle->_Super.Sector;
    air56_queued_sector = sector; /* actual injected channels, not the next requested pair */""")
    # An ADC IRQ may land between callback replacement and the first new JSQR.
    old = "    if (pHandle->PolarizationCounter < NB_CONVERSIONS)"
    assert text.count(old) == 2
    text = text.replace(old, """    if (air56_queued_sector == pHandle->PolarizationSector &&
        pHandle->PolarizationCounter < NB_CONVERSIONS)""")
    text = once(text, """    /* Offset calibration for C phase */
    pHandle->PolarizationCounter = 0U;

    /* Change function to be executed in ADCx_ISR */
    __disable_irq();""", """    /* Never expose a reset counter to the previous AB callback. */
    __disable_irq();
    pHandle->PolarizationCounter = 0U;""")
    # Include the SDK's optional RL/MP callbacks. No separate BDTR
    # read-modify-write may restore a stale MOE before the guard runs.
    text, ossi = re.subn(r"^ +TIMx->BDTR \|= LL_TIM_OSSI_ENABLE *;\n", "", text, flags=re.M)
    text, enables = re.subn(r"^ +LL_TIM_EnableAllOutputs *\(TIMx\);", """  if (!AIR56_EnableOutputs(TIMx))
  {
    pHandle->_Super.TurnOnLowSidesAction = false;
    pHandle->_Super.PWMState = false;
    return;
  }""", text, flags=re.M)
    assert ossi == 3 and enables == 5 and "LL_TIM_EnableAllOutputs" not in text
    return text


def interrupts(text):
    text = once(text, "    LL_TIM_ClearFlag_BRK(TIM1);",
                """    MCI_FaultProcessing(&Mci[M1], MC_DP_FAULT, 0U);
    LL_TIM_ClearFlag_BRK(TIM1);""")
    text = once(text, "    LL_TIM_ClearFlag_BRK2(TIM1);",
                """    MCI_FaultProcessing(&Mci[M1], MC_OVER_VOLT, 0U);
    LL_TIM_ClearFlag_BRK2(TIM1);""")
    return once(text, """  /* Systick is not executed due low priority so is necessary to call MC_Scheduler here.*/
  MC_Scheduler();""", """  /* A Break is not a scheduler tick. Leave the state machine and
   * transport to SysTick. No start transition may run from this ISR. */""")


def interface(text):
    for name in ("MCI_FaultProcessing", "MCI_FaultAcknowledged"):
        i = text.index("\n{", text.index("__weak " + ("void " if name == "MCI_FaultProcessing" else "bool ") + name + "("))
        j = text.index("\n}", i)
        body = text[i:j]
        # Otherwise a higher-priority fault between the read and the write of
        # PastFaults can be lost when the safety task retires a stale value.
        body = once(body, "\n{\n", "\n{\n  const uint32_t mask = __get_PRIMASK();\n  __disable_irq();\n")
        body = once(body, "\n  return", "\n  __set_PRIMASK(mask);\n  return")
        text = text[:i] + body + text[j:]
    return text


def wire(text):
    text = replace_builds(text, OLD, PAIR)
    text = once(text, "TIM_BDTR_BKE | TIM_BDTR_BKF | TIM_BDTR_AOE",
                "TIM_BDTR_BKE | TIM_BDTR_BKF | TIM_BDTR_AOE | TIM_BDTR_BKP")
    text = once(text, "TIM_BDTR_BKE | (9U <<", "TIM_BDTR_BKE | TIM_BDTR_BKP | (9U <<")
    anchor = "static void air56_uput(uint8_t *p, uint32_t v, unsigned n)\n{"
    return once(text, anchor, '#include "air56_start_guard.inc"\n\n' + anchor)


def tasks(text):
    text = once(text, "if ((state == START || state == RUN) && LL_TIM_IsEnabledAllOutputs(TIM1) &&",
                """if ((state == START || state == RUN || PWM_Handle_M1._Super.TurnOnLowSidesAction) &&
      LL_TIM_IsEnabledAllOutputs(TIM1) &&""")
    return once(text, """    LL_TIM_DisableAllOutputs(TIM1);
    MCI_FaultProcessing(&Mci[M1], MC_DURATION, 0);""",
                """    (void)AIR56_AdcPairFault(ADC1->ISR, ADC2->ISR, 4U);""")


def bounded_calibration(text):
    return once(text, """    while (*cnt < NB_CONVERSIONS)
    {""", """    /* CC1 stops advancing if TIM1 stalls. DWT runs independently.
     * Allow the original period budget plus one full PWM period. */
    const uint32_t begin = DWT->CYCCNT;
    const uint32_t budget = (hMaxPeriodsNumber + 1U) * 2U * (TIMx->ARR + 1U);
    while (*cnt < NB_CONVERSIONS)
    {
      if (!(TIMx->CR1 & TIM_CR1_CEN) || DWT->CYCCNT - begin >= budget)
      {
        *SWerror = 1U;
        break;
      }""")


TRANSFORMS = {PWM_DRIVER: driver, IRQ: interrupts, WIRE: wire, "Src/mc_tasks.c": tasks,
              "Src/mc_interface.c": interface, "Src/pwm_common.c": bounded_calibration}


def fingerprint(target):
    files = [p for d in ("Src", "Inc", "UNOQ_MOTOR", "libraries", "MCSDK_v6.4.2-Full", "Drivers", "web_hmi")
             for p in (target/d).rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    files.append(target/"AIR56B2_profile.json")
    return {f.relative_to(target).as_posix():digest(f) for f in sorted(files)}


def stage(target):
    proof = json.loads((BASE/"pc_verification.json").read_bytes())
    assert proof["pair"] == list(OLD) and digest(BASE/"image"/ELF.name) == proof["elf_sha256"]
    copy_sources(BASE, target)
    for name, transform in TRANSFORMS.items():
        path = target/name
        path.write_text(transform(path.read_text(encoding="utf-8")), encoding="utf-8")
    shutil.copyfile(ROOT/"tools/air56_start_guard.inc", target/"Inc/air56_start_guard.inc")
    version_peers(target, OLD, PAIR)
    checks = json.loads((UI/"verification.json").read_bytes())
    for sub, expected in checks["web_sha256"].items():
        src = UI/"web_hmi"/sub
        assert digest(src) == expected
        panel = replace_builds(src.read_bytes().decode(), SERVICE_PAIR, PAIR)
        if sub == "server.py":
            panel = once(panel, "Uno 1505 и Nucleo 1506", "Uno 1511 и Nucleo 1512")
            panel = once(panel, ".1505-1506.json", ".1511-1512.json")
            panel = once(panel, "Installed on the 1505/1506", "For the 1511/1512")
        (target/"web_hmi"/sub).write_bytes(panel.encode())
    (target/"prebuild.json").write_text(json.dumps(fingerprint(target), indent=2))


def build():
    if not __debug__ or OUT.exists():
        raise RuntimeError("Enable assertions and use a new build directory")
    stage(OUT)
    build_images(OUT)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", OUT/"image"/UNO)
    assert fingerprint(OUT) == json.loads((OUT/"prebuild.json").read_bytes())
    print("Built offline", PAIR)


if __name__ == "__main__":
    build()

