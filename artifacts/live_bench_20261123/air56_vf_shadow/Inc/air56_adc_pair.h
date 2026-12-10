#ifndef AIR56_ADC_PAIR_H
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
