"""Stage the stationary Id acquisition from the verified 2336 package, offline."""
import json
import shutil
from pathlib import Path

from prepare_air56_bootstrap import DRIVER, NEW as OLD, OUT as BASE, ROOT, digest
from prepare_air56_vf_comparison import replace

OUT = BASE.with_name("air56_start_pairs")
NEW = (2026112337, 2026112338)
RUN = BASE.parent / "foc_2336_5hz_20261127_210317_473265"


def between(text, start, end, replacement):
    left = text.index(start)
    right = text.index(end, left)
    return replace(text, text[left:right], replacement)


def driver(text):
    text = replace(text, "    if (!plan.valid)", """    const uint8_t request = pHandle->StartPairRequest;
    pHandle->StartPairRequest = 0U;
    if (!plan.valid)""")
    return between(text, "      extern volatile bool air56_check_vw;", "      pHdl->Sector = sectors[pair];", """
      if (request != 0U) {
        const uint8_t requested_pair = request - 1U;
        if (mic_current_window_safe(requested_pair, pHdl->CntPhA, pHdl->CntPhB, pHdl->CntPhC,
                plan.trigger, AIR56_ADC_SETTLE_TICKS, AIR56_ADC_ACQUIRE_TICKS)) {
          pair = requested_pair;
        }
      }
""")


def tasks(text):
    limits = "enum { AIR56_START_MIN_SAMPLES = 24, AIR56_START_MAX_SAMPLES = 40 };"
    text = between(text, limits, "static volatile air56_start_window_t", "")
    text = replace(text, "static uint32_t air56_plateau_index;", limits +
        '\n#include "air56_start_pairs.h"\nstatic air56_start_pair_record air56_pair_diag;\n'
        'static uint16_t air56_start_pair_max_q;\nstatic uint32_t air56_plateau_index;')
    text = between(text, "static inline void AIR56_AccumulateStart", "static bool AIR56_GetStartMean", "")
    text = replace(text, "if (n < AIR56_START_MIN_SAMPLES || n > AIR56_START_MAX_SAMPLES)",
        "if (!AIR56_ReadStartPairs(window, plateau, mean, "
        "&air56_start_pair_max_q, &air56_pair_diag))")
    text = replace(text, "const air56_start_window_t *window, qd_t *mean)",
                       "const air56_start_window_t *window, qd_t *mean, bool plateau)")
    text = replace(text, "  mean->d = (int16_t)(window->d / n);\n  mean->q = (int16_t)(window->q / n);", "")
    text = replace(text, "AIR56_GetStartMean(&window, &mean)", "AIR56_GetStartMean(&window, &mean,\n"
        "                sample.voltage.d == AIR56_FLUX_VOLTAGE_COUNTS(AIR56_NO_RESPONSE_V) &&\n"
        "                air56_stationary_vd == sample.voltage.d && air56_step_window.no_response_cap_checks >= 2U)")
    text = replace(text, "volatile bool air56_check_vw;", "")
    text = replace(text, "  air56_check_vw = false;", """  air56_pair_diag = (air56_start_pair_record){ .magic = AIR56_START_PAIRS_MAGIC, .start_ms = now };""")
    text = replace(text, "              air56_start_q_enabled = false;",
        "              air56_start_q_enabled = false;\n              PWM_Handle_M1.StartPairRequest = 0U;")
    text = replace(text, "air56_step_window.no_response_cap_checks >= 2U)\n    {",
        "air56_step_window.no_response_cap_checks >= 2U && PWM_Handle_M1._Super.Sector == SECTOR_5)\n    {")
    text = replace(text, "      air56_check_vw = air56_axis[1].sector == SECTOR_5 + 1U;", "")
    text = replace(text, "AIR56_AccumulateStart(&air56_start_window, FOCVars[M1].Iqd);",
        """const uint8_t sector = pwmcHandle[M1]->Sector;
    AIR56_AccumulateStart(&air56_start_window, FOCVars[M1].Iqd, sector);
    /* The planner consumes this request for the next period at its existing trigger. */
    PWM_Handle_M1.StartPairRequest = sector == SECTOR_5 ? 3U : 1U;""")
    text = replace(text, "AIR56_AccumulateStart(&test_window, foc.Iqd);",
        """AIR56_AccumulateStart(&test_window, foc.Iqd, pwm._Super.Sector);
    pwm.StartPairRequest = pwm._Super.Sector == SECTOR_5 ? 3U : 1U;
    __asm volatile ("" : : "m" (test_window) : "memory");""")
    text = replace(text, "id >= id_low && id <= id_high;", "id >= id_low && id <= id_high &&\n"
                   "      air56_pair_diag.last_uv >= id_low && air56_pair_diag.last_uv <= id_high;")
    text = replace(text, "const bool iq_ready = current.q", "const bool iq_ready = air56_start_pair_max_q <= iq_limit && current.q")
    text = replace(text, "const bool iq_allows_raise = air56_abs_i16", "const bool iq_allows_raise =\n"
                   "      air56_start_pair_max_q <= AIR56_FLUX_IQ_FOR_STEP && air56_abs_i16")
    return replace(text, "id_mean >= AIR56_RESPONSE_COUNTS && iq_allows_raise",
                   "id_mean >= AIR56_RESPONSE_COUNTS && air56_pair_diag.last_uv >= AIR56_RESPONSE_COUNTS && iq_allows_raise")


def pages(text):
    text = replace(text, "    const bool axis_page", """    const bool pairs_page = air56_page == 271U &&
        air56_pair_diag.magic == AIR56_START_PAIRS_MAGIC && air56_pair_diag.start_ms == air56_lso_trace.start_ms;
    const bool axis_page""")
    text = replace(text, "(axis_page || average_page", "(pairs_page || axis_page || average_page")
    text = replace(text, "        if (axis_page)", """        if (pairs_page)
        {
            memcpy(p + 7, &air56_pair_diag, sizeof(air56_pair_diag));
        }
        else if (axis_page)""")
    return replace(text, "page_index <= 270U", "page_index <= 271U")


def main():
    verified = json.loads((BASE / "verification.json").read_text())
    for name, expected in verified["images_sha256"].items():
        assert digest(BASE / "image" / name) == expected, name
    saved = json.loads((BASE / "preserved_inputs_sha256.json").read_text())
    for path in RUN.rglob("*"):
        if path.is_file():
            saved[path.relative_to(ROOT).as_posix()] = digest(path)
    OUT.mkdir()
    for name in ("Src", "Inc", "STM32CubeIDE", "MCSDK_v6.4.2-Full", "Drivers", "UNOQ_MOTOR", "libraries", "web_hmi"):
        shutil.copytree(BASE / name, OUT / name, ignore=shutil.ignore_patterns("Debug", "Release", "__pycache__"))
    shutil.copyfile(BASE / "AIR56B2_profile.json", OUT / "AIR56B2_profile.json")
    shutil.copyfile(Path(__file__).with_name("air56_start_pairs.h"), OUT / "Inc/air56_start_pairs.h")
    edits = {
        DRIVER / "Src/r3_2_g4xx_pwm_curr_fdbk.c": driver,
        DRIVER / "Inc/r3_2_g4xx_pwm_curr_fdbk.h": lambda s: replace(s, "  uint32_t PhaseBAdc1Offset;",
                   "  uint8_t StartPairRequest; /* one-shot: 1 = UV, 3 = VW */\n  uint32_t PhaseBAdc1Offset;"),
        "Src/mc_tasks.c": tasks,
        "Inc/air56_lso_uno.inc": pages,
        "UNOQ_MOTOR/UNOQ_MOTOR.ino": lambda s: replace(replace(s, "g_ma_value <= 270U", "g_ma_value <= 271U"),
                                                       "page>270U", "page>271U"),
        "web_hmi/server.py": lambda s: replace(s, "int(page[2]) <= 270", "int(page[2]) <= 271"),
    }
    for name, edit in edits.items():
        file = OUT / name
        source = edit(file.read_text(encoding="utf8"))
        for old, new in zip(OLD, NEW):
            source = source.replace(str(old), str(new))
        file.write_text(source, encoding="utf8")
    (OUT / "preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
