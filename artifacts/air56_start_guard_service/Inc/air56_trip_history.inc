/* One page per current conversion, oldest first; no DMA or timer writes. */
enum { AIR56_HISTORY_LENGTH = 16, AIR56_HISTORY_FIRST_PAGE = 293,
       AIR56_HISTORY_LAST_PAGE = AIR56_HISTORY_FIRST_PAGE + AIR56_HISTORY_LENGTH - 1 };
typedef struct {
  uint32_t sequence, cycles, raw_pair, adc_timer;
  uint16_t compare[4];
  int16_t ia, ib;
  uint8_t sector, bootstrap;
  uint16_t reserved;
} air56_history_sample;
_Static_assert(sizeof(air56_history_sample) == 32, "one UART page");
static struct {
  uint32_t written;
  air56_history_sample samples[AIR56_HISTORY_LENGTH];
} air56_history __attribute__((section(".air56_cpu_bss")));

static __attribute__((noinline)) void AIR56_RecordHistory(ab_t measured, uint8_t sector, bool bootstrap)
{
  uint32_t n = air56_history.written;
  air56_history_sample *r = &air56_history.samples[n % AIR56_HISTORY_LENGTH];
  r->sequence = n + 1U;
  r->cycles = DWT->CYCCNT - air56_lso_trace.start_cycles;
  r->raw_pair = air56_trip_raw_pair;
  r->adc_timer = air56_trip_adc_timer;
  r->compare[0] = TIM1->CCR1;
  r->compare[1] = TIM1->CCR2;
  r->compare[2] = TIM1->CCR3;
  r->compare[3] = TIM1->CCR4;
  r->ia = measured.a;
  r->ib = measured.b;
  r->sector = sector + 1U;
  r->bootstrap = bootstrap;
  /* History write time, not the ADC aperture. No peripheral writes.
   * Bit 15 marks the format. Bit 14 records an interrupted regular wait.
   * SysTick down-counter, in units of eight CPU ticks (reload 84999). */
  extern volatile uint32_t air56_regular_waiting;
  const uint32_t remaining = SysTick->VAL;
  r->reserved = (uint16_t)(0x8000U | (air56_regular_waiting ? 0x4000U : 0U) |
                          (remaining <= 84999U ? remaining >> 3 : 0x3fffU));
  air56_history.written = n + 1U;
}

static uint32_t AIR56_HistoryCount(void)
{
  return air56_history.written < AIR56_HISTORY_LENGTH ? air56_history.written : AIR56_HISTORY_LENGTH;
}
