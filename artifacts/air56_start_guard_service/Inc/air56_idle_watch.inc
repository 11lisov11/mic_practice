/* Diagnostic RAM only. No peripheral writes, no control or protection decisions.
 * The raw pair is the same word that R3_2_GetPhaseCurrents just published.
 * Ignore the first second of a continuous sector-1 OFF interval. */
typedef struct {
  uint32_t sequence, steady, compared, previous, prior_cycle;
  uint32_t score, at_sample, before, peak, after, after_valid;
  uint32_t captured_cycle, previous_packet_cycle, timer, sd_high, bif, pending;
} air56_idle_record;
static volatile air56_idle_record air56_idle_watch;

static __attribute__((noinline)) void AIR56_IdleObserve(void)
{
  volatile air56_idle_record *r = &air56_idle_watch;
  const uint32_t now = DWT->CYCCNT;
  const uint32_t gap = now - r->prior_cycle;
  const uint32_t pair = air56_trip_raw_pair;
  const MCI_State_t state = Mci[M1].State;
  const bool eligible = (state == IDLE || state == FAULT_NOW || state == FAULT_OVER) &&
      !(TIM1->BDTR & TIM_BDTR_MOE) && !air56_lso_trace.active &&
      !PWM_Handle_M1._Super.TurnOnLowSidesAction && PWM_Handle_M1._Super.Sector == SECTOR_1;
  r->sequence++;
  __DMB();
  if (!eligible || gap < 8000U || gap > 13000U)
  {
    r->steady = 0U;
    r->pending = 0U;
  }
  if (eligible)
  {
    if (r->steady < 16000U) { r->steady++; }
    else if (r->compared != UINT32_MAX)
    {
      const uint32_t prev = r->previous;
      const int32_t dv = (int32_t)(pair & 65535U) - (int32_t)(prev & 65535U);
      const int32_t dw = (int32_t)(pair >> 16) - (int32_t)(prev >> 16);
      const int32_t sum = dv + dw;
      const uint32_t score = (uint32_t)(sum < 0 ? -sum : sum);
      r->compared++;
      if (r->pending)
      {
        r->after = pair;
        r->after_valid = 1U;
        r->pending = 0U;
      }
      if (score > r->score)
      {
        r->score = score;
        r->at_sample = r->compared;
        r->before = prev;
        r->peak = pair;
        r->after = r->after_valid = 0U;
        r->pending = 1U;
        r->captured_cycle = now;
        r->previous_packet_cycle = air56_last_packet_cycles;
        r->timer = air56_trip_adc_timer;
        r->sd_high = (GPIOA->IDR & GPIO_PIN_6) != 0U;
        r->bif = (TIM1->SR & TIM_SR_BIF) != 0U;
      }
    }
    r->previous = pair;
  }
  r->prior_cycle = now;
  __DMB();
  r->sequence++;
}
