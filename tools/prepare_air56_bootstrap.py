"""Stage the AIR56 bootstrap fix from the sealed 2334 source tree; PC only."""
import json
import shutil
from hashlib import sha256

from prepare_air56_adc_zero import DRIVER, NEW as OLD, OUT as BASE, ROOT
from prepare_air56_vf_comparison import replace

OUT = BASE.with_name("air56_bootstrap")
NEW = (2026112335, 2026112336)
RUN = BASE.parent / "foc_2334_5hz_20261127_190154_343326"


def change_tasks(source):
    source = replace(source, "    MCI_FaultProcessing(&Mci[M1], returnValue, 0);", """    MCI_FaultProcessing(&Mci[M1], returnValue, 0);
    if ((returnValue & MC_OVER_CURR) && pwmcHandle[M1]->TurnOnLowSidesAction &&
        air56_lso_trace.active)
    {
      air56_capture_finish(AIR56_END_FAULT, HAL_GetTick());
    }""")
    source = replace(source, "static air56_axis_sample air56_axis[3];", "static air56_axis_sample air56_axis[4];")
    source = replace(source, "  air56_axis[2] = air56_axis[0];",
                     "  air56_axis[2] = air56_axis[0];\n  air56_axis[3] = air56_axis[0];")
    return replace(source, """  if (air56_lso_trace.active && (Mci[M1].State == START || Mci[M1].State == RUN))
  {
    air56_trace_current(&air56_lso_trace, measured.a, measured.b);
  }
  if ((Mci[M1].State == START || Mci[M1].State == RUN) &&
      air56_lso_overcurrent(measured.a, measured.b))""", """  const MCI_State_t state = Mci[M1].State;
  const bool drive = state == START || state == RUN;
  const bool bootstrap = pwmcHandle[M1]->TurnOnLowSidesAction && LL_TIM_IsEnabledAllOutputs(TIM1);
  if (!drive && !bootstrap)
  {
    /* The ADC callback above also accumulates polarization samples. Its sample
     * point must be rearmed even during synchronous calibration inside IDLE. */
    if (pwmcHandle[M1]->pFctSetADCSampPointSectX == R3_2_SetADCSampPointPolarization)
    {
      return R3_2_SetADCSampPointPolarization(pwmcHandle[M1]);
    }
    return MC_NO_FAULTS;
  }
  if (bootstrap)
  {
    /* TurnOnLowSides owns the three compare registers until SwitchOffPWM.
     * Never let the flux/current PI overwrite them during precharge. */
    if (air56_lso_overcurrent(measured.a, measured.b))
    {
      LL_TIM_DisableAllOutputs(TIM1);
      if (air56_lso_trace.active)
      {
        air56_trace_current(&air56_lso_trace, measured.a, measured.b);
        air56_save_overcurrent(&measured);
        if (!air56_lso_trace.first_fault) { air56_lso_trace.first_fault = MC_OVER_CURR; }
      }
      return MC_OVER_CURR;
    }
    if (air56_lso_trace.active)
    {
      AIR56_RecordAxis(&air56_axis[3], &PWM_Handle_M1, air56_trip_raw_pair, 0);
    }
    return MC_NO_FAULTS;
  }
  if (air56_lso_trace.active)
  {
    air56_trace_current(&air56_lso_trace, measured.a, measured.b);
  }
  if (air56_lso_overcurrent(measured.a, measured.b))""")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    manifest = json.loads((BASE / "verification.json").read_text())
    for name, expected in manifest["images_sha256"].items():
        assert digest(BASE / "image" / name) == expected
    saved = json.loads((BASE / "preserved_inputs_sha256.json").read_text())
    for path in RUN.rglob("*"):
        if path.is_file():
            saved[path.relative_to(ROOT).as_posix()] = digest(path)
    OUT.mkdir()
    for name in ("Src", "Inc", "STM32CubeIDE", "MCSDK_v6.4.2-Full", "Drivers", "UNOQ_MOTOR", "libraries", "web_hmi"):
        shutil.copytree(BASE / name, OUT / name, ignore=shutil.ignore_patterns("Debug", "Release", "__pycache__"))
    shutil.copyfile(BASE / "AIR56B2_profile.json", OUT / "AIR56B2_profile.json")
    header = DRIVER / "Inc/r3_2_g4xx_pwm_curr_fdbk.h"
    setter = "uint16_t R3_2_SetADCSampPointSectX(PWMC_Handle_t *pHdl);"
    edits = {
        header: lambda s: replace(s, setter, setter + "\nuint16_t R3_2_SetADCSampPointPolarization(PWMC_Handle_t *pHdl);"),
        "Src/mc_tasks.c": change_tasks,
        "Inc/air56_lso_uno.inc": lambda s: replace(replace(s, "air56_page <= 269U", "air56_page <= 270U"),
                                                   "page_index <= 269U", "page_index <= 270U"),
        "UNOQ_MOTOR/UNOQ_MOTOR.ino": lambda s: replace(replace(s, "g_ma_value <= 269U", "g_ma_value <= 270U"),
                                                       "page>269U", "page>270U"),
        "web_hmi/server.py": lambda s: replace(s, "int(page[2]) <= 269", "int(page[2]) <= 270"),
    }
    for name, edit in edits.items():
        path = OUT / name
        source = edit(path.read_text(encoding="utf8"))
        for old, new in zip(OLD, NEW):
            source = source.replace(str(old), str(new))
        path.write_text(source, encoding="utf8")
    (OUT / "preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
