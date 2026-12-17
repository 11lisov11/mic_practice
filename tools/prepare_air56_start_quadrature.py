"""Build a separate offline Nucleo image from the installed 2344 release."""
import json
import shutil
from pathlib import Path

import prepare_air56_start_pulses as prev
from prepare_air56_start_pairs import ROOT, digest, replace

BASE = prev.OUT
OUT = BASE.with_name("air56_start_quadrature")
NEW = (2026112345, 2026112346)
RUN = BASE.parent / "foc_2344_5hz_20261129_180533_502339"
CAP = RUN / "capture"


def tasks(s):
    s = replace(s, "static volatile int16_t air56_stationary_vd;", """static volatile int16_t air56_stationary_vd;
/* Publish both components to the ADC IRQ with one aligned Cortex-M4 store. */
static volatile uint32_t air56_stationary_word;
static int32_t air56_probe_integral; /* Vq counts, integrated at the window rate */
static struct {
  uint32_t magic, start_ms;
  uint16_t windows, corrected, disagree, reserved;
  int16_t uv_q, vw_q, vd, vq, min_q, max_q, last_id, last_iq;
} air56_q_diag;
_Static_assert(sizeof(air56_q_diag) == 32, "one quadrature page");

static void AIR56_PublishStationary(int16_t vd, int16_t vq)
{
  const qd_t vector = { .q = vq, .d = vd };
  uint32_t word;
  memcpy(&word, &vector, sizeof(word));
  air56_stationary_word = word;
}""")
    s = replace(s, "  ++air56_avg_diag.accepted;", """  air56_q_diag.uv_q = window->uv_q / window->uv;
  air56_q_diag.vw_q = window->vw_q / window->vw;
  ++air56_avg_diag.accepted;""")
    s = replace(s, "if (!air56_start_q_enabled) { air56_avg_diag.neutral_q_samples",
                "if (!air56_start_q_enabled && (int16_t)air56_stationary_word == 0) { air56_avg_diag.neutral_q_samples")
    s = replace(s, "              air56_stationary_vd = 0;", """              air56_stationary_vd = 0;
              AIR56_PublishStationary(0, 0);
              air56_probe_integral = 0;
              air56_q_diag = (__typeof__(air56_q_diag)){ .magic = 0x31425153U, .start_ms = air56_lso_trace.start_ms };""")
    s = replace(s, "            if (!coherent)\n            {", """            if (!coherent)
            {
              AIR56_PublishStationary(air56_stationary_vd, 0);""")
    s = replace(s, "              AIR56_PublishStationary(air56_stationary_vd, 0);",
                "              air56_probe_integral = 0;\n              AIR56_PublishStationary(air56_stationary_vd, 0);")
    s = replace(s,"      air56_start_q_enabled = true;", """      /* Carry the bounded stationary bias into the fast q regulator. */
      PID_SetIntegralTerm(pPIDIq[M1], air56_probe_integral * T_KIDIV);
      air56_start_q_enabled = true;""")
    # Count full-clamp unverified exposure independently of voltage direction
    # and diagnostic eligibility, including incomplete windows.
    s = replace(s, "            if (!coherent)\n", """            if (!air56_step_window.response_tick && air56_start_clamp_eighths == 8U)
            {
              ++air56_q_diag.windows;
            }
            if (!coherent)
""")
    s = replace(s,"air56_clamp_diag.clamped >= 2U * AIR56_RESPONSE_TICKS",
                  "air56_q_diag.windows >= 2U * AIR56_RESPONSE_TICKS")
    s = replace(s,"static inline alphabeta_t AIR56_CurrentVoltage", "static __attribute__((noinline)) alphabeta_t AIR56_CurrentVoltage")
    s = replace(s,"bool magnetizing, int16_t stationary_vd, bool allow_q)", "bool magnetizing, uint32_t stationary_word, bool allow_q)")
    s = replace(s,"  const qd_t voltage = {\n    .q = allow_q", """  qd_t stationary;
  memcpy(&stationary, &stationary_word, sizeof(stationary));
  const qd_t voltage = {
    .q = allow_q""")
    s = replace(s, "PI_Controller(pid_q, iq - measured.q) : 0,", "PI_Controller(pid_q, iq - measured.q) : stationary.q,")
    s = replace(s, ".d = magnetizing ? stationary_vd", ".d = magnetizing ? stationary.d")
    s = replace(s, "magnetizing, air56_stationary_vd, !magnetizing", "magnetizing, air56_stationary_word, !magnetizing")
    s = replace(s, "        AIR56_FLUX_VOLTAGE_COUNTS(18.0f), (index", "        ((uint32_t)AIR56_FLUX_VOLTAGE_COUNTS(18.0f) << 16), (index")
    s = replace(s, "if (clamp == 8U && !air56_start_q_enabled && FOCVars[M1].Vqd.q == 0 &&\n        FOCVars[M1].Vqd.d ==",
                  "if (clamp == 8U && !air56_start_q_enabled && air56_stationary_vd ==")
    s = replace(s, "  air56_stationary_vd = vd;", """  air56_stationary_vd = vd;
  int16_t q = 0;
  int16_t d = vd;
  if (!response_confirmed && air56_start_clamp_eighths == 8U && vd == cap)
  {
    const int u = air56_q_diag.uv_q, w = air56_q_diag.vw_q;
    /* Both independent reconstructions must request the same direction.
     * Use the smaller magnitude. Scale the fast PI integral gain by the
     * number of carriers per window, with conditional integration at the cap. */
    const int agree = u > 0 && w > 0 ? (u < w ? u : w) :
                      u < 0 && w < 0 ? (u > w ? u : w) : 0;
    const int proportional = -(agree * PID_GetKP(pPIDIq[M1])) / T_KPDIV;
    const int limit = vd / 4;
    if (!agree) { air56_probe_integral = 0; }
    else
    {
      const int step = (int)(-(int64_t)agree * PID_GetKI(pPIDIq[M1]) *
          (TF_REGULATION_RATE / MEDIUM_FREQUENCY_TASK_RATE) / T_KIDIV);
      const int prior = proportional + air56_probe_integral;
      if ((step > 0 && prior < limit) || (step < 0 && prior > -limit))
      {
        int next = air56_probe_integral + step;
        air56_probe_integral = next > limit ? limit : next < -limit ? -limit : next;
      }
    }
    int correction = proportional + air56_probe_integral;
    if ((agree > 0 && correction > 0) || (agree < 0 && correction < 0))
    {
      air56_probe_integral = 0;
      correction = proportional;
    }
    if (correction > limit) { correction = limit; }
    if (correction < -limit) { correction = -limit; }
    q = (int16_t)correction;
    /* d^2+q^2 <= vd^2. Round the voltage deduction upward. */
    d -= (q * q + vd - 1) / vd;
    air56_q_diag.disagree += (u * w < 0);
    air56_q_diag.corrected += (q != 0);
    air56_q_diag.vq = q;
    air56_q_diag.vd = d;
    if (q < air56_q_diag.min_q) { air56_q_diag.min_q = q; }
    if (q > air56_q_diag.max_q) { air56_q_diag.max_q = q; }
    air56_q_diag.last_id = id;
    air56_q_diag.last_iq = current.q;
  }
  else { air56_probe_integral = 0; }
  AIR56_PublishStationary(d, q);""")
    return s


def main():
    protected = json.loads((BASE/"preserved_inputs_sha256.json").read_text())
    assert digest(CAP/"capture.bin") == "f77ddaa00c2c4a26d4d3d8ad60a891dcc5a454a1cd499807e44bdb8f06456735"
    for file in RUN.rglob("*"):
        if file.is_file():
            protected[file.relative_to(ROOT).as_posix()] = digest(file)
    assert all(digest(ROOT/p)==h for p,h in protected.items())
    installed = json.loads((BASE/"usb_install_manifest.json").read_text())
    assert all(digest(BASE/"image"/p)==h for p,h in installed["images_sha256"].items())
    for name in ("Src","Inc","STM32CubeIDE","MCSDK_v6.4.2-Full","Drivers","UNOQ_MOTOR","libraries","web_hmi"):
        if not (OUT/name).exists():
            shutil.copytree(BASE/name,OUT/name,ignore=shutil.ignore_patterns("Debug","Release","__pycache__"))
    shutil.copyfile(BASE/"AIR56B2_profile.json",OUT/"AIR56B2_profile.json")
    (OUT/"preserved_inputs_sha256.json").write_text(json.dumps(protected,indent=2))
    for name in ("Src/mc_tasks.c","Inc/air56_lso_uno.inc","UNOQ_MOTOR/UNOQ_MOTOR.ino","web_hmi/server.py",
                 "STM32CubeIDE/STM32G431RBTX_FLASH.ld"):
        s=(BASE/name).read_text(encoding="utf8")
        if name.endswith("mc_tasks.c"):
            s=tasks(s)
        elif name.endswith(".inc"):
            s=replace(s,"    const bool clamp_page", """    const bool q_page = air56_page == 273U &&
        air56_q_diag.magic == 0x31425153U && air56_q_diag.start_ms == air56_lso_trace.start_ms;
    const bool clamp_page""")
            s=replace(s,"(clamp_page ||","(q_page || clamp_page ||")
            s=replace(s,"        if (clamp_page)", """        if (q_page) { memcpy(p + 7, &air56_q_diag, sizeof(air56_q_diag)); }
        else if (clamp_page)""")
            s=replace(s,"page_index <= 272U","page_index <= 273U")
        elif name.endswith(".ino"):
            s=replace(replace(s,"g_ma_value <= 272U","g_ma_value <= 273U"),"page>272U","page>273U")
        elif name.endswith(".py"):
            s=replace(s,"int(page[2]) <= 272","int(page[2]) <= 273")
        else:
            s=replace(s,"*(.text.TSK_HighFrequencyTask ", "*(.text.AIR56_CurrentVoltage* .text.TSK_HighFrequencyTask ")
        for old,new in zip(prev.NEW,NEW): s=s.replace(str(old),str(new))
        (OUT/name).write_text(s,encoding="utf8")
    prev.OUT=OUT
    prev.build()


if __name__=="__main__":
    main()
