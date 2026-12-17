"""Prepare a guarded stationary voltage ramp for the AIR56B2 LSO release."""
import json
import shutil
from hashlib import sha256

from prepare_air56_lso_adc_window import NEW as OLD, OUT as BASE, ROOT, replace

OUT = BASE.with_name('air56_lso_flux_voltage_r1')
NEW = (2026112317, 2026112318)
LSO = 'MCSDK_v6.4.2-Full/MotorControl/MCSDK/MCLibACIM/Any/Src/acim_lso_foc.c'


def tasks(source):
    source = replace(source, 'static volatile int16_t air56_magnetization_id;', '''static volatile int16_t air56_magnetization_id;
static uint16_t air56_flux_checks, air56_flux_saturated;
static int32_t air56_flux_id_sum, air56_flux_iq_sum;
static uint8_t air56_flux_step;
static float air56_observer_loss_counts;
static float air56_flux_residual_sum, air56_flux_window_id, air56_flux_window_flux;

enum {
  AIR56_FLUX_VOLTAGE_INITIAL = 14,
  AIR56_FLUX_VOLTAGE_STEP = 2,
  AIR56_FLUX_VOLTAGE_STEPS = 5,
  AIR56_FLUX_SATURATION_STEPS = MEDIUM_FREQUENCY_TASK_RATE / 50, /* 20 ms */
  AIR56_FLUX_TIMEOUT_STEPS = MEDIUM_FREQUENCY_TASK_RATE * 2 / 5, /* 400 ms */
  AIR56_FLUX_IQ_FOR_STEP = CURRENT_CONV_FACTOR / 4 /* 0.25 A, qualification unchanged */
};

#define AIR56_FLUX_VOLTAGE_COUNTS(v) ((int16_t)((v) * 1.7320508076f * 32767.0f / 350.0f))

typedef struct {
  uint32_t magic, start_ms;
  int16_t id_mean[AIR56_FLUX_VOLTAGE_STEPS], iq_mean[AIR56_FLUX_VOLTAGE_STEPS];
  uint8_t steps, result; /* 1: qualified, 2: stationary time limit */
  uint16_t observer_loss_mV;
} air56_flux_voltage_record;
#define AIR56_FLUX_VOLTAGE_MAGIC 0x3156464cU /* LFV1 */
_Static_assert(sizeof(air56_flux_voltage_record) == 32, "Flux voltage record must fit one page");
static air56_flux_voltage_record air56_flux_record __attribute__((section(".ccmram.air56_start_record")));''')
    start = source.index('              /* About 6.2 V holds')
    end = source.index('              air56_start_latest', start)
    source = source[:start] + '''              air56_flux_checks = 0;
              air56_flux_saturated = 0;
              air56_flux_step = 0;
              air56_observer_loss_counts = 0.0f;
              air56_flux_record = (air56_flux_voltage_record){ .magic = AIR56_FLUX_VOLTAGE_MAGIC,
                  .start_ms = air56_lso_trace.start_ms };
              const int16_t voltage_limit = AIR56_FLUX_VOLTAGE_COUNTS(AIR56_FLUX_VOLTAGE_INITIAL);
              AIR56_CurrentPILimits(pPIDIq[M1], voltage_limit, T_KIDIV);
              AIR56_CurrentPILimits(pPIDId[M1], voltage_limit, F_KIDIV);
''' + source[end:]
    source = replace(source, '            if (ACIM_IsMagnetized(&sample))\n            {',
                     '''            if (ACIM_IsMagnetized(&sample))
            {
              air56_flux_record.result = 1U;''')
    source = replace(source, '''                air56_start_record.speed_target = Mci[M1].hFinalSpeed;
              }
            }
#endif''', '''                air56_start_record.speed_target = Mci[M1].hFinalSpeed;
              }
            }
            else if (air56_flux_checks >= AIR56_FLUX_TIMEOUT_STEPS)
            {
              air56_flux_record.result = 2U;
              LL_TIM_DisableAllOutputs(TIM1);
              MCI_FaultProcessing(&Mci[M1], MC_START_UP, 0U);
              air56_run_started = false;
              if (air56_lso_trace.active)
              {
                air56_lso_trace.first_fault = MC_START_UP;
                air56_capture_finish(AIR56_END_FAULT, HAL_GetTick());
              }
            }
#endif''')
    source = replace(source, '''  const bool iq_ready = current.q >= -iq_limit && current.q <= iq_limit;
''', '''  const bool iq_ready = current.q >= -iq_limit && current.q <= iq_limit;
  ++air56_flux_checks;
  /* At 16 kHz an effective 1.35–2 us switching interval can cost 7–11 V per
   * pole at the operating bus. Leave Iq authority unchanged. Release only the
   * positive Id clamp, in 2 V steps, after measured sustained saturation.
   * The 24 V ceiling covers the d-axis switching loss plus Rs * Id.
   */
  const int16_t limit = AIR56_FLUX_VOLTAGE_COUNTS(AIR56_FLUX_VOLTAGE_INITIAL +
      AIR56_FLUX_VOLTAGE_STEP * air56_flux_step);
  if (air56_flux_step < AIR56_FLUX_VOLTAGE_STEPS &&
      air56_magnetization_steps == AIR56_MAGNETIZATION_STEPS && id < id_low &&
      air56_abs_i16(current.q) <= AIR56_FLUX_IQ_FOR_STEP && sample->voltage.d == limit)
  {
    if (air56_flux_saturated == 0U) { air56_flux_id_sum = air56_flux_iq_sum = 0; }
    air56_flux_id_sum += id;
    air56_flux_iq_sum += current.q;
    if (++air56_flux_saturated == AIR56_FLUX_SATURATION_STEPS)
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
      air56_flux_saturated = 0U;
    }
  }
  else
  {
    air56_flux_saturated = 0U;
  }
''')
    source = replace(source, '''  /* In the stationary frame lambda_r / Lm follows Id with the rotor time constant. */
  air56_start_flux_A +=''', '''  const float previous_flux = air56_start_flux_A;
  /* In the stationary frame lambda_r / Lm follows Id with the rotor time constant. */
  air56_start_flux_A +=''')
    source = replace(source, '''    if (bACIM_MagnValidCount < MAGN_VALIDATION_TICKS) { ++bACIM_MagnValidCount; }
''', '''    if (bACIM_MagnValidCount == 0U)
    {
      air56_flux_window_id = id_A;
      air56_flux_window_flux = previous_flux;
      air56_flux_residual_sum = 0.0f;
    }
    /* Estimate from the most recent complete qualification window.
     * Mean applied d voltage minus Rs*Id and change in stator flux estimates
     * the inverter drop. V and W carry opposite current in this fixed frame.
     */
    const float bus = VBS_GetAvBusVoltage_V(pACIM_LSO[M1]->pBVS);
    const float volts_per_count = bus * (RAD3DIV3 / 32767.0f);
    air56_flux_residual_sum += sample->voltage.d * volts_per_count - (float)RS * id_A;
    if (++bACIM_MagnValidCount == MAGN_VALIDATION_TICKS)
    {
      const float stator_flux_change = SIGMA * LS * (id_A - air56_flux_window_id) +
          (LM * LM / LR) * (air56_start_flux_A - air56_flux_window_flux);
      const float d_loss = (air56_flux_residual_sum - MEDIUM_FREQUENCY_TASK_RATE * stator_flux_change) /
          MAGN_VALIDATION_TICKS;
      const float pole_loss = 0.866025404f * d_loss;
      const float bounded = pole_loss < 0.0f ? 0.0f : (pole_loss > 14.0f ? 14.0f : pole_loss);
      air56_observer_loss_counts = bus > 0.0f ? bounded / volts_per_count : 0.0f;
      air56_flux_record.observer_loss_mV = (uint16_t)(1000.0f * bounded + 0.5f);
    }
''')
    source = replace(source, '''  return bACIM_MagnValidCount == MAGN_VALIDATION_TICKS &&
         air56_start_flux_A >= Convert_s16_to_A((qd_t){ .d = id_low }).fS_Component2 &&
         air56_start_flux_A <= Convert_s16_to_A((qd_t){ .d = id_high }).fS_Component2;''', '''  if (bACIM_MagnValidCount < MAGN_VALIDATION_TICKS) { return false; }
  if (air56_start_flux_A >= Convert_s16_to_A((qd_t){ .d = id_low }).fS_Component2 &&
      air56_start_flux_A <= Convert_s16_to_A((qd_t){ .d = id_high }).fS_Component2)
  {
    return true;
  }
  bACIM_MagnValidCount = 0;
  return false;''')
    source = replace(source, '__weak uint8_t TSK_HighFrequencyTask(void)\n{', '''__attribute__((noinline)) static void AIR56_ObserverStep(ACIM_LSO_Handle_t *lso, float loss)
{
  enum { SIGN_RAMP = (int)(CURRENT_CONV_FACTOR * 0.035f) };
  const FOCVars_t *foc = lso->pFOCVars;
  const int32_t a = foc->Iab.a, b = foc->Iab.b, c = -a - b;
  const int32_t sa = a < -SIGN_RAMP ? -SIGN_RAMP : (a > SIGN_RAMP ? SIGN_RAMP : a);
  const int32_t sb = b < -SIGN_RAMP ? -SIGN_RAMP : (b > SIGN_RAMP ? SIGN_RAMP : b);
  const int32_t sc = c < -SIGN_RAMP ? -SIGN_RAMP : (c > SIGN_RAMP ? SIGN_RAMP : c);
  const Vector_s16_Components ab_loss = {
    (int16_t)(loss * ((float)(2 * sa - sb - sc) / (3.0f * SIGN_RAMP))),
    (int16_t)(loss * ((float)(sc - sb) * (RAD3DIV3 / SIGN_RAMP)))
  };
  const Vector_s16_Components dq_loss = MCM_Park_Generic(ab_loss, foc->hElAngle);
  qd_t correction;
  memcpy(&correction, &dq_loss, sizeof(correction));
  const int32_t q = (int32_t)foc->Vqd.q - correction.q, d = (int32_t)foc->Vqd.d - correction.d;
  ACIM_LSO_CalcAngleVoltage(lso, (qd_t){
    .q = q < -INT16_MAX ? -INT16_MAX : (q > INT16_MAX ? INT16_MAX : q),
    .d = d < -INT16_MAX ? -INT16_MAX : (d > INT16_MAX ? INT16_MAX : d)
  });
}

#if defined(CCMRAM) || defined(CCMRAM_ENABLED)
#if defined(__GNUC__)
__attribute__((section("ccmram")))
#endif
#endif
__weak uint8_t TSK_HighFrequencyTask(void)
{''')
    source = replace(source, '''  if (Mci[M1].State != START)
  {
    ACIM_LSO_CalcAngle(pACIM_LSO[M1]);
  }''', '''  if (Mci[M1].State == RUN)
  {
    AIR56_ObserverStep(pACIM_LSO[M1], air56_observer_loss_counts);
  }
  else if (Mci[M1].State != START)
  {
    ACIM_LSO_CalcAngle(pACIM_LSO[M1]);
  }''')
    return replace(source, '''    const uint32_t begin = DWT->CYCCNT;
    ACIM_LSO_CalcAngle(&lso);''', '''    foc.Iab = (ab_t){ .a = a, .b = b };
    const uint32_t begin = DWT->CYCCNT;
    AIR56_ObserverStep(&lso, AIR56_FLUX_VOLTAGE_COUNTS(14.0f));''')


def observer(source):
    source = replace(source, 'void ACIM_LSO_CalcAngle(ACIM_LSO_Handle_t *pHandle)\n{',
                     'void ACIM_LSO_CalcAngleVoltage(ACIM_LSO_Handle_t *pHandle, qd_t applied)\n{')
    source = replace(source, 'Convert_s16_to_V(pHandle->pBVS, pHandle->pFOCVars->Vqd)',
                     'Convert_s16_to_V(pHandle->pBVS, applied)')
    return replace(source, '''  pHandle->hElAngle = Convert_Rad_to16bit(pHandle->fRotorFlux_Angle_rad);
}
''', '''  pHandle->hElAngle = Convert_Rad_to16bit(pHandle->fRotorFlux_Angle_rad);
}

void ACIM_LSO_CalcAngle(ACIM_LSO_Handle_t *pHandle)
{
  ACIM_LSO_CalcAngleVoltage(pHandle, pHandle->pFOCVars->Vqd);
}
''')


def export_page(source):
    source = replace(source, '    const bool start_q_page', '''    const bool flux_page = air56_flux_record.magic == AIR56_FLUX_VOLTAGE_MAGIC &&
        air56_flux_record.start_ms == air56_lso_trace.start_ms && air56_page == 263U;
    const bool start_q_page''')
    source = replace(source, '(start_q_page || field_page', '(flux_page || start_q_page || field_page')
    source = replace(source, '        if (start_q_page)', '''        if (flux_page)
        {
            memcpy(p + 7, &air56_flux_record, sizeof(air56_flux_record));
        }
        else if (start_q_page)''')
    return replace(source, 'page_index <= 262U', 'page_index <= 263U')


def stage_sources():
    edits = {
        'Src/mc_tasks.c': tasks,
        LSO: observer,
        LSO.replace('/Src/', '/Inc/').replace('.c', '.h'): lambda s: replace(s, 'void ACIM_LSO_CalcAngle(',
            'void ACIM_LSO_CalcAngleVoltage(ACIM_LSO_Handle_t *pHandle, qd_t applied);\nvoid ACIM_LSO_CalcAngle('),
        'Inc/air56_lso_uno.inc': export_page,
        'UNOQ_MOTOR/UNOQ_MOTOR.ino': lambda s: replace(replace(s, 'g_ma_value <= 262U', 'g_ma_value <= 263U'),
                                                    'page>262U', 'page>263U'),
        'web_hmi/server.py': lambda s: replace(s, 'int(page[2]) <= 262', 'int(page[2]) <= 263'),
    }
    for name, edit in edits.items():
        source = (BASE / name).read_text(encoding='utf8')
        for old, new in zip(OLD, NEW):
            source = source.replace(str(old), str(new))
        (OUT / name).write_text(edit(source), encoding='utf8')


def main():
    report = json.loads((BASE / 'verification.json').read_text(encoding='utf8'))
    assert report['passed'] and report['pair'] == list(OLD)
    for name, expected in report['images_sha256'].items():
        assert sha256((BASE / 'image' / name).read_bytes()).hexdigest() == expected
    assert sha256((BASE / 'web_hmi/server.py').read_bytes()).hexdigest() == report['web_hmi_sha256']
    preserved = json.loads((BASE / 'preserved_inputs_sha256.json').read_text(encoding='utf8'))
    for folder in OUT.parent.glob('lso_23*'):
        for path in folder.rglob('*'):
            if path.is_file():
                preserved[path.relative_to(ROOT).as_posix()] = sha256(path.read_bytes()).hexdigest()
    OUT.mkdir()
    for name in ('Drivers', 'Inc', 'MCSDK_v6.4.2-Full', 'Src', 'STM32CubeIDE', 'UNOQ_MOTOR', 'libraries', 'web_hmi'):
        shutil.copytree(BASE / name, OUT / name, ignore=shutil.ignore_patterns('Debug', 'Release', '__pycache__', '*.pyc'))
    for name in ('ACIM-AIR56B2-LSO_FOC.ioc', 'generation.log', 'AIR56B2_profile.json'):
        shutil.copyfile(BASE / name, OUT / name)
    stage_sources()
    (OUT / 'preserved_inputs_sha256.json').write_text(json.dumps(preserved, indent=2) + '\n', encoding='utf8')
    print(OUT)


if __name__ == '__main__':
    main()
