/* No-load qualification at speed. Reactive power over a field revolution
 * distinguishes a magnetized unloaded machine from a stalled induction rotor.
 * This is complementary to the independent fast field/slip fault checks.
 * A commanded pole loss in phase with current contributes no net reactive power. */
static struct {
  float turns, reactive, expected;
  uint16_t samples;
} air56_reactive;
static air56_field_fault air56_reactive_fault;
static volatile bool air56_reactive_trip;

static void AIR56_CheckReactivePower(void)
{
  const float reference = STC_GetMecSpeedRefUnit(pSTC[M1]) * ((float)POLE_PAIR_NUM / SPEED_UNIT);
  if (reference < 4.0f || air56_reactive_trip) { return; }
  const uint32_t mask = __get_PRIMASK();
  __disable_irq();
  const qd_t i = FOCVars[M1].Iqd, v = FOCVars[M1].Vqd;
  const float field = pACIM_LSO[M1]->fRotorFluxFreq_rads;
  const float rotor = pACIM_LSO[M1]->fRotorElSpeed_obs_rads;
  __set_PRIMASK(mask);
  const float to_volts = VBS_GetAvBusVoltage_V(pACIM_LSO[M1]->pBVS) * (RAD3DIV3 / 32767.0f);
  const float to_amps = ADC_REFERENCE_VOLTAGE / (65536.0f * RSHUNT * AMPLIFICATION_GAIN);
  const float iq = i.q * to_amps, id = i.d * to_amps;
  air56_reactive.reactive += to_volts * (v.q * id - v.d * iq);
  air56_reactive.expected += field * LS * (id * id + iq * iq);
  air56_reactive.turns += field / (AIR56_FIELD_RAD_PER_TURN * MEDIUM_FREQUENCY_TASK_RATE);
  ++air56_reactive.samples;
  if (air56_reactive.turns < 1.0f && air56_reactive.samples < MEDIUM_FREQUENCY_TASK_RATE*2U/5U)
  {
    return;
  }
  const float floor = 2.0f / 3.0f;
  const float ratio = air56_reactive.expected > 0.0f ?
      air56_reactive.reactive / air56_reactive.expected : 0.0f;
  if (!(air56_reactive.turns >= 1.0f && ratio >= floor && air56_field_finite(ratio)))
  {
    /* Page 261 reason 6: last two floats hold measured ratio and limit. */
    air56_reactive_fault = (air56_field_fault){ .reason = 6, .samples = air56_reactive.samples,
      .field_hz = field / AIR56_FIELD_RAD_PER_TURN, .rotor_hz = rotor / AIR56_FIELD_RAD_PER_TURN,
      .reference_hz = reference, .measured_slip_hz = ratio, .flux_counts = floor };
    __DMB();
    air56_reactive_trip = true;
  }
  memset(&air56_reactive, 0, sizeof(air56_reactive));
}
