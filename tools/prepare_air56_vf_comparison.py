"""Stage bounded V/f alongside the existing AIR56B2 LSO treatment."""
import json
import shutil
from hashlib import sha256

from prepare_air56_lso_adc_pair import NEW as OLD, OUT as BASE, ROOT, replace

OUT = BASE.with_name('air56_vf_comparison_r1')
NEW = (2026112327, 2026112328)

VF = '''/* 5 Hz V/f comparison using the same current acquisition and PWM driver. */
enum { AIR56_MODE_VF = 1U, AIR56_MODE_FOC = 2U };
#define AIR56_VF_PHASE_PEAK_V 15.0f
static volatile uint8_t air56_algorithm = AIR56_MODE_FOC;
static uint16_t air56_vf_millihz;
static uint32_t air56_vf_phase;
static volatile uint32_t air56_vf_increment;
static volatile int16_t air56_vf_voltage;

static void AIR56_VfRamp(void)
{
  _Static_assert(MEDIUM_FREQUENCY_TASK_RATE == 500U, "V/f ramp needs 500 Hz");
  _Static_assert(PWM_FREQUENCY == 16000U && REGULATION_EXECUTION_RATE == 1U,
                 "V/f phase accumulator needs a 16 kHz loop");
  if (air56_vf_millihz < 5000U) { air56_vf_millihz += 10U; }
  const uint32_t increment = (air56_vf_millihz * 67109U) / 250U;
  const float bus = VBS_GetAvBusVoltage_V(&BusVoltageSensor_M1._Super);
  const int16_t voltage = bus >= 250.0f && bus <= 350.0f ?
      (int16_t)(air56_vf_millihz * (AIR56_VF_PHASE_PEAK_V * 1.7320508076f * 32767.0f / 5000.0f) / bus) : 0;
  const uint32_t mask = __get_PRIMASK();
  __disable_irq();
  air56_vf_increment = increment;
  air56_vf_voltage = voltage;
  __set_PRIMASK(mask);
}

static inline alphabeta_t AIR56_VfVoltage(int16_t angle, int16_t voltage)
{
  const qd_t direct = { .q = 0, .d = voltage };
  Vector_s16_Components vector;
  memcpy(&vector, &direct, sizeof(vector));
  vector = MCM_Rev_Park_Generic(vector, angle);
  alphabeta_t command;
  memcpy(&command, &vector, sizeof(command));
  return command;
}
'''


def tasks(s):
    s = replace(s, 'static volatile uint32_t air56_adc_stamp;', VF + '\nstatic volatile uint32_t air56_adc_stamp;')
    s = replace(s, '              air56_adc_stamp = DWT->CYCCNT;\n              Mci[M1].State = START;', '''              air56_vf_millihz = 0;
              air56_vf_phase = 0;
              air56_vf_increment = 0;
              air56_vf_voltage = 0;
              air56_adc_stamp = DWT->CYCCNT;
              Mci[M1].State = START;''')
    s = replace(s, '''          else
          {
#if (defined(DEBUG_LSO))''', '''          else if (air56_algorithm == AIR56_MODE_VF)
          {
            AIR56_VfRamp();
          }
          else
          {
#if (defined(DEBUG_LSO))''')
    s = replace(s, '  const bool magnetizing = Mci[M1].State == START;', '''  if (Mci[M1].State == START && air56_algorithm == AIR56_MODE_VF)
  {
    air56_vf_phase += air56_vf_increment;
    const int16_t angle = (int16_t)(air56_vf_phase >> 16);
    FOCVars[M1].Iab = measured;
    FOCVars[M1].Ialphabeta = MCM_Clarke(measured);
    FOCVars[M1].hElAngle = angle;
    FOCVars[M1].Valphabeta = AIR56_VfVoltage(angle, air56_vf_voltage);
    return PWMC_SetPhaseVoltage(pwmcHandle[M1], FOCVars[M1].Valphabeta);
  }
  const bool magnetizing = Mci[M1].State == START;''')
    return replace(s, '    if (lso_cycles > worst_lso) { worst_lso = lso_cycles; }', '''    if (lso_cycles > worst_lso) { worst_lso = lso_cycles; }

    air56_lso_trace.rows = 0;
    air56_lso_trace.count = AIR56_TRACE_WINDOW - 1U;
    const uint32_t vf_begin = DWT->CYCCNT;
    if (!AIR56_AwaitAdcs(&air56_test_adc1, &air56_test_adc2, vf_begin, &flags1, &flags2))
    {
      code |= MC_DURATION;
    }
    PWMC_GetPhaseCurrents(&pwm._Super, &measured);
    air56_trace_current(&air56_lso_trace, measured.a, measured.b);
    if (air56_lso_overcurrent(measured.a, measured.b)) { code |= MC_OVER_CURR; }
    code |= PWMC_SetPhaseVoltage(&pwm._Super,
        AIR56_VfVoltage((int16_t)(index * 1024U), AIR56_FLUX_VOLTAGE_COUNTS(AIR56_VF_PHASE_PEAK_V)));
    const uint32_t vf_log = DWT->CYCCNT;
    air56_trace_cycles(&air56_lso_trace, vf_log, vf_log - vf_begin, code);
    air56_trace_total(&air56_lso_trace, 0U, DWT->CYCCNT - vf_begin);
    const uint32_t vf_cycles = DWT->CYCCNT - vf_begin;
    if (vf_cycles > worst) { worst = vf_cycles; }''')


def protocol(s):
    s = replace(s, 'ref > 0 ? (uint16_t)(ref * 10) : 0U, 2);',
                'air56_algorithm == AIR56_MODE_VF ? air56_vf_millihz / 10U :\n            ref > 0 ? (uint16_t)(ref * 10) : 0U, 2);')
    s = replace(s, '    p[4] = 2; /* FOC only */\n    p[5] = 2; /* LSO uses the existing bounded FOC route */',
                '    p[4] = AIR56_MODE_VF | AIR56_MODE_FOC;\n    p[5] = air56_algorithm;')
    s = replace(s, 'p[6] == 3 && p[7] == 2 &&',
                'p[6] == 3 && (p[7] == AIR56_MODE_VF || p[7] == AIR56_MODE_FOC) &&')
    s = replace(s, 'flags == 1 && mode == 6 && air56_frequency(p) == 5000U',
                'flags == 1 && mode == (air56_algorithm == AIR56_MODE_VF ? 3U : 6U) &&\n                       air56_frequency(p) == 5000U')
    s = replace(s, '    if (page && no_pwm && !air56_lso_trace.active)', '''    const bool selected = select && no_pwm && !air56_lso_trace.active &&
        Mci[M1].State == IDLE && Mci[M1].DirectCommand == MCI_NO_COMMAND;
    if (selected)
    {
        air56_algorithm = p[7];
    }
    if (page && no_pwm && !air56_lso_trace.active)''')
    s = replace(s, 'if (off || select) { air56_off_seen', 'if (off || selected) { air56_off_seen')
    s = replace(s, '|| off || select || clear)', '|| off || selected || clear)')
    return replace(s, '        MCI_ExecSpeedRamp(&Mci[M1], 50, 1000); /* 0.1 Hz mechanical units, one pole pair */', '''        if (air56_algorithm == AIR56_MODE_FOC)
        {
            MCI_ExecSpeedRamp(&Mci[M1], 50, 1000); /* 0.1 Hz mechanical, one pole pair */
        }''')


def uno(s):
    s = replace(s, '  if(algo!=2)return false;', '  if(algo!=1&&algo!=2)return false;')
    return replace(s, '  if(g_freq_cmd != 5.0f)return "LSO trial requires 5 Hz";', '''  if(g_freq_cmd != 5.0f || g_manual_scalar_mode || g_run_limit_ms != 5000U)
    return "bounded trial requires 5 Hz and 5000 ms";
  if(!g_research_caps.profile_ready || !(g_research_caps.experiment_flags & 1U))
    return "native timing not qualified";''')


def hmi(s):
    s = replace(s, "data.get('research_native_caps')==2", "data.get('research_native_caps')==3")
    s = replace(s, 'status.get("research_native_caps")!=2', 'status.get("research_native_caps")!=3')
    s = replace(s, '        ready=False  # LSO-only capability', '''        ready=name=='VF_FIXED' and native and bool(data.get('foc_experiment_flags',0)&1) and not data.get('foc_timing_fault',0)''')
    s = replace(s, "else 'Алгоритм доступен; перед пуском проверяются питание, токи и защиты.'",
                "else 'V/f: 5 Гц, 5 с, без нагрузки; без оценки оборотов.'")
    return replace(s, 'algorithm not in (1,2,3,4):\n                self._send_json',
                'algorithm not in (1,2):\n                self._send_json')


def main():
    seal = json.loads((BASE / 'verification.json').read_text(encoding='utf8'))
    assert seal['passed'] and seal['pair'] == list(OLD)
    files = {BASE / 'image' / path: digest for path, digest in seal['images_sha256'].items()}
    files[BASE / 'web_hmi/server.py'] = seal['web_hmi_sha256']
    for path, digest in files.items():
        assert sha256(path.read_bytes()).hexdigest() == digest, path

    saved = json.loads((BASE / 'preserved_inputs_sha256.json').read_text(encoding='utf8'))
    for run in [*OUT.parent.glob('lso_23*'), BASE / 'hardware_install_r1']:
        for path in run.rglob('*'):
            if path.is_file():
                saved[path.relative_to(ROOT).as_posix()] = sha256(path.read_bytes()).hexdigest()

    OUT.mkdir()
    for name in ('Drivers', 'Inc', 'MCSDK_v6.4.2-Full', 'Src', 'STM32CubeIDE', 'UNOQ_MOTOR', 'libraries', 'web_hmi'):
        shutil.copytree(BASE / name, OUT / name, ignore=shutil.ignore_patterns('Debug', 'Release', '__pycache__'))
    for name in ('ACIM-AIR56B2-LSO_FOC.ioc', 'AIR56B2_profile.json'):
        shutil.copyfile(BASE / name, OUT / name)
    edits = {'Src/mc_tasks.c': tasks, 'Inc/air56_lso_uno.inc': protocol,
             'UNOQ_MOTOR/UNOQ_MOTOR.ino': uno, 'web_hmi/server.py': hmi}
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
