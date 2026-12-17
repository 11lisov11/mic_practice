"""Build the bounded AIR56B2 scalar ramp offline from the trip-history release."""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import prepare_air56_start_pulses as builder
from prepare_air56_trip_history import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_vf_shadow import once

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts/scalar_ramp50_air56b2"
PAIR = (2026121201, 2026121202)
TASKS = Path("Src/mc_tasks.c")
WIRE = Path("Inc/air56_lso_uno.inc")
CAPTURE = Path("Inc/air56_lso_capture.h")
SKETCH = Path("UNOQ_MOTOR/UNOQ_MOTOR.ino")
WEB = Path("web_hmi/server.py")
PWM_DRIVER = Path("MCSDK_v6.4.2-Full/MotorControl/MCSDK/MCLib/G4xx/Src/r3_2_g4xx_pwm_curr_fdbk.c")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def web_profile(source):
    source = once(source, "def research_catalog(data):", """def scalar_ramp50_requested(status, seconds):
    return bool(seconds == 22 and status and
                (status.get("fw_build"), status.get("mc_fw_build")) == (2026121201, 2026121202)
                and status.get("research_native_valid") == 1
                and status.get("algorithm_selected") == status.get("algorithm_requested") == 1
                and status.get("freq_cmd") == 50.0
                and 0 <= status.get("mc_age_ms", 9999) < 300)


def research_catalog(data):""")
    source = once(source, "V/f: 5 Гц, 5 с, без нагрузки; без оценки оборотов.",
                  "V/f без нагрузки: 5 Гц на 5 с или плавно до 50 Гц с автостопом на 22 с.")
    source = once(source, "        effective_limit = self.start_runlimit_sec\n        if self.hv_arm.cfg.trial_gate is not None:",
                  """        st_ok, status, st_err = self.rpc.get()
        effective_limit = self.start_runlimit_sec
        if (st_ok and not manual_run and effective_limit == DEFAULT_START_RUNLIMIT_SEC
                and self.hv_arm.cfg.enabled and self.hv_arm.cfg.profile == ARM_PROFILE_HV
                and self.hv_arm.cfg.trial_gate is None and scalar_ramp50_requested(status, runlimit_sec)):
            effective_limit = 22.0
        if self.hv_arm.cfg.trial_gate is not None:""")
    return once(source, "        st_ok, status, st_err = self.rpc.get()\n        if manual_run and",
                "        if manual_run and")


def prepare():
    manifest = json.loads((BASE / "usb_install_manifest.json").read_text())
    assert manifest["pair"] == list(BASE_PAIR) and manifest["passed"]
    for name, value in manifest["images_sha256"].items():
        assert digest(BASE / "image" / name) == value
    OUT.mkdir(exist_ok=False)
    for name in ("Src", "Inc", "Drivers", "MCSDK_v6.4.2-Full", "STM32CubeIDE",
                 "UNOQ_MOTOR", "libraries", "web_hmi"):
        shutil.copytree(BASE/name, OUT/name, ignore=shutil.ignore_patterns("Debug", "Release", "__pycache__"))
    shutil.copyfile(BASE/"AIR56B2_profile.json", OUT/"AIR56B2_profile.json")
    for rule in (BASE/"STM32CubeIDE/Debug").rglob("*"):
        if rule.is_file() and (rule.suffix == ".mk" or rule.name in ("makefile", "objects.list")):
            target = OUT / rule.relative_to(BASE)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(rule.read_text().replace(str(BASE), str(OUT)).replace(BASE.as_posix(), OUT.as_posix()))

    def update(path, edits):
        target = OUT / path
        s = target.read_text(encoding="utf-8")
        for old, new in edits:
            s = once(s, old, new)
        for old, new in zip(BASE_PAIR, PAIR):
            s = s.replace(str(old), str(new))
        target.write_text(s, encoding="utf-8")

    update(TASKS, [
        ("static uint16_t air56_vf_millihz;",
         """static volatile bool air56_long_scalar; /* latched at accepted START */
bool air56_scalar_bias; /* scoped to the current PWM update */
enum { AIR56_VF50_MAX_MODULATION = 25886 }; /* 0.79 of the linear voltage range */
static uint16_t air56_vf_millihz;"""),
        ("if (air56_vf_millihz < 5000U) { air56_vf_millihz += 10U; }", """
  const uint16_t target = air56_long_scalar ? 50000U : 5000U;
  const uint16_t step = air56_long_scalar ? 5U : 10U;
  if (air56_vf_millihz < target) { air56_vf_millihz += step; }""".strip()),
        ("const int16_t voltage = bus >= 250.0f && bus <= 350.0f ?\n"
         "      (int16_t)(air56_vf_millihz * (AIR56_VF_PHASE_PEAK_V * 1.7320508076f * 32767.0f / 5000.0f) / bus) : 0;",
         """int16_t voltage = 0;
  if (bus >= 250.0f && bus <= 350.0f) {
    if (air56_vf_millihz <= 5000U) {
      voltage = (int16_t)(air56_vf_millihz * (AIR56_VF_PHASE_PEAK_V * 1.7320508076f * 32767.0f / 5000.0f) / bus);
    } else {
      /* 220 Vrms line-line at 50 Hz corresponds to 179.63 V phase peak. */
      const float peak = AIR56_VF_PHASE_PEAK_V + (air56_vf_millihz - 5000U) *
          ((179.63f - AIR56_VF_PHASE_PEAK_V) / 45000.0f);
      const float counts = peak * (1.7320508076f * 32767.0f) / bus;
      voltage = (int16_t)(counts < AIR56_VF50_MAX_MODULATION ? counts : AIR56_VF50_MAX_MODULATION);
    }
  }"""),
        ("air56_start_ms, AIR56_LSO_RUN_MS)", "air56_start_ms, air56_long_scalar ? 22000U : AIR56_LSO_RUN_MS)"),
        ("return PWMC_SetPhaseVoltage(pwmcHandle[M1], FOCVars[M1].Valphabeta);", """air56_scalar_bias = air56_long_scalar;
    const uint16_t result = PWMC_SetPhaseVoltage(pwmcHandle[M1], FOCVars[M1].Valphabeta);
    air56_scalar_bias = false;
    return result;"""),
        ("    code |= PWMC_SetPhaseVoltage(&pwm._Super,\n        AIR56_VfVoltage((int16_t)(index * 1024U), AIR56_FLUX_VOLTAGE_COUNTS(AIR56_VF_PHASE_PEAK_V)));",
         """    air56_scalar_bias = (index & 1U) != 0U;
    code |= PWMC_SetPhaseVoltage(&pwm._Super,
        AIR56_VfVoltage((int16_t)(index * 1024U), air56_scalar_bias ?
            AIR56_VF50_MAX_MODULATION : AIR56_FLUX_VOLTAGE_COUNTS(AIR56_VF_PHASE_PEAK_V)));
    air56_scalar_bias = false;"""),
        ("before_log - air56_begin, returnValue);", "before_log - air56_begin, returnValue, air56_long_scalar ? 800U : AIR56_TRACE_WINDOW);"),
        *[(f"{start}, code);", f"{start}, code, AIR56_TRACE_WINDOW);") for start in
          ("before_log - begin", "vf_log - vf_begin", "start_log - start_begin")],
    ])
    update(PWM_DRIVER, [
        ("    const mic_current_window_plan plan = mic_plan_current_window",
         """    const uint16_t latest = half > AIR56_ADC_APEX_RESERVE ? half - AIR56_ADC_APEX_RESERVE : 0U;
    mic_current_window_plan plan = mic_plan_current_window"""),
        ("        half > AIR56_ADC_APEX_RESERVE ? half - AIR56_ADC_APEX_RESERVE : 0U,\n        AIR56_ADC_SETTLE_TICKS, AIR56_ADC_ACQUIRE_TICKS);",
         """        latest, AIR56_ADC_SETTLE_TICKS, AIR56_ADC_ACQUIRE_TICKS);
    extern bool air56_scalar_bias;
    if (!plan.valid && air56_scalar_bias)
    {
      /* Lower all compares equally. This preserves the requested line voltages,
       * increases low-side conduction, and retains a minimum on-pulse. */
      const uint16_t min_pulse = 256U;
      uint16_t lowest = pHdl->CntPhA < pHdl->CntPhB ? pHdl->CntPhA : pHdl->CntPhB;
      if (pHdl->CntPhC < lowest) { lowest = pHdl->CntPhC; }
      if (lowest > min_pulse)
      {
        const uint16_t shift = lowest - min_pulse;
        pHdl->CntPhA -= shift;
        pHdl->CntPhB -= shift;
        pHdl->CntPhC -= shift;
        plan = mic_plan_current_window(pHdl->CntPhA, pHdl->CntPhB, pHdl->CntPhC, latest,
            AIR56_ADC_SETTLE_TICKS, AIR56_ADC_ACQUIRE_TICKS);
      }
    }"""),
    ])
    update(CAPTURE, [
        ("uint32_t fast, uint16_t fault)", "uint32_t fast, uint16_t fault, unsigned window)"),
        ("t->count >= AIR56_TRACE_WINDOW", "t->count >= window"),
        ("uint32_t freq_millihz,", "bool approved_frequency,"),
        ("freq_millihz == 5000 &&", "approved_frequency &&"),
    ])
    update(WIRE, [
        ("    const bool drive = flags", """    const uint32_t requested = air56_frequency(p);
    const bool long_scalar = air56_algorithm == AIR56_MODE_VF && requested == 50000U;
    const bool approved_frequency = requested == 5000U || long_scalar;
    const bool drive = flags"""),
        ("air56_frequency(p) == 5000U;", "approved_frequency && (!air56_lso_trace.active || long_scalar == air56_long_scalar);"),
        ("air56_frequency(p), &air56_lso_trace", "approved_frequency, &air56_lso_trace"),
        ("if (accepted) {", "if (accepted) {\n            air56_long_scalar = long_scalar;"),
    ])
    update(SKETCH, [
        ("if(g_freq_cmd != 5.0f || g_manual_scalar_mode || g_run_limit_ms != 5000U)\n"
         '    return "bounded trial requires 5 Hz and 5000 ms";',
         """const bool short_trial = g_freq_cmd == 5.0f && g_run_limit_ms == 5000U;
  const bool long_scalar = g_ma_algorithm == 1 && g_freq_cmd == 50.0f && g_run_limit_ms == 22000U;
  if (g_manual_scalar_mode || !(short_trial || long_scalar))
    return "choose 5 Hz/5 s or scalar 50 Hz/22 s";"""),
    ])
    update(WEB, [])
    hmi = OUT / WEB
    hmi.write_text(web_profile(hmi.read_text(encoding="utf-8")), encoding="utf-8")


def build():
    builder.OUT = OUT
    builder.build()
    subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT/"tools/build_unoq_mcsdk_scalar.ps1"), "-Sketch", str(OUT/"UNOQ_MOTOR"),
                    "-OutputDirectory", str(OUT/"build/uno"), "-LibrariesDirectory", str(OUT/"libraries")],
                   check=True, stdout=(OUT/"build_uno.log").open("w"), stderr=subprocess.STDOUT)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", OUT/"image/UNOQ-LSO_CAPTURE.elf-zsk.bin")


if __name__ == "__main__":
    prepare()
    build()
