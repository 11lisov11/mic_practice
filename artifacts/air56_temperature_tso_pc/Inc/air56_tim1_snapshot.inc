/* Short V/f only. Volatile MMIO reads, no timer or ADC configuration writes.
 * The OFF fixture can run only before the final (64th) case is published.
 * An accepted capture requires the complete OFF check. The two lifetimes do not overlap. */
typedef struct {
  uint32_t magic, epoch, frames, moe_missing, ccer_bad, first_bad, full, compact;
  uint32_t image[4][32];
  uint32_t samples[16][7];
} air56_tim1_capture;
_Static_assert(sizeof(air56_tim1_capture) == 992, "diagnostic wire size");
_Static_assert(sizeof(air56_tim1_capture) <= sizeof(TIM_TypeDef), "reuse OFF scratch only");
static union {
  TIM_TypeDef fixture;
  air56_tim1_capture capture;
} air56_tim1_storage;
#define air56_test_tim (air56_tim1_storage.fixture)
#define AIR56_T1 (air56_tim1_storage.capture)
static bool air56_tim1_short;
static const uint32_t air56_tim1_marks[4] = {800U, 17600U, 33600U, 49600U};

static void AIR56_Tim1Begin(uint32_t epoch)
{
  air56_tim1_short = air56_algorithm == AIR56_MODE_VF && !air56_long_scalar;
  if (!air56_tim1_short) { return; }
  memset(&AIR56_T1, 0, sizeof(AIR56_T1));
  AIR56_T1.magic = 0x314D4954U; /* TIM1 */
  AIR56_T1.epoch = epoch;
}

/* JDR1 was latched in R3_2_GetPhaseCurrents before the trigger reset.
 * Compare registers still refer to the previous command. CCR4 is OC, not input capture.
 * CR2 is read AFTER TRGO reset. EGR is write-only. DMAR is an indirect data port. */
static __attribute__((noinline)) void AIR56_Tim1Observe(void)
{
  air56_tim1_capture *d = &AIR56_T1;
  const uint32_t n = ++d->frames;
  const uint32_t bdtr = TIM1->BDTR, ccer = TIM1->CCER;
  if (!(bdtr & TIM_BDTR_MOE) || (ccer & 0xFFFU) != 0x555U) {
    if (!d->first_bad) { d->first_bad = n; }
    d->moe_missing += !(bdtr & TIM_BDTR_MOE);
    d->ccer_bad += (ccer & 0xFFFU) != 0x555U;
  }
  const bool full = d->full < 4U && n == air56_tim1_marks[d->full];
  const bool compact = d->compact < 16U && n == 1927U + 4013U * d->compact;
  if (!full && !compact) { return; }
  const PWMC_R3_2_Handle_t *p = &PWM_Handle_M1;
  const uint32_t s = p->_Super.Sector;
  const uint32_t z1 = s == SECTOR_1 || s == SECTOR_6 ? p->PhaseBAdc1Offset : p->PhaseAOffset;
  const uint32_t z2 = s == SECTOR_4 || s == SECTOR_5 ? p->PhaseBOffset : p->PhaseCOffset;
  const uint32_t zeros = (z1 & 65535U) | (z2 << 16);
  const uint32_t cycles = DWT->CYCCNT - air56_lso_trace.start_cycles;
  const uint32_t tag = (s + 1U) | ((GPIOA->IDR & GPIO_PIN_6) ? 8U : 0U) |
                       ((air56_trip_adc_timer >> 16 & 16U)) | (air56_vf_millihz << 8);
  if (full) {
    uint32_t *r = d->image[d->full];
    r[0] = n; r[1] = cycles; r[2] = air56_trip_raw_pair; r[3] = zeros; r[4] = tag;
    r[5] = TIM1->CR1; r[6] = TIM1->CR2; r[7] = TIM1->SMCR; r[8] = TIM1->DIER;
    r[9] = TIM1->SR; r[10] = TIM1->CCMR1; r[11] = TIM1->CCMR2; r[12] = ccer;
    r[13] = TIM1->CNT; r[14] = TIM1->PSC; r[15] = TIM1->ARR; r[16] = TIM1->RCR;
    r[17] = TIM1->CCR1; r[18] = TIM1->CCR2; r[19] = TIM1->CCR3; r[20] = TIM1->CCR4;
    r[21] = bdtr; r[22] = TIM1->CCR5; r[23] = TIM1->CCR6; r[24] = TIM1->CCMR3;
    r[25] = TIM1->DTR2; r[26] = TIM1->ECR; r[27] = TIM1->TISEL; r[28] = TIM1->AF1;
    r[29] = TIM1->AF2; r[30] = TIM1->OR; r[31] = TIM1->DCR;
    __DMB();
    ++d->full;
  } else {
    uint32_t *r = d->samples[d->compact];
    r[0] = cycles; r[1] = air56_trip_raw_pair; r[2] = zeros;
    r[3] = TIM1->CCR1 | (TIM1->CCR2 << 16);
    r[4] = TIM1->CCR3 | (TIM1->CCR4 << 16);
    r[5] = (ccer & 65535U) | (bdtr << 16);
    r[6] = tag;
    __DMB();
    ++d->compact;
  }
}

/* Only the short scalar profile reuses unused FOC and long-run slots.
 * 265, 270 and all trip records retain their original meaning. */
static int AIR56_Tim1Page(unsigned number)
{
  if (!air56_tim1_short) { return -1; }
  if (number >= 262U && number <= 264U) { return (int)number - 262; }
  if (number >= 266U && number <= 269U) { return (int)number - 263; }
  if (number >= 271U && number <= 273U) { return (int)number - 264; }
  if (number >= 309U && number <= 315U) { return (int)number - 299; }
  if (!air56_trip_saved && number >= 293U && number < 293U + AIR56_T1.compact) {
    return (int)number - 276;
  }
  return -1;
}

static void AIR56_Tim1Export(uint8_t *dst, unsigned number)
{
  const int slot = AIR56_Tim1Page(number);
  if (slot < 0) { return; }
  if (slot < 17) {
    memcpy(dst, ((const uint8_t *)&AIR56_T1) + 32U * (unsigned)slot, 32U);
  } else {
    memcpy(dst, &AIR56_T1.epoch, 4U);
    memcpy(dst + 4, AIR56_T1.samples[slot-17], 28U);
  }
}
