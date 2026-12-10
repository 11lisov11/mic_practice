"""Stage the 2321/2322 stationary-voltage window and its telemetry."""
import json
import shutil
from hashlib import sha256

from prepare_air56_lso_flux_voltage import OUT as FLUX_OUT, ROOT, replace

BASE = FLUX_OUT.with_name('air56_lso_flux_voltage_clear_r1')
OUT = BASE.with_name('air56_lso_step_window_r1')
OLD = (2026112319, 2026112320)
NEW = (2026112321, 2026112322)


def tasks(source):
    source = replace(source, 'static int32_t air56_flux_id_sum, air56_flux_iq_sum;',
                     'static int32_t air56_flux_id_sum, air56_flux_iq_sum, air56_flux_vd_sum;')
    source = replace(source, 'enum { AIR56_MAGNETIZATION_STEPS', '''typedef struct {
  uint32_t magic, start_ms;
  uint16_t checks, ramp, iq_blocked, id_blocked, cap_reached, windows, voltage_blocked, max_window;
  int16_t vd_min, vd_max, window_mean, window_limit;
} air56_step_window_record;
#define AIR56_STEP_WINDOW_MAGIC 0x3157534cU /* LSW1 */
_Static_assert(sizeof(air56_step_window_record) == 32, "Step window record must fit one page");
static air56_step_window_record air56_step_window __attribute__((section(".ccmram.air56_start_record")));

enum { AIR56_MAGNETIZATION_STEPS''')
    source = replace(source, '''              const int16_t voltage_limit = AIR56_FLUX_VOLTAGE_COUNTS(AIR56_FLUX_VOLTAGE_INITIAL);''',
                     '''              air56_step_window = (air56_step_window_record){ .magic = AIR56_STEP_WINDOW_MAGIC,
                  .start_ms = air56_lso_trace.start_ms, .vd_min = INT16_MAX, .vd_max = INT16_MIN };
              const int16_t voltage_limit = AIR56_FLUX_VOLTAGE_COUNTS(AIR56_FLUX_VOLTAGE_INITIAL);''')
    start = source.index('  if (air56_flux_step < AIR56_FLUX_VOLTAGE_STEPS')
    end = source.index('  if (air56_magnetization_steps == AIR56_MAGNETIZATION_STEPS && in_band && iq_ready)', start)
    return source[:start] + '''  const int16_t vd = sample->voltage.d;
  const bool ramp_done = air56_magnetization_steps == AIR56_MAGNETIZATION_STEPS;
  const bool iq_allows_step = air56_abs_i16(current.q) <= AIR56_FLUX_IQ_FOR_STEP;
  const bool below_cap = air56_flux_step < AIR56_FLUX_VOLTAGE_STEPS;
  ++air56_step_window.checks;
  if (!ramp_done) { ++air56_step_window.ramp; }
  else if (!iq_allows_step) { ++air56_step_window.iq_blocked; }
  else if (id >= id_low) { ++air56_step_window.id_blocked; }
  else if (!below_cap) { ++air56_step_window.cap_reached; }
  if (below_cap && ramp_done && id < id_low && iq_allows_step)
  {
    if (air56_flux_saturated == 0U)
    {
      air56_flux_id_sum = air56_flux_iq_sum = air56_flux_vd_sum = 0;
    }
    if (vd < air56_step_window.vd_min) { air56_step_window.vd_min = vd; }
    if (vd > air56_step_window.vd_max) { air56_step_window.vd_max = vd; }
    air56_flux_id_sum += id;
    air56_flux_iq_sum += current.q;
    air56_flux_vd_sum += vd;
    if (++air56_flux_saturated > air56_step_window.max_window)
    {
      air56_step_window.max_window = air56_flux_saturated;
    }
    if (air56_flux_saturated == AIR56_FLUX_SATURATION_STEPS)
    {
      ++air56_step_window.windows;
      air56_step_window.window_mean = air56_flux_vd_sum / AIR56_FLUX_SATURATION_STEPS;
      air56_step_window.window_limit = limit;
      air56_flux_saturated = 0U;
      /* Require at least 90% of the positive clamp over the whole window.
       * Current qualification still applies to every sample. Short Vd dips
       * caused by current feedback can no longer reset a whole window.
       */
      if (10 * air56_flux_vd_sum >= 9 * limit * AIR56_FLUX_SATURATION_STEPS)
      {
        air56_flux_record.id_mean[air56_flux_step] = air56_flux_id_sum / AIR56_FLUX_SATURATION_STEPS;
        air56_flux_record.iq_mean[air56_flux_step] = air56_flux_iq_sum / AIR56_FLUX_SATURATION_STEPS;
        air56_flux_record.steps = ++air56_flux_step;
        const int16_t updated = AIR56_FLUX_VOLTAGE_COUNTS(AIR56_FLUX_VOLTAGE_INITIAL +
            AIR56_FLUX_VOLTAGE_STEP * air56_flux_step);
        const uint32_t mask = __get_PRIMASK();
        __disable_irq();
        PID_SetUpperIntegralTermLimit(pPIDId[M1], (int32_t)updated * F_KIDIV);
        PID_SetUpperOutputLimit(pPIDId[M1], updated);
        __set_PRIMASK(mask);
      }
      else
      {
        ++air56_step_window.voltage_blocked;
      }
    }
  }
  else
  {
    air56_flux_saturated = 0U;
  }
''' + source[end:]


def pages(source):
    source = replace(source, '    const bool flux_page', '''    const bool step_page = air56_step_window.magic == AIR56_STEP_WINDOW_MAGIC &&
        air56_step_window.start_ms == air56_lso_trace.start_ms && air56_page == 264U;
    const bool flux_page''')
    source = replace(source, '(flux_page || start_q_page', '(step_page || flux_page || start_q_page')
    source = replace(source, '        if (flux_page)', '''        if (step_page)
        {
            memcpy(p + 7, &air56_step_window, sizeof(air56_step_window));
        }
        else if (flux_page)''')
    return replace(source, 'page_index <= 263U', 'page_index <= 264U')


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
    edits = {
        'Src/mc_tasks.c': tasks,
        'Inc/air56_lso_uno.inc': pages,
        'UNOQ_MOTOR/UNOQ_MOTOR.ino': lambda s: replace(replace(s, 'g_ma_value <= 263U', 'g_ma_value <= 264U'),
                                                    'page>263U', 'page>264U'),
        'web_hmi/server.py': lambda s: replace(s, 'int(page[2]) <= 263', 'int(page[2]) <= 264'),
    }
    for name, edit in edits.items():
        path = OUT / name
        source = path.read_text(encoding='utf8')
        for old, new in zip(OLD, NEW):
            source = source.replace(str(old), str(new))
        path.write_text(edit(source), encoding='utf8')
    (OUT / 'preserved_inputs_sha256.json').write_text(json.dumps(saved, indent=2) + '\n', encoding='utf8')
    print(OUT)


if __name__ == '__main__':
    main()
