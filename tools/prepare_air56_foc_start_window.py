"""Stage coherent current windows and neutral Q during FOC magnetization."""
import json
import shutil
from hashlib import sha256

from prepare_air56_vf_comparison import OUT as NATIVE, ROOT, replace
from prepare_air56_vf_receiver import NEW as OLD, OUT as SUPERVISOR

OUT = NATIVE.with_name('air56_foc_start_window_r1')
NEW = (2026112331, 2026112332)

WINDOW = '''
enum { AIR56_START_MIN_SAMPLES = 24, AIR56_START_MAX_SAMPLES = 40 };
typedef struct {
  int32_t d, q;
  uint16_t samples;
} air56_start_window_t;
static volatile air56_start_window_t air56_start_window;
static volatile bool air56_start_q_enabled;

typedef struct {
  uint32_t magic, start_ms, accepted, rejected, samples, neutral_q_samples;
  uint16_t min_samples, max_samples;
  int16_t min_id, max_id;
} air56_start_window_record;
#define AIR56_START_WINDOW_MAGIC 0x31574d46U /* FMW1 */
_Static_assert(sizeof(air56_start_window_record) == 32, "FOC acquisition diagnostic must fit one page");
static air56_start_window_record air56_avg_diag __attribute__((section(".ccmram.air56_start_record")));

static inline void AIR56_AccumulateStart(volatile air56_start_window_t *window, qd_t sample)
{
  if (window->samples <= AIR56_START_MAX_SAMPLES)
  {
    window->d += sample.d;
    window->q += sample.q;
    ++window->samples;
  }
}

static bool AIR56_GetStartMean(const air56_start_window_t *window, qd_t *mean)
{
  const uint16_t n = window->samples;
  if (n < AIR56_START_MIN_SAMPLES || n > AIR56_START_MAX_SAMPLES)
  {
    ++air56_avg_diag.rejected;
    return false;
  }
  mean->d = (int16_t)(window->d / n);
  mean->q = (int16_t)(window->q / n);
  ++air56_avg_diag.accepted;
  air56_avg_diag.samples += n;
  if (!air56_start_q_enabled) { air56_avg_diag.neutral_q_samples += n; }
  if (n < air56_avg_diag.min_samples) { air56_avg_diag.min_samples = n; }
  if (n > air56_avg_diag.max_samples) { air56_avg_diag.max_samples = n; }
  if (mean->d < air56_avg_diag.min_id) { air56_avg_diag.min_id = mean->d; }
  if (mean->d > air56_avg_diag.max_id) { air56_avg_diag.max_id = mean->d; }
  return true;
}
'''


def native_tasks(s):
    s = replace(s, '} air56_start_sample;\n', '} air56_start_sample;\n' + WINDOW)
    s = s.replace('ACIM_IsMagnetized(const air56_start_sample *sample)',
                  'ACIM_IsMagnetized(const air56_start_sample *sample, qd_t current)')
    s = replace(s, '              air56_start_latest = (air56_start_sample){0};', '''              air56_start_latest = (air56_start_sample){0};
              air56_start_window = (air56_start_window_t){0};
              air56_start_q_enabled = false;
              air56_avg_diag = (air56_start_window_record){.magic = AIR56_START_WINDOW_MAGIC,
                  .start_ms = air56_lso_trace.start_ms, .min_samples = UINT16_MAX,
                  .min_id = INT16_MAX, .max_id = INT16_MIN};''')
    s = replace(s, '''            const air56_start_sample sample = air56_start_latest;
            __set_PRIMASK(mask);
            if (ACIM_IsMagnetized(&sample))''', '''            const air56_start_sample sample = air56_start_latest;
            const air56_start_window_t window = air56_start_window;
            air56_start_window = (air56_start_window_t){0};
            __set_PRIMASK(mask);
            qd_t mean;
            const bool coherent = AIR56_GetStartMean(&window, &mean);
            if (!coherent)
            {
              ++air56_flux_checks;
              bACIM_MagnValidCount = 0;
              air56_step_window.response_streak = 0;
            }
            if (coherent && ACIM_IsMagnetized(&sample, mean))''')
    s = replace(s, 'Convert_s16_to_A(sample.current);', 'Convert_s16_to_A(mean);')
    s = replace(s, 'DEFAULT_FLUX_COMPONENT_A - sample.current.d;', 'DEFAULT_FLUX_COMPONENT_A - mean.d;')
    s = replace(s, '  const qd_t current = sample->current;\n', '')
    s = replace(s, '  air56_step_window.checks = air56_flux_checks;', '  ++air56_step_window.checks;')
    s = replace(s, 'The fast q loop, raw current\n   * trip, ADC aperture planner and handoff qualification keep running.',
                'The q loop engages after current response. The raw current trip,\n   * ADC aperture planner and handoff qualification keep running.')
    s = replace(s, '      air56_step_window.response_tick = air56_flux_checks;',
                '      air56_step_window.response_tick = air56_step_window.checks;\n      air56_start_q_enabled = true;')
    s = replace(s, '  const bool iq_ready = current.q >= -iq_limit && current.q <= iq_limit;', '''  const bool iq_ready = current.q >= -iq_limit && current.q <= iq_limit &&
      sample->current.q >= -iq_limit && sample->current.q <= iq_limit;''')
    s = replace(s, '  const bool iq_allows_raise = air56_abs_i16(current.q) <= AIR56_FLUX_IQ_FOR_STEP;', '''  const bool iq_allows_raise = air56_abs_i16(current.q) <= AIR56_FLUX_IQ_FOR_STEP &&
      air56_abs_i16(sample->current.q) <= AIR56_FLUX_IQ_FOR_STEP;''')
    s = replace(s, 'air56_abs_i16(current.q) > air56_abs_i16(air56_start_q.iq_peak)',
                'air56_abs_i16(sample->current.q) > air56_abs_i16(air56_start_q.iq_peak)')
    s = replace(s, 'air56_start_q.iq_peak = current.q;\n      air56_start_q.id_at_peak = current.d;',
                'air56_start_q.iq_peak = sample->current.q;\n      air56_start_q.id_at_peak = sample->current.d;')
    s = replace(s, 'bool magnetizing, int16_t stationary_vd)', 'bool magnetizing, int16_t stationary_vd, bool allow_q)')
    s = replace(s, '.q = PI_Controller(pid_q, iq - measured.q),', '.q = allow_q ? PI_Controller(pid_q, iq - measured.q) : 0,')
    s = replace(s, 'pPIDId[M1], magnetizing, air56_stationary_vd);',
                'pPIDId[M1], magnetizing, air56_stationary_vd, !magnetizing || air56_start_q_enabled);')
    s = replace(s, '    air56_start_latest = (air56_start_sample){ .current',
                '    AIR56_AccumulateStart(&air56_start_window, FOCVars[M1].Iqd);\n    air56_start_latest = (air56_start_sample){ .current')
    s = replace(s, '&foc, &iq, &id, false, 0);', '&foc, &iq, &id, false, 0, true);')
    return replace(s, '    if (vf_cycles > worst) { worst = vf_cycles; }', '''    if (vf_cycles > worst) { worst = vf_cycles; }

    air56_start_window_t test_window = { .samples = AIR56_START_MIN_SAMPLES };
    air56_lso_trace.rows = 0;
    air56_lso_trace.count = AIR56_TRACE_WINDOW - 1U;
    const uint32_t start_begin = DWT->CYCCNT;
    if (!AIR56_AwaitAdcs(&air56_test_adc1, &air56_test_adc2, start_begin, &flags1, &flags2))
    {
      code |= MC_DURATION;
    }
    PWMC_GetPhaseCurrents(&pwm._Super, &measured);
    air56_trace_current(&air56_lso_trace, measured.a, measured.b);
    if (air56_lso_overcurrent(measured.a, measured.b)) { code |= MC_OVER_CURR; }
    const alphabeta_t align = AIR56_CurrentVoltage(measured, 0, &foc, &iq, &id, true,
        AIR56_FLUX_VOLTAGE_COUNTS(18.0f), (index & 1U) != 0U);
    AIR56_AccumulateStart(&test_window, foc.Iqd);
    code |= PWMC_SetPhaseVoltage(&pwm._Super, align);
    const uint32_t start_log = DWT->CYCCNT;
    air56_trace_cycles(&air56_lso_trace, start_log, start_log - start_begin, code);
    air56_trace_total(&air56_lso_trace, 0U, DWT->CYCCNT - start_begin);
    const uint32_t start_cycles = DWT->CYCCNT - start_begin;
    if (start_cycles > worst) { worst = start_cycles; }''')


def pages(s):
    s = replace(s, '    const bool adc_pair_page', '''    const bool average_page = air56_avg_diag.magic == AIR56_START_WINDOW_MAGIC &&
        air56_avg_diag.start_ms == air56_lso_trace.start_ms && air56_page == 266U;
    const bool adc_pair_page''')
    s = replace(s, '(adc_pair_page || step_page', '(average_page || adc_pair_page || step_page')
    s = replace(s, '        if (adc_pair_page)', '''        if (average_page)
        {
            memcpy(p + 7, &air56_avg_diag, sizeof(air56_avg_diag));
        }
        else if (adc_pair_page)''')
    return replace(s, 'page_index <= 265U', 'page_index <= 266U')


def main():
    seal = json.loads((SUPERVISOR / 'verification.json').read_text())
    for name, digest in seal['images_sha256'].items():
        assert sha256((SUPERVISOR / 'image' / name).read_bytes()).hexdigest() == digest
    assert sha256((SUPERVISOR / 'web_hmi/server.py').read_bytes()).hexdigest() == seal['web_hmi_sha256']
    saved = json.loads((SUPERVISOR / 'preserved_inputs_sha256.json').read_text())
    for run in [SUPERVISOR / 'hardware_install_r1', *OUT.parent.glob('vf_2328_5hz_*')]:
        for path in run.rglob('*'):
            if path.is_file():
                saved[path.relative_to(ROOT).as_posix()] = sha256(path.read_bytes()).hexdigest()
    OUT.mkdir()
    for name in ('Drivers', 'Inc', 'MCSDK_v6.4.2-Full', 'Src', 'STM32CubeIDE', 'libraries', 'UNOQ_MOTOR', 'web_hmi'):
        base = SUPERVISOR if name in ('UNOQ_MOTOR','web_hmi') else NATIVE
        shutil.copytree(base / name, OUT / name, ignore=shutil.ignore_patterns('Debug','Release','__pycache__'))
    shutil.copyfile(NATIVE / 'AIR56B2_profile.json', OUT / 'AIR56B2_profile.json')
    edits = {
        'Src/mc_tasks.c': native_tasks,
        'Inc/air56_lso_uno.inc': pages,
        'UNOQ_MOTOR/UNOQ_MOTOR.ino': lambda s: replace(replace(s, 'g_ma_value <= 265U', 'g_ma_value <= 266U'),
                                                    'page>265U', 'page>266U'),
        'web_hmi/server.py': lambda s: replace(s, 'int(page[2]) <= 265', 'int(page[2]) <= 266'),
    }
    for name, edit in edits.items():
        path = OUT / name
        source = path.read_text(encoding='utf8')
        for old, new in zip(OLD, NEW):
            source = source.replace(str(old), str(new))
        path.write_text(edit(source), encoding='utf8')
    (OUT / 'preserved_inputs_sha256.json').write_text(json.dumps(saved, indent=2)+'\n', encoding='utf8')
    print(OUT)


if __name__ == '__main__':
    main()
