/* NUCLEO-G431RB. Stand-alone SRAM diagnostic entered after a halted system
 * reset. The debugger sets MSP and PC from the first two words. No flash,
 * timer, drive GPIO, motor library, USB, or serial configuration. */
#include "stm32g431xx.h"

typedef struct {
  uint32_t sequence;
  uint32_t sum[4]; /* U/ADC1, V/ADC1, V/ADC2, W/ADC2. 256 right-aligned samples each. */
  uint32_t low[4];
  uint32_t high[4];
} adc_window_t;

volatile adc_window_t adc_window;
void probe_main(void);
extern uint32_t stack_top;
__attribute__((section(".vectors"), used))
const uintptr_t vectors[] = {(uintptr_t)&stack_top, (uintptr_t)probe_main};

static void settle(void)
{
  /* At reset HSI16, even 1600 single cycles exceed regulator startup time. */
  for (unsigned i = 0; i < 1600; ++i) { __NOP(); }
}

static void init_adc(ADC_TypeDef *adc)
{
  adc->CR &= ~ADC_CR_DEEPPWD;
  adc->CR |= ADC_CR_ADVREGEN;
  settle();
  adc->CR |= ADC_CR_ADCAL;
  while (adc->CR & ADC_CR_ADCAL) {}
  settle();
  adc->ISR = ADC_ISR_ADRDY;
  adc->CR |= ADC_CR_ADEN;
  while (!(adc->ISR & ADC_ISR_ADRDY)) {}
  adc->SMPR1 = ADC_SMPR1_SMP1 | ADC_SMPR1_SMP6 | ADC_SMPR1_SMP7;
}

static uint32_t read_channel(ADC_TypeDef *adc, unsigned channel)
{
  adc->SQR1 = channel << ADC_SQR1_SQ1_Pos;
  adc->CR |= ADC_CR_ADSTART;
  while (!(adc->ISR & ADC_ISR_EOS)) {}
  uint32_t value = adc->DR;
  adc->ISR = ADC_ISR_EOS;
  return value;
}

void probe_main(void)
{
  __disable_irq();
  adc_window.sequence = 0;
  /* Refuse to take over a running application. Only enter after system reset. */
  if (RCC->APB2ENR & RCC_APB2ENR_TIM1EN) { for (;;) {} }
  RCC->AHB2ENR |= RCC_AHB2ENR_GPIOAEN | RCC_AHB2ENR_GPIOCEN | RCC_AHB2ENR_ADC12EN;
  (void)RCC->AHB2ENR;
  GPIOA->MODER |= 3U;    /* PA0 */
  GPIOC->MODER |= 0xFU; /* PC0, PC1 */
  ADC12_COMMON->CCR = ADC_CCR_CKMODE_1; /* HCLK/2 */
  init_adc(ADC1);
  init_adc(ADC2);
  for (;;) {
    uint32_t sum[4] = {0};
    uint32_t low[4] = {4095,4095,4095,4095};
    uint32_t high[4] = {0};
    for (unsigned sample = 0; sample < 256; ++sample) {
      uint32_t v[4];
      v[0] = read_channel(ADC1, 1);
      v[1] = read_channel(ADC1, 7);
      v[2] = read_channel(ADC2, 7);
      v[3] = read_channel(ADC2, 6);
      for (unsigned k = 0; k < 4; ++k) {
        sum[k] += v[k];
        if (v[k] < low[k]) low[k] = v[k];
        if (v[k] > high[k]) high[k] = v[k];
      }
    }
    ++adc_window.sequence;
    __DMB();
    for (unsigned k = 0; k < 4; ++k) {
      adc_window.sum[k] = sum[k];
      adc_window.low[k] = low[k];
      adc_window.high[k] = high[k];
    }
    __DMB();
    ++adc_window.sequence;
  }
}
