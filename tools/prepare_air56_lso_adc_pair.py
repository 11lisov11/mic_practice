"""Stage ADC1/ADC2 pair qualification for the AIR56B2 LSO firmware."""
import json
import shutil
from hashlib import sha256

from prepare_air56_lso_stationary_drive import OUT as BASE, NEW as OLD, ROOT, replace

OUT = BASE.with_name('air56_lso_adc_pair_r1')
NEW = (2026112325, 2026112326)

HEADER = '''#ifndef AIR56_ADC_PAIR_H
#define AIR56_ADC_PAIR_H

#include <stdbool.h>
#include "stm32g4xx.h"

enum { AIR56_ADC_PAIR_WAIT_CYCLES = 64U };
#define AIR56_ADC_PAIR_FLAGS (ADC_ISR_JEOS | ADC_ISR_JQOVF)
#define AIR56_ADC_PAIR_CLEAR (AIR56_ADC_PAIR_FLAGS | ADC_ISR_JEOC)

/* Return both hardware statuses before clearing any flag. The wait is for
 * a short intra-pair skew. It cannot extend into the next PWM period.
 */
static inline bool AIR56_AwaitAdcs(ADC_TypeDef *first, ADC_TypeDef *second,
    uint32_t started, uint32_t *status1, uint32_t *status2)
{
  *status1 = first->ISR;
  *status2 = second->ISR;
  while (!(*status2 & AIR56_ADC_PAIR_FLAGS) &&
         DWT->CYCCNT - started < AIR56_ADC_PAIR_WAIT_CYCLES)
  {
    *status2 = second->ISR;
  }
  return ((*status1 & *status2 & ADC_ISR_JEOS) != 0U) &&
         (((*status1 | *status2) & ADC_ISR_JQOVF) == 0U);
}

bool AIR56_AdcPairFault(uint32_t status1, uint32_t status2, uint8_t origin);

#endif
'''


def irq(source):
    source = replace(source, '#include "mcp_config.h"', '''#include "mcp_config.h"
#include "air56_adc_pair.h"
#include "air56_st_lso_limits.h"''')
    source = replace(source, '''  // Clear Flags M1
  LL_ADC_ClearFlag_JEOS( ADC1 );

#if !defined(ACIM_VF)
  // Highfrequency task
  TSK_HighFrequencyTask();''', '''#if !defined(ACIM_VF)
  const uint32_t began = DWT->CYCCNT;
  if (!(ADC1->ISR & AIR56_ADC_PAIR_FLAGS)) { return; }
  uint32_t status1, status2;
  const bool complete = AIR56_AwaitAdcs(ADC1, ADC2, began, &status1, &status2);
  const uint32_t mask = __get_PRIMASK();
  __disable_irq();
  /* A higher priority TIM1 update may already have rejected this epoch. */
  const uint32_t now1 = ADC1->ISR, now2 = ADC2->ISR;
  const bool still_ready = (now1 & now2 & ADC_ISR_JEOS) != 0U &&
      !((now1 | now2) & ADC_ISR_JQOVF) && !LL_TIM_IsActiveFlag_UPDATE(TIM1);
  ADC1->ISR = AIR56_ADC_PAIR_CLEAR;
  ADC2->ISR = AIR56_ADC_PAIR_CLEAR;
  __set_PRIMASK(mask);
  if (!(complete && still_ready))
  {
    AIR56_AdcPairFault(status1, status2, 1U);
    return;
  }
  TSK_HighFrequencyTask();
  if (DWT->CYCCNT - began > AIR56_LSO_FAST_CYCLES)
  {
    AIR56_AdcPairFault(status1, status2, 3U);
  }''')
    return replace(source, '''    AIR56_LsoWatchAdc();
    R3_2_TIMx_UP_IRQHandler(&PWM_Handle_M1);''', '''    AIR56_LsoWatchAdc();
    const uint32_t status1 = ADC1->ISR, status2 = ADC2->ISR;
    /* These flags, if still set, are from the previous timer epoch. */
    if ((status1 | status2) & AIR56_ADC_PAIR_FLAGS)
    {
        const bool stopped = AIR56_AdcPairFault(status1, status2, 2U);
        ADC1->ISR = AIR56_ADC_PAIR_CLEAR;
        ADC2->ISR = AIR56_ADC_PAIR_CLEAR;
        if (stopped) { return; }
    }
    R3_2_TIMx_UP_IRQHandler(&PWM_Handle_M1);''')


def tasks(source):
    source = replace(source, '#include "air56_st_lso_limits.h"', '''#include "air56_st_lso_limits.h"
#include "air56_adc_pair.h"''')
    source = replace(source, '/* Called by the timer independently of ADC completion.', '''typedef struct {
  uint32_t magic, start_ms, adc1_isr, adc2_isr;
  uint16_t jdr1, jdr2, cnt, ccr1, ccr2, ccr3, ccr4, sector_origin;
} air56_adc_pair_record;
#define AIR56_ADC_PAIR_MAGIC 0x31504441U /* ADP1 */
_Static_assert(sizeof(air56_adc_pair_record) == 32, "ADC pair diagnostic must fit one page");
static air56_adc_pair_record air56_adc_pair __attribute__((section(".ccmram.air56_start_record")));

bool AIR56_AdcPairFault(uint32_t status1, uint32_t status2, uint8_t origin)
{
  if (!LL_TIM_IsEnabledAllOutputs(TIM1)) { return false; }
  LL_TIM_DisableAllOutputs(TIM1);
  MCI_FaultProcessing(&Mci[M1], MC_DURATION, 0U);
  if (air56_lso_trace.active)
  {
    air56_adc_pair = (air56_adc_pair_record){
      .magic = AIR56_ADC_PAIR_MAGIC, .start_ms = air56_lso_trace.start_ms,
      .adc1_isr = status1, .adc2_isr = status2,
      .jdr1 = (uint16_t)ADC1->JDR1, .jdr2 = (uint16_t)ADC2->JDR1,
      .cnt = (uint16_t)TIM1->CNT, .ccr1 = (uint16_t)TIM1->CCR1, .ccr2 = (uint16_t)TIM1->CCR2,
      .ccr3 = (uint16_t)TIM1->CCR3, .ccr4 = (uint16_t)TIM1->CCR4,
      .sector_origin = PWM_Handle_M1._Super.Sector | ((uint16_t)origin << 8)
    };
    air56_lso_trace.first_fault = MC_DURATION;
    air56_capture_finish(AIR56_END_FAULT, HAL_GetTick());
  }
  return true;
}

/* Called by the timer independently of ADC completion.''')
    return replace(source, '''    const uint32_t begin = DWT->CYCCNT;
    AIR56_ObserverStep(&lso, AIR56_FLUX_VOLTAGE_COUNTS(14.0f));''', '''    air56_test_adc1.ISR = ADC_ISR_JEOS;
    air56_test_adc2.ISR = ADC_ISR_JEOS;
    uint32_t flags1, flags2;
    const uint32_t begin = DWT->CYCCNT;
    if (!AIR56_AwaitAdcs(&air56_test_adc1, &air56_test_adc2, begin, &flags1, &flags2))
    {
      code |= MC_DURATION;
    }
    AIR56_ObserverStep(&lso, AIR56_FLUX_VOLTAGE_COUNTS(14.0f));''')


def pages(source):
    source = replace(source, '    const bool step_page', '''    const bool adc_pair_page = air56_adc_pair.magic == AIR56_ADC_PAIR_MAGIC &&
        air56_adc_pair.start_ms == air56_lso_trace.start_ms && air56_page == 265U;
    const bool step_page''')
    source = replace(source, '(step_page || flux_page', '(adc_pair_page || step_page || flux_page')
    source = replace(source, '        if (step_page)', '''        if (adc_pair_page)
        {
            memcpy(p + 7, &air56_adc_pair, sizeof(air56_adc_pair));
        }
        else if (step_page)''')
    return replace(source, 'page_index <= 264U', 'page_index <= 265U')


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
    (OUT / 'Inc/air56_adc_pair.h').write_text(HEADER, encoding='utf8')
    edits = {
        'Src/mc_tasks.c': tasks,
        'Src/stm32g4xx_mc_it.c': irq,
        'Src/pwm_common.c': lambda s: replace(s, '  LL_ADC_ClearFlag_JEOS(ADC1);',
            '''  LL_ADC_ClearFlag_JEOS(ADC1);
  LL_ADC_ClearFlag_JEOS(ADC2);
  LL_ADC_ClearFlag_JQOVF(ADC1);
  LL_ADC_ClearFlag_JQOVF(ADC2);'''),
        'Inc/air56_lso_uno.inc': pages,
        'UNOQ_MOTOR/UNOQ_MOTOR.ino': lambda s: replace(replace(s, 'g_ma_value <= 264U', 'g_ma_value <= 265U'),
                                                    'page>264U', 'page>265U'),
        'web_hmi/server.py': lambda s: replace(s, 'int(page[2]) <= 264', 'int(page[2]) <= 265'),
    }
    for name, edit in edits.items():
        path = OUT / name
        text = path.read_text(encoding='utf8')
        for old, new in zip(OLD, NEW):
            text = text.replace(str(old), str(new))
        path.write_text(edit(text), encoding='utf8')
    (OUT / 'preserved_inputs_sha256.json').write_text(json.dumps(saved, indent=2) + '\n', encoding='utf8')
    print(OUT)


if __name__ == '__main__':
    main()
