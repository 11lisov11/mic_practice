"""Stage the fixed-field startup PWM candidate without touching the installed pair."""
import json
import shutil
from pathlib import Path

from prepare_air56_start_pairs import DRIVER, NEW as OLD, OUT as BASE, ROOT, digest, replace

OUT = BASE.with_name("air56_start_clamp")
NEW = (2026112339, 2026112340)
RUN = BASE.parent / "foc_2338_5hz_20261127_212314_736588"


def driver(source):
    needle = "    const uint16_t half = pHandle->Half_PWMPeriod;"
    return replace(source, needle, """    /* START only. A common offset leaves all line-to-line volt-seconds intact.
     * At full shift the lowest leg stays low for the whole carrier cycle.
     * The regular three-edge ADC aperture and the TIM1 dead time still apply. */
    const uint8_t shift = pHandle->StartClampEighths;
    pHandle->StartClampEighths = 0U;
    if (shift > 0U && shift <= 8U && pHandle->StartPairRequest != 0U)
    {
      uint16_t lowest = pHdl->CntPhA < pHdl->CntPhB ? pHdl->CntPhA : pHdl->CntPhB;
      if (pHdl->CntPhC < lowest) { lowest = pHdl->CntPhC; }
      const uint16_t offset = (uint16_t)(((uint32_t)lowest * shift) / 8U);
      pHdl->CntPhA -= offset;
      pHdl->CntPhB -= offset;
      pHdl->CntPhC -= offset;
    }
""" + needle)


def tasks(source):
    source = replace(source, "static air56_start_pair_record air56_pair_diag;",
                     """static air56_start_pair_record air56_pair_diag;
static struct {
  uint32_t magic, start_ms;
  uint16_t centered, clamped;
  int32_t centered_uv, centered_vw, clamped_uv, clamped_vw;
  uint16_t v_compare, w_compare;
} air56_clamp_diag;
_Static_assert(sizeof(air56_clamp_diag) == 32, "one startup PWM diagnostic page");""")
    source = replace(source, "  air56_pair_diag = (air56_start_pair_record)",
                     "  memset(&air56_clamp_diag, 0, sizeof(air56_clamp_diag));\n"
                     "  air56_clamp_diag.magic = 0x31504D43U;\n  air56_clamp_diag.start_ms = now;\n"
                     "  air56_pair_diag = (air56_start_pair_record)")
    source = replace(source, "static volatile bool air56_start_q_enabled;",
                     "static uint8_t air56_quiet_cap_windows, air56_previous_clamp;\nstatic volatile uint8_t air56_start_clamp_eighths;\nstatic volatile bool air56_start_q_enabled;")
    source = replace(source, "              PWM_Handle_M1.StartPairRequest = 0U;",
                     "              air56_quiet_cap_windows = 0U;\n              air56_previous_clamp = 255U;\n              air56_start_clamp_eighths = 0U;\n"
                     "              PWM_Handle_M1.StartClampEighths = 0U;\n              PWM_Handle_M1.StartPairRequest = 0U;")
    source = replace(source, "    PWM_Handle_M1.StartPairRequest = sector",
                     "    PWM_Handle_M1.StartClampEighths = air56_start_clamp_eighths;\n    PWM_Handle_M1.StartPairRequest = sector")
    source = replace(source, "    pwm.StartPairRequest = pwm.",
                     "    pwm.StartClampEighths = (uint8_t)(index % 9U);\n    pwm.StartPairRequest = pwm.")
    source = replace(source, "            if (!coherent)\n            {",
                     "            if (!coherent)\n            {\n              air56_previous_clamp = 255U;\n              air56_quiet_cap_windows = 0U;")
    source = replace(source, "  const bool response_confirmed = air56_step_window.response_tick != 0U;",
                     """  const bool response_confirmed = air56_step_window.response_tick != 0U;
  const bool centered_window = air56_start_clamp_eighths == 0U;
  /* Exclude the window containing a change of common mode, and any q drive. */
  if (!air56_start_q_enabled && sample->voltage.q == 0 &&
      sample->voltage.d == AIR56_FLUX_VOLTAGE_COUNTS(AIR56_NO_RESPONSE_V) &&
      air56_stationary_vd == sample->voltage.d && air56_start_clamp_eighths == air56_previous_clamp)
  {
    if (centered_window)
    {
      ++air56_clamp_diag.centered;
      air56_clamp_diag.centered_uv += air56_pair_diag.last_uv;
      air56_clamp_diag.centered_vw += air56_pair_diag.last_vw;
    }
    else if (air56_start_clamp_eighths == 8U)
    {
      ++air56_clamp_diag.clamped;
      air56_clamp_diag.clamped_uv += air56_pair_diag.last_uv;
      air56_clamp_diag.clamped_vw += air56_pair_diag.last_vw;
      air56_clamp_diag.v_compare = (uint16_t)TIM1->CCR2;
      air56_clamp_diag.w_compare = (uint16_t)TIM1->CCR3;
    }
  }
  air56_previous_clamp = air56_start_clamp_eighths;
  if (response_confirmed)
  {
    if (!centered_window) { --air56_start_clamp_eighths; }
  }
  else
  {
    /* Leave healthy centered starts alone. Try a different zero vector only
     * after 50 ms at the existing ceiling with both measured Id values low. */
    const unsigned dwell = MEDIUM_FREQUENCY_TASK_RATE / 20U;
    if (sample->voltage.d == AIR56_FLUX_VOLTAGE_COUNTS(AIR56_NO_RESPONSE_V) &&
        iq_allows_raise && air56_abs_i16(id) < AIR56_RESPONSE_COUNTS &&
        air56_abs_i16(air56_pair_diag.last_uv) < AIR56_RESPONSE_COUNTS)
    {
      if (air56_quiet_cap_windows < dwell) { ++air56_quiet_cap_windows; }
    }
    else { air56_quiet_cap_windows = 0U; }
    if ((air56_start_clamp_eighths || air56_quiet_cap_windows == dwell) &&
        air56_start_clamp_eighths < 8U) { ++air56_start_clamp_eighths; }
  }""")
    return replace(source, "in_band && iq_ready && response_confirmed)",
                   "in_band && iq_ready && response_confirmed && centered_window)")


def pages(source):
    source = replace(source, "    const bool pairs_page", """    const bool clamp_page = air56_page == 272U &&
        air56_clamp_diag.magic == 0x31504D43U && air56_clamp_diag.start_ms == air56_lso_trace.start_ms;
    const bool pairs_page""")
    source = replace(source, "(pairs_page || axis_page", "(clamp_page || pairs_page || axis_page")
    source = replace(source, "        if (pairs_page)", """        if (clamp_page)
        {
            memcpy(p + 7, &air56_clamp_diag, sizeof(air56_clamp_diag));
        }
        else if (pairs_page)""")
    return replace(source, "page_index <= 271U", "page_index <= 272U")


def main():
    prev = json.loads((BASE/"verification.json").read_text(encoding="utf8"))
    for name, expected in prev["images_sha256"].items():
        assert digest(BASE/"image"/name) == expected
    saved = json.loads((BASE/"preserved_inputs_sha256.json").read_text(encoding="utf8"))
    for file in RUN.rglob("*"):
        if file.is_file():
            saved[file.relative_to(ROOT).as_posix()] = digest(file)
    OUT.mkdir()
    for name in ("Src","Inc","STM32CubeIDE","MCSDK_v6.4.2-Full","Drivers","UNOQ_MOTOR","libraries","web_hmi"):
        shutil.copytree(BASE/name, OUT/name, ignore=shutil.ignore_patterns("Debug","Release","__pycache__"))
    shutil.copyfile(BASE/"AIR56B2_profile.json", OUT/"AIR56B2_profile.json")
    edit_sources()
    (OUT/"preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2), encoding="utf8")


def edit_sources():
    edits = {
        DRIVER/"Src/r3_2_g4xx_pwm_curr_fdbk.c": driver,
        DRIVER/"Inc/r3_2_g4xx_pwm_curr_fdbk.h": lambda s: replace(s, "  uint8_t StartPairRequest;",
             "  uint8_t StartClampEighths; /* consumed with the next stationary pair request */\n  uint8_t StartPairRequest;"),
        Path("Src/mc_tasks.c"): tasks,
        Path("Inc/air56_lso_uno.inc"): pages,
        Path("UNOQ_MOTOR/UNOQ_MOTOR.ino"): lambda s: replace(replace(s, "g_ma_value <= 271U", "g_ma_value <= 272U"), "page>271U", "page>272U"),
        Path("web_hmi/server.py"): lambda s: replace(s, "int(page[2]) <= 271", "int(page[2]) <= 272"),
    }
    for path in edits:
        f = OUT/path
        s = edits[path]((BASE/path).read_text(encoding="utf8"))
        for old, new in zip(OLD, NEW):
            s = s.replace(str(old), str(new))
        f.write_text(s, encoding="utf8")


if __name__ == "__main__":
    main()
