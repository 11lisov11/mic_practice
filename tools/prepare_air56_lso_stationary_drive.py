"""Stage the bounded fixed-angle voltage controller and record its current response."""
import json
import shutil
from hashlib import sha256

from prepare_air56_lso_step_window import OUT as BASE, NEW as OLD, ROOT, replace

OUT = BASE.with_name('air56_lso_stationary_drive_r1')
NEW = (2026112323, 2026112324)


def tasks(source):
    start = source.index('static volatile int16_t air56_magnetization_id;')
    end = source.index('static float air56_observer_loss_counts;', start)
    source = source[:start] + '''static volatile int16_t air56_stationary_vd;
static uint16_t air56_flux_checks;
static float air56_stationary_id;
''' + source[end:]
    source = replace(source, '  AIR56_FLUX_SATURATION_STEPS = MEDIUM_FREQUENCY_TASK_RATE / 50, /* 20 ms */',
                     '''  AIR56_RESPONSE_TICKS = MEDIUM_FREQUENCY_TASK_RATE / 50, /* 20 ms */
  AIR56_NO_RESPONSE_V = 18,
  AIR56_MAX_STATIONARY_V = 24,
  AIR56_RESPONSE_COUNTS = CURRENT_CONV_FACTOR / 9, /* 0.11 A sustained */''')
    start = source.index('typedef struct {\n  uint32_t magic, start_ms;\n  uint16_t checks, ramp')
    end = source.index('enum { AIR56_MAGNETIZATION_STEPS', start)
    source = source[:start] + '''typedef struct {
  uint32_t magic, start_ms;
  uint16_t checks, iq_blocked, response_streak, max_response_streak, plateau_ticks;
  uint16_t response_tick, no_response_cap_checks, full_cap_checks;
  int16_t vd_min, vd_max, mean_id_min, mean_id_max;
} air56_step_window_record;
#define AIR56_STEP_WINDOW_MAGIC 0x3257534cU /* LSW2 */
_Static_assert(sizeof(air56_step_window_record) == 32, "Stationary drive record must fit one page");
static air56_step_window_record air56_step_window __attribute__((section(".ccmram.air56_start_record")));

''' + source[end:]
    source = replace(source, '''              air56_magnetization_id = 0;
              air56_flux_checks = 0;
              air56_flux_saturated = 0;
              air56_flux_step = 0;''', '''              air56_stationary_vd = 0;
              air56_stationary_id = 0.0f;
              air56_flux_checks = 0;''')
    source = replace(source, '''.start_ms = air56_lso_trace.start_ms, .vd_min = INT16_MAX, .vd_max = INT16_MIN };''',
                     '''.start_ms = air56_lso_trace.start_ms, .vd_min = INT16_MAX, .vd_max = INT16_MIN,
                  .mean_id_min = INT16_MAX, .mean_id_max = INT16_MIN };''')
    source = replace(source, '''              AIR56_CurrentPILimits(pPIDIq[M1], INT16_MAX, T_KIDIV);
              AIR56_CurrentPILimits(pPIDId[M1], INT16_MAX, F_KIDIV);
              Mci[M1].State = RUN;''', '''              AIR56_CurrentPILimits(pPIDIq[M1], INT16_MAX, T_KIDIV);
              AIR56_CurrentPILimits(pPIDId[M1], INT16_MAX, F_KIDIV);
              /* Preserve the voltage through the switch to the fast current PI. */
              const int32_t error = DEFAULT_FLUX_COMPONENT_A - sample.current.d;
              const int32_t proportional = (PID_GetKP(pPIDId[M1]) * error) / F_KPDIV;
              PID_SetIntegralTerm(pPIDId[M1], (sample.voltage.d - proportional) * F_KIDIV);
              Mci[M1].State = RUN;''')
    source = replace(source, '''    FOCVars_t *foc, PID_Handle_t *pid_q, PID_Handle_t *pid_d, int16_t id_ref)''',
                     '''    FOCVars_t *foc, PID_Handle_t *pid_q, PID_Handle_t *pid_d, bool magnetizing, int16_t stationary_vd)''')
    source = replace(source, '''    .d = PI_Controller(pid_d, (int32_t)id_ref - measured.d)''',
                     '''    .d = magnetizing ? stationary_vd : PI_Controller(pid_d, DEFAULT_FLUX_COMPONENT_A - measured.d)''')
    source = replace(source, '''  const int16_t id_ref = magnetizing ? air56_magnetization_id : DEFAULT_FLUX_COMPONENT_A;
  const alphabeta_t applied = AIR56_CurrentVoltage(measured, angle, &FOCVars[M1], pPIDIq[M1], pPIDId[M1], id_ref);''',
                     '''  const alphabeta_t applied = AIR56_CurrentVoltage(measured, angle, &FOCVars[M1], pPIDIq[M1],
      pPIDId[M1], magnetizing, air56_stationary_vd);''')
    source = replace(source, '''        ACIM_LSO_GetElAngle(&lso), &foc, &iq, &id, DEFAULT_FLUX_COMPONENT_A);''',
                     '''        ACIM_LSO_GetElAngle(&lso), &foc, &iq, &id, false, 0);''')
    source = replace(source, '''    air56_magnetization_id = (int16_t)(DEFAULT_FLUX_COMPONENT_A * air56_magnetization_steps / AIR56_MAGNETIZATION_STEPS);
''', '')
    start = source.index('  ++air56_flux_checks;')
    end = source.index('  if (air56_magnetization_steps == AIR56_MAGNETIZATION_STEPS && in_band && iq_ready)', start)
    return source[:start] + '''  /* A separate slew-limited controller drives the fixed stator field during
   * START. Incremental voltage uses averaged Id. The fast q loop, raw current
   * trip, ADC aperture planner and handoff qualification keep running.
   * Without sustained positive Id, 18 V is the ceiling and RUN is inhibited.
   */
  ++air56_flux_checks;
  air56_step_window.checks = air56_flux_checks;
  air56_stationary_id += 0.25f * (id - air56_stationary_id);
  const int16_t id_mean = (int16_t)air56_stationary_id;
  if (id_mean < air56_step_window.mean_id_min) { air56_step_window.mean_id_min = id_mean; }
  if (id_mean > air56_step_window.mean_id_max) { air56_step_window.mean_id_max = id_mean; }
  if (sample->voltage.d < air56_step_window.vd_min) { air56_step_window.vd_min = sample->voltage.d; }
  if (sample->voltage.d > air56_step_window.vd_max) { air56_step_window.vd_max = sample->voltage.d; }
  const bool iq_allows_raise = air56_abs_i16(current.q) <= AIR56_FLUX_IQ_FOR_STEP;
  if (!iq_allows_raise) { ++air56_step_window.iq_blocked; }
  if (id_mean >= AIR56_RESPONSE_COUNTS && iq_allows_raise && sample->voltage.d > 0)
  {
    if (air56_step_window.response_streak < AIR56_RESPONSE_TICKS)
    {
      ++air56_step_window.response_streak;
    }
    if (air56_step_window.response_streak > air56_step_window.max_response_streak)
    {
      air56_step_window.max_response_streak = air56_step_window.response_streak;
    }
    if (air56_step_window.response_streak == AIR56_RESPONSE_TICKS && !air56_step_window.response_tick)
    {
      air56_step_window.response_tick = air56_flux_checks;
    }
  }
  else
  {
    air56_step_window.response_streak = 0;
  }
  const bool response_confirmed = air56_step_window.response_tick != 0U;
  const int16_t cap = AIR56_FLUX_VOLTAGE_COUNTS(response_confirmed ?
      AIR56_MAX_STATIONARY_V : AIR56_NO_RESPONSE_V);
  const int32_t ref = (int32_t)id_ref * air56_magnetization_steps / AIR56_MAGNETIZATION_STEPS;
  int32_t delta = (ref - id_mean) / 12;
  if (!iq_allows_raise && delta > 0) { delta = 0; }
  if (delta > 65) { delta = 65; }
  if (delta < -65) { delta = -65; }
  const int32_t target = air56_stationary_vd + delta;
  const int16_t vd = target <= 0 ? 0 : target >= cap ? cap : (int16_t)target;
  air56_stationary_vd = vd;
  if (vd == cap)
  {
    ++air56_step_window.plateau_ticks;
    if (response_confirmed) { ++air56_step_window.full_cap_checks; }
    else { ++air56_step_window.no_response_cap_checks; }
  }
  if (air56_flux_record.steps < AIR56_FLUX_VOLTAGE_STEPS)
  {
    const int16_t next_report = AIR56_FLUX_VOLTAGE_COUNTS(AIR56_FLUX_VOLTAGE_INITIAL +
        AIR56_FLUX_VOLTAGE_STEP * air56_flux_record.steps);
    if (sample->voltage.d >= next_report)
    {
      air56_flux_record.id_mean[air56_flux_record.steps] = id_mean;
      air56_flux_record.iq_mean[air56_flux_record.steps++] = current.q;
    }
  }
''' + source[end:].replace('&& in_band && iq_ready)', '&& in_band && iq_ready && response_confirmed)', 1)


def main():
    report = json.loads((BASE / 'verification.json').read_text(encoding='utf8'))
    assert report['passed'] and report['pair'] == list(OLD)
    for name, digest in report['images_sha256'].items():
        assert sha256((BASE / 'image' / name).read_bytes()).hexdigest() == digest
    assert sha256((BASE / 'web_hmi/server.py').read_bytes()).hexdigest() == report['web_hmi_sha256']
    saved = json.loads((BASE / 'preserved_inputs_sha256.json').read_text(encoding='utf8'))
    for run in OUT.parent.glob('lso_23*'):
        for path in run.rglob('*'):
            if path.is_file():
                saved[path.relative_to(ROOT).as_posix()] = sha256(path.read_bytes()).hexdigest()
    OUT.mkdir()
    for name in ('Drivers', 'Inc', 'MCSDK_v6.4.2-Full', 'Src', 'STM32CubeIDE', 'UNOQ_MOTOR', 'libraries', 'web_hmi'):
        shutil.copytree(BASE / name, OUT / name, ignore=shutil.ignore_patterns('Debug', 'Release', '__pycache__'))
    for name in ('ACIM-AIR56B2-LSO_FOC.ioc', 'AIR56B2_profile.json'):
        shutil.copyfile(BASE / name, OUT / name)
    for name in ('Src/mc_tasks.c', 'Inc/air56_lso_uno.inc', 'UNOQ_MOTOR/UNOQ_MOTOR.ino', 'web_hmi/server.py'):
        path = OUT / name
        source = path.read_text(encoding='utf8')
        for old, new in zip(OLD, NEW):
            source = source.replace(str(old), str(new))
        path.write_text(tasks(source) if name == 'Src/mc_tasks.c' else source, encoding='utf8')
    (OUT / 'preserved_inputs_sha256.json').write_text(json.dumps(saved, indent=2) + '\n', encoding='utf8')
    print(OUT)


if __name__ == '__main__':
    main()
