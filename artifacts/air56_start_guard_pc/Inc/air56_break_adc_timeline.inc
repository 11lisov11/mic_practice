/* TIM2 timestamps TIM1 TRGO and the first PA6 falling edge in the same
 * clock domain. EXTI6 only feeds DMAMUX; BKIN and its IRQ are untouched. */
enum {
  AIR56_TIMELINE_EVENT = 311U, AIR56_TIMELINE_LAST = 312U, AIR56_TIMELINE_PREVIOUS = 313U,
  AIR56_BREAK_ENTRY_PAGE = 314U, AIR56_BREAK_ENTRY_MAGIC = 0x31454244U,
  AIR56_TIMELINE_EVENT_MAGIC = 0x31545645U, AIR56_TIMELINE_ADC_MAGIC = 0x31544441U,
  AIR56_TL_EDGE = 1U, AIR56_TL_BREAK = 2U, AIR56_TL_DMA_ERROR = 4U, AIR56_TL_START_HIGH = 8U,
  AIR56_TL_ADC_TRIGGER = 1U, AIR56_TL_ADC_TWO_RANKS = 2U, AIR56_TL_ADC_TRIP = 4U,
  AIR56_TL_ADC_SD_HIGH = 8U, AIR56_TL_ADC_EXTI = 16U, AIR56_TL_ADC_BIF = 32U,
  AIR56_TL_ADC_MOE = 64U, AIR56_TL_ADC_OVERCAPTURE = 128U
};

typedef struct {
  uint32_t magic, epoch, sd_dma, break_irq, break_sr, break_level, frozen, flags;
} air56_timeline_event;

typedef struct {
  uint32_t magic, epoch, trigger, observed_start, rank1, rank2, observed_end, flags;
} air56_timeline_adc;

_Static_assert(sizeof(air56_timeline_event) == 32 && sizeof(air56_timeline_adc) == 32, "capture pages");
typedef struct {
  uint32_t magic, epoch, begin, end, exti_before, exti_after, dma_remaining, dma_isr;
} air56_break_entry;

_Static_assert(sizeof(air56_break_entry) == 32, "capture page");
static air56_break_entry air56_timeline_break_entry;
enum { AIR56_SD_EDGES_PAGE = 315U, AIR56_SD_EDGES_MAGIC = 0x31454453U };
typedef struct {
  uint32_t magic, epoch, falling, rising, dma_isr, rg_status, remaining, final_level;
} air56_sd_edges;
_Static_assert(sizeof(air56_sd_edges) == 32, "capture page");
static air56_sd_edges air56_timeline_edges;
static volatile uint32_t air56_timeline_sd_rise;
static volatile bool air56_timeline_armed;
static volatile bool air56_timeline_break_seen;
static volatile uint32_t air56_timeline_break_irq, air56_timeline_break_sr, air56_timeline_break_level;
static uint32_t air56_timeline_start_flags;
/* DMA writes into main SRAM, not the CPU-only CCM alias. */
static volatile uint32_t air56_timeline_sd_dma;
static air56_timeline_event air56_timeline_event_page;
static air56_timeline_adc air56_timeline_last, air56_timeline_previous;

static void AIR56_TimelineBegin(uint32_t now)
{
  air56_timeline_event_page.magic = air56_timeline_last.magic = air56_timeline_previous.magic = 0U;
  air56_timeline_break_entry.magic = 0U;
  air56_timeline_edges.magic = 0U;
  air56_timeline_break_seen = false;
  air56_timeline_break_irq = air56_timeline_break_sr = air56_timeline_break_level = 0U;
  if (!air56_long_scalar) { return; }
  __HAL_RCC_SYSCFG_CLK_ENABLE();
  __HAL_RCC_DMA1_CLK_ENABLE();
  __HAL_RCC_DMAMUX1_CLK_ENABLE();
  /* Do not take a line or DMA channel from an existing owner. */
  if (NVIC_GetEnableIRQ(EXTI9_5_IRQn) ||
      ((EXTI->IMR1 | EXTI->EMR1 | EXTI->RTSR1 | EXTI->FTSR1) & GPIO_PIN_6) ||
      ((DMA1_Channel3->CCR | DMA1_Channel4->CCR) & DMA_CCR_EN) ||
      ((DMAMUX1_RequestGenerator0->RGCR | DMAMUX1_RequestGenerator1->RGCR) & DMAMUX_RGxCR_GE))
  { return; }

  __HAL_RCC_TIM2_CLK_ENABLE(); /* MCSDK's boot timer synchronization is complete. */
  TIM2->CR1 = 0U;
  TIM2->CR2 = 0U;
  TIM2->SMCR = 0U; /* ITR0 = TIM1 TRGO, slave mode disabled. */
  TIM2->DIER = 0U;
  TIM2->CCER = 0U;
  TIM2->CCMR1 = TIM_CCMR1_CC1S; /* IC1 = TRC, rising, no input filter. */
  TIM2->PSC = 0U;
  TIM2->ARR = UINT32_MAX;
  TIM2->EGR = TIM_EGR_UG;
  TIM2->CNT = 0U;
  TIM2->SR = 0U;
  TIM2->CCER = TIM_CCER_CC1E;
  TIM2->CR1 = TIM_CR1_CEN;

  CLEAR_BIT(SYSCFG->EXTICR[1], SYSCFG_EXTICR2_EXTI6); /* PA6, preserve its AF/BKIN. */
  EXTI->PR1 = GPIO_PIN_6;
  EXTI->FTSR1 |= GPIO_PIN_6;
  air56_timeline_sd_dma = 0U;
  air56_timeline_sd_rise = 0U;
  DMA1->IFCR = DMA_IFCR_CGIF3 | DMA_IFCR_CGIF4;
  DMA1_Channel4->CPAR = (uint32_t)(uintptr_t)&TIM2->CNT;
  DMA1_Channel4->CMAR = (uint32_t)(uintptr_t)&air56_timeline_sd_rise;
  DMA1_Channel4->CNDTR = 1U;
  DMAMUX1_Channel3->CCR = DMA_REQUEST_GENERATOR1;
  DMA1_Channel4->CCR = DMA_CCR_PSIZE_1 | DMA_CCR_MSIZE_1 | DMA_CCR_EN;
  DMA1_Channel3->CPAR = (uint32_t)(uintptr_t)&TIM2->CNT;
  DMA1_Channel3->CMAR = (uint32_t)(uintptr_t)&air56_timeline_sd_dma;
  DMA1_Channel3->CNDTR = 1U;
  DMAMUX1_Channel2->CCR = DMA_REQUEST_GENERATOR0;
  DMAMUX1_RequestGenStatus->RGCFR = DMAMUX_RGCFR_COF0 | DMAMUX_RGCFR_COF1;
  DMA1_Channel3->CCR = DMA_CCR_PSIZE_1 | DMA_CCR_MSIZE_1 | DMA_CCR_EN;
  /* GPOL sees the physical edge independently of FTSR (PA9 control).
   * Capture at most one DMA read per direction. Never rearm on a second Break.
   * An edge during setup invalidates pairing if the baseline is not HIGH. */
  const uint32_t initial_level = GPIOA->IDR & GPIO_PIN_6;
  DMAMUX1_RequestGenerator1->RGCR = HAL_DMAMUX1_REQ_GEN_EXTI6 | DMAMUX_RGxCR_GPOL_0 | DMAMUX_RGxCR_GE;
  DMAMUX1_RequestGenerator0->RGCR = HAL_DMAMUX1_REQ_GEN_EXTI6 | DMAMUX_RGxCR_GPOL_1 | DMAMUX_RGxCR_GE;
  EXTI->IMR1 |= GPIO_PIN_6;
  air56_timeline_start_flags = (initial_level && (GPIOA->IDR & GPIO_PIN_6)) ? AIR56_TL_START_HIGH : 0U;
  air56_timeline_event_page.epoch = now;
  __DMB();
  air56_timeline_armed = true;
}

void AIR56_TimelineObserveBreak(uint32_t sr)
{
  if (!air56_timeline_armed || air56_timeline_break_seen) { return; }
  air56_timeline_break_irq = TIM2->CNT;
  air56_timeline_break_sr = sr;
  air56_timeline_break_level = GPIOA->IDR & GPIO_PIN_6;
  /* Sample only. The TIM1 hardware has already disabled its outputs.
   * Bracket ISR status with two reads to expose a transition during the snapshot. */
  const uint32_t exti_before = EXTI->PR1 & GPIO_PIN_6;
  const uint32_t remaining_before = DMA1_Channel3->CNDTR & UINT16_MAX;
  const uint32_t dma_isr = DMA1->ISR;
  const uint32_t remaining_after = DMA1_Channel3->CNDTR & UINT16_MAX;
  const uint32_t exti_after = EXTI->PR1 & GPIO_PIN_6;
  const uint32_t end = TIM2->CNT;
  air56_timeline_break_entry = (air56_break_entry){
    AIR56_BREAK_ENTRY_MAGIC, air56_timeline_event_page.epoch, air56_timeline_break_irq, end,
    exti_before, exti_after, remaining_before | (remaining_after << 16), dma_isr
  };
  __DMB();
  air56_timeline_break_seen = true;
}

static void AIR56_TimelineRecordAdc(uint8_t sector, bool trip)
{
  if (!air56_timeline_armed || !air56_lso_trace.active ||
      (air56_timeline_last.magic && (air56_timeline_last.flags & AIR56_TL_ADC_TRIP))) { return; }
  const uint32_t begin = TIM2->CNT;
  const uint32_t status = TIM2->SR;
  const uint32_t trigger = TIM2->CCR1; /* Read consumes CC1IF. */
  if (status & TIM_SR_CC1OF) { TIM2->SR = ~TIM_SR_CC1OF; }
  const bool two = air56_current_probe_frame;
  uint32_t flags = ((uint32_t)sector + 1U) << 16;
  /* The paired plan guarantees a rising ADC trigger; single-rank fallback can fall. */
  if (two && (status & (TIM_SR_CC1IF | TIM_SR_CC1OF)) == TIM_SR_CC1IF &&
      begin - trigger < 2U * TIM1->ARR) { flags |= AIR56_TL_ADC_TRIGGER; }
  if (status & TIM_SR_CC1OF) { flags |= AIR56_TL_ADC_OVERCAPTURE; }
  if (two) { flags |= AIR56_TL_ADC_TWO_RANKS; }
  if (trip) { flags |= AIR56_TL_ADC_TRIP; }
  if (GPIOA->IDR & GPIO_PIN_6) { flags |= AIR56_TL_ADC_SD_HIGH; }
  if (EXTI->PR1 & GPIO_PIN_6) { flags |= AIR56_TL_ADC_EXTI; }
  if (TIM1->SR & TIM_SR_BIF) { flags |= AIR56_TL_ADC_BIF; }
  if (TIM1->BDTR & TIM_BDTR_MOE) { flags |= AIR56_TL_ADC_MOE; }
  const uint32_t end = TIM2->CNT;
  const uint32_t second = two ? ((uint16_t)ADC1->JDR2 | (ADC2->JDR2 << 16)) : 0U;
  air56_timeline_previous = air56_timeline_last;
  air56_timeline_last = (air56_timeline_adc){
    AIR56_TIMELINE_ADC_MAGIC, air56_lso_trace.start_ms, trigger, begin,
    air56_trip_raw_pair, second, end, flags
  };
}

static __attribute__((noinline)) void AIR56_TimelineFinalize(uint32_t now)
{
  /* Allow a pending lower-priority Break ISR and both DMA channels to retire.
   * Never wait here or change a protection flag. */
  if (!air56_timeline_armed || air56_lso_trace.active || !air56_lso_trace.reason ||
      now - air56_lso_trace.end_ms < 2U || (TIM1->BDTR & TIM_BDTR_MOE)) { return; }
  air56_timeline_armed = false;
  DMAMUX1_RequestGenerator0->RGCR = 0U;
  DMAMUX1_RequestGenerator1->RGCR = 0U;
  EXTI->IMR1 &= ~GPIO_PIN_6;
  EXTI->FTSR1 &= ~GPIO_PIN_6;
  DMA1_Channel3->CCR &= ~DMA_CCR_EN;
  DMA1_Channel4->CCR &= ~DMA_CCR_EN;
  __DSB();
  air56_timeline_edges = (air56_sd_edges){
    AIR56_SD_EDGES_MAGIC, air56_timeline_event_page.epoch,
    air56_timeline_sd_dma, air56_timeline_sd_rise,
    DMA1->ISR & 0xFF00U, DMAMUX1_RequestGenStatus->RGSR & 3U,
    (DMA1_Channel3->CNDTR & UINT16_MAX) | (DMA1_Channel4->CNDTR << 16),
    GPIOA->IDR & GPIO_PIN_6
  };
  uint32_t flags = air56_timeline_start_flags;
  if (DMA1->ISR & DMA_ISR_TCIF3) { flags |= AIR56_TL_EDGE; }
  if ((DMA1->ISR & DMA_ISR_TEIF3) || (DMAMUX1_RequestGenStatus->RGSR & DMAMUX_RGSR_OF0))
  { flags |= AIR56_TL_DMA_ERROR; }
  if (air56_timeline_break_seen) { flags |= AIR56_TL_BREAK; }
  air56_timeline_event_page = (air56_timeline_event){
    AIR56_TIMELINE_EVENT_MAGIC, air56_lso_trace.start_ms, air56_timeline_sd_dma,
    air56_timeline_break_irq, air56_timeline_break_sr, air56_timeline_break_level, TIM2->CNT, flags
  };
  EXTI->PR1 = GPIO_PIN_6;
  TIM2->CR1 = 0U;
}
