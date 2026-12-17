/* Observe V/f independently. The only outputs are two bursts of eight records. */
typedef struct {
  uint32_t epoch_ms, carrier;
  ab_t phase_current;
  alphabeta_t previous_voltage;
  int16_t observation_angle;
  uint16_t bus_V;
  float flux_A, field_rad_s, rotor_rad_s;
} air56_vf_observation;
_Static_assert(sizeof(air56_vf_observation) == 32, "one capture page");

static struct {
  ACIM_LSO_Handle_t observer;
  PI_Float_Handle_t speed_pi;
  FOCVars_t feedback;
  uint32_t carrier, next_carrier, count, epoch_ms;
  air56_vf_observation records[16];
} air56_shadow __attribute__((section(".air56_cpu_bss")));

/* Read-only statistics at the 5 Hz plateau. These conditions are necessary,
 * not sufficient, for a transfer. They never own PWM or authorize RUN. */
typedef struct {
  uint32_t epoch, samples, streak, longest, flux_fail, id_fail, field_fail, slip_fail;
} air56_shadow_gate_stats;
static air56_shadow_gate_stats air56_shadow_gate;
_Static_assert(sizeof(air56_shadow_gate) == 32, "one gate page");

static void AIR56_ShadowBegin(void)
{
  air56_shadow.count = 0;
  air56_shadow.carrier = 0;
  air56_shadow.next_carrier = 17600U; /* 1.1 s after the first V/f carrier */
  air56_shadow.epoch_ms = air56_lso_trace.start_ms;
  air56_shadow_gate = (air56_shadow_gate_stats){ .epoch = air56_shadow.epoch_ms };
  air56_shadow.observer = *pACIM_LSO[M1];
  air56_shadow.speed_pi = *pACIM_LSO[M1]->fPI;
  air56_shadow.observer.fPI = &air56_shadow.speed_pi;
  air56_shadow.observer.pFOCVars = &air56_shadow.feedback;
  ACIM_LSO_Clear(&air56_shadow.observer);
}

static qd_t AIR56_ShadowPark(alphabeta_t ab, int16_t angle)
{
  Vector_s16_Components vector;
  qd_t result;
  memcpy(&vector, &ab, sizeof(vector));
  vector = MCM_Park_Generic(vector, angle);
  memcpy(&result, &vector, sizeof(result));
  return result;
}

static __attribute__((noinline)) void AIR56_ShadowStep(ab_t current, alphabeta_t stationary,
                                                       alphabeta_t previous, unsigned frequency_mHz)
{
  ACIM_LSO_Handle_t *lso = &air56_shadow.observer;
  const int16_t angle = lso->hElAngle;
  air56_shadow.feedback.Iqd = AIR56_ShadowPark(stationary, angle);
  ACIM_LSO_CalcAngleVoltage(lso, AIR56_ShadowPark(previous, angle));
  ++air56_shadow.carrier;
  if ((air56_shadow.carrier & 31U) == 0U && frequency_mHz == 5000U) {
    const float amps_per_count = 3.3f / (65536.0f * 0.04f * 2.1f);
    const float tau = 6.28318530718f;
    const float flux = lso->fFlux_qdr_obs.fS_Component2;
    const float field = lso->fRotorFluxFreq_rads, rotor = lso->fRotorElSpeed_obs_rads;
    const int32_t id = air56_shadow.feedback.Iqd.d;
    const bool flux_ok = flux >= 590 * amps_per_count && flux <= 1095 * amps_per_count;
    const bool id_ok = id >= 590 && id <= 1095;
    const bool field_ok = field >= 4.25f * tau && field <= 5.75f * tau;
    const bool slip_ok = rotor > 0 && rotor <= 5.75f * tau &&
                         rotor - field >= -0.75f * tau && rotor - field <= 0.75f * tau;
    ++air56_shadow_gate.samples;
    air56_shadow_gate.flux_fail += !flux_ok;
    air56_shadow_gate.id_fail += !id_ok;
    air56_shadow_gate.field_fail += !field_ok;
    air56_shadow_gate.slip_fail += !slip_ok;
    air56_shadow_gate.streak = flux_ok && id_ok && field_ok && slip_ok ? air56_shadow_gate.streak + 1U : 0U;
    if (air56_shadow_gate.streak > air56_shadow_gate.longest)
      air56_shadow_gate.longest = air56_shadow_gate.streak;
  }
  if (air56_shadow.carrier == air56_shadow.next_carrier && air56_shadow.count < 16U) {
    air56_shadow.records[air56_shadow.count++] = (air56_vf_observation){
      air56_shadow.epoch_ms, air56_shadow.carrier, current, previous, angle,
      VBS_GetAvBusVoltage_V(lso->pBVS), lso->fFlux_qdr_obs.fS_Component2,
      lso->fRotorFluxFreq_rads, lso->fRotorElSpeed_obs_rads};
    /* 25 ms between samples in a burst, 2 s between burst starts. */
    air56_shadow.next_carrier += air56_shadow.count % 8U ? 400U : 29200U;
  }
}
