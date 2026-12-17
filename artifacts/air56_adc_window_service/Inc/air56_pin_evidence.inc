/* One writer per sample point. This is pad readback, not IPM feedback.
 * In short V/f only, collect an AND/OR signature at opposite ends of TIM1.
 * Avoid bootstrap, count only the central non-switching part of each half.
 * The snapshot is frozen on first software trip. No peripheral writes. */
typedef struct {
  uint32_t magic, epoch;
  uint32_t observations[2], levels[2], last[2];
} air56_pin_record;
_Static_assert(sizeof(air56_pin_record) == 32, "one UART page");
static volatile air56_pin_record air56_pins;
static volatile bool air56_pin_sampling;

void AIR56_PinRead(unsigned apex)
{
  if (!air56_pin_sampling || !air56_lso_trace.active || air56_trip_saved) return;
  const uint32_t count = TIM1->CNT;
  const uint32_t a = GPIOA->IDR;
  const uint32_t b = GPIOB->IDR;
  const uint32_t sr = TIM1->SR;
  const uint32_t bdtr = TIM1->BDTR;
  const uint32_t after = TIM1->CNT;
  /* Bits 0..5 are UH VH WH UL VL WL, bit 6 SD and bit 7 BIF. */
  const uint32_t pins = ((a >> 8) & 7U) | ((a >> 4) & 8U) | ((b & 3U) << 4);
  const uint32_t status = pins | (a & 64U) | (sr & TIM_SR_BIF);
  air56_pins.last[apex] = status | ((bdtr & TIM_BDTR_MOE) >> 7) | (count << 16);
  if (!(bdtr & TIM_BDTR_MOE) ||
      (apex ? (count < 4300U || after < 4300U) : (count > 1000U || after > 1000U))) return;
  const uint32_t old = air56_pins.levels[apex];
  air56_pins.levels[apex] = ((old & status) & 255U) | (old & 0xFF00U) | (status << 8);
  ++air56_pins.observations[apex];
}
