#ifndef AIR56_START_PAIRS_H
#define AIR56_START_PAIRS_H

/* At the fixed START angle Id = (Iw - Iv)/sqrt(3). Keep direct V/W
 * and reconstructed U/V estimates separate until the 500 Hz task. */
typedef struct {
  int32_t uv_d, vw_d, uv_q, vw_q;
  uint16_t uv, vw, samples;
} air56_start_window_t;

typedef struct {
  uint32_t magic, start_ms;
  uint16_t complete, plateau, uv_samples, vw_samples;
  int32_t plateau_uv_sum, plateau_vw_sum;
  int16_t last_uv, last_vw;
  uint16_t max_difference, rejected;
} air56_start_pair_record;

_Static_assert(sizeof(air56_start_pair_record) == 32, "one pair diagnostic page");
#define AIR56_START_PAIRS_MAGIC 0x31524449U /* IDR1 */

static inline void AIR56_AccumulateStart(volatile air56_start_window_t *w, qd_t current,
                                         uint8_t sector)
{
  if (w->samples > AIR56_START_MAX_SAMPLES) { return; }
  ++w->samples;
  if (sector == SECTOR_5) {
    w->uv_d += current.d;
    w->uv_q += current.q;
    ++w->uv;
  } else if (sector == SECTOR_1) {
    w->vw_d += current.d;
    w->vw_q += current.q;
    ++w->vw;
  }
}

static bool AIR56_ReadStartPairs(const air56_start_window_t *w, bool plateau, qd_t *mean, uint16_t *max_q,
                                 air56_start_pair_record *record)
{
  const unsigned n = w->samples;
  record->uv_samples += w->uv;
  record->vw_samples += w->vw;
  if (n < AIR56_START_MIN_SAMPLES || n > AIR56_START_MAX_SAMPLES ||
      w->uv < AIR56_START_MIN_SAMPLES / 2 || w->vw < AIR56_START_MIN_SAMPLES / 2 ||
      w->uv + w->vw != n) {
    ++record->rejected;
    return false;
  }
  const int16_t uv = (int16_t)(w->uv_d / w->uv);
  const int16_t vw = (int16_t)(w->vw_d / w->vw);
  record->last_uv = uv;
  record->last_vw = vw;
  ++record->complete;
  const unsigned difference = uv >= vw ? (unsigned)(uv - vw) : (unsigned)(vw - uv);
  if (difference > record->max_difference) { record->max_difference = (uint16_t)difference; }
  if (plateau) {
    ++record->plateau;
    record->plateau_uv_sum += uv;
    record->plateau_vw_sum += vw;
  }
  mean->d = vw;
  const int q_uv = w->uv_q / w->uv, q_vw = w->vw_q / w->vw;
  const unsigned a = (unsigned)(q_uv < 0 ? -q_uv : q_uv);
  const unsigned b = (unsigned)(q_vw < 0 ? -q_vw : q_vw);
  *max_q = (uint16_t)(a > b ? a : b);
  mean->q = (int16_t)((w->uv_q + w->vw_q) / (int)n);
  return true;
}
#endif
