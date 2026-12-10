// Arduino UNO Q motor-control sketch (RouterBridge RPC + Nucleo UART)
// Target: arduino:zephyr:unoq (STM32U585)
//
// IMPORTANT (UNOQ): /dev/ttyHS1 on the Linux side is the control link to the MCU.
// In RouterBridge mode the core maps that internal link to the router serial and
// exposes debug/control logs through Monitor. D0/D1/Serial1 stay dedicated to
// the Nucleo motor-controller link.
#define USE_ROUTER_BRIDGE 1
#define USE_MSGPACK_RPC 0
// Rename the vendor fallback before postvariant.h implicitly includes RouterBridge.
#define __loopHook mic_router_compat_hook
#include <Arduino.h>
#undef __loopHook
#include <Arduino_LED_Matrix.h>
#include <SPI.h>
#if USE_ROUTER_BRIDGE
#include <Arduino_RouterBridge.h>
static_assert(UPDATE_THREAD_PRIORITY == 5, "Review RouterBridge scheduling after library update");
#endif
#if defined(ARDUINO_ARCH_ZEPHYR)
#include <zephyr/kernel.h>
#endif
#include "id_ref_lut_motor1.h"

#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#include <math.h>
#include "uno_q_control.h"
#include "timed_run.h"
#include "research_wire.h"
#include "foc_experiment.h"
#include "multi_command.h"
#include "identify_wire.h"
#include "noise_wire.h"
static id_meta g_id_meta={};static id_blob g_id_blob={};
static nd_blob g_idle_noise={};static uint8_t g_noise_view_page=0;
static uint8_t g_id_view_page=0;static uint32_t g_id_execute_crc=0,g_id_running_crc=0;

#include "foc_timing_wire.h"
#include "boot_wire.h"
#include "clear_recovery_wire.h"
static uint8_t g_clear_recovery[UV3_FRAME];static bool g_clear_recovery_seen=false;
#include "observer_trace_wire.h"
#include "observer_start_history_wire.h"
static nh_receiver g_start_history={};
static bool g_history_route_ready=false;
static od_receiver g_observer_trace={};
static mb_receiver g_native_boot={};
static ft_receiver g_foc_timing={};
static xp_receiver g_research_caps={};
static uint8_t g_ma_algorithm=2;
static uint16_t g_lso_page_index;
static uint8_t g_lso_page[UV3_FRAME];
static bool g_lso_page_valid;
static uint32_t g_capture_cookie;
static uint8_t g_uart_startup[UV3_FRAME];
static uint32_t g_uart_startup_ms;
static bool g_uart_startup_seen;
static bool g_ma_pending=false;
static uint8_t g_ma_op,g_ma_index;
static uint32_t g_ma_value;

#include "superseded_reply.h"
#include "as5600_teacher.h"
#include "uno_encoder_adapter.h"
#include "fault_wire.h"
#include "peer_epoch.h"
static pe_records g_encoder_records={};
static pe_history g_encoder_history={};
#define g_i2c_fault g_encoder_records.fault
#define g_wire_capture g_encoder_records.wire
#include "encoder_health_wire.h"
static eh_receiver g_encoder_health={};
#include "bus_clear_wire.h"
#define g_bus_clear g_encoder_records.clear
#define g_bus_clear_seen g_encoder_records.clear_seen
#include "release_wire.h"
#define g_release_capture g_encoder_records.release
#include "nucleo_fault_diagnostics.h"
#include "mcsdk_supervisory.h"
#include "link_timing.h"
static LinkTiming g_link_timing;
#include "deferred_log.h"
static DeferredLogQueue g_deferred_log;
#include "scoped_control_lock.h"
#include "rpc_route_policy.h"
static RpcRoutePolicy g_rpc_routes;
#include "uart_v3_transport.h"
#include "manual_scalar_control.h"
#include "break_wire.h"
#include "bkin_wave_wire.h"
static bw_receiver g_break_wire;
#include "uart_reject_wire.h"
static bkw_receiver g_bkin_wave;
#include "repeat_state.h"
#include "repeat_wave_wire.h"
static rpw_receiver g_repeat_wave;
static uint8_t g_repeat_meta[UV3_FRAME];
static uint32_t g_repeat_meta_ms;
static bool g_repeat_meta_valid;
static urw_receiver g_uart_reject;
#include "current_wire.h"
static ct_receiver g_current;
#include "peak_wire.h"
static pc_receiver g_peak;
#include "zero_wire.h"
static zh_receiver g_zero_history;
static uint8_t g_rx_rejected[UV3_FRAME];
static uint32_t g_rx_rejected_ms, g_rx_poll_ms, g_rx_poll_gap_max_ms;
#if USE_ROUTER_BRIDGE
// Loadable sketches cannot rely on kernel iterable-section initialization.
static struct k_mutex g_control_mutex{};
struct ControlMutex {
  void lock() {
    if (k_mutex_lock(&g_control_mutex, K_FOREVER) != 0) k_panic();
  }
  void unlock() { k_mutex_unlock(&g_control_mutex); }
};
static ControlMutex g_control_owner;
#endif
#if USE_ROUTER_BRIDGE
#define LOG_SERIAL Monitor
#elif USE_MSGPACK_RPC
// Router RPC link to the Linux side (/dev/ttyHS1).
#define LOG_SERIAL Serial1
#else
#define LOG_SERIAL Serial
#endif
// RouterBridge aliases Serial to Monitor on UNO Q. Serial1 is the physical D0/D1
// UART used for the Nucleo link; do not also poll it as a text UI stream.
#if USE_ROUTER_BRIDGE
#include "nucleo_buffered_serial.h"
static NucleoBufferedSerial g_nucleo_serial(DEVICE_DT_GET(DT_PHANDLE_BY_IDX(DT_PATH(zephyr_user), serials, 0)));
#define NUCLEO_SERIAL g_nucleo_serial
#else
#define NUCLEO_SERIAL Serial
#define UI_SERIAL Serial1
#endif
#define RPC_BAUD 115200
static const uint32_t FW_BUILD_ID = 2026120101U;
static const uint8_t RPC_SCHEMA_VERSION = 3U;
static const uint8_t MC_CAP_VF = 0x01U;
#ifndef UART_ECHO_TEST
#define UART_ECHO_TEST 0
#endif
#ifndef PIN_TOGGLE_TEST
#define PIN_TOGGLE_TEST 0
#endif
#ifndef UART_TEST_SERIAL1
#define UART_TEST_SERIAL1 0
#endif
// ----------------------- Pins -----------------------
// PWM pins for IPM (6 signals)
// J2: 3=PWM-1H, 5=PWM-1L, 7=PWM-2H, 9=PWM-2L, 11=PWM-3H, 13=PWM-3L
static const uint8_t PWM_UH_PIN = 3;   // D3  (TIM3_CH3) -> PWM-1H
static const uint8_t PWM_UL_PIN = 5;   // D5  (TIM1_CH4) -> PWM-1L (invert in overlay)
static const uint8_t PWM_VH_PIN = 6;   // D6  (TIM3_CH4) -> PWM-2H
static const uint8_t PWM_VL_PIN = 8;   // D8  (TIM3_CH1) -> PWM-2L (enable PWM)
static const uint8_t PWM_WH_PIN = 9;   // D9  (TIM4_CH3) -> PWM-3H
static const uint8_t PWM_WL_PIN = 10;  // D10 (TIM4_CH4) -> PWM-3L (invert in overlay)
static const bool PWM_LOW_INVERTED = true;
// Safety mode: drive only high-side PWM, keep low-sides OFF to avoid shoot-through.
static const bool PWM_THREE_PWM_MODE = true;
// External PWM bridge to Nucleo (SPI/UART) for hardware dead-time + complementary outputs.
static const bool USE_EXTERNAL_PWM = true;
// MCSDK owns the PWM pins and accepts only a scalar V/F setpoint over UART.
#if defined(UNOQ_LOGIC_BENCH) && UNOQ_LOGIC_BENCH
// Logic-only image used with the isolated Nucleo PWM bench. Never release it
// as the production UNO Q firmware.
static const bool NUCLEO_MCSDK_ACIM_BACKEND = false;
#else
static const bool NUCLEO_MCSDK_ACIM_BACKEND = true;
#endif
static const bool USE_NUCLEO_SPI = false;
static const bool FORCE_SPI_BITBANG = false;
static const bool USE_NUCLEO_UART_FALLBACK = true;
static const uint32_t NUCLEO_UART_BAUD = 921600;
static const uint32_t NUCLEO_HEARTBEAT_MS = 50;
// Nucleo closes the fast control loops; UNO Q only sends supervisory setpoints.
// A 20 Hz command stream survives concurrent RouterBridge status polling without
// overflowing the small Zephyr UART receive buffer.
static const uint32_t NUCLEO_RUN_MIN_SEND_US = 50000;
// Scalar V/f is generated locally by the Nucleo. The same 20 Hz heartbeat is
// enough for the frequency ramp and cuts UART activity near switching nodes.
static const uint32_t NUCLEO_SCALAR_MIN_SEND_US = 50000;
static const uint32_t NUCLEO_RUN_REPLY_GUARD_US = 8000;
// Motor-controller UART protocol. BP_* identifiers are retained as wire-ABI
// compatibility names; the active peer is the STM32G431RB Nucleo firmware.
static const size_t BP_FRAME_LEN = UV3_FRAME;
static const size_t BP_CRC_OFF = UV3_PAYLOAD;
static const uint8_t BP_VER = UV3_VERSION;
static const uint8_t BP_FLAG_ENABLE = 0x01;
static const uint8_t BP_FLAG_ESTOP = 0x02;
static const uint8_t BP_FLAG_DIAG_PWM = 0x04;
static const uint8_t BP_FLAG_CLEAR_FAULT = 0x08;
static const uint8_t BP_FLAG_VECTOR_ROTATE = 0x10;
static const uint8_t BP_STATUS_LINK_OK = 0x01;
static const uint8_t BP_STATUS_ENABLED = 0x02;
static const uint8_t BP_STATUS_ESTOP = 0x04;
static const uint8_t BP_STATUS_FAULT = 0x08;
static const uint8_t BP_STATUS_TIMEOUT = 0x10;
static const uint8_t BP_STATUS_PWM_ACTIVE = 0x20;
static const uint8_t BP_MODE_OFF = 0;
static const uint8_t BP_MODE_DIAG = 1;
static const uint8_t BP_MODE_DUTY = 2;
static const uint8_t BP_MODE_SCALAR = 3;
static const uint8_t BP_MODE_VECTOR = 4;
static const uint8_t BP_MODE_FOC = 5;
static const uint8_t BP_EXT_RESERVED_0 = 0x01;
static const uint8_t BP_EXT_PFC = 0x02;
static const uint8_t BP_EXT_BRAKE_PWM = 0x04;
static const uint8_t BP_EXT_PRECHARGE_RELAY = 0x08;
// Wire-protocol compatibility only. The current hardware does not install K1,
// so no command may assert the legacy precharge relay bit.
static const bool BP_PRECHARGE_RELAY_PRESENT = false;
static const uint8_t BP_CMD_FAN_DUTY_LO = 17;
static const uint8_t BP_CMD_FAN_DUTY_HI = 18;
static const uint8_t BP_RSP_FAN_DUTY_Q8 = 22;
static const uint8_t BP_RSP_FAN_TACH_X30 = 30;
static const float BP_FAN_TACH_RPM_STEP = 30.0f;
// New motor-controller zero capture; the high point remains provisional and HV arming
// is blocked by the HMI until a known-voltage capture is recorded.
static const uint16_t BP_VBUS_ZERO_RAW = 1966U;
static const uint16_t BP_VBUS_CAL_RAW = 3459U;
static const float BP_VBUS_CAL_V = 315.0f;
static const uint32_t BP_VBUS_STALE_MS = 500;
static const float BP_TEMP_VREF = 3.3f;
static const uint8_t BP_TEMP_SENSOR_NTC = 0;
static const uint8_t BP_TEMP_SENSOR_TSO = 1;
static const uint8_t BP_TEMP_SENSOR_MODE = BP_TEMP_SENSOR_TSO;
static const float BP_TEMP_PULLUP_OHM = 12000.0f;
static const float BP_TEMP_NTC_R25_OHM = 85000.0f;
static const float BP_TEMP_NTC_BETA_K = 4092.0f;
static const float BP_TEMP_TSO_V25 = 1.16f;
static const float BP_TEMP_TSO_MV_PER_C = 18.0f;
static const uint8_t BP_TEMP_FLAG_VALID = 0x01;
static const uint8_t BP_TEMP_FLAG_FAULT = 0x02;
static const float BP_PHASE_VREF = 3.3f;
static const uint8_t BP_PHASE_FLAG_VALID = 0x01;
static const uint8_t BP_PHASE_FLAG_C_VIRTUAL = 0x02;
static const uint8_t MC_TELEMETRY_FLAG_FW_BUILD_VALID = 0x10;
static const uint8_t MC_TELEMETRY_FLAG_SOFTSTART_READY = 0x20;
static const uint8_t MC_TELEMETRY_FLAG_VBUS_VALID = 0x40;
static const uint8_t MC_TELEMETRY_FLAG_MCSDK_UNITS = 0x80;
// SPI pins for UNOQ header
static const uint8_t NUCLEO_SPI_CS = 10;   // D10
static const uint8_t NUCLEO_SPI_SCK = 13;  // D13
static const uint8_t NUCLEO_SPI_MOSI = 11; // D11
static const uint8_t NUCLEO_SPI_MISO = 12; // D12
static SPISettings g_spi_settings(1000000, MSBFIRST, SPI_MODE0);
static const uint8_t PWM_MAX = 255;
static const uint16_t PWM_FULL = PWM_MAX + 1;
// Button input (external button to GND), internal pull-up enabled
static const uint8_t BUTTON_PIN = 2; // D2
// LED
static const uint8_t LED_PIN = LED_BUILTIN;
// Brake / enable output (to inverter brake/enable input)
static const uint8_t BRAKE_PIN = 4; // D4
static const bool BRAKE_ACTIVE_HIGH = true;
// Analog pins for sensing (optional)
static const uint8_t ADC_VDC_PIN = A0;
static const uint8_t ADC_IA_PIN  = A1;
static const uint8_t ADC_IB_PIN  = A2;
static const uint8_t ADC_IC_PIN  = A3;
static const bool USE_IC_SENSOR = true;
// ----------------------- Control constants -----------------------
static const uint32_t CONTROL_HZ = 1000;                  // 1 kHz control loop (PWM stays 10 kHz)
static const uint32_t CONTROL_US = 1000000UL / CONTROL_HZ;
static const uint32_t TELEMETRY_MS = 20;                  // 50 Hz telemetry
#define LOG_TELEMETRY_DATA 0
// IEK AIR56B2 is a 2-pole induction motor: one electrical pole pair.
static const float POLE_PAIRS = 1.0f;
static const float VDC_NOMINAL = 24.0f;
static const float VDC_ADC_VREF = 3.3f;
static const float VDC_ADC_DIVIDER = 11.0f;
static const float VDC_ADC_MIN_V = 5.0f;
static const float VDC_ADC_MAX_V = 60.0f;
static const float CURRENT_GAIN_A_PER_LSB = 0.004f;
static const float ADC_OFFSET_DEFAULT = 2048.0f;
static const uint32_t OFFSET_CAL_SAMPLES = 1024;
static const float DUTY_MIN = 0.03f;
static const float DUTY_MAX = 0.97f;
static const float PWM_DEADTIME_DUTY = 0.02f;
static const float ALIGN_TIME_MS = 400.0f;
static const float ALIGN_ID_REF_A = 1.0f;
static const float RUN_ID_REF_A = 1.0f;
static const float RUN_IQ_REF_A = 1.5f;
static const float IQ_RAMP_A_PER_S = 5.0f;
static const float FREQ_RAMP_HZ_PER_S = 5.0f; // scalar open-loop startup must not outrun the rotor
static const float CONTROL_DT = 1.0f / CONTROL_HZ;
static const float IQ_RAMP_STEP = IQ_RAMP_A_PER_S * CONTROL_DT;
static const float FREQ_RAMP_STEP = FREQ_RAMP_HZ_PER_S * CONTROL_DT;
static const float MIC_FREQ_TOL_HZ = 0.2f;
static const float MIC_FREQ_TOL_REL = 0.05f;
static const float MIC_FREQ_MIN_HZ = 1.0f;
static const float MIC_IQ_NOM_A = RUN_IQ_REF_A;
static const float MIC_ID_MIN_A = 0.5f * RUN_ID_REF_A;
static const float MIC_ID_MAX_A = 1.2f * RUN_ID_REF_A;
static const float MIC_ID_RATE_LIMIT_A_PER_S = 0.8f;
static const uint32_t MIC_ENC_STALE_MS = 500;
static const float MIC_SLIP_GATE_HZ = 0.5f;
static const float MIC_SLIP_GATE_REL = 0.02f;
static const float MIC_RS = 3.2f;
static const float MIC_LM = 0.25f;
static const float MIC_K_FE = 1e-4f;
static const float MIC_K_SW = 1e-5f;
static const float MIC_F_SW = 10000.0f;
static const uint32_t MODE_SWITCH_DEADTIME_MS = 500;
// ESTOP must stay latched until an explicit CLEAR/ESTOP CLEAR command.
static const uint32_t ESTOP_AUTO_CLEAR_MS = 0;
static const uint32_t BP_REPLY_TIMEOUT_MS = 500;
// Every START must be a bounded test/run. This prevents raw serial/RPC commands
// from bypassing the PC/HMI bench gate and leaving the inverter enabled.
static const bool START_REQUIRE_RUN_LIMIT = true;
static const float CURRENT_LIMIT_A = 6.0f;
// Experimental opt-in backend: UNO Q sends id/iq setpoints and the motor controller closes
// measured-angle FOC from AS5600/Hall/current ADC. Disabled by default so the
// already-validated duty backend remains the safe preflight baseline.
static const bool BP_FOC_BACKEND_DEFAULT = false;
static const float BP_FOC_CURRENT_A_PER_PU = CURRENT_LIMIT_A;
static const float AIR56B2_RATED_ELECTRICAL_FREQ_HZ = 50.0f;
static const float AIR56B2_MAX_ELECTRICAL_FREQ_HZ = AIR56B2_RATED_ELECTRICAL_FREQ_HZ;
static const float VF_BASE_FREQ_HZ = AIR56B2_RATED_ELECTRICAL_FREQ_HZ;
static const float VF_VOLT_PER_HZ_RATIO = 0.5f;
// Low-frequency scalar boost: enough startup voltage to overcome stiction
// without changing the high-frequency V/Hz slope.
static const float VF_START_BOOST_V = 24.0f;
static const float VF_START_BOOST_TAPER_HZ = 10.0f;
static const float VF_START_BOOST_MIN_FREQ_HZ = 0.1f;
static const float CTRL_PI = 3.1415926f;
static const float CTRL_TWO_PI = 6.2831852f;
static const float INV_SQRT3 = 0.5773503f;
// ----------------------- Types -----------------------
typedef enum {
  STATE_SAFE = 0,
  STATE_VF_RUN,
  STATE_FOC_ALIGN,
  STATE_FOC_RUN,
  STATE_FAULT
} ControlState;
typedef enum {
  MODE_VF = 0,
  MODE_FOC,
  MODE_MIC
} ControlMode;
typedef struct {
  float kp;
  float ki;
  float integrator;
  float out_min;
  float out_max;
} PIController;
static void pwm_force_off(bool force_link = false);
static void schedule_mode_switch(ControlMode next_mode, bool restart_after_switch);
static void request_mode(ControlMode next_mode, bool duty_mode, bool diag_pwm);
static void matrix_init();
static bool matrix_test_active();
static void matrix_start_test(uint32_t duration_ms);
static void matrix_update();
static void matrix_set_pixel(int x, int y);
static void matrix_draw_digit(int x0, int y0, int digit);
static void hard_stop(bool clear_cmd, bool force_link = false);
static void request_normal_stop();
static void ext_brake_set(float duty);
static void fan_set(float duty);
static void io_test_set(bool on);
static const char *start_precheck(uint32_t now_ms);
static void nucleo_uart_init();
static void nucleo_send_pwm(float d_u, float d_v, float d_w, bool enable, bool force = false);
static void nucleo_send_stop(bool force = false);
// ----------------------- Globals -----------------------
static ControlState g_state = STATE_SAFE;
static ControlMode g_mode = MODE_VF;
static ControlMode g_mode_pending = MODE_VF;
static bool g_mode_change_pending = false;
static bool g_pwm_enabled = false;
static bool g_pwm_outputs_active = false;
static bool g_pwm_forced_gpio = false;
static bool g_stop_requested = false;
static bool g_start_req = false;
static bool g_stop_req = false;
static bool g_toggle_req = false;
static uint32_t g_run_limit_ms = 0;
static TimedRun g_timed_run;
static bool g_manual_scalar_mode = false;
static bool g_manual_coast_down = false;
static uint16_t g_manual_accel_centi = 500;
static uint16_t g_manual_decel_centi = 100;
static bool g_manual_operator_seen = false;
static uint32_t g_manual_operator_ms = 0;
static bool g_manual_decreasing = false;
static float g_manual_reference_hz = 0.0f;
static bool g_manual_reference_valid = false;
static bool g_manual_bus_hold = false;
static bool manual_command(const char *cmd);
static bool manual_set_frequency(float f);
static uint32_t g_run_deadline_ms = 0;
static float g_vdc = VDC_NOMINAL;
static float g_v_limit = 12.0f;
static float g_vf_v_per_hz = 0.0f;
static float g_vf_volt_per_hz_ratio = VF_VOLT_PER_HZ_RATIO;
static float g_vf_start_boost_v = VF_START_BOOST_V;
static float g_theta = 0.0f;
static float g_omega_ref = 0.0f;
static float g_freq_cmd = 0.0f;
static float g_freq_ref = 0.0f;
static float g_id_ref = 0.0f;
static float g_iq_ref = 0.0f;
static float g_id_target = 0.0f;
static float g_iq_target = 0.0f;
static float g_offset_a = ADC_OFFSET_DEFAULT;
static float g_offset_b = ADC_OFFSET_DEFAULT;
static float g_offset_c = ADC_OFFSET_DEFAULT;
static uint32_t g_offset_count = 0;
static float g_offset_acc_a = 0.0f;
static float g_offset_acc_b = 0.0f;
static float g_offset_acc_c = 0.0f;
static bool g_offset_ready = false;
static PIController g_pi_id;
static PIController g_pi_iq;
static uint32_t g_align_ticks = 0;
static uint32_t g_last_control_us = 0;
static uint32_t g_last_telem_ms = 0;
static uint32_t g_last_button_ms = 0;
static bool g_led_on = false;
static uint32_t g_led_tick = 0;
static uint32_t g_link_led_ms = 0;
static bool g_link_led_state = false;
static uint32_t g_nucleo_last_rx_ms = 0;
static uint16_t g_nucleo_rx_good = 0;
static uint16_t g_nucleo_rx_bad = 0;
static uint32_t g_nucleo_last_tx_ms = 0;
static uint16_t g_bp_enc_raw = 0;
static bool g_bp_enc_ok = false;
static uint32_t g_bp_enc_ms = 0;
static As5600Sample g_as5600;
// Encoder speed estimate computed on UNO Q from motor-controller AS5600 samples.
// Units: RPM is mechanical (shaft) rpm. Electrical Hz assumes POLE_PAIRS.
static float g_enc_rpm = 0.0f;
static float g_enc_mech_hz = 0.0f;
static float g_enc_elec_hz = 0.0f;
static bool g_enc_speed_valid = false;
static uint16_t g_enc_prev_raw = 0;
static uint32_t g_enc_prev_ms = 0;
static int32_t g_enc_accum_counts = 0;
static uint32_t g_enc_accum_ms = 0;
// Motor-controller reply fields (decoded from the UART reply frame).
static uint8_t g_bp_status = 0;
static uint8_t g_bp_fault_code = 0;
static uint8_t g_bp_last_mode = 0;
static uint8_t g_bp_ext_flags = 0;
static uint16_t g_bp_brake_q15 = 0;
static uint16_t g_bp_vbus_raw = 0;
static float g_bp_vdc = 0.0f;
static uint32_t g_bp_vbus_ms = 0;
static uint16_t g_bp_temp_raw = 0;
static uint8_t g_bp_temp_flags = 0;
static float g_bp_temp_v = 0.0f;
static float g_bp_temp_c = 0.0f;
static uint32_t g_bp_temp_ms = 0;
static uint16_t g_bp_phase_a_raw = 0;
static uint16_t g_bp_phase_b_raw = 0;
static uint16_t g_bp_phase_c_raw = 2048;
static uint8_t g_bp_phase_flags = 0;
static uint32_t g_bp_fw_build = 0;
static NucleoFaultDiagnostics g_mc_diagnostics;
static bool g_bp_mcsdk_telemetry = false;
static bool g_bp_vbus_valid = false;
static bool g_bp_softstart_ready = false;
static float g_bp_phase_a_v = 0.0f;
static float g_bp_phase_b_v = 0.0f;
static float g_bp_phase_c_v = 0.0f;
static uint32_t g_bp_phase_ms = 0;
static uint16_t g_bp_ne_accepted = 0;
static uint16_t g_bp_ne_observed = 0;
static uint16_t g_bp_recovered_drops = 0;
static uint8_t g_bp_ne_flags = 0;
static uint8_t g_bp_transport_fault = 0;
static uint16_t g_bp_good_cnt = 0;
static uint16_t g_bp_bad_cnt = 0;
static uint8_t g_bp_last_seq = 0;
static uint32_t g_bp_last_rsp_ms = 0;
// Motor-controller boot ping (0x5A 0xA5 ...) detector for wiring/baud diagnostics.
static uint32_t g_bp_ping_pairs = 0;
static uint32_t g_bp_ping_ms = 0;
static uint8_t g_bp_ping_prev = 0;
static const bool SELFTEST_ON_BOOT = false;
static uint8_t g_selftest_step = 0;
static uint32_t g_selftest_ms = 0;
static bool g_scope_test = false;
static bool g_scope_u = false;
static bool g_scope_v = false;
static bool g_scope_w = false;
static uint32_t g_scope_last_u_us = 0;
static uint32_t g_scope_last_v_us = 0;
static uint32_t g_scope_last_w_us = 0;
static bool g_pwm_test = false;
static float g_pwm_test_duty = 0.5f;
static bool g_diag_pwm = false;
static bool g_duty_mode = false;
static bool g_bp_foc_backend = BP_FOC_BACKEND_DEFAULT;
static uint8_t g_bp_cmd_mode = BP_MODE_OFF;
static float g_duty_u = 0.2f;
static float g_duty_v = 0.4f;
static float g_duty_w = 0.6f;
static char g_line_buf[96];
static uint8_t g_line_len = 0;
static char g_line_buf_ui[96];
static uint8_t g_line_len_ui = 0;
static ControlState g_last_state = STATE_SAFE;
static uint8_t g_last_fault = 0;
static bool g_last_pwm = false;
static uint32_t g_last_reg_ms = 0;
static float g_last_ia = 0.0f;
static float g_last_ib = 0.0f;
static float g_last_ic = 0.0f;
static float g_last_id = 0.0f;
static float g_last_iq = 0.0f;
static float g_last_i_rms = 0.0f;
static float g_last_vd = 0.0f;
static float g_last_vq = 0.0f;
static uint8_t g_fault = 0;
#include "stop_evidence.h"
static StopEvidence g_stop_evidence;
static uint32_t g_stop_origin;
static bool g_mic_active = false;
static float g_mic_id_ref = RUN_ID_REF_A;
static float g_mic_saving_pct = 0.0f;
static float g_mic_p_loss = 0.0f;
static float g_mic_p_loss_base = 0.0f;
static int16_t g_mic_id_ref_q10 = (int16_t)(RUN_ID_REF_A * 1024.0f);
static uint8_t g_mic_gated = 0;
static uint8_t g_mic_enable_ai = 0;
static bool g_mic_enc_used = false;
static float g_mic_freq_meas_hz = 0.0f;
static float g_mic_speed_err_hz = 0.0f;
static float g_mic_speed_tol_hz = 0.0f;
static uint16_t g_mic_link_flags = 0u;
static uint16_t g_mic_status_flags = 0u;
static bool g_estop_latched = false;
static uint32_t g_estop_auto_clear_deadline_ms = 0;
static bool g_mode_switch_pending = false;
static uint32_t g_mode_switch_deadline_ms = 0;
static bool g_restart_after_mode_switch = false;
static float g_last_nonzero_freq = 10.0f;
static bool g_last_mic_active = false;
static bool g_brake_on = false;
static uint8_t g_ext_flags = 0;
static uint16_t g_brake_q15 = 0;
static uint16_t g_fan_q15 = 0;
static uint8_t g_bp_fan_duty_q8 = 0;
static uint8_t g_bp_fan_tach_x30 = 0;
static float g_bp_fan_duty = 0.0f;
static float g_bp_fan_rpm = 0.0f;
static bool g_io_test_mode = false;
static bool g_clear_fault_req = false;
static uint8_t g_nucleo_seq = 0;
static uint32_t g_nucleo_last_send_ms = 0;
static uint32_t g_nucleo_last_send_us = 0;
static bool g_nucleo_waiting_rsp = false;
static bool g_nucleo_waiting_clear = false;
static SupersededReplies g_nucleo_superseded;
static uint16_t g_nucleo_rx_superseded = 0;
static uint16_t g_nucleo_rx_bad_integrity = 0;
static uint16_t g_nucleo_rx_bad_sequence = 0;
static uint8_t g_nucleo_waiting_seq = 0;
static uint32_t g_nucleo_last_ack_us = 0;
static uint32_t g_nucleo_keepalive_ms = 0;
static uint32_t g_uart_bridge_ms = 0;
static Arduino_LED_Matrix g_matrix;
static bool g_matrix_ready = false;
static uint32_t g_matrix_last_ms = 0;
static uint32_t g_matrix_test_until_ms = 0;
static uint8_t g_matrix_pixels[104];
static uint32_t g_matrix_frame[4];
static const uint8_t MATRIX_W = 13;
static const uint8_t MATRIX_H = 8;
static const uint8_t DIGIT_3X5[10][5] = {
  {0x7, 0x5, 0x5, 0x5, 0x7},
  {0x2, 0x6, 0x2, 0x2, 0x7},
  {0x7, 0x1, 0x7, 0x4, 0x7},
  {0x7, 0x1, 0x7, 0x1, 0x7},
  {0x5, 0x5, 0x7, 0x1, 0x1},
  {0x7, 0x4, 0x7, 0x1, 0x7},
  {0x7, 0x4, 0x7, 0x5, 0x7},
  {0x7, 0x1, 0x2, 0x2, 0x2},
  {0x7, 0x5, 0x7, 0x5, 0x7},
  {0x7, 0x5, 0x7, 0x1, 0x7}
};
#if USE_ROUTER_BRIDGE
static bool g_bridge_ready = false;
static bool g_bridge_cmd_ready = false;
static bool g_bridge_get_ready = false;
static bool g_monitor_ready = false;
static bool g_bridge_announced = false;
static uint32_t g_bridge_last_ms = 0;
#endif
// ----------------------- MsgPack RPC -----------------------
#define RX_BUF_SIZE 256
#define TX_BUF_SIZE 256
static uint8_t g_rx_buf[RX_BUF_SIZE];
static size_t g_rx_len = 0;
static uint8_t g_tx_buf[TX_BUF_SIZE];
static size_t g_tx_len = 0;
static int32_t g_rpc_msgid = 1;
static void mp_tx_reset(void) {
  g_tx_len = 0;
}
static bool mp_tx_u8(uint8_t v) {
  if (g_tx_len >= TX_BUF_SIZE) {
    return false;
  }
  g_tx_buf[g_tx_len++] = v;
  return true;
}
static bool mp_tx_bytes(const void *data, size_t len) {
  if ((g_tx_len + len) > TX_BUF_SIZE) {
    return false;
  }
  memcpy(&g_tx_buf[g_tx_len], data, len);
  g_tx_len += len;
  return true;
}
static bool mp_tx_u16(uint16_t v) {
  uint8_t b[2];
  b[0] = (uint8_t)((v >> 8) & 0xFF);
  b[1] = (uint8_t)(v & 0xFF);
  return mp_tx_bytes(b, 2);
}
static bool mp_tx_u32(uint32_t v) {
  uint8_t b[4];
  b[0] = (uint8_t)((v >> 24) & 0xFF);
  b[1] = (uint8_t)((v >> 16) & 0xFF);
  b[2] = (uint8_t)((v >> 8) & 0xFF);
  b[3] = (uint8_t)(v & 0xFF);
  return mp_tx_bytes(b, 4);
}
static bool mp_tx_int(int32_t v) {
  if (v >= 0 && v <= 127) {
    return mp_tx_u8((uint8_t)v);
  }
  if (v >= -32 && v < 0) {
    return mp_tx_u8((uint8_t)v);
  }
  if (v >= -128 && v <= 127) {
    if (!mp_tx_u8(0xD0)) return false;
    return mp_tx_u8((uint8_t)v);
  }
  if (v >= -32768 && v <= 32767) {
    if (!mp_tx_u8(0xD1)) return false;
    return mp_tx_u16((uint16_t)v);
  }
  if (!mp_tx_u8(0xD2)) return false;
  return mp_tx_u32((uint32_t)v);
}
static bool mp_tx_bool(bool v) {
  return mp_tx_u8(v ? 0xC3 : 0xC2);
}
static bool mp_tx_nil(void) {
  return mp_tx_u8(0xC0);
}
static bool mp_tx_float(float f) {
  union { float f; uint32_t u; } u;
  u.f = f;
  if (!mp_tx_u8(0xCA)) return false;
  return mp_tx_u32(u.u);
}
static bool mp_tx_array(uint32_t n) {
  if (n < 16) {
    return mp_tx_u8(0x90 | (uint8_t)n);
  }
  if (n < 65536) {
    if (!mp_tx_u8(0xDC)) return false;
    return mp_tx_u16((uint16_t)n);
  }
  return false;
}
static bool mp_tx_str(const char *s) {
  size_t n = strlen(s);
  if (n < 32) {
    if (!mp_tx_u8(0xA0 | (uint8_t)n)) return false;
    return mp_tx_bytes(s, n);
  }
  if (n < 256) {
    if (!mp_tx_u8(0xD9)) return false;
    if (!mp_tx_u8((uint8_t)n)) return false;
    return mp_tx_bytes(s, n);
  }
  return false;
}
static void mp_tx_send(void) {
  if (g_tx_len > 0) {
    LOG_SERIAL.write(g_tx_buf, g_tx_len);
  }
}

static bool mp_rx_u8(const uint8_t *buf, size_t len, size_t *idx, uint8_t *out) {
  if (*idx >= len) return false;
  *out = buf[(*idx)++];
  return true;
}
static bool mp_rx_u16(const uint8_t *buf, size_t len, size_t *idx, uint16_t *out) {
  if ((*idx + 1) >= len) return false;
  uint16_t v = ((uint16_t)buf[*idx] << 8) | buf[*idx + 1];
  *idx += 2;
  *out = v;
  return true;
}
static bool mp_rx_u32(const uint8_t *buf, size_t len, size_t *idx, uint32_t *out) {
  if ((*idx + 3) >= len) return false;
  uint32_t v = ((uint32_t)buf[*idx] << 24) | ((uint32_t)buf[*idx + 1] << 16) |
               ((uint32_t)buf[*idx + 2] << 8) | buf[*idx + 3];
  *idx += 4;
  *out = v;
  return true;
}
static bool mp_rx_int(const uint8_t *buf, size_t len, size_t *idx, int32_t *out) {
  if (*idx >= len) return false;
  uint8_t t = buf[*idx];
  if (t <= 0x7F) {
    *out = t;
    (*idx)++;
    return true;
  }
  if (t >= 0xE0) {
    *out = (int8_t)t;
    (*idx)++;
    return true;
  }
  (*idx)++;
  if (t == 0xD0) {
    if (*idx >= len) return false;
    *out = (int8_t)buf[*idx];
    (*idx)++;
    return true;
  }
  if (t == 0xD1) {
    uint16_t v;
    if (!mp_rx_u16(buf, len, idx, &v)) return false;
    *out = (int16_t)v;
    return true;
  }
  if (t == 0xD2) {
    uint32_t v;
    if (!mp_rx_u32(buf, len, idx, &v)) return false;
    *out = (int32_t)v;
    return true;
  }
  if (t == 0xCC) {
    if (*idx >= len) return false;
    *out = buf[(*idx)++];
    return true;
  }
  if (t == 0xCD) {
    uint16_t v;
    if (!mp_rx_u16(buf, len, idx, &v)) return false;
    *out = v;
    return true;
  }
  if (t == 0xCE) {
    uint32_t v;
    if (!mp_rx_u32(buf, len, idx, &v)) return false;
    *out = (int32_t)v;
    return true;
  }
  return false;
}
static bool mp_rx_array(const uint8_t *buf, size_t len, size_t *idx, uint32_t *out) {
  if (*idx >= len) return false;
  uint8_t t = buf[*idx];
  if ((t & 0xF0) == 0x90) {
    *out = (uint32_t)(t & 0x0F);
    (*idx)++;
    return true;
  }
  (*idx)++;
  if (t == 0xDC) {
    uint16_t v;
    if (!mp_rx_u16(buf, len, idx, &v)) return false;
    *out = v;
    return true;
  }
  if (t == 0xDD) {
    uint32_t v;
    if (!mp_rx_u32(buf, len, idx, &v)) return false;
    *out = v;
    return true;
  }
  return false;
}
static bool mp_rx_map(const uint8_t *buf, size_t len, size_t *idx, uint32_t *out) {
  if (*idx >= len) return false;
  uint8_t t = buf[*idx];
  if ((t & 0xF0) == 0x80) {
    *out = (uint32_t)(t & 0x0F);
    (*idx)++;
    return true;
  }
  (*idx)++;
  if (t == 0xDE) {
    uint16_t v;
    if (!mp_rx_u16(buf, len, idx, &v)) return false;
    *out = v;
    return true;
  }
  if (t == 0xDF) {
    uint32_t v;
    if (!mp_rx_u32(buf, len, idx, &v)) return false;
    *out = v;
    return true;
  }
  return false;
}
static bool mp_rx_str(const uint8_t *buf, size_t len, size_t *idx, char *out, size_t out_len) {
  if (*idx >= len) return false;
  uint8_t t = buf[*idx];
  uint32_t n = 0;
  if ((t & 0xE0) == 0xA0) {
    n = (uint32_t)(t & 0x1F);
    (*idx)++;
  } else {
    (*idx)++;
    if (t == 0xD9) {
      if (*idx >= len) return false;
      n = buf[(*idx)++];
    } else if (t == 0xDA) {
      uint16_t v;
      if (!mp_rx_u16(buf, len, idx, &v)) return false;
      n = v;
    } else if (t == 0xDB) {
      uint32_t v;
      if (!mp_rx_u32(buf, len, idx, &v)) return false;
      n = v;
    } else if (t == 0xC4) { // bin8
      if (*idx >= len) return false;
      n = buf[(*idx)++];
    } else if (t == 0xC5) { // bin16
      uint16_t v;
      if (!mp_rx_u16(buf, len, idx, &v)) return false;
      n = v;
    } else if (t == 0xC6) { // bin32
      uint32_t v;
      if (!mp_rx_u32(buf, len, idx, &v)) return false;
      n = v;
    } else {
      return false;
    }
  }
  if ((*idx + n) > len) return false;
  uint32_t copy = (n < (out_len - 1)) ? n : (out_len - 1);
  memcpy(out, &buf[*idx], copy);
  out[copy] = '\0';
  *idx += n;
  return true;
}
static bool mp_rx_cmd_string(const uint8_t *buf, size_t len, size_t *idx, char *out, size_t out_len);
static bool mp_skip(const uint8_t *buf, size_t len, size_t *idx);
static bool mp_skip_array(const uint8_t *buf, size_t len, size_t *idx, uint32_t count) {
  for (uint32_t i = 0; i < count; i++) {
    if (!mp_skip(buf, len, idx)) return false;
  }
  return true;
}
static bool mp_skip_map(const uint8_t *buf, size_t len, size_t *idx, uint32_t count) {
  for (uint32_t i = 0; i < count; i++) {
    if (!mp_skip(buf, len, idx)) return false; // key
    if (!mp_skip(buf, len, idx)) return false; // value
  }
  return true;
}
static bool mp_skip(const uint8_t *buf, size_t len, size_t *idx) {
  if (*idx >= len) return false;
  uint8_t t = buf[(*idx)++];
  if (t <= 0x7F || t >= 0xE0) {
    return true;
  }
  if ((t & 0xE0) == 0xA0) {
    uint32_t n = (uint32_t)(t & 0x1F);
    if ((*idx + n) > len) return false;
    *idx += n;
    return true;
  }
  if (t == 0xC4) { // bin8
    if (*idx >= len) return false;
    uint32_t n = buf[(*idx)++];
    if ((*idx + n) > len) return false;
    *idx += n;
    return true;
  }
  if (t == 0xC5) { // bin16
    uint16_t n;
    if (!mp_rx_u16(buf, len, idx, &n)) return false;
    if ((*idx + n) > len) return false;
    *idx += n;
    return true;
  }
  if (t == 0xC6) { // bin32
    uint32_t n;
    if (!mp_rx_u32(buf, len, idx, &n)) return false;
    if ((*idx + n) > len) return false;
    *idx += n;
    return true;
  }
  if ((t & 0xF0) == 0x90) {
    uint32_t n = (uint32_t)(t & 0x0F);
    return mp_skip_array(buf, len, idx, n);
  }
  if ((t & 0xF0) == 0x80) {
    uint32_t n = (uint32_t)(t & 0x0F);
    return mp_skip_map(buf, len, idx, n);
  }
  if (t == 0xCC || t == 0xD0) {
    if (*idx >= len) return false;
    (*idx)++;
    return true;
  }
  if (t == 0xCD || t == 0xD1) {
    if ((*idx + 1) >= len) return false;
    *idx += 2;
    return true;
  }
  if (t == 0xCE || t == 0xD2 || t == 0xCA) {
    if ((*idx + 3) >= len) return false;
    *idx += 4;
    return true;
  }
  if (t == 0xCB) {
    if ((*idx + 7) >= len) return false;
    *idx += 8;
    return true;
  }
  if (t == 0xC0 || t == 0xC2 || t == 0xC3) {
    return true;
  }
  if (t == 0xD9) {
    if (*idx >= len) return false;
    uint32_t n = buf[(*idx)++];
    if ((*idx + n) > len) return false;
    *idx += n;
    return true;
  }
  if (t == 0xDA) {
    uint16_t n;
    if (!mp_rx_u16(buf, len, idx, &n)) return false;
    if ((*idx + n) > len) return false;
    *idx += n;
    return true;
  }
  if (t == 0xDB) {
    uint32_t n;
    if (!mp_rx_u32(buf, len, idx, &n)) return false;
    if ((*idx + n) > len) return false;
    *idx += n;
    return true;
  }
  if (t == 0xDC) {
    uint16_t n;
    if (!mp_rx_u16(buf, len, idx, &n)) return false;
    return mp_skip_array(buf, len, idx, n);
  }
  if (t == 0xDD) {
    uint32_t n;
    if (!mp_rx_u32(buf, len, idx, &n)) return false;
    return mp_skip_array(buf, len, idx, n);
  }
  if (t == 0xDE) {
    uint16_t n;
    if (!mp_rx_u16(buf, len, idx, &n)) return false;
    return mp_skip_map(buf, len, idx, n);
  }
  if (t == 0xDF) {
    uint32_t n;
    if (!mp_rx_u32(buf, len, idx, &n)) return false;
    return mp_skip_map(buf, len, idx, n);
  }
  return false;
}
static bool mp_rx_cmd_string(const uint8_t *buf, size_t len, size_t *idx, char *out, size_t out_len) {
  if (*idx >= len) return false;
  size_t start = *idx;
  if (mp_rx_str(buf, len, idx, out, out_len)) {
    return true;
  }
  // Reset and try container types.
  *idx = start;
  uint8_t t = buf[*idx];
  // Array: try first element as string, then skip the rest.
  if ((t & 0xF0) == 0x90 || t == 0xDC || t == 0xDD) {
    uint32_t n = 0;
    if (!mp_rx_array(buf, len, idx, &n)) return false;
    bool ok = false;
    if (n > 0) {
      ok = mp_rx_cmd_string(buf, len, idx, out, out_len);
      for (uint32_t i = 1; i < n; i++) {
        if (!mp_skip(buf, len, idx)) {
          *idx = len;
          break;
        }
      }
    }
    return ok;
  }
  // Map: accept {"cmd": "..."} as a convenience.
  if ((t & 0xF0) == 0x80 || t == 0xDE || t == 0xDF) {
    uint32_t n = 0;
    if (!mp_rx_map(buf, len, idx, &n)) return false;
    bool found = false;
    for (uint32_t i = 0; i < n; i++) {
      char key[16];
      size_t k0 = *idx;
      if (!mp_rx_str(buf, len, idx, key, sizeof(key))) {
        *idx = k0;
        if (!mp_skip(buf, len, idx)) { *idx = len; break; }
        if (!mp_skip(buf, len, idx)) { *idx = len; break; }
        continue;
      }
      if (strcmp(key, "cmd") == 0) {
        found = mp_rx_str(buf, len, idx, out, out_len);
        if (!found) {
          // Consume value even if we couldn't decode it as a string.
          (void)mp_skip(buf, len, idx);
        }
      } else {
        if (!mp_skip(buf, len, idx)) { *idx = len; break; }
      }
    }
    return found;
  }

  // Unknown type: consume it and report failure.
  if (!mp_skip(buf, len, idx)) {
    *idx = len;
  }
  return false;
}
static void rpc_send_response_bool(int32_t msgid, bool ok) {
  mp_tx_reset();
  mp_tx_array(4);
  mp_tx_int(1);       // response
  mp_tx_int(msgid);
  mp_tx_nil();
  mp_tx_bool(ok);
  mp_tx_send();
}
static void rpc_send_response_error(int32_t msgid, const char *err) {
  mp_tx_reset();
  mp_tx_array(4);
  mp_tx_int(1);
  mp_tx_int(msgid);
  mp_tx_str(err);
  mp_tx_nil();
  mp_tx_send();
}
static void rpc_send_response_get(int32_t msgid) {
  float ia = g_last_ia;
  float ib = g_last_ib;
  float ic = g_last_ic;
  mp_tx_reset();
  mp_tx_array(4);
  mp_tx_int(1);
  mp_tx_int(msgid);
  mp_tx_nil();
  // Keep this in sync with web_hmi/server.py (array result mapping).
  mp_tx_array(99);
  mp_tx_int((int32_t)g_state);
  mp_tx_int((int32_t)g_mode);
  mp_tx_int(g_pwm_enabled ? 1 : 0);
  mp_tx_float(g_freq_ref);
  mp_tx_float((g_freq_ref * 60.0f) / POLE_PAIRS);
  mp_tx_float(ia);
  mp_tx_float(ib);
  mp_tx_float(ic);
  mp_tx_float(g_vdc);
  mp_tx_float(g_last_id);
  mp_tx_float(g_last_iq);
  mp_tx_float(g_last_i_rms);
  mp_tx_int(g_mic_active ? 1 : 0);
  mp_tx_float(g_mic_id_ref);
  mp_tx_float(g_mic_saving_pct);
  mp_tx_float(g_freq_cmd);
  mp_tx_int(g_estop_latched ? 1 : 0);
  mp_tx_int(0);  // Legacy NTC field; J2-21 is unused on STEVAL-IPM15B.
  mp_tx_int((g_ext_flags & BP_EXT_PFC) ? 1 : 0);
  mp_tx_int((g_ext_flags & BP_EXT_BRAKE_PWM) ? 1 : 0);
  float brake = (g_ext_flags & BP_EXT_BRAKE_PWM) ? ((float)g_brake_q15 / 32767.0f) : 0.0f;
  mp_tx_float(brake);

  // Encoder telemetry from the motor controller.
  bool enc_recent = (uint32_t)(millis() - g_bp_enc_ms) < 500U;
  int enc_ok = (g_bp_enc_ok && enc_recent) ? 1 : 0;
  float enc_deg = ((float)g_bp_enc_raw * 360.0f) / 4096.0f;
  mp_tx_int((int32_t)g_bp_enc_raw);
  mp_tx_int(enc_ok);
  mp_tx_float(enc_deg);

  // Motor-controller link stats (UNO Q-side counters + ages).
  uint32_t bp_age = (g_nucleo_last_rx_ms == 0) ? 999999U : (uint32_t)(millis() - g_nucleo_last_rx_ms);
  mp_tx_int((int32_t)g_nucleo_rx_good);
  mp_tx_int((int32_t)g_nucleo_rx_bad);
  mp_tx_int((int32_t)bp_age);

  // Decoded fields from the last motor-controller reply.
  mp_tx_int((int32_t)g_bp_status);
  mp_tx_int((int32_t)g_bp_fault_code);
  mp_tx_int((int32_t)g_bp_last_mode);
  mp_tx_int((int32_t)g_bp_last_seq);

  // Boot ping detector (0x5A 0xA5 ...) ages.
  uint32_t ping_age = (g_bp_ping_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_ping_ms);
  mp_tx_int((int32_t)g_bp_ping_pairs);
  mp_tx_int((int32_t)ping_age);

  uint32_t rsp_age = (g_bp_last_rsp_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_last_rsp_ms);
  mp_tx_int((int32_t)rsp_age);
  // Extended encoder telemetry (append-only).
  mp_tx_float(enc_ok ? g_enc_rpm : 0.0f);
  mp_tx_float(enc_ok ? g_enc_mech_hz : 0.0f);
  mp_tx_float(enc_ok ? g_enc_elec_hz : 0.0f);
  mp_tx_int((int32_t)g_mic_gated);
  mp_tx_int((int32_t)g_mic_enable_ai);
  mp_tx_int(g_mic_enc_used ? 1 : 0);
  mp_tx_float(g_mic_freq_meas_hz);
  mp_tx_float(g_mic_speed_err_hz);
  mp_tx_float(g_mic_speed_tol_hz);
  mp_tx_int((int32_t)g_mic_link_flags);
  mp_tx_int((int32_t)g_mic_status_flags);
  mp_tx_int(g_diag_pwm ? 1 : 0);
  mp_tx_int(g_duty_mode ? 1 : 0);
  uint32_t bp_vbus_age = (g_bp_vbus_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_vbus_ms);
  mp_tx_int((int32_t)g_bp_vbus_raw);
  mp_tx_float(g_bp_vdc);
  mp_tx_int((int32_t)bp_vbus_age);
  mp_tx_int((int32_t)g_bp_temp_raw);
  mp_tx_float(g_bp_temp_v);
  mp_tx_float(g_bp_temp_c);
  mp_tx_int((int32_t)g_bp_temp_flags);
  mp_tx_int((int32_t)g_bp_phase_a_raw);
  mp_tx_int((int32_t)g_bp_phase_b_raw);
  mp_tx_int((int32_t)g_bp_phase_c_raw);
  mp_tx_float(g_bp_phase_a_v);
  mp_tx_float(g_bp_phase_b_v);
  mp_tx_float(g_bp_phase_c_v);
  mp_tx_int((int32_t)g_bp_phase_flags);
  uint32_t bp_phase_age = (g_bp_phase_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_phase_ms);
  mp_tx_int((int32_t)bp_phase_age);
  mp_tx_int((int32_t)g_bp_ext_flags);
  mp_tx_int(g_io_test_mode ? 1 : 0);
  mp_tx_int((g_bp_ext_flags & BP_EXT_PRECHARGE_RELAY) ? 1 : 0);
  mp_tx_float((float)g_fan_q15 / 32767.0f);
  mp_tx_float(g_bp_fan_duty);
  mp_tx_float(g_bp_fan_rpm);
  mp_tx_int(g_bp_foc_backend ? 1 : 0);
  mp_tx_int((int32_t)g_bp_cmd_mode);
  mp_tx_int((int32_t)FW_BUILD_ID);
  mp_tx_int(matrix_test_active() ? 1 : 0);
  mp_tx_int(g_bp_mcsdk_telemetry ? 1 : 0);
  mp_tx_int(g_bp_vbus_valid ? 1 : 0);
  mp_tx_int(0);  // RPC index 74: legacy precharge_managed, always false.
  mp_tx_int((int32_t)RPC_SCHEMA_VERSION);
  mp_tx_int(g_bp_softstart_ready ? 1 : 0);
  mp_tx_int((int32_t)MC_CAP_VF);  // Current Nucleo MCSDK image supports scalar V/f only.
  mp_tx_int((int32_t)g_bp_fw_build);  // RPC index 78: Nucleo firmware identity.
  mp_tx_int(g_mc_diagnostics.valid ? 1 : 0);
  mp_tx_int(g_mc_diagnostics.reason);
  mp_tx_int(g_mc_diagnostics.uart_errors);
  mp_tx_int(g_mc_diagnostics.motor_state);
  mp_tx_int(g_mc_diagnostics.current_faults);
  mp_tx_int(g_mc_diagnostics.occurred_faults);
  mp_tx_int(g_mc_diagnostics.sequence);
  mp_tx_int(g_mc_diagnostics.tx_status);
  mp_tx_int(g_mc_diagnostics.last_bad_valid ? 1 : 0);
  mp_tx_int(g_mc_diagnostics.last_bad_reason);
  mp_tx_int(g_mc_diagnostics.last_uart_errors);
  mp_tx_int(g_mc_diagnostics.last_tx_status);
  mp_tx_int(1); // manual scalar capability
  mp_tx_int(g_manual_scalar_mode ? 1 : 0);
  mp_tx_float(g_manual_accel_centi*0.01f);
  mp_tx_float(g_manual_decel_centi*0.01f);
  mp_tx_int(g_manual_coast_down ? 1 : 0);
  mp_tx_float(g_manual_reference_hz);
  mp_tx_int(g_manual_reference_valid && bp_age < 300U ? 1 : 0);
  mp_tx_int(g_manual_bus_hold ? 1 : 0);
  mp_tx_send();
}
static void rpc_send_register(const char *name) {
  mp_tx_reset();
  const int32_t msgid = g_rpc_msgid++;
  mp_tx_array(4);
  mp_tx_int(0);  // request
  mp_tx_int(msgid);
  mp_tx_str("$/register");
  mp_tx_array(1);
  mp_tx_str(name);
  mp_tx_send();
}
static void rpc_send_reset(void) {
  mp_tx_reset();
  mp_tx_array(3);
  mp_tx_int(2);
  mp_tx_str("$/reset");
  mp_tx_array(0);
  mp_tx_send();
}
static void rpc_send_mon_write(const char *line) {
  mp_tx_reset();
  mp_tx_array(3);
  mp_tx_int(2);
  mp_tx_str("mon/write");
  mp_tx_array(1);
  mp_tx_str(line);
  mp_tx_send();
}
static bool icmp(const char *a, const char *b) {
  while (*a && *b) {
    char ca = (char)tolower(*a++);
    char cb = (char)tolower(*b++);
    if (ca != cb) return false;
  }
  return (*a == '\0' && *b == '\0');
}
static bool starts_ci(const char *s, const char *prefix) {
  while (*prefix) {
    char cs = (char)tolower(*s++);
    char cp = (char)tolower(*prefix++);
    if (cs != cp) return false;
  }
  return true;
}
static bool is_digit_char(char c) {
  return c >= '0' && c <= '9';
}
static bool parse_float_token(const char **p, float *out) {
  while (**p == ' ' || **p == '\t') (*p)++;
  if (**p == '\0') return false;
  const char *start = *p;
  const char *s = start;
  if (*s == '+' || *s == '-') s++;
  bool any_digit = false;
  while (is_digit_char(*s)) {
    any_digit = true;
    s++;
  }
  if (*s == '.') {
    s++;
    while (is_digit_char(*s)) {
      any_digit = true;
      s++;
    }
  }
  if (!any_digit) return false;
  if (*s == 'e' || *s == 'E') {
    s++;
    if (*s == '+' || *s == '-') s++;
    bool exp_digit = false;
    while (is_digit_char(*s)) {
      exp_digit = true;
      s++;
    }
    if (!exp_digit) return false;
  }
  if (*s != '\0' && *s != ' ' && *s != '\t') return false;
  float v = (float)atof(start);
  if (isnan(v) || isinf(v)) return false;
  *out = v;
  *p = s;
  return true;
}
static bool parse_single_float_arg(const char *p, float *out) {
  if (!parse_float_token(&p, out)) return false;
  while (*p == ' ' || *p == '\t') p++;
  return *p == '\0';
}
static int parse_duty_triple(const char *p, float *a, float *b, float *c) {
  float vals[3] = {0};
  int count = 0;
  while (*p && count < 3) {
    float v = 0.0f;
    if (!parse_float_token(&p, &v)) {
      return 0;
    }
    vals[count++] = v;
  }
  while (*p == ' ' || *p == '\t') p++;
  if (*p != '\0') return 0;
  if (count == 1) {
    *a = vals[0];
    *b = vals[0];
    *c = vals[0];
    return 1;
  }
  if (count >= 3) {
    *a = vals[0];
    *b = vals[1];
    *c = vals[2];
    return 3;
  }
  return 0;
}
static void clear_estop_latch() {
  g_estop_latched = false;
  g_fault = 0;
  g_nucleo_rx_bad = 0;
  g_bp_bad_cnt = 0;
  g_clear_fault_req = true;
  g_estop_auto_clear_deadline_ms = 0;
  hard_stop(false, true);
  brake_set(false);
  ext_brake_set(0.0f);
}
static void request_estop_stop() {
  g_estop_latched = true;
  g_fault = 2;
  // Emergency stop wins over any pending motor-controller CLEAR handshake.
  g_clear_fault_req = false;
  g_estop_auto_clear_deadline_ms = (ESTOP_AUTO_CLEAR_MS > 0) ? (millis() + ESTOP_AUTO_CLEAR_MS) : 0;
  hard_stop(false, true);
  brake_set(false);
  ext_brake_set(0.0f);
  pwm_write(0, 0, 0);
}
static void handle_estop_command(const char *arg) {
  while (*arg == ' ' || *arg == '\t') arg++;
  if (icmp(arg, "CLEAR") || icmp(arg, "OFF") || icmp(arg, "RESET")) {
    clear_estop_latch();
  } else {
    request_estop_stop();
  }
}
static bool handle_fan_command(const char *arg) {
  while (*arg == ' ' || *arg == '\t') arg++;
  if (icmp(arg, "ON") || icmp(arg, "1")) {
    fan_set(1.0f);
    return true;
  }
  if (icmp(arg, "OFF") || icmp(arg, "0")) {
    fan_set(0.0f);
    return true;
  }
  if (starts_ci(arg, "PWM")) {
    arg += 3;
  }
  float duty = 0.0f;
  if (!parse_single_float_arg(arg, &duty)) {
    return false;
  }
  fan_set(clampf(duty, 0.0f, 1.0f));
  return true;
}
static bool handle_encbus_command(const char *arg) {
  (void)arg;return false; // Sensor is owned by Nucleo; no second I2C master.
}
static bool handle_mcfoc_command(const char *arg) {
  while (*arg == ' ' || *arg == '\t') arg++;
  if (icmp(arg, "OFF") || icmp(arg, "0")) {
    g_bp_foc_backend = false;
    if (g_pwm_enabled || g_state != STATE_SAFE) {
      request_normal_stop();
    } else {
      nucleo_send_stop(true);
    }
    return true;
  }
  if (icmp(arg, "ON") || icmp(arg, "1")) {
    if (NUCLEO_MCSDK_ACIM_BACKEND) {
      return false;
    }
    if (g_pwm_enabled || g_state != STATE_SAFE || g_estop_latched || g_fault != 0) {
      return false;
    }
    g_bp_foc_backend = true;
    nucleo_send_stop(true);
    return true;
  }
  return false;
}
static void estop_auto_clear_tick() {
  if (!g_estop_latched) {
    return;
  }
  if (g_estop_auto_clear_deadline_ms == 0) {
    return;
  }
  if (g_state != STATE_SAFE || g_pwm_enabled) {
    return;
  }
  uint32_t now = millis();
  if ((int32_t)(now - g_estop_auto_clear_deadline_ms) < 0) {
    return;
  }
  clear_estop_latch();
}
static bool bp_fault_or_timeout(uint32_t now_ms) {
  bool bp_fault = (g_bp_fault_code != 0) ||
                  ((g_bp_status & BP_STATUS_FAULT) != 0u) ||
                  ((g_bp_status & BP_STATUS_TIMEOUT) != 0u);
  bool bp_stale = false;
  if (g_pwm_enabled) {
    if (g_bp_last_rsp_ms == 0) {
      if (g_nucleo_last_tx_ms != 0) {
        bp_stale = (uint32_t)(now_ms - g_nucleo_last_tx_ms) > BP_REPLY_TIMEOUT_MS;
      }
    } else {
      bp_stale = (uint32_t)(now_ms - g_bp_last_rsp_ms) > BP_REPLY_TIMEOUT_MS;
    }
  }
  return bp_fault || bp_stale;
}
static const char *start_precheck(uint32_t now_ms) {
  if(g_ma_pending)return "algorithm configuration pending";
  if ((g_research_caps.experiment_flags & 4U) &&
      (!(g_research_caps.experiment_flags & 8U) || !g_capture_cookie))
    return "completed capture awaits verified archive";
  if(g_freq_cmd != 5.0f || g_manual_scalar_mode || g_run_limit_ms != 5000U)
    return "bounded trial requires 5 Hz and 5000 ms";
  if(!g_research_caps.profile_ready || !(g_research_caps.experiment_flags & 1U))
    return "native timing not qualified";
  const bool native_fresh=g_bp_mcsdk_telemetry&&(uint32_t)(now_ms-g_bp_last_rsp_ms)<300U;
  if(!xp_fresh(&g_research_caps,native_fresh,now_ms)||g_research_caps.selected!=g_ma_algorithm)
    return "native algorithm acknowledgement missing";
  if(g_ma_algorithm==4){
    if(!id_execution_allowed(&g_id_meta,now_ms,g_id_execute_crc,g_manual_scalar_mode,g_run_limit_ms))return "bounded identification authorization required";
  }
  if(g_ma_algorithm!=1&&g_ma_algorithm!=4&&(!g_research_caps.profile_ready||
      !fe_start_policy(g_research_caps.qualification,
        g_capture_cookie && (g_research_caps.experiment_flags & 8U) ?
            g_research_caps.experiment_flags & ~FE_DONE : g_research_caps.experiment_flags,
        g_ma_algorithm,g_manual_scalar_mode,g_run_limit_ms,g_freq_cmd)))
    return "FOC calculated trial requires timing ready, bounded5s and0to5Hz";
  // Native loop owns current control; AS5600 remains disabled.
  if (g_estop_latched) {
    return "estop latched";
  }
  if (g_state != STATE_SAFE) {
    return "not safe";
  }
  if (g_pwm_enabled) {
    return "pwm already enabled";
  }
  if (!msc_start_allowed(g_manual_scalar_mode, g_run_limit_ms,
      msc_operator_alive(now_ms, g_manual_operator_seen, g_manual_operator_ms))) {
    return "runlimit required";
  }
  if (USE_EXTERNAL_PWM) {
    if (g_nucleo_last_rx_ms == 0 ||
        (uint32_t)(now_ms - g_nucleo_last_rx_ms) > BP_REPLY_TIMEOUT_MS ||
        g_bp_last_rsp_ms == 0 ||
        (uint32_t)(now_ms - g_bp_last_rsp_ms) > BP_REPLY_TIMEOUT_MS) {
      return "bluepill link stale";
    }
    if ((g_bp_status & BP_STATUS_LINK_OK) == 0U) {
      return "bluepill link not ready";
    }
    if (g_bp_fault_code != 0 ||
        (g_bp_status & (BP_STATUS_ESTOP | BP_STATUS_FAULT | BP_STATUS_TIMEOUT)) != 0U) {
      return "bluepill unsafe";
    }
    if ((g_bp_status & BP_STATUS_PWM_ACTIVE) != 0U) {
      return "bluepill pwm active";
    }
    if (g_nucleo_rx_bad != 0U || g_bp_bad_cnt != 0U) {
      return "bluepill bad counter";
    }
  }
  return nullptr;
}
class NullStream : public Stream {
 public:
  int available() override { return 0; }
  int read() override { return -1; }
  int peek() override { return -1; }
  void flush() override {}
  size_t write(uint8_t) override { return 1; }
};
static NullStream g_null_stream;
static void rpc_process_request(int32_t msgid, const char *method, const uint8_t *buf, size_t len, size_t *idx, uint32_t param_count) {
  if (strcmp(method, "cmd") == 0) {
    char cmd_buf[80];
    if (param_count < 1) {
      rpc_send_response_error(msgid, "bad params");
      return;
    }
    // Consume the full request even on parse errors to avoid desyncing the stream.
    if (!mp_rx_cmd_string(buf, len, idx, cmd_buf, sizeof(cmd_buf))) {
      for (uint32_t i = 1; i < param_count; i++) {
        (void)mp_skip(buf, len, idx);
      }
      rpc_send_response_error(msgid, "bad params");
      return;
    }
    for (uint32_t i = 1; i < param_count; i++) {
      if (!mp_skip(buf, len, idx)) {
        // Drop remaining payload on failure.
        *idx = len;
        rpc_send_response_error(msgid, "bad params");
        return;
      }
    }
    const char *cmd = cmd_buf;
    while (*cmd == ' ' || *cmd == '\t') cmd++;
    bool handled = true;
    if (starts_ci(cmd,"LSO SAVED ") || starts_ci(cmd,"LSO PAGE ") || starts_ci(cmd,"NOISE PAGE ") || starts_ci(cmd,"IDENT ") || starts_ci(cmd,"SET ALGORITHM ") || starts_ci(cmd,"MODEL ") ||
        starts_ci(cmd, "CONTROL HEARTBEAT") || starts_ci(cmd, "SET RUNMODE") ||
        starts_ci(cmd, "SET ACCEL") || starts_ci(cmd, "SET DECEL") || starts_ci(cmd, "SET DOWNMODE")) {
      handled = manual_command(cmd);
    } else if (icmp(cmd, "START")) {
      const char *start_err = start_precheck(millis());
      if (start_err != nullptr) {
        rpc_send_response_error(msgid, start_err);
        return;
      }
      if (g_mode == MODE_MIC && g_freq_cmd < 0.1f) {
        g_freq_cmd = (g_last_nonzero_freq > 0.1f) ? g_last_nonzero_freq : 10.0f;
      }
      g_start_req = true;
    } else if (icmp(cmd, "STOP")) {
      request_normal_stop();
    } else if (icmp(cmd, "CLEAR") || icmp(cmd, "RESET")) {
      clear_estop_latch();
    } else if (starts_ci(cmd, "MODE")) {
      const char *p = cmd + 4;
      while (*p == ' ' || *p == '\t') p++;
      if (icmp(p, "VF")) {
        request_mode(MODE_VF, false, false);
      } else if (icmp(p, "FOC")) {
        request_mode(MODE_FOC, false, false);
      } else if (icmp(p, "MIC")) {
        request_mode(MODE_MIC, false, false);
      } else if (icmp(p, "DUTY")) {
        request_mode(MODE_VF, true, false);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "DIAG")) {
      const char *p = cmd + 4;
      while (*p == ' ' || *p == '\t') p++;
      if (icmp(p, "ON") || icmp(p, "1")) {
        request_mode(MODE_VF, false, true);
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        g_diag_pwm = false;
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "DUTY")) {
      const char *p = cmd + 4;
      float du = g_duty_u;
      float dv = g_duty_v;
      float dw = g_duty_w;
      if (parse_duty_triple(p, &du, &dv, &dw) > 0) {
        g_duty_u = clampf(du, 0.0f, 1.0f);
        g_duty_v = clampf(dv, 0.0f, 1.0f);
        g_duty_w = clampf(dw, 0.0f, 1.0f);
        g_duty_mode = true;
        g_diag_pwm = false;
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "SET FREQ")) {
      const char *p = cmd + 8;
      float f = 0.0f;
      if (parse_single_float_arg(p, &f)) {
        handled = manual_set_frequency(f);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "SET VFBOOST")) {
      const char *p = cmd + 11;
      float v = 0.0f;
      if (parse_single_float_arg(p, &v)) {
        g_vf_start_boost_v = clampf(v, 0.0f, 120.0f);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "SET VFRATIO")) {
      const char *p = cmd + 11;
      float r = 0.0f;
      if (parse_single_float_arg(p, &r)) {
        g_vf_volt_per_hz_ratio = clampf(r, 0.0f, 1.0f);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "SET RUNLIMIT")) {
      const char *p = cmd + 12;
      float seconds = 0.0f;
      if (parse_single_float_arg(p, &seconds)) {
        set_run_limit(seconds);
      } else {
        handled = false;
      }
    } else if (icmp(cmd, "DISPLAY TEST")) {
      matrix_start_test(15000U);
    } else if (starts_ci(cmd, "ESTOP")) {
      const char *p = cmd + 5;
      handle_estop_command(p);
    } else if (starts_ci(cmd, "SCOPE")) {
      const char *p = cmd + 5;
      while (*p == ' ' || *p == '\t') p++;
      if (icmp(p, "ON") || icmp(p, "1")) {
        scope_set(true);
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        scope_set(false);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "PWMTEST")) {
      const char *p = cmd + 7;
      while (*p == ' ' || *p == '\t') p++;
      if (icmp(p, "ON") || icmp(p, "1")) {
        pwm_test_set(true);
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        pwm_test_set(false);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "IOTEST")) {
      const char *p = cmd + 6;
      while (*p == ' ' || *p == '\t') p++;
      if (icmp(p, "ON") || icmp(p, "1")) {
        io_test_set(true);
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        io_test_set(false);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "PFC")) {
      const char *p = cmd + 3;
      while (*p == ' ' || *p == '\t') p++;
      if (icmp(p, "ON") || icmp(p, "1")) {
        ext_flag_set(BP_EXT_PFC, true);
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        ext_flag_set(BP_EXT_PFC, false);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "PRECHARGE") || starts_ci(cmd, "RELAY")) {
      const char *p = starts_ci(cmd, "PRECHARGE") ? (cmd + 9) : (cmd + 5);
      while (*p == ' ' || *p == '\t') p++;
      if (icmp(p, "ON") || icmp(p, "1")) {
        if (BP_PRECHARGE_RELAY_PRESENT) {
          ext_flag_set(BP_EXT_PRECHARGE_RELAY, true);
        } else {
          handled = false;
        }
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        ext_flag_set(BP_EXT_PRECHARGE_RELAY, false);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "FAN")) {
      handled = handle_fan_command(cmd + 3);
    } else if (starts_ci(cmd, "ENC BUS ")) {
      handled = handle_encbus_command(cmd + 8);

    } else if (starts_ci(cmd, "MCFOC")) {
      handled = handle_mcfoc_command(cmd + 5);
    } else if (starts_ci(cmd, "BPFOC")) {
      handled = handle_mcfoc_command(cmd + 5);  // Legacy alias.
    } else if (starts_ci(cmd, "BRAKE")) {
      const char *p = cmd + 5;
      while (*p == ' ' || *p == '\t') p++;
      if (starts_ci(p, "PWM")) {
        p += 3;
        float duty = 0.0f;
        if (parse_single_float_arg(p, &duty)) {
          ext_brake_set(clampf(duty, 0.0f, 1.0f));
        } else {
          handled = false;
        }
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        brake_set(false);
        ext_brake_set(0.0f);
      } else if (icmp(p, "ON") || icmp(p, "1")) {
        brake_set(true);
        ext_brake_set(0.0f);
      } else {
        handled = false;
      }
    } else {
      handled = false;
    }
    if (!handled) {
      rpc_send_response_error(msgid, "unknown cmd");
      return;
    }
    rpc_send_response_bool(msgid, true);
    return;
  }
  if (strcmp(method, "get") == 0) {
    for (uint32_t i = 0; i < param_count; i++) {
      if (!mp_skip(buf, len, idx)) {
        rpc_send_response_error(msgid, "bad params");
        return;
      }
    }
    rpc_send_response_get(msgid);
    return;
  }
  for (uint32_t i = 0; i < param_count; i++) {
    if (!mp_skip(buf, len, idx)) {
      return;
    }
  }
  rpc_send_response_error(msgid, "no method");
}
static bool rpc_try_parse_one(size_t *consumed) {
  size_t idx = 0;
  uint32_t arr_len = 0;
  if (!mp_rx_array(g_rx_buf, g_rx_len, &idx, &arr_len)) {
    return false;
  }
  if (arr_len < 3) {
    *consumed = idx;
    return true;
  }
  int32_t msg_type = 0;
  if (!mp_rx_int(g_rx_buf, g_rx_len, &idx, &msg_type)) return false;
  if (msg_type == 0) {
    int32_t msgid = 0;
    if (!mp_rx_int(g_rx_buf, g_rx_len, &idx, &msgid)) return false;
    char method[32];
    if (!mp_rx_str(g_rx_buf, g_rx_len, &idx, method, sizeof(method))) return false;
    uint32_t param_count = 0;
    if (!mp_rx_array(g_rx_buf, g_rx_len, &idx, &param_count)) return false;
    // arduino-router may deliver the request over UART in multiple chunks (e.g. up to the
    // params array header first, then the actual string bytes). Do not dispatch until the
    // full params payload is present, otherwise we'll incorrectly answer "bad params" and
    // break framing.
    size_t idx_check = idx;
    for (uint32_t i = 0; i < param_count; i++) {
      if (!mp_skip(g_rx_buf, g_rx_len, &idx_check)) {
        return false; // need more bytes
      }
    }
    rpc_process_request(msgid, method, g_rx_buf, g_rx_len, &idx, param_count);
    idx = idx_check;
  } else if (msg_type == 1) {
    int32_t msgid = 0;
    if (!mp_rx_int(g_rx_buf, g_rx_len, &idx, &msgid)) return false;
    if (!mp_skip(g_rx_buf, g_rx_len, &idx)) return false; // error
    if (!mp_skip(g_rx_buf, g_rx_len, &idx)) return false; // result
  } else if (msg_type == 2) {
    char method[32];
    if (!mp_rx_str(g_rx_buf, g_rx_len, &idx, method, sizeof(method))) return false;
    uint32_t param_count = 0;
    if (!mp_rx_array(g_rx_buf, g_rx_len, &idx, &param_count)) return false;
    for (uint32_t i = 0; i < param_count; i++) {
      if (!mp_skip(g_rx_buf, g_rx_len, &idx)) {
        return false;
      }
    }
  } else {
    // Unknown message type: try to skip remaining elements
    for (uint32_t i = 1; i < arr_len; i++) {
      if (!mp_skip(g_rx_buf, g_rx_len, &idx)) {
        return false;
      }
    }
  }
  *consumed = idx;
  return true;
}
static void rpc_poll(void) {
  while (LOG_SERIAL.available() > 0) {
    if (g_rx_len >= RX_BUF_SIZE) {
      g_rx_len = 0;
      break;
    }
    g_rx_buf[g_rx_len++] = (uint8_t)LOG_SERIAL.read();
  }
  while (g_rx_len > 0) {
    size_t consumed = 0;
    if (!rpc_try_parse_one(&consumed)) {
      break;
    }
    if (consumed == 0 || consumed > g_rx_len) {
      g_rx_len = 0;
      break;
    }
    memmove(g_rx_buf, &g_rx_buf[consumed], g_rx_len - consumed);
    g_rx_len -= consumed;
  }
}
// ----------------------- Helpers -----------------------
static const char *state_name(ControlState s) {
  switch (s) {
    case STATE_SAFE: return "SAFE";
    case STATE_VF_RUN: return "VF_RUN";
    case STATE_FOC_ALIGN: return "FOC_ALIGN";
    case STATE_FOC_RUN: return "FOC_RUN";
    case STATE_FAULT: return "FAULT";
    default: return "UNKNOWN";
  }
}
static const char *mode_name(ControlMode m) {
  if (m == MODE_VF) return "VF";
  if (m == MODE_MIC) return "MIC";
  return "FOC";
}
static void bridge_notify_line(const String &line) {
#if USE_ROUTER_BRIDGE
  const unsigned int key = irq_lock();
  g_deferred_log.push(line.c_str(), micros());
  irq_unlock(key);
#elif USE_MSGPACK_RPC
  rpc_send_mon_write(line.c_str());
#else
  LOG_SERIAL.println(line);
#endif
}
static String format_fixed(float value, uint8_t decimals) {
  if (isnan(value)) return String("nan");
  if (isinf(value)) return value < 0.0f ? String("-inf") : String("inf");

  bool negative = value < 0.0f;
  float mag = negative ? -value : value;
  uint32_t scale = 1U;
  for (uint8_t i = 0; i < decimals; ++i) {
    scale *= 10U;
  }
  uint32_t scaled = (uint32_t)(mag * (float)scale + 0.5f);
  uint32_t whole = (scale > 0U) ? (scaled / scale) : scaled;
  uint32_t frac = (scale > 0U) ? (scaled % scale) : 0U;

  String out;
  out.reserve(20);
  if (negative && (whole != 0U || frac != 0U)) {
    out += '-';
  }
  out += String((unsigned long)whole);
  if (decimals == 0U) {
    return out;
  }
  out += '.';
  uint32_t div = scale / 10U;
  while (div > 0U) {
    out += (char)('0' + ((frac / div) % 10U));
    div /= 10U;
  }
  return out;
}
static float mic_estimate_p_loss(float id, float iq, float omega_e) {
  float i2 = (id * id) + (iq * iq);
  float p_cu = 1.5f * MIC_RS * i2;
  float psi = MIC_LM * id;
  float p_fe = MIC_K_FE * omega_e * omega_e * psi * psi;
  float p_sw = MIC_K_SW * MIC_F_SW * sqrtf(i2);
  return p_cu + p_fe + p_sw;
}
static bool mic_encoder_feedback_recent(uint32_t now_ms) {
  return g_bp_enc_ok &&
         g_enc_speed_valid &&
         ((uint32_t)(now_ms - g_bp_enc_ms) < MIC_ENC_STALE_MS);
}
static uint16_t mic_link_flags(uint32_t now_ms) {
  uint16_t flags = 0u;
  if (g_nucleo_last_rx_ms == 0) {
    flags |= 0x01u;
  } else {
    uint32_t age = (uint32_t)(now_ms - g_nucleo_last_rx_ms);
    if (age > BP_REPLY_TIMEOUT_MS) {
      flags |= 0x01u;
    }
  }
  if ((g_bp_status & 0x01u) == 0u) {
    flags |= 0x02u;
  }
  if (g_pwm_enabled && ((g_bp_status & 0x20u) == 0u)) {
    flags |= 0x04u;
  }
  if (!mic_encoder_feedback_recent(now_ms)) {
    flags |= 0x08u;
  }
  return flags;
}
static float mic_feedback_elec_hz(uint32_t now_ms, bool *enc_used) {
  bool enc_recent = mic_encoder_feedback_recent(now_ms);
  if (enc_used) {
    *enc_used = enc_recent;
  }
  if (enc_recent) {
    return fabsf(g_enc_elec_hz);
  }
  return 0.0f;
}
static void mic_update_metrics() {
  float omega_e = CTRL_TWO_PI * g_freq_ref;
  float p_loss = mic_estimate_p_loss(g_last_id, g_last_iq, omega_e);
  float p_loss_base = mic_estimate_p_loss(RUN_ID_REF_A, g_last_iq, omega_e);
  float saving = 0.0f;
  if (p_loss_base > 1e-6f) {
    saving = (p_loss_base - p_loss) / p_loss_base * 100.0f;
  }
  if (!g_mic_active) {
    saving = 0.0f;
  }
  g_mic_p_loss = p_loss;
  g_mic_p_loss_base = p_loss_base;
  g_mic_saving_pct = saving;
}
static void mic_diag_reset() {
  g_mic_active = false;
  g_mic_id_ref = RUN_ID_REF_A;
  g_mic_saving_pct = 0.0f;
  g_mic_id_ref_q10 = (int16_t)(RUN_ID_REF_A * 1024.0f);
  g_mic_gated = 0;
  g_mic_enable_ai = 0;
  g_mic_enc_used = false;
  g_mic_freq_meas_hz = 0.0f;
  g_mic_speed_err_hz = 0.0f;
  g_mic_speed_tol_hz = 0.0f;
  g_mic_link_flags = 0u;
  g_mic_status_flags = 0u;
}
static void scope_set(bool enabled) {
  if (USE_EXTERNAL_PWM && enabled) {
    bridge_notify_line(String("LOG SCOPE IGNORED (EXT PWM)"));
    return;
  }
  if (enabled == g_scope_test) return;
  g_scope_test = enabled;
  g_start_req = false;
  g_stop_req = false;
  g_stop_requested = false;
  g_freq_cmd = 0.0f;
  g_freq_ref = 0.0f;
  g_pwm_enabled = false;
  g_io_test_mode = false;
  g_state = STATE_SAFE;
  g_scope_u = false;
  g_scope_v = false;
  g_scope_w = false;
  g_scope_last_u_us = micros();
  g_scope_last_v_us = g_scope_last_u_us;
  g_scope_last_w_us = g_scope_last_u_us;
  pwm_force_off();
  bridge_notify_line(enabled ? String("LOG SCOPE ON") : String("LOG SCOPE OFF"));
}
static void scope_tick() {
  if (USE_EXTERNAL_PWM) {
    return;
  }
  uint32_t now = micros();
  if ((uint32_t)(now - g_scope_last_u_us) >= 500U) { // ~1 kHz
    g_scope_last_u_us = now;
    g_scope_u = !g_scope_u;
    analogWrite(PWM_UH_PIN, pwm_level(g_scope_u, false));
    analogWrite(PWM_UL_PIN, PWM_THREE_PWM_MODE ? (PWM_LOW_INVERTED ? PWM_FULL : 0)
                                               : pwm_level(!g_scope_u, PWM_LOW_INVERTED));
  }
  if ((uint32_t)(now - g_scope_last_v_us) >= 800U) { // ~625 Hz
    g_scope_last_v_us = now;
    g_scope_v = !g_scope_v;
    analogWrite(PWM_VH_PIN, pwm_level(g_scope_v, false));
    analogWrite(PWM_VL_PIN, PWM_THREE_PWM_MODE ? (PWM_LOW_INVERTED ? PWM_FULL : 0)
                                               : pwm_level(!g_scope_v, PWM_LOW_INVERTED));
  }
  if ((uint32_t)(now - g_scope_last_w_us) >= 1200U) { // ~416 Hz
    g_scope_last_w_us = now;
    g_scope_w = !g_scope_w;
    analogWrite(PWM_WH_PIN, pwm_level(g_scope_w, false));
    analogWrite(PWM_WL_PIN, PWM_THREE_PWM_MODE ? (PWM_LOW_INVERTED ? PWM_FULL : 0)
                                               : pwm_level(!g_scope_w, PWM_LOW_INVERTED));
  }
}
static void pwm_test_set(bool enabled) {
  if (enabled == g_pwm_test) return;
  if (USE_EXTERNAL_PWM && enabled) {
    bridge_notify_line(String("LOG PWMTEST IGNORED (EXT PWM)"));
    return;
  }
  g_pwm_test = enabled;
  g_scope_test = false;
  g_start_req = false;
  g_stop_req = false;
  g_stop_requested = false;
  g_freq_cmd = 0.0f;
  g_freq_ref = 0.0f;
  g_state = STATE_SAFE;
  g_io_test_mode = false;
  g_pwm_enabled = enabled;
  bridge_notify_line(enabled ? String("LOG PWMTEST ON") : String("LOG PWMTEST OFF"));
  if (!enabled) {
    pwm_force_off();
  }
}
static bool handle_command_line_stream(const char *cmd, Stream &out) {
  while (*cmd == ' ' || *cmd == '	') cmd++;
  if (*cmd == '\0') {
    return false;
  }
  String line;
  line.reserve(96);
  line += "LOG CMD ";
  line += cmd;
  bridge_notify_line(line);
  bool handled = true;
  if (starts_ci(cmd,"LSO SAVED ") || starts_ci(cmd,"LSO PAGE ") || starts_ci(cmd,"NOISE PAGE ") || starts_ci(cmd,"IDENT ") || starts_ci(cmd,"SET ALGORITHM ") || starts_ci(cmd,"MODEL ") ||
        starts_ci(cmd, "CONTROL HEARTBEAT") || starts_ci(cmd, "SET RUNMODE") ||
        starts_ci(cmd, "SET ACCEL") || starts_ci(cmd, "SET DECEL") || starts_ci(cmd, "SET DOWNMODE")) {
      handled = manual_command(cmd);
    } else if (icmp(cmd, "START")) {
    const char *start_err = start_precheck(millis());
    if (start_err != nullptr) {
      out.print("ERR ");
      out.println(start_err);
      return false;
    }
    if (g_mode == MODE_MIC && g_freq_cmd < 0.1f) {
      g_freq_cmd = (g_last_nonzero_freq > 0.1f) ? g_last_nonzero_freq : 10.0f;
    }
    g_start_req = true;
  } else if (icmp(cmd, "STOP")) {
    request_normal_stop();
  } else if (icmp(cmd, "CLEAR") || icmp(cmd, "RESET")) {
    clear_estop_latch();
  } else if (starts_ci(cmd, "MODE")) {
    const char *p = cmd + 4;
    while (*p == ' ' || *p == '	') p++;
    if (icmp(p, "VF")) {
      request_mode(MODE_VF, false, false);
    } else if (icmp(p, "FOC")) {
      request_mode(MODE_FOC, false, false);
    } else if (icmp(p, "MIC")) {
      request_mode(MODE_MIC, false, false);
    } else if (icmp(p, "DUTY")) {
      request_mode(MODE_VF, true, false);
    } else {
      handled = false;
    }
  } else if (starts_ci(cmd, "DIAG")) {
    const char *p = cmd + 4;
    while (*p == ' ' || *p == '\t') p++;
    if (icmp(p, "ON") || icmp(p, "1")) {
      request_mode(MODE_VF, false, true);
    } else if (icmp(p, "OFF") || icmp(p, "0")) {
      g_diag_pwm = false;
    } else {
      handled = false;
    }
  } else if (starts_ci(cmd, "DUTY")) {
    const char *p = cmd + 4;
    float du = g_duty_u;
    float dv = g_duty_v;
    float dw = g_duty_w;
    if (parse_duty_triple(p, &du, &dv, &dw) > 0) {
      g_duty_u = clampf(du, 0.0f, 1.0f);
      g_duty_v = clampf(dv, 0.0f, 1.0f);
      g_duty_w = clampf(dw, 0.0f, 1.0f);
      g_duty_mode = true;
      g_diag_pwm = false;
    } else {
      handled = false;
    }
  } else if (starts_ci(cmd, "SET FREQ")) {
    const char *p = cmd + 8;
    float f = 0.0f;
    if (parse_single_float_arg(p, &f)) {
      handled = manual_set_frequency(f);
    } else {
      handled = false;
    }
  } else if (starts_ci(cmd, "SET VFBOOST")) {
    const char *p = cmd + 11;
    float v = 0.0f;
    if (parse_single_float_arg(p, &v)) {
      g_vf_start_boost_v = clampf(v, 0.0f, 120.0f);
    } else {
      handled = false;
    }
  } else if (starts_ci(cmd, "SET VFRATIO")) {
    const char *p = cmd + 11;
    float r = 0.0f;
    if (parse_single_float_arg(p, &r)) {
      g_vf_volt_per_hz_ratio = clampf(r, 0.0f, 1.0f);
    } else {
      handled = false;
    }
  } else if (starts_ci(cmd, "SET RUNLIMIT")) {
    const char *p = cmd + 12;
    float seconds = 0.0f;
    if (parse_single_float_arg(p, &seconds)) {
      set_run_limit(seconds);
    } else {
      handled = false;
    }
  } else if (icmp(cmd, "DISPLAY TEST")) {
    matrix_start_test(15000U);
  } else if (starts_ci(cmd, "ESTOP")) {
    const char *p = cmd + 5;
    handle_estop_command(p);
  } else if (starts_ci(cmd, "PFC")) {
    const char *p = cmd + 3;
    while (*p == ' ' || *p == '	') p++;
    if (icmp(p, "ON") || icmp(p, "1")) {
      ext_flag_set(BP_EXT_PFC, true);
    } else if (icmp(p, "OFF") || icmp(p, "0")) {
      ext_flag_set(BP_EXT_PFC, false);
    } else {
      handled = false;
    }
  } else if (starts_ci(cmd, "PRECHARGE") || starts_ci(cmd, "RELAY")) {
    const char *p = starts_ci(cmd, "PRECHARGE") ? (cmd + 9) : (cmd + 5);
    while (*p == ' ' || *p == '	') p++;
    if (icmp(p, "ON") || icmp(p, "1")) {
      if (BP_PRECHARGE_RELAY_PRESENT) {
        ext_flag_set(BP_EXT_PRECHARGE_RELAY, true);
      } else {
        handled = false;
      }
    } else if (icmp(p, "OFF") || icmp(p, "0")) {
      ext_flag_set(BP_EXT_PRECHARGE_RELAY, false);
    } else {
      handled = false;
    }
  } else if (starts_ci(cmd, "FAN")) {
    handled = handle_fan_command(cmd + 3);
  } else if (starts_ci(cmd, "ENC BUS ")) {
    handled = handle_encbus_command(cmd + 8);

  } else if (starts_ci(cmd, "MCFOC")) {
    handled = handle_mcfoc_command(cmd + 5);
  } else if (starts_ci(cmd, "BPFOC")) {
    handled = handle_mcfoc_command(cmd + 5);  // Legacy alias.
  } else if (starts_ci(cmd, "SCOPE")) {
    const char *p = cmd + 5;
    while (*p == ' ' || *p == '	') p++;
    if (icmp(p, "ON") || icmp(p, "1")) {
      scope_set(true);
    } else if (icmp(p, "OFF") || icmp(p, "0")) {
      scope_set(false);
    } else {
      handled = false;
    }
    } else if (starts_ci(cmd, "PWMTEST")) {
      const char *p = cmd + 7;
      while (*p == ' ' || *p == '	') p++;
      if (icmp(p, "ON") || icmp(p, "1")) {
        pwm_test_set(true);
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        pwm_test_set(false);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "IOTEST")) {
      const char *p = cmd + 6;
      while (*p == ' ' || *p == '	') p++;
      if (icmp(p, "ON") || icmp(p, "1")) {
        io_test_set(true);
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        io_test_set(false);
      } else {
        handled = false;
      }
    } else if (starts_ci(cmd, "BRAKE")) {
      const char *p = cmd + 5;
      while (*p == ' ' || *p == '	') p++;
      if (starts_ci(p, "PWM")) {
        p += 3;
        float duty = 0.0f;
        if (parse_single_float_arg(p, &duty)) {
          ext_brake_set(clampf(duty, 0.0f, 1.0f));
        } else {
          handled = false;
        }
      } else if (icmp(p, "OFF") || icmp(p, "0")) {
        brake_set(false);
        ext_brake_set(0.0f);
      } else if (icmp(p, "ON") || icmp(p, "1")) {
        brake_set(true);
        ext_brake_set(0.0f);
      } else {
        handled = false;
      }
    } else if (icmp(cmd, "GET") || icmp(cmd, "STATUS")) {
      out.println(rpc_get());
      return true;
    } else {
      handled = false;
    }
    if (!handled) {
      out.println("ERR unknown cmd");
      return false;
    }
    out.println("OK");
    return true;
}
static bool rpc_cmd(String cmd) {
#if USE_ROUTER_BRIDGE
  ScopedControlLock<ControlMutex> owner(g_control_owner);
#endif
  return handle_command_line_stream(cmd.c_str(), g_null_stream);
}

static String manual_status_fields(uint32_t bp_age) {
  String s;
  s.reserve(256);
  s += " manual_scalar_capable=1";
  s += " manual_run_mode="; s += String(g_manual_scalar_mode ? 1 : 0);
  s += " accel_hz_per_s="; s += format_fixed(g_manual_accel_centi*0.01f, 2);
  s += " decel_hz_per_s="; s += format_fixed(g_manual_decel_centi*0.01f, 2);
  s += " downmode_coast="; s += String(g_manual_coast_down ? 1 : 0);
  s += " mc_frequency_reference_hz="; s += format_fixed(g_manual_reference_hz, 2);
  s += " mc_frequency_reference_valid="; s += String(g_manual_reference_valid && bp_age < 300U ? 1 : 0);
  s += " mc_decel_bus_hold="; s += String(g_manual_bus_hold ? 1 : 0);
  return s;
}

static String rpc_capture_page(uint32_t part, uint32_t page) {
  // Called by rpc_history while holding g_control_owner, after its RUN guard.
  const bool adc = part == 3U;
  if (!(adc ? g_peak.complete : g_observer_trace.complete)) return "ERR NOT_COMPLETE";
  const uint8_t *data = adc ? g_peak.data : g_observer_trace.data;
  const unsigned size = adc ? (unsigned)PC_WIRE_BYTES : (unsigned)OD_WIRE_BYTES;
  const unsigned chunk = 192U;
  if (page >= (size + chunk - 1U) / chunk) return "ERR PAGE";
  const unsigned offset = page * chunk;
  const unsigned count = size - offset < chunk ? size - offset : chunk;
  String reply;
  reply.reserve(440);
  reply = "CP ";
  reply += String((unsigned long)part);
  reply += " "; reply += String((unsigned long)page);
  reply += " "; reply += String((unsigned long)size);
  reply += " "; reply += String((unsigned long)odw_u32(data + 8));
  reply += " "; reply += String((unsigned long)odw_u32(data + 60));
  reply += " ";
  const char hex[] = "0123456789abcdef";
  for (unsigned i = offset; i < offset + count; ++i) {
    reply += hex[data[i] >> 4];
    reply += hex[data[i] & 15];
  }
  return reply;
}

static String rpc_history(uint32_t part,uint32_t page) {
#if USE_ROUTER_BRIDGE
  ScopedControlLock<ControlMutex> owner(g_control_owner);
#endif
  if(g_pwm_enabled||g_pwm_outputs_active||(g_bp_status&BP_STATUS_PWM_ACTIVE))return "ERR RUN";
  if (part == 3U || part == 4U) return rpc_capture_page(part, page);
  if(!g_start_history.complete)return "ERR NOT_COMPLETE";
  const uint8_t*data=nullptr;unsigned size=0;
  if(part==0){data=g_start_history.meta;size=NH_META_BYTES;}
  else if(part==1){data=(const uint8_t*)g_start_history.rows;size=g_start_history.count*NH_ROW;}
  else if(part==2){data=(const uint8_t*)g_start_history.checkpoints;size=(g_start_history.count/16U)*4U;}
  else return "ERR PART";
  const unsigned chunk=192U,offset=page*chunk;
  if(page>1024U||(size?offset>=size:page!=0U))return "ERR PAGE";
  unsigned len=size-offset;if(len>chunk)len=chunk;
  String out;out.reserve(480);out="NH ";out+=String((unsigned long)g_start_history.epoch);
  out+=" ";out+=String(nhr_exact(&g_start_history)?1:0);out+=" ";out+=String((unsigned long)size);out+=" ";
  if(!len)out+="-";
  const char hex[]="0123456789abcdef";
  for(unsigned i=0;i<len;++i){out+=hex[data[offset+i]>>4];out+=hex[data[offset+i]&15];}return out;
}
static String rpc_get() {
#if USE_ROUTER_BRIDGE
  ScopedControlLock<ControlMutex> owner(g_control_owner);
#endif
  mic_rpc_note(11);
  const uint32_t timing_started = micros();
  const unsigned int timing_key = irq_lock();
  const LinkTiming timing = g_link_timing;
  const uint32_t log_dropped = g_deferred_log.dropped;
  const uint32_t log_pending = g_deferred_log.count;
  irq_unlock(timing_key);
  float ia = g_last_ia;
  float ib = g_last_ib;
  float ic = g_last_ic;
  float speed_rpm = (g_freq_ref * 60.0f) / POLE_PAIRS;
  String s;
  s.reserve(16384);
  s+="DATA nh_complete=";s+=String(g_start_history.complete?1:0);
  s+=" nh_exact=";s+=String(nhr_exact(&g_start_history)?1:0);
  s+=" nh_count=";s+=String((unsigned long)g_start_history.count);
  s+=" nh_bad=";s+=String((unsigned long)g_start_history.bad);s+=" ";
  s += "freq="; s += format_fixed(g_freq_ref, 2);
  s += " speed="; s += format_fixed(speed_rpm, 1);
  s += " ia="; s += format_fixed(ia, 2);
  s += " ib="; s += format_fixed(ib, 2);
  s += " ic="; s += format_fixed(ic, 2);
  s += " vdc="; s += format_fixed(g_vdc, 2);
  s += " state="; s += String(state_name(g_state));
  s += " mode="; s += String(mode_name(g_mode));
  s += " pwm="; s += String(g_pwm_enabled ? 1 : 0);
  s += " id="; s += format_fixed(g_last_id, 2);
  s += " iq="; s += format_fixed(g_last_iq, 2);
  s += " irm="; s += format_fixed(g_last_i_rms, 2);
  s += " mic="; s += String(g_mic_active ? 1 : 0);
  s += " idref="; s += format_fixed(g_mic_id_ref, 2);
  s += " save="; s += format_fixed(g_mic_saving_pct, 2);
  s += " freqcmd="; s += format_fixed(g_freq_cmd, 2);
  s += " estop="; s += String(g_estop_latched ? 1 : 0);
  s += " iotest="; s += String(g_io_test_mode ? 1 : 0);
  s += " ntc=0";
  s += " pfc="; s += String((g_ext_flags & BP_EXT_PFC) ? 1 : 0);
  s += " precharge="; s += String((g_ext_flags & BP_EXT_PRECHARGE_RELAY) ? 1 : 0);
  float brake = (g_ext_flags & BP_EXT_BRAKE_PWM) ? ((float)g_brake_q15 / 32767.0f) : 0.0f;
  s += " brake="; s += String((g_ext_flags & BP_EXT_BRAKE_PWM) ? 1 : 0);
  s += " brake_duty="; s += format_fixed(brake, 2);
  s += " fan_duty="; s += format_fixed((float)g_fan_q15 / 32767.0f, 2);
  s += " bp_fan_duty="; s += format_fixed(g_bp_fan_duty, 2);
  s += " bp_fan_rpm="; s += format_fixed(g_bp_fan_rpm, 0);
  s += " diag="; s += String(g_diag_pwm ? 1 : 0);
  s += " duty="; s += String(g_duty_mode ? 1 : 0);
  bool enc_recent = (uint32_t)(millis() - g_bp_enc_ms) < 500U;
  float enc_deg = ((float)g_bp_enc_raw * 360.0f) / 4096.0f;
  s += " enc_raw="; s += String((int)g_bp_enc_raw);
  s += " enc_ok="; s += String((g_bp_enc_ok && enc_recent) ? 1 : 0);
  s += " enc_deg="; s += format_fixed(enc_deg, 1);
  s += " enc_rpm="; s += format_fixed((g_bp_enc_ok && enc_recent) ? g_enc_rpm : 0.0f, 1);
  s += " enc_mech_hz="; s += format_fixed((g_bp_enc_ok && enc_recent) ? g_enc_mech_hz : 0.0f, 2);
  s += " enc_elec_hz="; s += format_fixed((g_bp_enc_ok && enc_recent) ? g_enc_elec_hz : 0.0f, 2);
  if (NUCLEO_MCSDK_ACIM_BACKEND) {
    s += " mc_clear_recovery_hex=";
    if(g_clear_recovery_seen){static const char cc_digits[]="0123456789abcdef";
      for(unsigned i=0;i<UV3_FRAME;++i){s+=cc_digits[g_clear_recovery[i]>>4];s+=cc_digits[g_clear_recovery[i]&15U];}}
    else s+="-";
    s += " rpc_response_timeouts=";s += String((unsigned long)mic_rpc_health.response_timeouts);
    s += " rpc_send_timeouts=";s += String((unsigned long)mic_rpc_health.send_timeouts);
    s += " rpc_late_responses=";s += String((unsigned long)mic_rpc_health.late_responses);
    s += " rpc_route_attempts=";s+=String((unsigned long)__atomic_load_n(&g_rpc_routes.attempts,__ATOMIC_RELAXED));
    s += " rpc_route_failures=";s+=String((unsigned long)__atomic_load_n(&g_rpc_routes.failures,__ATOMIC_RELAXED));
    s += " rpc_route_reply_ms=";s+=String((unsigned long)__atomic_load_n(&g_rpc_routes.last_reply,__ATOMIC_RELAXED));
    s += " rpc_route_renewed=";s+=String((unsigned long)__atomic_load_n(&g_rpc_routes.renewed,__ATOMIC_RELAXED));
    s += " rpc_unknown_methods=";s += String((unsigned long)mic_rpc_health.unknown_methods);
    s += " rpc_stack_budget=";s += String((unsigned long)Bridge.micStackBudget());
    s += " rpc_stack_free=";s += String((unsigned long)Bridge.micStackFree());
    s += " enc_source=disabled";
    const bool native_fresh=g_bp_mcsdk_telemetry&&(uint32_t)(millis()-g_bp_last_rsp_ms)<300U;
    s += " mc_boot_packet_hex=";
    if(g_native_boot.received){
      static const char digits[]="0123456789abcdef";
      for(unsigned i=0;i<UV3_FRAME;++i){s+=digits[g_native_boot.packet[i]>>4];s+=digits[g_native_boot.packet[i]&15U];}
    }else s+="-";
    s += " mc_boot_fresh=";s += String(mb_fresh(&g_native_boot,g_bp_fw_build,native_fresh,millis())?1:0);
    s += " foc_runtime_valid=";s += String(ft_fresh(&g_foc_timing,native_fresh,millis())?1:0);
    s += " foc_runtime_flags=";s += String((unsigned)g_foc_timing.flags);
    s += " foc_runtime_good=";s += String((unsigned long)g_foc_timing.good);
    s += " foc_runtime_bad=";s += String((unsigned long)g_foc_timing.bad);
    s += " foc_runtime_w0=";s += String((unsigned long)g_foc_timing.words[0]);
    s += " foc_runtime_w1=";s += String((unsigned long)g_foc_timing.words[1]);
    s += " foc_runtime_w2=";s += String((unsigned long)g_foc_timing.words[2]);
    s += " foc_runtime_w3=";s += String((unsigned long)g_foc_timing.words[3]);
    s += " foc_runtime_w4=";s += String((unsigned long)g_foc_timing.words[4]);
    s += " foc_runtime_w5=";s += String((unsigned long)g_foc_timing.words[5]);
    s += " foc_runtime_w6=";s += String((unsigned long)g_foc_timing.words[6]);
    s += " foc_runtime_w7=";s += String((unsigned long)g_foc_timing.words[7]);
    s += " foc_runtime_w8=";s += String((unsigned long)g_foc_timing.words[8]);
    s += " foc_runtime_w9=";s += String((unsigned long)g_foc_timing.words[9]);
    s += " foc_runtime_w10=";s += String((unsigned long)g_foc_timing.words[10]);
    s += " foc_runtime_w11=";s += String((unsigned long)g_foc_timing.words[11]);
    s += " foc_runtime_w12=";s += String((unsigned long)g_foc_timing.words[12]);
    s += " foc_runtime_w13=";s += String((unsigned long)g_foc_timing.words[13]);
    s += " foc_runtime_w14=";s += String((unsigned long)g_foc_timing.words[14]);
    s += " foc_runtime_w15=";s += String((unsigned long)g_foc_timing.words[15]);
    s += " foc_runtime_w16=";s += String((unsigned long)g_foc_timing.words[16]);
    s += " foc_runtime_w17=";s += String((unsigned long)g_foc_timing.words[17]);
    s += " foc_runtime_w18=";s += String((unsigned long)g_foc_timing.words[18]);
    s += " foc_runtime_w19=";s += String((unsigned long)g_foc_timing.words[19]);
    s += " foc_runtime_w20=";s += String((unsigned long)g_foc_timing.words[20]);
    s += " foc_runtime_w21=";s += String((unsigned long)g_foc_timing.words[21]);
    s += " foc_runtime_w22=";s += String((unsigned long)g_foc_timing.words[22]);
    s += " foc_runtime_w23=";s += String((unsigned long)g_foc_timing.words[23]);
    s += " foc_runtime_w24=";s += String((unsigned long)g_foc_timing.words[24]);
    s += " foc_runtime_w25=";s += String((unsigned long)g_foc_timing.words[25]);
    s += " foc_runtime_w26=";s += String((unsigned long)g_foc_timing.words[26]);
    s += " foc_runtime_w27=";s += String((unsigned long)g_foc_timing.words[27]);
    s += " foc_runtime_w28=";s += String((unsigned long)g_foc_timing.words[28]);
    s += " foc_runtime_w29=";s += String((unsigned long)g_foc_timing.words[29]);
    s += " foc_runtime_w30=";s += String((unsigned long)g_foc_timing.words[30]);
    s += " foc_runtime_w31=";s += String((unsigned long)g_foc_timing.words[31]);
    s += " foc_runtime_w32=";s += String((unsigned long)g_foc_timing.words[32]);
    s += " foc_runtime_w33=";s += String((unsigned long)g_foc_timing.words[33]);
    s += " foc_runtime_w34=";s += String((unsigned long)g_foc_timing.words[34]);
    s += " foc_runtime_w35=";s += String((unsigned long)g_foc_timing.words[35]);
    s += " foc_runtime_w36=";s += String((unsigned long)g_foc_timing.words[36]);
    s += " foc_runtime_w37=";s += String((unsigned long)g_foc_timing.words[37]);
    s += " foc_runtime_w38=";s += String((unsigned long)g_foc_timing.words[38]);
    s += " foc_runtime_w39=";s += String((unsigned long)g_foc_timing.words[39]);
    s += " foc_runtime_w40=";s += String((unsigned long)g_foc_timing.words[40]);
    s += " foc_runtime_w41=";s += String((unsigned long)g_foc_timing.words[41]);
    s += " foc_runtime_w42=";s += String((unsigned long)g_foc_timing.words[42]);
    s += " foc_runtime_w43=";s += String((unsigned long)g_foc_timing.words[43]);
    s += " foc_runtime_w44=";s += String((unsigned long)g_foc_timing.words[44]);
    s += " foc_runtime_w45=";s += String((unsigned long)g_foc_timing.words[45]);
    s += " foc_runtime_w46=";s += String((unsigned long)g_foc_timing.words[46]);
    s += " foc_runtime_w47=";s += String((unsigned long)g_foc_timing.words[47]);
    s += " foc_runtime_w48=";s += String((unsigned long)g_foc_timing.words[48]);
    s += " foc_runtime_w49=";s += String((unsigned long)g_foc_timing.words[49]);
    s += " foc_runtime_w50=";s += String((unsigned long)g_foc_timing.words[50]);
    s += " foc_runtime_w51=";s += String((unsigned long)g_foc_timing.words[51]);
    s += " foc_runtime_w52=";s += String((unsigned long)g_foc_timing.words[52]);
    s += " foc_runtime_w53=";s += String((unsigned long)g_foc_timing.words[53]);
    s += " foc_runtime_w54=";s += String((unsigned long)g_foc_timing.words[54]);
    s += " foc_runtime_w55=";s += String((unsigned long)g_foc_timing.words[55]);
    s += " foc_runtime_w56=";s += String((unsigned long)g_foc_timing.words[56]);
    s += " foc_runtime_w57=";s += String((unsigned long)g_foc_timing.words[57]);
    s += " foc_runtime_w58=";s += String((unsigned long)g_foc_timing.words[58]);
    s += " foc_runtime_w59=";s += String((unsigned long)g_foc_timing.words[59]);
    s += " foc_runtime_w60=";s += String((unsigned long)g_foc_timing.words[60]);
    s += " foc_runtime_w61=";s += String((unsigned long)g_foc_timing.words[61]);
    s += " foc_runtime_w62=";s += String((unsigned long)g_foc_timing.words[62]);
    s += " research_native_valid=";s += String(xp_fresh(&g_research_caps,native_fresh,millis())?1:0);
    s += " research_native_caps=";s += String((unsigned)g_research_caps.caps);
    s += " research_native_good=";s += String((unsigned long)g_research_caps.good);
    s += " research_native_bad=";s += String((unsigned long)g_research_caps.bad);
    s += " algorithm_selected=";s += String((unsigned)g_research_caps.selected);
    s += " algorithm_requested=";s += String((unsigned)g_ma_algorithm);
    s += " algorithm_qualification=";s += String((unsigned)g_research_caps.qualification);
    s += " algorithm_profile_crc=";s += String((unsigned long)g_research_caps.profile_crc);
    s += " foc_experiment_flags=";s += String((unsigned)g_research_caps.experiment_flags);
    s += " foc_timing_fault=";s += String((unsigned)g_research_caps.timing_fault);
    s += " foc_timing_cases=";s += String((unsigned)g_research_caps.timing_cases);
    s += " algorithm_fast_cycles=";s += String((unsigned long)g_research_caps.fast_cycles);
    s += " algorithm_observer_cycles=";s += String((unsigned long)g_research_caps.observer_cycles);
    s += " algorithm_fault=";s += String((unsigned)g_research_caps.fault);
    s += " rpm_est=";s += String(g_research_caps.rpm_est,2);
    s += " rpm_est_valid=";s += String((unsigned)g_research_caps.estimate_valid);
    const bool id_fresh=g_id_meta.seen&&(uint32_t)(millis()-g_id_meta.seen_ms)<1500U;
    s += " id_valid=";s += String(id_fresh?1:0);
    s += " id_timing_cycles=";s += String((unsigned long)g_id_meta.timing_cycles);
    s += " id_flags=";s += String((unsigned)g_id_meta.flags);
    s += " id_config_crc=";s += String((unsigned long)g_id_meta.config_crc);
    s += " id_result_crc=";s += String((unsigned long)g_id_meta.result_crc);
    s += " id_run_id=";s += String((unsigned long)g_id_meta.run_id);
    s += " id_kind=";s += String((unsigned long)g_id_meta.kind);
    s += " id_frequency=";s += String(g_id_meta.frequency,3);
    s += " id_duration_ms=";s += String((unsigned long)g_id_meta.duration_ms);
    s += " id_fault=";s += String((unsigned)g_id_meta.fault);
    s += " id_wire_good=";s += String((unsigned long)g_id_blob.good);
    s += " id_wire_bad=";s += String((unsigned long)g_id_blob.bad);
    const bool id_complete=id_fresh&&(g_id_meta.flags&4U)&&g_id_blob.complete&&g_id_blob.crc==g_id_meta.result_crc;
    s += " id_complete=";s += String(id_complete?1:0);
    s += " noise_complete=";s += String(g_idle_noise.complete?1:0);
    s += " noise_crc=";s += String((unsigned long)g_idle_noise.crc);
    s += " noise_good=";s += String((unsigned long)g_idle_noise.good);
    s += " noise_bad=";s += String((unsigned long)g_idle_noise.bad);
    s += " noise_view_page=";s += String((unsigned)g_noise_view_page);
    s += " noise_page_hex=";
    if(g_idle_noise.complete){
      const char digits[]="0123456789abcdef";
      for(unsigned j=0;j<128;j++){uint8_t value=g_idle_noise.bytes[128U*g_noise_view_page+j];s+=digits[value>>4];s+=digits[value&15];}
    }else s+="-";
    s += " id_view_page=";s += String((unsigned)g_id_view_page);
    s += " id_page_hex=";
    if(id_complete){
      const char digits[]="0123456789abcdef";
      for(unsigned j=0;j<128;j++){uint8_t value=g_id_blob.bytes[128U*g_id_view_page+j];s+=digits[value>>4];s+=digits[value&15];}
    }else s += "-";

    s += " run_id="; s += String((unsigned long)g_timed_run.id);
    s += " run_start_ms="; s += String((unsigned long)g_timed_run.start_ms);
    s += " run_stop_ms="; s += String((unsigned long)g_timed_run.stop_ms);
    s += " run_limit_ms="; s += String((unsigned long)g_timed_run.limit_ms);
    s += " run_reason="; s += String((unsigned long)g_timed_run.reason);
    s += " run_elapsed_ms="; s += String((unsigned long)g_timed_run.elapsed(millis()));
  }
  s += " mic_gated="; s += String((int)g_mic_gated);
  s += " mic_enable_ai="; s += String((int)g_mic_enable_ai);
  s += " mic_enc_used="; s += String(g_mic_enc_used ? 1 : 0);
  s += " mic_fmeas="; s += format_fixed(g_mic_freq_meas_hz, 2);
  s += " mic_ferr="; s += format_fixed(g_mic_speed_err_hz, 2);
  s += " mic_ftol="; s += format_fixed(g_mic_speed_tol_hz, 2);
  s += " mic_lflags="; s += String((int)g_mic_link_flags);
  s += " mic_sflags="; s += String((int)g_mic_status_flags);
  uint32_t bp_age = (g_nucleo_last_rx_ms == 0) ? 999999U : (uint32_t)(millis() - g_nucleo_last_rx_ms);
  s += " bp_good="; s += String((int)g_nucleo_rx_good);
  s += " bp_bad="; s += String((int)g_nucleo_rx_bad);
  s += " bp_superseded="; s += String((int)g_nucleo_rx_superseded);
  s += " bp_bad_integrity="; s += String((int)g_nucleo_rx_bad_integrity);
  s += " bp_bad_sequence="; s += String((int)g_nucleo_rx_bad_sequence);
  s += " bp_clear_pending="; s += String(g_clear_fault_req ? 1 : 0);
  s += " bp_age_ms="; s += String((int)bp_age);
  // Low-level motor-controller link observability.
  s += " bp_status="; s += String((int)g_bp_status);
  s += " uno_local_fault=";s += String((unsigned)g_fault);
  s += " uno_stop_ready=";s += String((unsigned long)g_stop_evidence.ready);
  s += " uno_stop_origin=";s += String((unsigned long)g_stop_evidence.origin);
  s += " uno_stop_ms=";s += String((unsigned long)g_stop_evidence.at_ms);
  s += " uno_stop_run_id=";s += String((unsigned long)g_stop_evidence.run_id);
  s += " uno_stop_local_fault=";s += String((unsigned long)g_stop_evidence.local_fault);
  s += " uno_stop_peer_status=";s += String((unsigned long)g_stop_evidence.peer_status);
  s += " uno_stop_peer_fault=";s += String((unsigned long)g_stop_evidence.peer_fault);
  s += " uno_stop_reply_age_ms=";s += String((unsigned long)g_stop_evidence.reply_age_ms);
  s += " uno_stop_superseded=";s += String((unsigned long)g_stop_evidence.superseded);

  s += " bp_fault="; s += String((int)g_bp_fault_code);
  s += " mc_diag_valid="; s += String(g_mc_diagnostics.valid ? 1 : 0);
  s += " mc_fault_reason="; s += String((int)g_mc_diagnostics.reason);
  s += " mc_uart_error_flags="; s += String((int)g_mc_diagnostics.uart_errors);
  s += " mc_fault_motor_state="; s += String((int)g_mc_diagnostics.motor_state);
  s += " mc_fault_current_mask="; s += String((int)g_mc_diagnostics.current_faults);
  s += " mc_fault_occurred_mask="; s += String((int)g_mc_diagnostics.occurred_faults);
  s += " mc_fault_sequence="; s += String((int)g_mc_diagnostics.sequence);
  s += " mc_fault_tx_status="; s += String((int)g_mc_diagnostics.tx_status);
  s += " mc_last_bad_valid="; s += String(g_mc_diagnostics.last_bad_valid ? 1 : 0);
  s += " mc_last_bad_reason="; s += String((int)g_mc_diagnostics.last_bad_reason);
  s += " mc_last_uart_error_flags="; s += String((int)g_mc_diagnostics.last_uart_errors);
  s += " mc_last_tx_status="; s += String((int)g_mc_diagnostics.last_tx_status);
  s += " bp_mode="; s += String((int)g_bp_last_mode);
  s += " bp_cmd_mode="; s += String((int)g_bp_cmd_mode);
  s += " bp_foc_backend="; s += String(g_bp_foc_backend ? 1 : 0);
  s += " bp_seq="; s += String((int)g_bp_last_seq);
  s += " bp_ne_accepted="; s += String((int)g_bp_ne_accepted);
  s += " bp_ne_observed="; s += String((int)g_bp_ne_observed);
  s += " bp_recovered_drops="; s += String((int)g_bp_recovered_drops);
  s += " bp_ne_flags="; s += String((int)g_bp_ne_flags);
  s += " bp_transport_fault="; s += String((int)g_bp_transport_fault);
  s += " bp_good_cnt="; s += String((int)g_bp_good_cnt);
  s += " bp_bad_cnt="; s += String((int)g_bp_bad_cnt);
  s += " bp_ext="; s += String((int)g_bp_ext_flags);
  float bp_brake = (float)g_bp_brake_q15 / 32767.0f;
  s += " bp_brake_duty="; s += format_fixed(bp_brake, 2);
  s += " bp_vbus_raw="; s += String((int)g_bp_vbus_raw);
  s += " bp_vdc="; s += format_fixed(g_bp_vdc, 2);
  uint32_t bp_vbus_age = (g_bp_vbus_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_vbus_ms);
  s += " bp_vbus_age_ms="; s += String((int)bp_vbus_age);
  s += " bp_temp_raw="; s += String((int)g_bp_temp_raw);
  s += " bp_temp_v="; s += format_fixed(g_bp_temp_v, 3);
  s += " bp_temp_c="; s += format_fixed(g_bp_temp_c, 1);
  s += " bp_temp_flags="; s += String((int)g_bp_temp_flags);
  s += " bp_temp_valid="; s += String((g_bp_temp_flags & BP_TEMP_FLAG_VALID) ? 1 : 0);
  s += " bp_temp_fault="; s += String((g_bp_temp_flags & BP_TEMP_FLAG_FAULT) ? 1 : 0);
  uint32_t bp_temp_age = (g_bp_temp_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_temp_ms);
  s += " bp_temp_age_ms="; s += String((int)bp_temp_age);
  s += " bp_phase_a_raw="; s += String((int)g_bp_phase_a_raw);
  s += " bp_phase_b_raw="; s += String((int)g_bp_phase_b_raw);
  s += " bp_phase_c_raw="; s += String((int)g_bp_phase_c_raw);
  s += " bp_phase_a_v="; s += format_fixed(g_bp_phase_a_v, 3);
  s += " bp_phase_b_v="; s += format_fixed(g_bp_phase_b_v, 3);
  s += " bp_phase_c_v="; s += format_fixed(g_bp_phase_c_v, 3);
  s += " bp_phase_flags="; s += String((int)g_bp_phase_flags);
  s += " bp_mcsdk_telemetry="; s += String(g_bp_mcsdk_telemetry ? 1 : 0);
  s += " bp_vbus_valid="; s += String(g_bp_vbus_valid ? 1 : 0);
  s += " bp_softstart_ready="; s += String(g_bp_softstart_ready ? 1 : 0);
  s += " bp_fw_build="; s += String((unsigned long)g_bp_fw_build);
  s += " bp_precharge_managed=0";
  s += " bp_phase_valid="; s += String((g_bp_phase_flags & BP_PHASE_FLAG_VALID) ? 1 : 0);
  s += " bp_phase_c_virtual="; s += String((g_bp_phase_flags & BP_PHASE_FLAG_C_VIRTUAL) ? 1 : 0);
  uint32_t bp_phase_age = (g_bp_phase_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_phase_ms);
  s += " bp_phase_age_ms="; s += String((int)bp_phase_age);
  uint32_t bp_rsp_age = (g_bp_last_rsp_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_last_rsp_ms);
  s += " bp_rsp_age_ms="; s += String((int)bp_rsp_age);
  uint32_t ping_age = (g_bp_ping_ms == 0) ? 999999U : (uint32_t)(millis() - g_bp_ping_ms);
  s += " bp_ping_pairs="; s += String((unsigned long)g_bp_ping_pairs);
  s += " bp_ping_age_ms="; s += String((int)ping_age);
  s += " fw_build="; s += String((unsigned long)FW_BUILD_ID);
  s += " rpc_schema="; s += String((int)RPC_SCHEMA_VERSION);
  s += " mc_caps="; s += String((int)MC_CAP_VF);
  s += " matrix_test=";
  s += String(matrix_test_active() ? 1 : 0);
  s += " uno_loop_active_max_us="; s += String((unsigned long)timing.loop_active_max_us);
  s += " uno_tx_active_max_gap_us="; s += String((unsigned long)timing.tx_active_max_gap_us);
  s += " uno_rx_active_max_gap_us="; s += String((unsigned long)timing.rx_active_max_gap_us);
  s += " uno_tx_call_max_us="; s += String((unsigned long)timing.tx_call_max_us);
  s += " uno_rpc_max_us="; s += String((unsigned long)timing.rpc_max_us);
  s += " uno_tx_short_writes="; s += String((unsigned long)timing.tx_short_writes);
  s += " uno_bridge_service_priority="; s += String(NUCLEO_MCSDK_ACIM_BACKEND ? 4 : CONFIG_NUM_PREEMPT_PRIORITIES - 1);
  s += " uno_control_priority="; s += String(NUCLEO_MCSDK_ACIM_BACKEND ? 4 : CONFIG_MAIN_THREAD_PRIORITY);
  s += " uno_rpc_priority="; s += String(UPDATE_THREAD_PRIORITY);
  s += " uno_local_adc_acquired="; s += String(NUCLEO_MCSDK_ACIM_BACKEND ? 0 : 1);
  s += " uno_tx_all_max_gap_us="; s += String((unsigned long)timing.tx_all_max_gap_us);
  s += " uno_tx_last_gap_us="; s += String((unsigned long)timing.tx_last_gap_us);
  s += " uno_tx_gaps_over_watchdog="; s += String((unsigned long)timing.tx_gaps_over_watchdog);
  s += " uno_tx_count="; s += String((unsigned long)timing.tx_count);
  s += " uno_rx_count="; s += String((unsigned long)timing.rx_count);
  s += " uno_log_dropped="; s += String((unsigned long)log_dropped);
  s += " uno_log_pending="; s += String((unsigned long)log_pending);
  // ControlMutex already protects snapshot writers. Never format strings with IRQs off.
  s += " mc_break_rx_good="; s += String((unsigned long)g_break_wire.good_pages);
  s += " mc_break_rx_bad="; s += String((unsigned long)g_break_wire.bad_pages);
  static const char break_hex[] = "0123456789abcdef";
  const auto &rejected=g_break_wire.first_reject;
  s += " mc_break_reject_valid="; s += String((unsigned)rejected.valid);
  s += " mc_break_reject_code="; s += String((unsigned)rejected.reason);
  s += " mc_break_reject_ms="; s += String((unsigned long)rejected.now_ms);
  s += " mc_break_reject_peer_fw="; s += String((unsigned long)rejected.peer_build);
  s += " mc_break_reject_fresh_off="; s += String((unsigned)rejected.fresh_off);
  s += " mc_break_reject_bp_status="; s += String((unsigned)rejected.bp_status);
  s += " mc_break_reject_pwm="; s += String((unsigned)rejected.pwm_enabled);
  s += " mc_break_reject_rsp_age_ms="; s += String((unsigned long)rejected.rsp_age_ms);
  s += " mc_break_reject_good_before="; s += String((unsigned long)rejected.good_pages_before);
  s += " mc_break_reject_packet_hex=";
  if (!rejected.valid) s += "-";
  else for (unsigned i=0;i<UV3_FRAME;++i) {
    s += break_hex[rejected.packet[i]>>4]; s += break_hex[rejected.packet[i]&15];
  }

  s += " mc_uart_reject_hex=";
  if(g_uart_reject.complete) {
    for(unsigned i=0;i<URW_RECORD_BYTES;++i) {
      const uint8_t byte=g_uart_reject.data[i];s+=break_hex[byte>>4];s+=break_hex[byte&15];
    }
  } else s+="-";
  s+=" mc_uart_reject_good_pages=";s+=String((unsigned long)g_uart_reject.good_pages);
  s+=" mc_uart_reject_bad_pages=";s+=String((unsigned long)g_uart_reject.bad_pages);
  s += " mc_break_wave_hex=";
  if (g_bkin_wave.complete) {
    for (unsigned i=0;i<BKW_RECORD_BYTES;++i) {
      const uint8_t byte=g_bkin_wave.data[i];
      s += break_hex[byte>>4]; s += break_hex[byte&15];
    }
  } else s += "-";
  s += " mc_break_wave_age_ms="; s += String((unsigned long)(g_bkin_wave.complete ?
      (uint32_t)(millis()-g_bkin_wave.received_ms) : 999999U));
  s += " mc_break_wave_good_pages="; s += String((unsigned long)g_bkin_wave.good_pages);
  s += " mc_break_wave_bad_pages="; s += String((unsigned long)g_bkin_wave.bad_pages);

  s += " mc_uart_startup_hex=";
  if (g_uart_startup_seen && g_bp_fw_build == 2026120102U &&
      (uint32_t)(millis()-g_bp_last_rsp_ms)<300U) {
    for (unsigned i=0;i<UV3_FRAME;++i) {
      s += break_hex[g_uart_startup[i]>>4];
      s += break_hex[g_uart_startup[i]&15];
    }
  } else s += "-";
  s += " mc_uart_startup_age_ms=";
  s += String((unsigned long)(g_uart_startup_seen ? millis()-g_uart_startup_ms : 999999U));
  s += " mc_lso_page_hex=";
  if (g_lso_page_valid) {
    for (unsigned i=0;i<UV3_FRAME;++i) {
      s += break_hex[g_lso_page[i]>>4];
      s += break_hex[g_lso_page[i]&15];
    }
  } else s += "-";
  s += " repeat_meta_hex=";
  if(g_repeat_meta_valid){for(unsigned i=0;i<UV3_FRAME;++i){
    s+=break_hex[g_repeat_meta[i]>>4];s+=break_hex[g_repeat_meta[i]&15];}}
  else s+="-";
  s+=" repeat_meta_age_ms=";s+=String((unsigned long)(g_repeat_meta_valid?(uint32_t)(millis()-g_repeat_meta_ms):999999U));
  s+=" mc_repeat_wave_hex=";
  if(g_repeat_wave.complete){for(unsigned i=0;i<RPW_RECORD_BYTES;++i){
    s+=break_hex[g_repeat_wave.data[i]>>4];s+=break_hex[g_repeat_wave.data[i]&15];}}
  else s+="-";
  s+=" mc_repeat_wave_age_ms=";s+=String((unsigned long)(g_repeat_wave.complete?(uint32_t)(millis()-g_repeat_wave.received_ms):999999U));
  s+=" mc_repeat_wave_good=";s+=String((unsigned long)g_repeat_wave.good_pages);
  s+=" mc_repeat_wave_bad=";s+=String((unsigned long)g_repeat_wave.bad_pages);

  for (unsigned kind=0;kind<3;++kind) {
    s += kind == 0 ? " mc_break0_hex=" : kind==1 ? " mc_break1_hex=" : " mc_break2_hex=";
    if (g_break_wire.complete[kind]) {
      for (unsigned i=0;i<BW_BYTES;++i) {
        const uint8_t byte=g_break_wire.data[kind][i];
        s += break_hex[byte>>4]; s += break_hex[byte&15];
      }
    } else s += "-";
    s += kind == 0 ? " mc_break0_age_ms=" : kind==1 ? " mc_break1_age_ms=" : " mc_break2_age_ms=";
    s += String((unsigned long)(g_break_wire.complete[kind] ?
        (uint32_t)(millis()-g_break_wire.received_ms[kind]) : 999999U));
  }

  const auto rx_stats = g_nucleo_serial.stats();
  s += " uno_rx_dropped="; s += String((unsigned long)rx_stats.dropped);
  s += " uno_rx_rescued="; s += String((unsigned long)rx_stats.rescued);
  s += " uno_rx_hw_errors="; s += String((unsigned long)rx_stats.errors);
  s += " uno_rx_hw_flags="; s += String((unsigned long)rx_stats.error_flags);
  s += " uno_rx_high_water="; s += String((unsigned long)rx_stats.high_water);
  s += " uno_rx_pending="; s += String((unsigned long)rx_stats.pending);
  s += " uno_uart_fifo=";s += String((unsigned long)rx_stats.fifo_enabled);
  s += " uno_uart_rx_batch_max=";s += String((unsigned long)rx_stats.max_batch);
  s += " uno_uart_irq_cycles_max=";s += String((unsigned long)rx_stats.max_irq_cycles);
  s += " uno_uart_lock_cycles_max=";s += String((unsigned long)rx_stats.max_lock_cycles);
  s += " uno_uart_tx_rejected=";s += String((unsigned long)rx_stats.tx_rejected);
  s += " uno_rx_poll_gap_max_ms="; s += String((unsigned long)g_rx_poll_gap_max_ms);
  s += " uno_rx_rejected_ms="; s += String((unsigned long)g_rx_rejected_ms);
  s += " uno_rx_rejected_hex=";
  if (!g_rx_rejected_ms) s += "-";
  else for (unsigned i=0;i<UV3_FRAME;++i) {
    s += break_hex[g_rx_rejected[i]>>4]; s += break_hex[g_rx_rejected[i]&15];
  }
  s += " mc_observer_trace_hex=-";
  s+=" mc_observer_trace_complete=";s+=String(g_observer_trace.complete?1:0);
  s+=" mc_observer_trace_good=";s+=String((unsigned long)g_observer_trace.good);
  s+=" mc_observer_trace_bad=";s+=String((unsigned long)g_observer_trace.bad);
  s += " mc_adc_peak_hex=-";
  s+=" mc_adc_peak_good=";s+=String((unsigned long)g_peak.good);
  s+=" mc_adc_peak_bad=";s+=String((unsigned long)g_peak.bad);
  s+=" mc_adc_peak_complete=";s+=String(g_peak.complete?1:0);
  s += " mc_zero_history_hex=";
  if(g_zero_history.complete) {
    for(unsigned page=0;page<g_zero_history.count;++page)for(unsigned i=0;i<UV3_FRAME;++i) {
      uint8_t value=g_zero_history.frames[page][i];s+=break_hex[value>>4];s+=break_hex[value&15];
    }
  } else s+="-";
  s+=" mc_zero_history_good=";s+=String((unsigned long)g_zero_history.good);
  s+=" mc_zero_history_bad=";s+=String((unsigned long)g_zero_history.bad);
  s += " mc_current_packet_hex=";
  if(g_current.has_summary) for(unsigned i=0;i<UV3_FRAME;++i) {
    s += break_hex[g_current.summary[i]>>4];s += break_hex[g_current.summary[i]&15];
  } else s += "-";
  s += " mc_current_detail_hex=";
  if(g_current.has_detail) for(unsigned i=0;i<UV3_FRAME;++i) {
    s += break_hex[g_current.detail[i]>>4];s += break_hex[g_current.detail[i]&15];
  } else s += "-";
  s += " mc_current_age_ms=";s += String((unsigned long)(g_current.has_summary?millis()-g_current.summary_ms:999999U));
  s += " mc_current_detail_age_ms=";s += String((unsigned long)(g_current.has_detail?millis()-g_current.detail_ms:999999U));
  s += " mc_current_quality_hex=";
  if(g_current.has_quality) for(unsigned i=0;i<UV3_FRAME;++i) {
    s += break_hex[g_current.quality[i]>>4];s += break_hex[g_current.quality[i]&15];
  } else s += "-";
  s += " mc_current_quality_age_ms=";s += String((unsigned long)(g_current.has_quality?millis()-g_current.quality_ms:999999U));
  s += " mc_current_good=";s += String((unsigned long)g_current.good);
  s += " mc_current_bad=";s += String((unsigned long)g_current.bad);
  s += manual_status_fields(bp_age);
  const unsigned int timing_done_key = irq_lock();
  g_link_timing.rpc(micros() - timing_started);
  irq_unlock(timing_done_key);
  mic_rpc_note(12,s.length());
  return s;
}

static void serial_poll() {
#if !USE_MSGPACK_RPC
  while (LOG_SERIAL.available() > 0) {
    char c = (char)LOG_SERIAL.read();
    if (c == '\n' || c == '\r') {
      if (g_line_len > 0) {
        g_line_buf[g_line_len] = '\0';
        handle_command_line_stream(g_line_buf, LOG_SERIAL);
        g_line_len = 0;
      }
    } else {
      if (g_line_len < (sizeof(g_line_buf) - 1)) {
        g_line_buf[g_line_len++] = c;
      }
    }
  }
#endif
#if !USE_ROUTER_BRIDGE
  while (UI_SERIAL.available() > 0) {
    char c = (char)UI_SERIAL.read();
    if (c == '\n' || c == '\r') {
      if (g_line_len_ui > 0) {
        g_line_buf_ui[g_line_len_ui] = '\0';
        handle_command_line_stream(g_line_buf_ui, UI_SERIAL);
        g_line_len_ui = 0;
      }
    } else {
      if (g_line_len_ui < (sizeof(g_line_buf_ui) - 1)) {
        g_line_buf_ui[g_line_len_ui++] = c;
      }
    }
  }
#endif
}
#if USE_ROUTER_BRIDGE
static void bridge_tick() {
  if (g_pwm_enabled || g_pwm_outputs_active || (g_bp_status & BP_STATUS_PWM_ACTIVE) != 0U) return;
  uint32_t now = millis();
  if ((uint32_t)(now - g_bridge_last_ms) < 1000U) {
    return;
  }
  g_bridge_last_ms = now;
  if (!Bridge) {
    // The local Bridge override reuses its transport and updater. Retry only
    // here, where local and remote PWM are already required to be OFF.
    g_bridge_ready = Bridge.begin(RPC_BAUD);
    g_bridge_cmd_ready = false;
    g_bridge_get_ready = false;g_history_route_ready=false;
    g_monitor_ready = false;
    g_bridge_announced = false;
    return;
  }
  g_bridge_ready = true;
  if (!g_monitor_ready) {
    g_monitor_ready = Monitor.begin(RPC_BAUD);
  }
  if (!g_bridge_cmd_ready) {
    g_bridge_cmd_ready = Bridge.provide("cmd", rpc_cmd);
  }
  if (!g_history_route_ready)g_history_route_ready=Bridge.provide("history", rpc_history);
  if (!g_bridge_get_ready) {
    g_bridge_get_ready = Bridge.provide("get", rpc_get);
  }
  // A router reconnect may forget routes while the local callbacks still exist.
  // Renew routes only OFF, retaining dispatcher instances, buffers and motor evidence.
  if(g_rpc_routes.due(now,g_pwm_enabled,g_pwm_outputs_active,
      (g_bp_status & BP_STATUS_PWM_ACTIVE)!=0U,g_bridge_cmd_ready&&g_bridge_get_ready)) {
    const uint8_t cmd_result=Bridge.refreshProvided("cmd");
    const uint8_t get_result=Bridge.refreshProvided("get");
    if(g_history_route_ready)(void)Bridge.refreshProvided("history");
    g_rpc_routes.finish(millis(),cmd_result,get_result);
  }
  if (!g_bridge_announced && g_bridge_cmd_ready && g_bridge_get_ready && g_monitor_ready) {
    g_bridge_announced = true;
    Monitor.println("LOG BRIDGE READY");
  }
}
K_THREAD_STACK_DEFINE(bridge_service_stack, 4096);
static k_thread bridge_service_thread;
static void bridge_service_worker(void *, void *, void *) {
  for (;;) {
    bridge_tick();
    if (Monitor) {
      DeferredLogLine line;
      const unsigned int key = irq_lock();
      const bool available = g_deferred_log.pop(line);
      irq_unlock(key);
      if (available) {
        // Deferred events are logs, never replayed as current STAT telemetry.
        String record("LOG DEFERRED t_us=");
        record += String((unsigned long)line.timestamp_us);
        record += " ";
        record += line.text;
        Monitor.println(record);
      }
    }
    k_msleep(5);
  }
}
static void bridge_service_begin() {
  k_thread_create(&bridge_service_thread, bridge_service_stack,
                  K_THREAD_STACK_SIZEOF(bridge_service_stack), bridge_service_worker,
                  nullptr, nullptr, nullptr, NUCLEO_MCSDK_ACIM_BACKEND ? 4 : CONFIG_NUM_PREEMPT_PRIORITIES - 1, 0, K_NO_WAIT);
}
#endif
static void send_telemetry() {
  uint32_t now = millis();
  if ((uint32_t)(now - g_last_telem_ms) < TELEMETRY_MS) {
    return;
  }
  g_last_telem_ms = now;
  mic_update_metrics();

  if (g_state != g_last_state) {
    String line;
    line.reserve(32);
    line += "STAT ";
    line += state_name(g_state);
    bridge_notify_line(line);
    g_last_state = g_state;
  }

  if (g_fault != g_last_fault) {
    if (g_fault != 0) {
      String line;
      line.reserve(24);
      line += "FAULT ";
      line += g_fault;
      bridge_notify_line(line);
    }
    g_last_fault = g_fault;
  }

  if (g_pwm_enabled != g_last_pwm) {
    String line;
    line.reserve(24);
    line += "LOG PWM ";
    line += (g_pwm_enabled ? "ON" : "OFF");
    bridge_notify_line(line);
    g_last_pwm = g_pwm_enabled;
  }

  if (g_mic_active != g_last_mic_active) {
    String line;
    line.reserve(20);
    line += "LOG MIC ";
    line += (g_mic_active ? "ON" : "OFF");
    bridge_notify_line(line);
    g_last_mic_active = g_mic_active;
  }

#if LOG_TELEMETRY_DATA
  float speed_rpm = (g_freq_ref * 60.0f) / POLE_PAIRS;
  String line;
  line.reserve(192);
  line += "DATA freq=";
  line += format_fixed(g_freq_ref, 2);
  line += " speed=";
  line += format_fixed(speed_rpm, 1);
  line += " ia=";
  line += format_fixed(g_last_ia, 2);
  line += " ib=";
  line += format_fixed(g_last_ib, 2);
  line += " ic=";
  line += format_fixed(g_last_ic, 2);
  line += " vdc=";
  line += format_fixed(g_vdc, 2);
  line += " id=";
  line += format_fixed(g_last_id, 2);
  line += " iq=";
  line += format_fixed(g_last_iq, 2);
  line += " vd=";
  line += format_fixed(g_last_vd, 2);
  line += " vq=";
  line += format_fixed(g_last_vq, 2);
  line += " pwm=";
  line += (g_pwm_enabled ? 1 : 0);
  bridge_notify_line(line);
#endif
}
static void rpc_service() {
  uint32_t now = millis();
  if ((uint32_t)(now - g_last_reg_ms) >= 1000U) {
    g_last_reg_ms = now;
    rpc_send_register("cmd");
    rpc_send_register("get");
  }
}
static float clampf(float v, float lo, float hi) {
  if (isnan(v) || isinf(v)) return lo;
  if (v < lo) return lo;
  if (v > hi) return hi;
  return v;
}
static float sanitize_small_float(float v, float eps = 1e-6f) {
  if (!isfinite(v) || fabsf(v) < eps) {
    return 0.0f;
  }
  return v;
}
static float ramp_toward(float v, float target, float step) {
  if (v < target) {
    v += step;
    if (v > target) v = target;
  } else if (v > target) {
    v -= step;
    if (v < target) v = target;
  }
  return v;
}
static void pi_init(PIController *pi, float kp, float ki, float out_min, float out_max) {
  pi->kp = kp;
  pi->ki = ki;
  pi->integrator = 0.0f;
  pi->out_min = out_min;
  pi->out_max = out_max;
}
static float pi_run(PIController *pi, float error, float ts) {
  pi->integrator += pi->ki * error * ts;
  pi->integrator = clampf(pi->integrator, pi->out_min, pi->out_max);
  float out = pi->kp * error + pi->integrator;
  return clampf(out, pi->out_min, pi->out_max);
}
static uint8_t duty_u8(float duty) {
  return (uint8_t)(clampf(duty, 0.0f, 1.0f) * PWM_MAX);
}
static uint16_t q15_unit(float duty) {
  duty = clampf(duty, 0.0f, 1.0f);
  return (uint16_t)(duty * 32767.0f);
}
static int16_t q15_signed(float value) {
  value = clampf(value, -1.0f, 1.0f);
  return (int16_t)(value * 32767.0f);
}
static int16_t bp_foc_current_q15(float current_a) {
  float scale = BP_FOC_CURRENT_A_PER_PU;
  if (scale < 0.001f) {
    scale = 1.0f;
  }
  return q15_signed(current_a / scale);
}
static uint32_t bp_freq_millihz(float freq_hz) {
  freq_hz = clampf(freq_hz, 0.0f, AIR56B2_MAX_ELECTRICAL_FREQ_HZ);
  int32_t value = (int32_t)(freq_hz * 1000.0f);
  return (uint32_t)value;
}
static uint16_t bp_scalar_vmag_q15() {
  float freq_abs = fabsf(g_freq_ref);
  float boost_v = 0.0f;
  if (freq_abs >= VF_START_BOOST_MIN_FREQ_HZ) {
    float boost_taper = 1.0f - clampf(freq_abs / VF_START_BOOST_TAPER_HZ, 0.0f, 1.0f);
    boost_v = g_vf_start_boost_v * boost_taper;
  }
  float v_mag = (g_vf_v_per_hz * g_freq_ref) + boost_v;
  v_mag = clampf(v_mag, 0.0f, g_v_limit);
  // MODE_SCALAR uses alpha/beta magnitude in per-unit and then
  // maps it to duty with 0.5 + 0.5*v. Match the UNO Q voltage-domain SVM.
  float mag_pu = (g_vdc > 0.1f) ? ((2.0f * v_mag) / g_vdc) : 0.0f;
  return q15_unit(clampf(mag_pu, 0.0f, 0.95f));
}
static void ext_flag_set(uint8_t flag, bool on) {
  if (flag == BP_EXT_PRECHARGE_RELAY && !BP_PRECHARGE_RELAY_PRESENT) {
    g_ext_flags &= (uint8_t)(~BP_EXT_PRECHARGE_RELAY);
    return;
  }
  if (on) {
    g_ext_flags |= flag;
  } else {
    g_ext_flags &= (uint8_t)(~flag);
  }
  if (USE_EXTERNAL_PWM && !g_pwm_enabled) {
    // Service outputs must reach the motor controller immediately in normal Wi-Fi mode;
    // waiting for the SAFE heartbeat made relay operation nondeterministic.
    nucleo_send_stop(true);
  }
}
static void ext_brake_set(float duty) {
  if (duty <= 0.0001f) {
    g_brake_q15 = 0;
    g_ext_flags &= (uint8_t)(~BP_EXT_BRAKE_PWM);
    return;
  }
  g_brake_q15 = q15_unit(duty);
  g_ext_flags |= BP_EXT_BRAKE_PWM;
}
static void fan_set(float duty) {
  g_fan_q15 = q15_unit(duty);
  if (USE_EXTERNAL_PWM && !g_pwm_enabled) {
    nucleo_send_stop(true);
  }
}
static void io_test_set(bool on) {
  g_io_test_mode = on;
  g_pwm_enabled = false;
  g_state = STATE_SAFE;
  g_stop_requested = false;
  g_start_req = false;
  g_stop_req = false;
  g_run_limit_ms = 0;
  g_run_deadline_ms = 0;
  g_mode_switch_pending = false;
  g_restart_after_mode_switch = false;
  g_diag_pwm = false;
  g_duty_mode = false;
  if (!on) {
    g_ext_flags &= (uint8_t)(~(BP_EXT_RESERVED_0 | BP_EXT_PFC | BP_EXT_BRAKE_PWM | BP_EXT_PRECHARGE_RELAY));
    g_brake_q15 = 0;
    nucleo_send_stop(true);
    return;
  }
  // Service I/O test: allow the motor controller to apply ext_flags while keeping PWM off.
  nucleo_send_pwm(0.0f, 0.0f, 0.0f, true, true);
}
static float bp_temp_voltage_from_raw(uint16_t raw) {
  return ((float)raw * BP_TEMP_VREF) / 4095.0f;
}
static float bp_vdc_from_raw(uint16_t raw) {
  if (raw <= BP_VBUS_ZERO_RAW) {
    return 0.0f;
  }
  const float denom = (float)BP_VBUS_CAL_RAW - (float)BP_VBUS_ZERO_RAW;
  if (denom <= 1.0f) {
    return 0.0f;
  }
  return ((float)raw - (float)BP_VBUS_ZERO_RAW) * (BP_VBUS_CAL_V / denom);
}
static float bp_phase_voltage_from_raw(uint16_t raw) {
  return ((float)raw * BP_PHASE_VREF) / 4095.0f;
}
static bool bp_temp_c_from_raw(uint16_t raw, float *temp_c) {
  if (!temp_c || raw == 0U || raw >= 4095U) {
    return false;
  }
  const float v = bp_temp_voltage_from_raw(raw);
  if (v <= 0.001f || v >= (BP_TEMP_VREF - 0.001f)) {
    return false;
  }
  if (BP_TEMP_SENSOR_MODE == BP_TEMP_SENSOR_TSO) {
    *temp_c = 25.0f + ((v - BP_TEMP_TSO_V25) * 1000.0f) / BP_TEMP_TSO_MV_PER_C;
    return isfinite(*temp_c);
  }
  const float r_ntc = BP_TEMP_PULLUP_OHM * v / (BP_TEMP_VREF - v);
  if (!isfinite(r_ntc) || r_ntc <= 0.0f) {
    return false;
  }
  const float inv_t = (1.0f / 298.15f) + (logf(r_ntc / BP_TEMP_NTC_R25_OHM) / BP_TEMP_NTC_BETA_K);
  if (!isfinite(inv_t) || inv_t <= 0.0f) {
    return false;
  }
  *temp_c = (1.0f / inv_t) - 273.15f;
  return true;
}
static void enc_speed_update(uint16_t raw, bool ok, uint32_t now_ms) {
  if (!ok) {
    g_enc_speed_valid = false;
    g_enc_accum_counts = 0;
    g_enc_accum_ms = 0;
    g_enc_rpm = 0.0f;
    g_enc_mech_hz = 0.0f;
    g_enc_elec_hz = 0.0f;
    return;
  }
  if (!g_enc_speed_valid) {
    g_enc_speed_valid = true;
    g_enc_prev_raw = raw;
    g_enc_prev_ms = now_ms;
    g_enc_accum_counts = 0;
    g_enc_accum_ms = 0;
    return;
  }
  uint32_t dt_ms = now_ms - g_enc_prev_ms;
  if (dt_ms == 0 || dt_ms > 250U) {
    // Large gaps or duplicate timestamps: re-sync without producing a spike.
    g_enc_prev_raw = raw;
    g_enc_prev_ms = now_ms;
    g_enc_accum_counts = 0;
    g_enc_accum_ms = 0;
    return;
  }
  int32_t dr = (int32_t)raw - (int32_t)g_enc_prev_raw;
  // 12-bit wrap handling: choose the shortest path.
  if (dr > 2048) dr -= 4096;
  if (dr < -2048) dr += 4096;
  g_enc_prev_raw = raw;
  g_enc_prev_ms = now_ms;
  g_enc_accum_counts += dr;
  g_enc_accum_ms += dt_ms;

  // Accumulate over >=20ms to reduce quantization noise on small dt.
  if (g_enc_accum_ms < 20U) {
    return;
  }
  float dt_s = (float)g_enc_accum_ms * 0.001f;
  float rev = (float)g_enc_accum_counts / 4096.0f;
  float rpm_inst = (dt_s > 1e-6f) ? (rev / dt_s) * 60.0f : 0.0f;
  // 1st order low-pass: alpha tuned for 20..50ms updates.
  const float alpha = 0.25f;
  g_enc_rpm = g_enc_rpm + alpha * (rpm_inst - g_enc_rpm);
  g_enc_mech_hz = g_enc_rpm / 60.0f;
  g_enc_elec_hz = (g_enc_rpm * POLE_PAIRS) / 60.0f;
  g_enc_rpm = sanitize_small_float(g_enc_rpm);
  g_enc_mech_hz = sanitize_small_float(g_enc_mech_hz);
  g_enc_elec_hz = sanitize_small_float(g_enc_elec_hz);
  g_enc_accum_counts = 0;
  g_enc_accum_ms = 0;
}
static bool nucleo_check_reply(const uint8_t *rx, bool require_sequence, uint8_t expected_sequence) {
  if (!rx) return false;
  if (rx[0] != 0x55 || rx[1] != 0xAA) return false;
  if (rx[2] != BP_VER) return false;
  if (!uv3_crc_ok(rx)) return false;
  if (require_sequence && rx[4] != expected_sequence) return false;
  const bool clear_ack = unoq_clear_reply_ack(
      require_sequence && g_nucleo_waiting_rsp && rx[4] == g_nucleo_waiting_seq,
      g_nucleo_waiting_clear, rx[10], rx[3]);
  uint32_t now_ms = millis();
  const uint32_t previous_build = g_bp_fw_build;
  const uint16_t previous_good = g_bp_good_cnt;
  const uint32_t previous_age = now_ms - g_bp_last_rsp_ms;
  g_bp_ne_accepted = (uint16_t)rx[31] | ((uint16_t)rx[32] << 8);
  g_bp_ne_observed = (uint16_t)rx[33] | ((uint16_t)rx[34] << 8);
  g_bp_recovered_drops = (uint16_t)rx[35] | ((uint16_t)rx[36] << 8);
  g_bp_ne_flags = rx[37];
  g_bp_transport_fault = rx[38];
  g_bp_status = rx[3];
  g_bp_last_seq = rx[4];
  g_bp_good_cnt = (uint16_t)rx[5] | ((uint16_t)rx[6] << 8);
  g_bp_bad_cnt = (uint16_t)rx[7] | ((uint16_t)rx[8] << 8);
  g_bp_fault_code = rx[9];
  g_bp_last_mode = rx[10];
  if (!NUCLEO_MCSDK_ACIM_BACKEND) {
    g_bp_enc_raw = (uint16_t)rx[11] | ((uint16_t)rx[12] << 8);
    g_bp_enc_ok = (rx[13] != 0);
    g_bp_enc_ms = now_ms;
    enc_speed_update(g_bp_enc_raw, g_bp_enc_ok, now_ms);
  }
  g_bp_ext_flags = rx[14];
  g_bp_brake_q15 = (uint16_t)rx[15] | ((uint16_t)rx[16] << 8);
  g_bp_phase_flags = rx[29];
  g_bp_mcsdk_telemetry = (g_bp_phase_flags & MC_TELEMETRY_FLAG_MCSDK_UNITS) != 0U;
  g_bp_vbus_valid = (g_bp_phase_flags & MC_TELEMETRY_FLAG_VBUS_VALID) != 0U;
  g_bp_softstart_ready = (g_bp_phase_flags & MC_TELEMETRY_FLAG_SOFTSTART_READY) != 0U;
  if ((g_bp_phase_flags & MC_TELEMETRY_FLAG_FW_BUILD_VALID) != 0U &&
      (g_bp_phase_flags & BP_PHASE_FLAG_VALID) == 0U) {
    g_bp_fw_build = (uint32_t)rx[23] |
                    ((uint32_t)rx[24] << 8U) |
                    ((uint32_t)rx[25] << 16U) |
                    ((uint32_t)rx[26] << 24U);
  } else {
    g_bp_fw_build = 0U;
  }
  if (bkw_peer_reset(&g_bkin_wave,previous_build,g_bp_fw_build,previous_good,g_bp_good_cnt,previous_age))
    {
      memset(&g_native_boot,0,sizeof(g_native_boot));g_clear_recovery_seen=false;odw_reset(&g_observer_trace);
      rpw_reset(&g_repeat_wave);g_repeat_meta_valid=false;
      pe_reset(&g_encoder_history,&g_encoder_records);
      memset(&g_encoder_health,0,sizeof(g_encoder_health));
      bw_reset(&g_break_wire);urw_reset(&g_uart_reject);ct_reset(&g_current);pc_reset(&g_peak);zh_reset(&g_zero_history);
    }
  g_manual_reference_valid=g_bp_mcsdk_telemetry && g_bp_fw_build==2026120102U && (rx[11]&0xFEU)==0xA0U;
  if (g_manual_reference_valid) {
    const uint16_t reference=(uint16_t)(rx[12] | ((uint16_t)rx[13]<<8));
    if (reference>5000U) return false;
    g_manual_reference_hz=reference*0.01f;
    g_manual_bus_hold=(rx[11]&1U)!=0;
  } else g_manual_bus_hold=false;
  g_mc_diagnostics = decode_nucleo_fault_diagnostics(rx, g_bp_mcsdk_telemetry, g_bp_fw_build);
  if (g_mc_diagnostics.valid) g_bp_brake_q15 = 0U;
  g_bp_vbus_raw = (uint16_t)rx[17] | ((uint16_t)rx[18] << 8);
  if (g_bp_mcsdk_telemetry) {
    g_bp_vdc = (float)g_bp_vbus_raw * 0.1f;
  } else {
    if (g_bp_vbus_raw > 4095U) {
      g_bp_vbus_raw = 4095U;
    }
    g_bp_vdc = bp_vdc_from_raw(g_bp_vbus_raw);
  }
  g_bp_vbus_ms = now_ms;
  g_bp_temp_raw = (uint16_t)rx[19] | ((uint16_t)rx[20] << 8);
  g_bp_temp_flags = rx[21];
  if (g_bp_mcsdk_telemetry) {
    g_bp_temp_v = 0.0f;
    g_bp_temp_c = ((float)(int16_t)g_bp_temp_raw) * 0.1f;
  } else {
    if (g_bp_temp_raw > 4095U) {
      g_bp_temp_raw = 4095U;
    }
    g_bp_temp_v = bp_temp_voltage_from_raw(g_bp_temp_raw);
    float temp_c = 0.0f;
    if ((g_bp_temp_flags & BP_TEMP_FLAG_VALID) != 0 && bp_temp_c_from_raw(g_bp_temp_raw, &temp_c)) {
      g_bp_temp_c = temp_c;
    } else {
      g_bp_temp_c = 0.0f;
    }
  }
  g_bp_temp_ms = now_ms;
  g_bp_fan_duty_q8 = g_mc_diagnostics.valid ? 0U : rx[BP_RSP_FAN_DUTY_Q8];
  g_bp_fan_tach_x30 = g_mc_diagnostics.valid ? 0U : rx[BP_RSP_FAN_TACH_X30];
  g_bp_fan_duty = (float)g_bp_fan_duty_q8 / 255.0f;
  g_bp_fan_rpm = (float)g_bp_fan_tach_x30 * BP_FAN_TACH_RPM_STEP;
  if ((g_bp_phase_flags & BP_PHASE_FLAG_VALID) != 0U) {
    g_bp_phase_a_raw = (uint16_t)rx[23] | ((uint16_t)rx[24] << 8);
    g_bp_phase_b_raw = (uint16_t)rx[25] | ((uint16_t)rx[26] << 8);
    g_bp_phase_c_raw = (uint16_t)rx[27] | ((uint16_t)rx[28] << 8);
  } else {
    g_bp_phase_a_raw = 0U;
    g_bp_phase_b_raw = 0U;
    g_bp_phase_c_raw = 0U;
  }
  if (g_bp_phase_a_raw > 4095U) g_bp_phase_a_raw = 4095U;
  if (g_bp_phase_b_raw > 4095U) g_bp_phase_b_raw = 4095U;
  if (g_bp_phase_c_raw > 4095U) g_bp_phase_c_raw = 4095U;
  g_bp_phase_a_v = bp_phase_voltage_from_raw(g_bp_phase_a_raw);
  g_bp_phase_b_v = bp_phase_voltage_from_raw(g_bp_phase_b_raw);
  g_bp_phase_c_v = bp_phase_voltage_from_raw(g_bp_phase_c_raw);
  g_bp_phase_ms = now_ms;
  g_bp_last_rsp_ms = now_ms;
  const unsigned int timing_rx_key = irq_lock();
  g_link_timing.rx(micros(), g_pwm_enabled || ((rx[3] & BP_STATUS_PWM_ACTIVE) != 0U));
  irq_unlock(timing_rx_key);
  if (g_nucleo_waiting_rsp && g_bp_last_seq == g_nucleo_waiting_seq) {
    g_nucleo_waiting_rsp = false;
    g_nucleo_last_ack_us = micros();
  }
  // A correlated safe-off reply acknowledges delivery, not removal of a
  // physical fault. Never keep resetting Nucleo's counters during undervoltage.
  if (g_clear_fault_req) {
    bool fault = (g_bp_fault_code != 0) || ((g_bp_status & 0x08u) != 0u);
    if (clear_ack || (!require_sequence && !fault)) {
      g_clear_fault_req = false;
    }
  }
  return true;
}

// Non-blocking UART reply parser (Nucleo -> UNO Q).
// We keep it simple: sync to 0x55 0xAA header, then collect one reply frame.
static void nucleo_uart_poll() {
  static uint8_t st = 0;
  static uint8_t idx = 0;
  static uint8_t buf[BP_FRAME_LEN];
  const uint32_t poll_ms = millis();
  if(g_pwm_enabled || (g_bp_status&0x22U) || !g_bp_mcsdk_telemetry || g_bp_fw_build!=EH_PEER || (uint32_t)(poll_ms-g_bp_last_rsp_ms)>=300U){g_encoder_health.valid=false;g_encoder_health.mask=0;}
  if (g_rx_poll_ms) LinkTiming::maximum(g_rx_poll_gap_max_ms, poll_ms-g_rx_poll_ms);
  g_rx_poll_ms = poll_ms;
  while (NUCLEO_SERIAL.available() > 0) {
    uint8_t b = (uint8_t)NUCLEO_SERIAL.read();
    // Detect the motor controller's boot ping (0x5A 0xA5 ...) to diagnose RX wiring/baud
    // even when no valid reply frames are received yet.
    if (g_bp_ping_prev == 0x5A && b == 0xA5) {
      if (g_bp_ping_pairs < 0xFFFFFFFFu) g_bp_ping_pairs++;
      g_bp_ping_ms = millis();
    }
    g_bp_ping_prev = b;
    if (st == 0) {
      if (b == 0x55) {
        buf[0] = b;
        st = 1;
      }
      continue;
    }
    if (st == 1) {
      if (b == 0xAA) {
        buf[1] = b;
        idx = 2;
        st = 2;
      } else if (b == 0x55) {
        buf[0] = b;
        st = 1;
      } else {
        st = 0;
      }
      continue;
    }
    // st == 2
    buf[idx++] = b;
    if (idx >= sizeof(buf)) {
      st = 0;
      idx = 0;
      if (!uv3_crc_ok(buf)) {
        memcpy(g_rx_rejected,buf,sizeof(buf)); g_rx_rejected_ms=millis();
      }
      if(buf[2]==ND_WIRE){
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry&&!g_pwm_enabled&&!(g_bp_status&0x22U)&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)nd_receive(&g_idle_noise,buf,g_bp_fw_build,off);continue;
      }
      if(buf[2]==ID_STATUS_WIRE||buf[2]==ID_PAGE_WIRE){
        const uint32_t now=millis();const bool fresh=g_bp_mcsdk_telemetry&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        if(buf[2]==ID_STATUS_WIRE)(void)id_receive_status(&g_id_meta,buf,g_bp_fw_build,fresh,now);
        else (void)id_receive_page(&g_id_blob,buf,g_bp_fw_build,fresh);
        continue;
      }
      if(buf[2]==CC_WIRE){
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry&&!g_pwm_enabled&&!(g_bp_status&0x22U)&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        if(off&&cc_valid(buf,g_bp_fw_build)){memcpy(g_clear_recovery,buf,UV3_FRAME);g_clear_recovery_seen=true;}
        continue;
      }
      if(buf[2]==MB_WIRE){
        const uint32_t now=millis();
        const bool fresh=g_bp_mcsdk_telemetry&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        const bool prior=g_native_boot.received;
        const uint32_t prior_crc=prior?mb_u32(g_native_boot.packet+30):0;
        if(mb_receive(&g_native_boot,buf,g_bp_fw_build,fresh,now)&&prior&&
           prior_crc!=mb_u32(g_native_boot.packet+30)){g_clear_recovery_seen=false;rpw_reset(&g_repeat_wave);g_repeat_meta_valid=false;}
        continue;
      }
      if(buf[2]==FT_WIRE){
        const uint32_t now=millis();const bool fresh=g_bp_mcsdk_telemetry&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)ft_receive(&g_foc_timing,buf,g_bp_fw_build,fresh,now);continue;
      }
      if (buf[2] == 0xB7) {
        const uint32_t now = millis();
        if (g_bp_fw_build == 2026120102U && (uint32_t)(now-g_bp_last_rsp_ms)<300U &&
            buf[3] == 1 && xp_u32(buf+4)==g_bp_fw_build && uv3_crc_ok(buf)) {
          memcpy(g_uart_startup,buf,UV3_FRAME);
          g_uart_startup_ms=now;
          g_uart_startup_seen=true;
        }
        continue;
      }
      if (buf[2] == 0xB6) {
        const unsigned page = buf[3] | (unsigned)buf[4] << 8;
        if (!g_pwm_enabled && !(g_bp_status & 0x22U) && g_bp_fw_build == 2026120102U &&
            (uint32_t)(millis()-g_bp_last_rsp_ms)<300U &&
            page == g_lso_page_index && uv3_crc_ok(buf)) {
          memcpy(g_lso_page, buf, UV3_FRAME);
          g_lso_page_valid = true;
          if (page == 290 && xp_u32(buf+7) == 0x314B4341U && xp_u32(buf+35) == 1U)
            g_capture_cookie = xp_u32(buf+31);
        }
        continue;
      }
      if(buf[2]==XP_WIRE){
        const uint32_t now=millis();
        const bool fresh=g_bp_mcsdk_telemetry&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        if (xp_receive(&g_research_caps,buf,g_bp_fw_build,fresh,now) &&
            !(g_research_caps.experiment_flags & (2U|4U|8U))) g_capture_cookie = 0;
        continue;
      }
      if(buf[2]==WC_WIRE){
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry&&!g_pwm_enabled&&!(g_bp_status&0x22U)&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)wc_receive(&g_wire_capture,buf,g_bp_fw_build,off);continue;
      }
      if(buf[2]==EH_WIRE){
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry&&!g_pwm_enabled&&(g_bp_status&0x22U)==0U&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)eh_receive(&g_encoder_health,buf,g_bp_fw_build,off,now);continue;
      }

      if(buf[2]==0xde){
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry&&!g_pwm_enabled&&!(g_bp_status&0x22U)&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        if(bc_packet_valid(buf,g_bp_fw_build,off)){memcpy(g_bus_clear,buf,UV3_FRAME);g_bus_clear_seen=true;}
        continue;
      }

      if(buf[2]==PR_WIRE){
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry&&!g_pwm_enabled&&!(g_bp_status&0x22U)&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)pr_receive(&g_release_capture,buf,g_bp_fw_build,off);continue;
      }

      if(buf[2]==FC_WIRE) {
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry && !g_pwm_enabled && !(g_bp_status&0x22U) &&
            (uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)fc_receive(&g_i2c_fault,buf,g_bp_fw_build,off);continue;
      }
      if(buf[2]==EW_VERSION) {
        const uint32_t now=millis();
        const bool fresh=g_bp_mcsdk_telemetry && (uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)ew_receive(&g_remote_encoder,buf,g_bp_fw_build,fresh,now);continue;
      }
      if(buf[2]==NH_WIRE){
        (void)nhr_receive(&g_start_history,buf,g_bp_fw_build,2026120102U);continue;
      }
      if(buf[2]==OD_WIRE){
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry&&!g_pwm_enabled&&(g_bp_status&0x22U)==0U&&(uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)odw_receive(&g_observer_trace,buf,g_bp_fw_build,2026120102U,off);continue;
      }
      if(buf[2]==PC_WIRE) {
        const uint32_t now=millis();
        const bool off=g_bp_mcsdk_telemetry && !g_pwm_enabled && (g_bp_status&0x22U)==0 &&
            (uint32_t)(now-g_bp_last_rsp_ms)<300U;
        (void)pc_receive(&g_peak,buf,g_bp_fw_build,off,now);continue;
      }
      if(buf[2]==ZH_WIRE) {
        const uint32_t observed_ms=millis();
        const bool off=!g_pwm_enabled && (g_bp_status&0x22U)==0 &&
            g_bp_mcsdk_telemetry && (uint32_t)(observed_ms-g_bp_last_rsp_ms)<300U;
        (void)zh_receive(&g_zero_history,buf,g_bp_fw_build,off);continue;
      }
      if(buf[2]==CT_SUMMARY || buf[2]==CT_DETAIL || buf[2]==CT_QUALITY) {
        const uint32_t observed_ms=millis();
        const bool fresh=g_bp_mcsdk_telemetry && (uint32_t)(observed_ms-g_bp_last_rsp_ms)<300U;
        const bool old_quality=g_current.has_quality;
        const uint32_t old_tick=old_quality?ct_u32(g_current.quality+10):0;
        if(ct_receive(&g_current,buf,g_bp_fw_build,fresh,observed_ms) && buf[2]==CT_QUALITY && old_quality &&
           (int32_t)(ct_u32(buf+10)-old_tick)<0){
          memset(&g_native_boot,0,sizeof(g_native_boot));g_clear_recovery_seen=false;odw_reset(&g_observer_trace);
      rpw_reset(&g_repeat_wave);g_repeat_meta_valid=false;
      pe_reset(&g_encoder_history,&g_encoder_records);
          memset(&g_encoder_health,0,sizeof(g_encoder_health));
          zh_reset(&g_zero_history);
        }
        continue;
      }
      if(buf[2]==URW_VERSION) {
        const uint32_t observed_ms=millis();
        const bool fresh_off=g_bp_mcsdk_telemetry && !g_pwm_enabled &&
            (g_bp_status&0x22U)==0U && (uint32_t)(observed_ms-g_bp_last_rsp_ms)<300U;
        (void)urw_receive(&g_uart_reject,buf,g_bp_fw_build,fresh_off,observed_ms);continue;
      }
      if(buf[2]==RPW_VERSION || buf[2]==RPM_VERSION){
        const uint32_t observed_ms=millis();
        const bool fresh_off=g_bp_mcsdk_telemetry&&!g_pwm_enabled&&
          !(g_bp_status&0x22U)&&(uint32_t)(observed_ms-g_bp_last_rsp_ms)<300U;
        if(buf[2]==RPW_VERSION){
          (void)rpw_receive(&g_repeat_wave,buf,g_bp_fw_build,fresh_off,observed_ms);
        }else if(rpm_valid(buf,g_bp_fw_build,fresh_off)){
          memcpy(g_repeat_meta,buf,UV3_FRAME);g_repeat_meta_ms=observed_ms;g_repeat_meta_valid=true;
        }
        continue;
      }

      if (buf[2] == BKW_VERSION) {
        const uint32_t observed_ms=millis();
        const uint32_t observed_age=(uint32_t)(observed_ms-g_bp_last_rsp_ms);
        const bool fresh_off = g_bp_mcsdk_telemetry && !g_pwm_enabled &&
            (g_bp_status & 0x22U) == 0U && observed_age < 300U;
        (void)bkw_receive(&g_bkin_wave,buf,g_bp_fw_build,fresh_off,observed_ms);
        continue;
      }
      if (buf[2] == BW_VERSION) {
        const bool had_rejection=g_break_wire.first_reject.valid;
        const uint32_t observed_ms=millis();
        const uint32_t observed_age=(uint32_t)(observed_ms-g_bp_last_rsp_ms);
        const bool fresh_off = g_bp_mcsdk_telemetry && !g_pwm_enabled &&
            (g_bp_status & 0x22U) == 0U && observed_age < 300U;
        if (!uv3_crc_ok(buf)) {
          (void)bw_note_reject(&g_break_wire,BW_REJECT_FRAME_CRC,buf,g_bp_fw_build,fresh_off,observed_ms);
          if (g_nucleo_rx_bad < 0xFFFFU) ++g_nucleo_rx_bad;
          if (g_nucleo_rx_bad_integrity < 0xFFFFU) ++g_nucleo_rx_bad_integrity;
        } else {
          (void)bw_receive(&g_break_wire,buf,g_bp_fw_build,fresh_off,observed_ms);
        }
        if (!had_rejection && g_break_wire.first_reject.valid) {
          g_break_wire.first_reject.bp_status=g_bp_status;
          g_break_wire.first_reject.pwm_enabled=g_pwm_enabled;
          g_break_wire.first_reject.rsp_age_ms=observed_age;
        }
        continue;
      }
      const bool integrity_ok = buf[0] == 0x55 && buf[1] == 0xAA &&
          buf[2] == BP_VER && uv3_crc_ok(buf);
      if (integrity_ok && g_nucleo_superseded.consume(
              buf[4], micros(), BP_REPLY_TIMEOUT_MS * 1000U)) {
        if (g_nucleo_rx_superseded < 0xFFFFu) g_nucleo_rx_superseded++;
      } else if (g_nucleo_waiting_rsp &&
          nucleo_check_reply(buf, true, g_nucleo_waiting_seq)) {
        if (g_nucleo_rx_good < 0xFFFFu) g_nucleo_rx_good++;
        g_nucleo_last_rx_ms = millis();
        g_link_led_ms = g_nucleo_last_rx_ms;
      } else {
        if (g_nucleo_rx_bad < 0xFFFFu) g_nucleo_rx_bad++;
        if (!integrity_ok) {
          if (g_nucleo_rx_bad_integrity < 0xFFFFu) g_nucleo_rx_bad_integrity++;
        } else if (g_nucleo_rx_bad_sequence < 0xFFFFu) {
          g_nucleo_rx_bad_sequence++;
        }
      }
    }
  }
}
static void nucleo_spi_init() {
  if (!USE_NUCLEO_SPI) {
    return;
  }
  pinMode(NUCLEO_SPI_CS, OUTPUT);
  digitalWrite(NUCLEO_SPI_CS, HIGH);
  if (FORCE_SPI_BITBANG) {
    pinMode(NUCLEO_SPI_SCK, OUTPUT);
    pinMode(NUCLEO_SPI_MOSI, OUTPUT);
    pinMode(NUCLEO_SPI_MISO, INPUT);
    digitalWrite(NUCLEO_SPI_SCK, LOW);
    digitalWrite(NUCLEO_SPI_MOSI, LOW);
    return;
  }
  SPI.begin();
}
static void nucleo_uart_init() {
  if (!USE_EXTERNAL_PWM) {
    return;
  }
  if (USE_NUCLEO_SPI) {
    nucleo_spi_init();
    if (USE_NUCLEO_UART_FALLBACK) {
      NUCLEO_SERIAL.begin(NUCLEO_UART_BAUD);
    }
    return;
  }
  NUCLEO_SERIAL.begin(NUCLEO_UART_BAUD);
  while (NUCLEO_SERIAL.available() > 0) {
    (void)NUCLEO_SERIAL.read();
  }
}
static void nucleo_spi_transfer(const uint8_t *tx, uint8_t *rx, size_t len) {
  if (!USE_NUCLEO_SPI || tx == nullptr || rx == nullptr || len == 0) {
    return;
  }
  if (FORCE_SPI_BITBANG) {
    digitalWrite(NUCLEO_SPI_CS, LOW);
    delayMicroseconds(2);
    for (size_t i = 0; i < len; ++i) {
      uint8_t t = tx[i];
      uint8_t r = 0;
      for (int bit = 7; bit >= 0; --bit) {
        digitalWrite(NUCLEO_SPI_MOSI, (t & (1U << bit)) ? HIGH : LOW);
        digitalWrite(NUCLEO_SPI_SCK, HIGH);
        delayMicroseconds(2);
        if (digitalRead(NUCLEO_SPI_MISO)) {
          r |= (uint8_t)(1U << bit);
        }
        digitalWrite(NUCLEO_SPI_SCK, LOW);
        delayMicroseconds(2);
      }
      rx[i] = r;
    }
    digitalWrite(NUCLEO_SPI_CS, HIGH);
    return;
  }
  SPI.beginTransaction(g_spi_settings);
  digitalWrite(NUCLEO_SPI_CS, LOW);
  delayMicroseconds(2);
  for (size_t i = 0; i < len; ++i) {
    rx[i] = SPI.transfer(tx[i]);
  }
  delayMicroseconds(2);
  digitalWrite(NUCLEO_SPI_CS, HIGH);
  SPI.endTransaction();
}
static void nucleo_send_pwm(float d_u, float d_v, float d_w, bool enable, bool force) {
  if (!USE_EXTERNAL_PWM) {
    return;
  }
  uint32_t now = millis();
  uint32_t now_us = micros();
  const bool mcsdk_scalar =
      NUCLEO_MCSDK_ACIM_BACKEND && enable && !g_estop_latched && !g_io_test_mode;
  const bool local_scalar = mcsdk_scalar ||
      (enable && !g_estop_latched && !g_diag_pwm && !g_duty_mode &&
       g_mode == MODE_VF && g_state == STATE_VF_RUN);
  // When outputs are off we throttle updates to a heartbeat rate,
  // but if a CLEAR is pending we keep sending until it is acknowledged.
  if (!force && !enable && !g_clear_fault_req && (uint32_t)(now - g_nucleo_last_send_ms) < NUCLEO_HEARTBEAT_MS) {
    return;
  }
  if (!force && !g_estop_latched && USE_NUCLEO_UART_FALLBACK) {
    nucleo_uart_poll();
    if (g_nucleo_waiting_rsp) {
      if ((uint32_t)(now_us - g_nucleo_last_send_us) < NUCLEO_RUN_REPLY_GUARD_US) {
        return;
      }
      // Still the current request until an actual replacement is transmitted.
      // The50ms cadence may return below; an8ms-old reply remains correlated.
    }
  }
  const uint32_t min_send_us = local_scalar ? NUCLEO_SCALAR_MIN_SEND_US : NUCLEO_RUN_MIN_SEND_US;
  if (!force && (enable || g_clear_fault_req) &&
      (uint32_t)(now_us - g_nucleo_last_send_us) < min_send_us) {
    return;
  }
  uint8_t pkt[BP_FRAME_LEN] = {0};
  uint8_t seq = g_nucleo_seq++;
  bool enable_eff = enable;
  bool estop_eff = g_estop_latched;
  bool diag_eff = g_diag_pwm;
  bool clear_eff = g_clear_fault_req;
  bool io_test_eff = enable && g_io_test_mode && !g_pwm_enabled;
  uint8_t mode = BP_MODE_OFF;
  uint8_t ext_flags = g_ext_flags;
  if (!BP_PRECHARGE_RELAY_PRESENT) {
    ext_flags &= (uint8_t)(~BP_EXT_PRECHARGE_RELAY);
  }
  uint16_t brake_q15 = g_brake_q15;
  uint16_t fan_q15 = g_fan_q15;
  int16_t bp_id_q15 = 0;
  int16_t bp_iq_q15 = 0;
  uint32_t bp_foc_freq_millihz = 0;
  float du_eff = d_u;
  float dv_eff = d_v;
  float dw_eff = d_w;

  if (NUCLEO_MCSDK_ACIM_BACKEND) {
    // Service outputs belong to separate hardware. They are never tunnelled
    // through the motor-control UART adapter.
    ext_flags = 0;
    brake_q15 = 0;
    fan_q15 = 0;
    io_test_eff = false;
    diag_eff = false;
    // An UNO-side I/O test has no matching MCSDK service endpoint. Keep the
    // drive stopped instead of issuing a legacy mode that Nucleo must reject.
    if (g_io_test_mode || unoq_mcsdk_zero_stop(true, g_freq_cmd)) {
      enable_eff = false;
    }
  }

  // For CLEAR we must send a "safe" frame: MODE OFF + ENABLE=0 + ESTOP=0
  // (see the motor-controller can_clear_fault()).
  if (clear_eff) {
    enable_eff = false;
    estop_eff = false;
    diag_eff = false;
    mode = BP_MODE_OFF;
    ext_flags = 0;
    brake_q15 = 0;
    du_eff = 0.0f;
    dv_eff = 0.0f;
    dw_eff = 0.0f;
  } else if (io_test_eff && !estop_eff) {
    // The motor controller applies service outputs in its MODE_OFF/ENABLE=0 path.
    // Keeping this frame disabled prevents any PWM mode from being entered.
    enable_eff = false;
    diag_eff = false;
    mode = BP_MODE_OFF;
    ext_flags &= (uint8_t)(~BP_EXT_BRAKE_PWM);
    brake_q15 = 0;
    du_eff = 0.0f;
    dv_eff = 0.0f;
    dw_eff = 0.0f;
  } else if (enable_eff && !estop_eff) {
    if (mcsdk_scalar) {
      mode = ma_wire_mode(g_ma_algorithm);
    } else {
      const bool foc_backend_allowed =
          g_bp_foc_backend &&
          !diag_eff &&
          !g_duty_mode &&
          (g_mode == MODE_FOC || g_mode == MODE_MIC) &&
          (g_state == STATE_FOC_ALIGN || g_state == STATE_FOC_RUN);
      if (foc_backend_allowed) {
        mode = BP_MODE_FOC;
        bp_id_q15 = bp_foc_current_q15(g_id_ref);
        bp_iq_q15 = bp_foc_current_q15(g_iq_ref);
        bp_foc_freq_millihz = bp_freq_millihz(g_freq_ref);
      } else if (local_scalar) {
        mode = BP_MODE_SCALAR;
      } else {
        mode = diag_eff ? BP_MODE_DIAG : BP_MODE_DUTY;
      }
    }
  }

  uint8_t flags = 0;
  if (enable_eff) flags |= BP_FLAG_ENABLE;
  if (estop_eff) flags |= BP_FLAG_ESTOP;
  if (clear_eff) flags |= BP_FLAG_CLEAR_FAULT;
  if (diag_eff) flags |= BP_FLAG_DIAG_PWM;

  uint16_t du_q15 = q15_unit(du_eff);
  uint16_t dv_q15 = q15_unit(dv_eff);
  uint16_t dw_q15 = q15_unit(dw_eff);

  pkt[0] = 0xAA;
  pkt[1] = 0x55;
  pkt[2] = BP_VER;
  pkt[3] = flags;
  pkt[4] = mode;
  pkt[5] = seq;
  if (mode == BP_MODE_FOC) {
    pkt[6] = (uint8_t)((uint16_t)bp_id_q15 & 0xFF);
    pkt[7] = (uint8_t)(((uint16_t)bp_id_q15 >> 8) & 0xFF);
    pkt[8] = (uint8_t)((uint16_t)bp_iq_q15 & 0xFF);
    pkt[9] = (uint8_t)(((uint16_t)bp_iq_q15 >> 8) & 0xFF);
    pkt[10] = (uint8_t)(bp_foc_freq_millihz & 0xFF);
    pkt[11] = (uint8_t)((bp_foc_freq_millihz >> 8) & 0xFF);
    pkt[12] = (uint8_t)((bp_foc_freq_millihz >> 16) & 0xFF);
    pkt[13] = (uint8_t)((bp_foc_freq_millihz >> 24) & 0xFF);
  } else if (mode == BP_MODE_SCALAR || mode==6U || mode==7U || mode==9U) {
    uint32_t scalar_freq_millihz = bp_freq_millihz(
        unoq_scalar_wire_frequency(mcsdk_scalar, g_freq_cmd, g_freq_ref));
    // MCSDK owns V/f voltage too; its receiver ignores this legacy field.
    const uint16_t scalar_vmag_q15 = mcsdk_scalar ? 0U : bp_scalar_vmag_q15();
    pkt[6] = (uint8_t)(scalar_freq_millihz & 0xFF);
    pkt[7] = (uint8_t)((scalar_freq_millihz >> 8) & 0xFF);
    pkt[8] = (uint8_t)((scalar_freq_millihz >> 16) & 0xFF);
    pkt[9] = (uint8_t)((scalar_freq_millihz >> 24) & 0xFF);
    pkt[10] = (uint8_t)(scalar_vmag_q15 & 0xFF);
    pkt[11] = (uint8_t)((scalar_vmag_q15 >> 8) & 0xFF);
    pkt[12] = 0;
    pkt[13] = 0;
  } else {
    pkt[6] = (uint8_t)(du_q15 & 0xFF);
    pkt[7] = (uint8_t)((du_q15 >> 8) & 0xFF);
    pkt[8] = (uint8_t)(dv_q15 & 0xFF);
    pkt[9] = (uint8_t)((dv_q15 >> 8) & 0xFF);
    pkt[10] = (uint8_t)(dw_q15 & 0xFF);
    pkt[11] = (uint8_t)((dw_q15 >> 8) & 0xFF);
    pkt[12] = 0;
    pkt[13] = 0;
  }
  if (mcsdk_scalar && enable_eff && !clear_eff && g_manual_scalar_mode) {
    const uint16_t rate = g_manual_decreasing ? g_manual_decel_centi : g_manual_accel_centi;
    pkt[10] = (uint8_t)rate;
    pkt[11] = (uint8_t)(rate >> 8);
    pkt[12] = g_manual_coast_down ? MSC_TAG_COAST : MSC_TAG_RAMP;
    pkt[13] = MSC_TAG_END;
  }
  if (mcsdk_scalar && flags == BP_FLAG_ENABLE && (mode == 3U || mode == 6U))
    xp_put(pkt+10, g_capture_cookie);
  pkt[14] = ext_flags;
  pkt[15] = (uint8_t)(brake_q15 & 0xFF);
  pkt[16] = (uint8_t)((brake_q15 >> 8) & 0xFF);
  pkt[BP_CMD_FAN_DUTY_LO] = (uint8_t)(fan_q15 & 0xFF);
  pkt[BP_CMD_FAN_DUTY_HI] = (uint8_t)((fan_q15 >> 8) & 0xFF);
  // A read-only LSO page may travel with E-stop asserted. Never clear its flag.
  const bool stopped_page = ((g_ma_op == 7 && g_ma_value <= 291U) || g_ma_op == 8) && g_ma_index == 0 && estop_eff &&
                            !enable_eff && !clear_eff && !force && !g_pwm_enabled && g_state == STATE_SAFE;
  if (g_ma_pending && (stopped_page || ma_config_allowed(enable_eff,estop_eff,clear_eff,force,g_state==STATE_SAFE))) {
    ma_config_encode(pkt,g_ma_op,g_ma_index,g_ma_value);
    if (stopped_page) { pkt[3] = BP_FLAG_ESTOP; }
    mode = 8;
    g_ma_pending = false;
  }
  uv3_seal(pkt);
  g_bp_cmd_mode = mode;
  if (USE_NUCLEO_SPI) {
    uint8_t rx[BP_FRAME_LEN] = {0};
    nucleo_spi_transfer(pkt, rx, sizeof(pkt));
    if (nucleo_check_reply(rx, false, seq)) {
      if (g_nucleo_rx_good < 0xFFFFu) g_nucleo_rx_good++;
      g_nucleo_last_rx_ms = now;
      g_link_led_ms = now;
    } else {
      if (g_nucleo_rx_bad < 0xFFFFu) g_nucleo_rx_bad++;
    }
  }
  if (USE_NUCLEO_UART_FALLBACK) {
    // Accept only the reply that echoes this command sequence. A delayed or
    // replayed valid frame must not refresh status or acknowledge CLEAR.
    if (g_nucleo_waiting_rsp) {
      g_nucleo_superseded.retire(g_nucleo_waiting_seq, g_nucleo_last_send_us);
    }
    g_nucleo_superseded.forget(seq);
    g_nucleo_waiting_rsp = true;
    g_nucleo_waiting_seq = seq;
    g_nucleo_waiting_clear = clear_eff;
    const uint32_t timing_tx_begin = micros();
    const size_t timing_written = NUCLEO_SERIAL.write(pkt, sizeof(pkt));
    const uint32_t timing_tx_end = micros();
    const unsigned int timing_tx_key = irq_lock();
    g_link_timing.tx(timing_tx_end, timing_tx_end - timing_tx_begin, timing_written,
                     (flags & BP_FLAG_ENABLE) != 0U);
    irq_unlock(timing_tx_key);
    nucleo_uart_poll();
  }
  g_nucleo_last_send_ms = now;
  g_nucleo_last_send_us = now_us;
  g_nucleo_last_tx_ms = now;
}
static void nucleo_send_stop(bool force) {
  nucleo_send_pwm(0.0f, 0.0f, 0.0f, false, force);
}
static void pwm_force_off(bool force_link) {
  if (USE_EXTERNAL_PWM) {
    // The first shutdown frame is forced by hard_stop(). Repeated SAFE/ESTOP
    // control ticks use the normal heartbeat limiter to avoid UART flooding.
    nucleo_send_stop(force_link);
    g_pwm_outputs_active = false;
    g_pwm_forced_gpio = false;
    return;
  }
  analogWrite(PWM_UH_PIN, 0);
  analogWrite(PWM_UL_PIN, PWM_LOW_INVERTED ? PWM_FULL : 0);
  analogWrite(PWM_VH_PIN, 0);
  analogWrite(PWM_VL_PIN, PWM_LOW_INVERTED ? PWM_FULL : 0);
  analogWrite(PWM_WH_PIN, 0);
  analogWrite(PWM_WL_PIN, PWM_LOW_INVERTED ? PWM_FULL : 0);
  g_pwm_outputs_active = false;
  g_pwm_forced_gpio = false;
}
static void brake_set(bool on) {
  if (NUCLEO_MCSDK_ACIM_BACKEND) {
    pinMode(BRAKE_PIN, INPUT);
    g_brake_on = false;
    return;
  }
  g_brake_on = on;
  if (BRAKE_ACTIVE_HIGH) {
    digitalWrite(BRAKE_PIN, on ? HIGH : LOW);
  } else {
    digitalWrite(BRAKE_PIN, on ? LOW : HIGH);
  }
}
static void pwm_restore() {
  if (USE_EXTERNAL_PWM) {
    return;
  }
  if (!g_pwm_forced_gpio) {
    return;
  }
  analogWrite(PWM_UH_PIN, 0);
  analogWrite(PWM_UL_PIN, PWM_LOW_INVERTED ? PWM_FULL : 0);
  analogWrite(PWM_VH_PIN, 0);
  analogWrite(PWM_VL_PIN, PWM_LOW_INVERTED ? PWM_FULL : 0);
  analogWrite(PWM_WH_PIN, 0);
  analogWrite(PWM_WL_PIN, PWM_LOW_INVERTED ? PWM_FULL : 0);
  g_pwm_forced_gpio = false;
}
static void pwm_write_phase(uint8_t pin_hi, uint8_t pin_lo, float duty) {
  float hi_on = clampf(duty, 0.0f, 1.0f);
  float hi_pwm = hi_on;
  if (PWM_THREE_PWM_MODE) {
    // High-side PWM only; low-side forced off for safety.
    analogWrite(pin_hi, duty_u8(hi_pwm));
    analogWrite(pin_lo, PWM_LOW_INVERTED ? PWM_FULL : 0);
    return;
  }
  float lo_on = 1.0f - hi_on;
  hi_on = clampf(hi_on - PWM_DEADTIME_DUTY, 0.0f, 1.0f);
  lo_on = clampf(lo_on - PWM_DEADTIME_DUTY, 0.0f, 1.0f);
  hi_pwm = hi_on;
  float lo_pwm = PWM_LOW_INVERTED ? (1.0f - lo_on) : lo_on;
  analogWrite(pin_hi, duty_u8(hi_pwm));
  analogWrite(pin_lo, duty_u8(lo_pwm));
}
static void pwm_write(float d_u, float d_v, float d_w) {
  if (!g_pwm_enabled) {
    if (g_pwm_outputs_active) {
      pwm_force_off();
    }
    // Keep SPI heartbeat even when outputs are disabled.
    if (USE_EXTERNAL_PWM) {
      nucleo_send_pwm(0.0f, 0.0f, 0.0f, g_io_test_mode);
    }
    return;
  }
  if (g_duty_mode || g_diag_pwm) {
    d_u = g_duty_u;
    d_v = g_duty_v;
    d_w = g_duty_w;
  }
  if (USE_EXTERNAL_PWM) {
    g_pwm_outputs_active = true;
    nucleo_send_pwm(d_u, d_v, d_w, true);
    return;
  }
  pwm_restore();
  g_pwm_outputs_active = true;
  d_u = clampf(d_u, 0.0f, 1.0f);
  d_v = clampf(d_v, 0.0f, 1.0f);
  d_w = clampf(d_w, 0.0f, 1.0f);
  pwm_write_phase(PWM_UH_PIN, PWM_UL_PIN, d_u);
  pwm_write_phase(PWM_VH_PIN, PWM_VL_PIN, d_v);
  pwm_write_phase(PWM_WH_PIN, PWM_WL_PIN, d_w);
}
static void hard_stop(bool clear_cmd, bool force_link) {
  if(ma_config_cancel(clear_cmd,force_link,g_pwm_enabled,g_start_req,g_state==STATE_SAFE)){g_ma_pending=false;g_id_execute_crc=0;g_id_running_crc=0;} // Explicit STOP outranks configuration.
  const bool outputs_were_active = g_pwm_enabled || g_pwm_outputs_active || g_state != STATE_SAFE;
  if(outputs_were_active && g_timed_run.active){
    g_stop_evidence.capture(g_stop_origin,millis(),g_timed_run.id,g_fault,g_estop_latched,
      g_bp_status,g_bp_fault_code,g_bp_last_rsp_ms,g_nucleo_last_tx_ms,g_nucleo_waiting_rsp,
      g_nucleo_waiting_seq,g_nucleo_rx_superseded);
  }
  g_stop_origin=0;
  g_timed_run.finish(millis(),TimedRun::STOP);
  g_io_test_mode = false;
  g_pwm_enabled = false;
  g_state = STATE_SAFE;
  g_stop_requested = false;
  g_start_req = false;
  g_stop_req = false;
  g_run_limit_ms = 0;
  g_run_deadline_ms = 0;
  g_mode_switch_pending = false;
  g_restart_after_mode_switch = false;
  g_align_ticks = 0;
  g_freq_ref = 0.0f;
  g_omega_ref = 0.0f;
  g_id_ref = 0.0f;
  g_iq_ref = 0.0f;
  g_id_target = 0.0f;
  g_iq_target = 0.0f;
  g_theta = 0.0f;
  mic_diag_reset();
  g_last_vd = 0.0f;
  g_last_vq = 0.0f;
  if (clear_cmd) {
    g_freq_cmd = 0.0f;
  }
  // Every stop path must release service outputs. This also covers run-limit,
  // link-loss and ESTOP shutdowns when no HMI request can follow.
  g_ext_flags &= (uint8_t)(~(BP_EXT_RESERVED_0 | BP_EXT_PFC | BP_EXT_BRAKE_PWM | BP_EXT_PRECHARGE_RELAY));
  g_brake_q15 = 0;
  pwm_force_off(force_link || outputs_were_active);
}

static bool manual_set_frequency(float f) {
  if (!msc_finite(f) || f < 0.0f || f > AIR56B2_MAX_ELECTRICAL_FREQ_HZ) return false;
  // A coast retarget is a STOP, never an automatic restart into a spinning rotor.
  if (g_pwm_enabled && g_manual_scalar_mode && g_manual_coast_down && f < g_freq_cmd) {
    ext_brake_set(0.0f);
    hard_stop(false);
  }
  g_freq_cmd=f;
  g_manual_decreasing=g_pwm_enabled && f < (g_manual_reference_valid ? g_manual_reference_hz : g_freq_ref);
  if (f > 0.1f) g_last_nonzero_freq=f;
  return true;
}
static bool manual_command(const char *cmd) {
  if (starts_ci(cmd,"LSO SAVED ")) {
    unsigned long receipt; char tail;
    if (g_state != STATE_SAFE || g_pwm_enabled || g_start_req || g_ma_pending ||
        strlen(cmd+10) != 8 || sscanf(cmd+10,"%8lx%c",&receipt,&tail) != 1 ||
        !receipt || !g_lso_page_valid || g_lso_page_index != 290 ||
        xp_u32(g_lso_page+7) != 0x314B4341U || xp_u32(g_lso_page+31) != receipt) return false;
    g_ma_op = 8; g_ma_index = 0; g_ma_value = receipt; g_ma_pending = true;
    return true;
  }
  if (starts_ci(cmd,"LSO PAGE ")) {
    unsigned page; char extra;
    if (g_pwm_enabled || g_start_req || g_state!=STATE_SAFE || g_ma_pending ||
        sscanf(cmd+9,"%u %c",&page,&extra)!=1 || page>291U) return false;
    g_lso_page_index = (uint16_t)page;
    g_lso_page_valid = false;
    g_ma_op = 7; g_ma_index = 0; g_ma_value = page; g_ma_pending = true;
    return true;
  }
  if(starts_ci(cmd,"NOISE PAGE ")){
    unsigned page;char extra;
    if(g_pwm_enabled||g_start_req||g_state!=STATE_SAFE||!g_idle_noise.complete||
      sscanf(cmd+11,"%u %c",&page,&extra)!=1||page>=17)return false;
    g_noise_view_page=(uint8_t)page;return true;
  }
  if(starts_ci(cmd,"IDENT ")){
    if(g_pwm_enabled||g_start_req||g_state!=STATE_SAFE)return false;
    unsigned index=0;unsigned long raw=0;char extra;
    if(sscanf(cmd+6,"PAGE %u %c",&index,&extra)==1){
      if(index>=13)return false;g_id_view_page=(uint8_t)index;return true;
    }
    if(g_ma_pending)return false;
    if(sscanf(cmd+6,"SET %u %lx %c",&index,&raw,&extra)==2){
      if(index>=15)return false;g_ma_op=4;g_ma_index=(uint8_t)index;g_ma_value=(uint32_t)raw;g_ma_pending=true;return true;
    }
    if(sscanf(cmd+6,"COMMIT %lx %c",&raw,&extra)==1){
      g_ma_op=5;g_ma_index=0;g_ma_value=(uint32_t)raw;g_ma_pending=true;g_id_execute_crc=0;return true;
    }
    if(sscanf(cmd+6,"ACK %lx %c",&raw,&extra)==1){
      g_ma_op=6;g_ma_index=0;g_ma_value=(uint32_t)raw;g_ma_pending=true;g_id_execute_crc=0;return true;
    }
    if(sscanf(cmd+6,"EXECUTE %lx %c",&raw,&extra)==1){
      if(!g_id_meta.seen||!(g_id_meta.flags&1U)||(g_id_meta.flags&14U)||
         (uint32_t)(millis()-g_id_meta.seen_ms)>1500U||raw!=g_id_meta.config_crc)return false;
      g_id_execute_crc=(uint32_t)raw;return true;
    }
    return false;
  }

  if(starts_ci(cmd,"SET ALGORITHM ")){
    if(g_pwm_enabled||g_start_req||g_state!=STATE_SAFE||g_ma_pending)return false;
    const char*p=cmd+14;unsigned algo=icmp(p,"VF")?1:icmp(p,"FOC")?2:icmp(p,"ADAPTIVE_PWM")?3:icmp(p,"IDENT")?4:0;
    if(algo!=1&&algo!=2)return false;
    g_ma_algorithm=(uint8_t)algo;g_ma_op=3;g_ma_index=(uint8_t)algo;g_ma_value=0;g_ma_pending=true;
    return true;
  }
  if(starts_ci(cmd,"MODEL ")){
    if(g_pwm_enabled||g_start_req||g_state!=STATE_SAFE||g_ma_pending)return false;
    unsigned op=0,index=0;unsigned long raw=0;char tail;
    if(sscanf(cmd+6,"%u %u %lx %c",&op,&index,&raw,&tail)!=3||op<1||op>2||(op==1?index>12:(index>7&&index!=128)))return false;
    g_ma_op=(uint8_t)op;g_ma_index=(uint8_t)index;g_ma_value=(uint32_t)raw;g_ma_pending=true;return true;
  }

  if (icmp(cmd,"CONTROL HEARTBEAT")) {
    g_manual_operator_ms=millis();g_manual_operator_seen=true;return true;
  }
  if (starts_ci(cmd,"SET RUNMODE")) {
    if (g_pwm_enabled || g_start_req || g_state != STATE_SAFE) return false;
    const char *p=cmd+11;while (*p==' ') ++p;
    if (icmp(p,"MANUAL")) g_manual_scalar_mode=true;
    else if (icmp(p,"BOUNDED")) g_manual_scalar_mode=false;
    else return false;
    g_run_limit_ms=0;g_run_deadline_ms=0;return true;
  }
  if (starts_ci(cmd,"SET DOWNMODE")) {
    if (g_pwm_enabled || g_start_req) return false;
    const char *p=cmd+12;while (*p==' ') ++p;
    if (icmp(p,"COAST")) g_manual_coast_down=true;
    else if (icmp(p,"RAMP")) g_manual_coast_down=false;
    else return false;
    return true;
  }
  const bool accel=starts_ci(cmd,"SET ACCEL");
  if (accel || starts_ci(cmd,"SET DECEL")) {
    float value=0;
    if (!parse_single_float_arg(cmd+9,&value) || !msc_finite(value) || value<0.1f || value>(accel ? 50.0f : 5.0f)) return false;
    const uint16_t rate=(uint16_t)(value*100.0f+0.5f);
    if (!msc_rate_valid(rate)) return false;
    if (accel) g_manual_accel_centi=rate;else g_manual_decel_centi=rate;
    return true;
  }
  return false;
}

static void request_normal_stop() {
  if(!g_stop_origin)g_stop_origin=StopEvidence::NORMAL_REQUEST;
  ext_brake_set(0.0f);
  hard_stop(true);
}
static uint8_t pwm_level(bool on, bool inverted) {
  if (inverted) {
    return on ? 0 : PWM_MAX;
  }
  return on ? PWM_MAX : 0;
}
static void svm(float v_alpha, float v_beta, float vdc, float *d_a, float *d_b, float *d_c) {
  float v_a = v_alpha;
  float v_b = (-0.5f * v_alpha) + (0.8660254f * v_beta);
  float v_c = (-0.5f * v_alpha) - (0.8660254f * v_beta);
  float v_max = v_a;
  if (v_b > v_max) v_max = v_b;
  if (v_c > v_max) v_max = v_c;
  float v_min = v_a;
  if (v_b < v_min) v_min = v_b;
  if (v_c < v_min) v_min = v_c;
  float v_offset = -0.5f * (v_max + v_min);
  v_a += v_offset;
  v_b += v_offset;
  v_c += v_offset;
  float inv_vdc = (vdc > 0.1f) ? (1.0f / vdc) : 0.0f;
  *d_a = 0.5f + (v_a * inv_vdc);
  *d_b = 0.5f + (v_b * inv_vdc);
  *d_c = 0.5f + (v_c * inv_vdc);
  float duty_min = DUTY_MIN;
  float duty_max = DUTY_MAX;
  if (g_stop_requested) {
    duty_min = 0.0f;
    duty_max = 1.0f;
  }
  *d_a = clampf(*d_a, duty_min, duty_max);
  *d_b = clampf(*d_b, duty_min, duty_max);
  *d_c = clampf(*d_c, duty_min, duty_max);
}
static void apply_mode_if_safe() {
  if (g_mode_change_pending && g_state == STATE_SAFE) {
    g_mode = g_mode_pending;
    g_mode_change_pending = false;
  }
}
static void cancel_mode_switch() {
  g_mode_pending = g_mode;
  g_mode_change_pending = false;
  g_mode_switch_pending = false;
  g_mode_switch_deadline_ms = 0;
  g_restart_after_mode_switch = false;
}
static void set_run_limit(float seconds) {
  if (seconds <= 0.0f) {
    if (g_pwm_enabled && START_REQUIRE_RUN_LIMIT && !g_manual_scalar_mode) request_normal_stop();
    g_run_limit_ms = 0;
    g_run_deadline_ms = 0;
    return;
  }
  seconds = clampf(seconds, 0.1f, 600.0f);
  g_run_limit_ms = (uint32_t)(seconds * 1000.0f + 0.5f);
  if (g_pwm_enabled) {
    g_run_deadline_ms = unoq_bounded_run_deadline(millis(), g_run_limit_ms,
        g_run_deadline_ms, START_REQUIRE_RUN_LIMIT);
    g_timed_run.limit_ms=uint32_t(g_run_deadline_ms-g_timed_run.start_ms);
  }
}
static bool should_restart_after_mode_switch() {
  return g_pwm_enabled && !g_stop_req && !g_stop_requested && !g_estop_latched;
}
static void request_mode(ControlMode next_mode, bool duty_mode, bool diag_pwm) {
  if (NUCLEO_MCSDK_ACIM_BACKEND) {
    // This target is V/F only. Never label a scalar MCSDK run as FOC or MIC.
    next_mode = MODE_VF;
    duty_mode = false;
    diag_pwm = false;
    g_bp_foc_backend = false;
  }
  bool same_mode = (g_mode == next_mode);
  bool same_flags = (g_duty_mode == duty_mode && g_diag_pwm == diag_pwm);
  g_duty_mode = duty_mode;
  g_diag_pwm = diag_pwm;
  if (g_state == STATE_SAFE) {
    cancel_mode_switch();
    g_mode = next_mode;
    return;
  }
  if (same_mode && same_flags) {
    cancel_mode_switch();
    return;
  }
  schedule_mode_switch(next_mode, should_restart_after_mode_switch());
}
static void schedule_mode_switch(ControlMode next_mode, bool restart_after_switch) {
  g_mode_pending = next_mode;
  g_mode_change_pending = true;
  g_mode_switch_pending = true;
  g_restart_after_mode_switch = restart_after_switch;
  g_mode_switch_deadline_ms = 0;
  g_run_limit_ms = 0;
  g_run_deadline_ms = 0;
  g_stop_requested = false;
  g_start_req = false;
  g_stop_req = false;
  g_pwm_enabled = false;
  g_state = STATE_SAFE;
  g_freq_ref = 0.0f;
  g_iq_ref = 0.0f;
  g_id_ref = 0.0f;
  g_theta = 0.0f;
  g_omega_ref = 0.0f;
  mic_diag_reset();
  pwm_force_off();
  apply_mode_if_safe();
}
static float read_vdc() {
  // Never block the UART owner on an unrelated local ADC. Age gates still apply.
  if (NUCLEO_MCSDK_ACIM_BACKEND) return g_bp_vdc;
  if (USE_EXTERNAL_PWM && g_bp_vbus_ms != 0 &&
      (uint32_t)(millis() - g_bp_vbus_ms) <= BP_VBUS_STALE_MS) {
    return g_bp_vdc;
  }
  uint16_t raw = analogRead(ADC_VDC_PIN);
  float vdc = ((float)raw * VDC_ADC_VREF * VDC_ADC_DIVIDER) / 4095.0f;
  if (vdc < VDC_ADC_MIN_V || vdc > VDC_ADC_MAX_V) {
    return g_vdc;
  }
  return vdc;
}
// ----------------------- Control loop -----------------------
static bool manual_watchdog_tick() {
  // Independent of Linux/HMI lifetime and of the continuously running UART sender.
  if (g_pwm_enabled && g_manual_scalar_mode &&
      !msc_operator_alive(millis(), g_manual_operator_seen, g_manual_operator_ms)) {
    request_estop_stop();
    return true;
  }
  return false;
}
static void control_step() {
  if (manual_watchdog_tick()) return;
  if(g_ma_algorithm==4&&g_pwm_enabled&&g_id_meta.seen&&(uint32_t)(millis()-g_id_meta.seen_ms)<1500U&&
     (g_id_meta.flags&8U)&&g_id_meta.config_crc==g_id_running_crc){request_normal_stop();return;}
  if (!NUCLEO_MCSDK_ACIM_BACKEND) {
  // ADC offsets calibration in SAFE
  if (!g_offset_ready && g_state == STATE_SAFE && !g_pwm_enabled) {
    float ra = (float)analogRead(ADC_IA_PIN);
    float rb = (float)analogRead(ADC_IB_PIN);
    float rc = (float)analogRead(ADC_IC_PIN);
    g_offset_acc_a += ra;
    g_offset_acc_b += rb;
    g_offset_acc_c += rc;
    g_offset_count++;
    if (g_offset_count >= OFFSET_CAL_SAMPLES) {
      g_offset_a = g_offset_acc_a / (float)g_offset_count;
      g_offset_b = g_offset_acc_b / (float)g_offset_count;
      g_offset_c = g_offset_acc_c / (float)g_offset_count;
      g_offset_ready = true;
    }
  }
  float ia = ((float)analogRead(ADC_IA_PIN) - g_offset_a) * CURRENT_GAIN_A_PER_LSB;
  float ib = ((float)analogRead(ADC_IB_PIN) - g_offset_b) * CURRENT_GAIN_A_PER_LSB;
  float ic = 0.0f;
  if (USE_IC_SENSOR) {
    ic = ((float)analogRead(ADC_IC_PIN) - g_offset_c) * CURRENT_GAIN_A_PER_LSB;
  } else {
    ic = -ia - ib;
  }
  g_last_ia = ia;
  g_last_ib = ib;
  g_last_ic = ic;
  g_last_i_rms = sqrtf((ia * ia + ib * ib + ic * ic) / 3.0f);
  } else {
    // No local current acquisition: MCSDK owns current control/protection.
    g_last_ia = g_last_ib = g_last_ic = g_last_i_rms = 0.0f;
  }
  const float ia = g_last_ia, ib = g_last_ib, ic = g_last_ic;
  if (unoq_local_current_trip(NUCLEO_MCSDK_ACIM_BACKEND, g_offset_ready,
                             g_pwm_enabled, ia, ib, ic, CURRENT_LIMIT_A)) {
      g_fault = 1;
      hard_stop(false);
      ext_brake_set(0.0f);
      pwm_write(0, 0, 0);
      return;
  }
  if (g_estop_latched) {
    brake_set(false);
    hard_stop(false);
    ext_brake_set(0.0f);
    estop_auto_clear_tick();
    pwm_write(0, 0, 0);
    return;
  }
  uint32_t now_ms = millis();
  if (bp_fault_or_timeout(now_ms)) {
    g_stop_origin=StopEvidence::PEER_GUARD;
    g_fault = (g_bp_fault_code != 0) ? g_bp_fault_code : 3;
    brake_set(false);
    hard_stop(false);
    ext_brake_set(0.0f);
    pwm_write(0, 0, 0);
    return;
  }
  if (g_pwm_enabled && g_run_deadline_ms != 0U && (int32_t)(now_ms - g_run_deadline_ms) >= 0) {
    // A finite run completing is normal STOP; genuine ESTOP/SD/UART paths above remain.
    g_stop_origin=StopEvidence::LIMIT;
    g_timed_run.finish(now_ms,TimedRun::LIMIT);
    request_normal_stop();
    return;
  }
  if (g_toggle_req) {
    g_toggle_req = false;
    if (g_state == STATE_SAFE) {
      const char *start_err = start_precheck(now_ms);
      if (start_err == nullptr) {
        g_start_req = true;
      } else {
        bridge_notify_line(String("ERR START ") + start_err);
      }
    } else {
      g_stop_req = true;
    }
  }
  if (g_stop_req) {
    request_normal_stop();
    return;
  }
  // Auto-stop if target frequency is zero while PWM is enabled
  if (g_pwm_enabled && g_freq_cmd < 0.1f && !g_duty_mode && !g_diag_pwm) {
    if (unoq_mcsdk_zero_stop(NUCLEO_MCSDK_ACIM_BACKEND, g_freq_cmd)) {
      request_normal_stop();
      return;
    }
    g_stop_requested = true;
  }
  if (g_start_req) {
    g_start_req = false;
    const char *start_err = start_precheck(now_ms);
    if (start_err == nullptr) {
      g_manual_decreasing=false;
      g_id_running_crc=g_id_execute_crc;g_id_execute_crc=0;
      brake_set(true);
      g_stop_requested = false;
      g_freq_ref = 0.0f;
      g_theta = 0.0f;
      g_io_test_mode = false;
      g_pwm_enabled = true;
      const uint32_t run_begin_ms=millis();
      g_run_deadline_ms = (g_run_limit_ms > 0U) ?
          unoq_bounded_run_deadline(run_begin_ms, g_run_limit_ms, 0U, START_REQUIRE_RUN_LIMIT) : 0U;
      g_timed_run.start(run_begin_ms,g_run_limit_ms);
      if (g_mode == MODE_VF) {
        g_state = STATE_VF_RUN;
      } else {
        g_state = STATE_FOC_ALIGN;
        g_align_ticks = (uint32_t)((ALIGN_TIME_MS * CONTROL_HZ) / 1000.0f);
        g_id_target = ALIGN_ID_REF_A;
        g_iq_target = 0.0f;
        g_id_ref = 0.0f;
        g_iq_ref = 0.0f;
      }
    } else {
      bridge_notify_line(String("ERR START ") + start_err);
    }
  }
  apply_mode_if_safe();
  if (g_state == STATE_SAFE && !g_pwm_enabled) {
    if (g_stop_requested) {
      brake_set(true);
    }
    if (g_pwm_outputs_active) {
      pwm_force_off(false);
    }
    if (g_mode_switch_pending) {
      if (g_mode_switch_deadline_ms == 0) {
        g_mode_switch_deadline_ms = now_ms + MODE_SWITCH_DEADTIME_MS;
      }
      if ((int32_t)(now_ms - g_mode_switch_deadline_ms) >= 0) {
        g_mode_switch_pending = false;
        g_mode_switch_deadline_ms = 0;
        if (g_restart_after_mode_switch && !g_estop_latched) {
          if (g_freq_cmd < 0.1f && g_last_nonzero_freq > 0.1f) {
            g_freq_cmd = g_last_nonzero_freq;
          }
          const char *start_err = start_precheck(now_ms);
          if (start_err == nullptr) {
            g_start_req = true;
          } else {
            bridge_notify_line(String("ERR START ") + start_err);
          }
        }
        g_restart_after_mode_switch = false;
      }
    }
    g_freq_ref = 0.0f;
    g_omega_ref = 0.0f;
    g_id_ref = 0.0f;
    g_iq_ref = 0.0f;
    mic_diag_reset();
    g_last_vd = 0.0f;
    g_last_vq = 0.0f;
    return;
  }
  float i_alpha = ia;
  float i_beta = (ia + (2.0f * ib)) * INV_SQRT3;
  float sin_t = sinf(g_theta);
  float cos_t = cosf(g_theta);
  float id = (i_alpha * cos_t) + (i_beta * sin_t);
  float iq = (-i_alpha * sin_t) + (i_beta * cos_t);
  g_last_id = id;
  g_last_iq = iq;
  float vd = 0.0f;
  float vq = 0.0f;
  float v_alpha = 0.0f;
  float v_beta = 0.0f;
  if (g_state == STATE_FOC_ALIGN) {
    mic_diag_reset();
    if (g_align_ticks > 0) g_align_ticks--;
    if (g_align_ticks == 0) {
      g_state = STATE_FOC_RUN;
      g_id_target = RUN_ID_REF_A;
      g_iq_target = RUN_IQ_REF_A;
    }
    g_theta = 0.0f;
    g_omega_ref = 0.0f;
    g_id_ref = ramp_toward(g_id_ref, g_id_target, IQ_RAMP_STEP);
    g_iq_ref = 0.0f;
    vd = pi_run(&g_pi_id, g_id_ref - id, CONTROL_DT);
    vq = pi_run(&g_pi_iq, g_iq_ref - iq, CONTROL_DT);
    float v_mag = sqrtf(vd * vd + vq * vq);
    if (v_mag > g_v_limit && v_mag > 0.0f) {
      float scale = g_v_limit / v_mag;
      vd *= scale;
      vq *= scale;
    }
    v_alpha = (vd * cos_t) - (vq * sin_t);
    v_beta = (vd * sin_t) + (vq * cos_t);
  } else if (g_state == STATE_FOC_RUN) {
    g_freq_ref = ramp_toward(g_freq_ref, g_freq_cmd,
        g_manual_scalar_mode ? ((g_freq_cmd >= g_freq_ref ? g_manual_accel_centi : g_manual_decel_centi)*0.01f*CONTROL_DT) : FREQ_RAMP_STEP);
    g_omega_ref = CTRL_TWO_PI * g_freq_ref;
    if (g_stop_requested) {
      mic_diag_reset();
      g_id_target = 0.0f;
      g_iq_target = 0.0f;
    } else if (g_mode == MODE_MIC) {
      float load_pu = fabsf(g_last_iq) / (MIC_IQ_NOM_A > 1e-6f ? MIC_IQ_NOM_A : 1.0f);
      if (load_pu > 1.0f) load_pu = 1.0f;
      uint32_t now_ms = millis();
      bool enc_used = false;
      float freq_meas = mic_feedback_elec_hz(now_ms, &enc_used);
      float freq_ref_abs = fabsf(g_freq_ref);
      float freq_ramp_err = fabsf(g_freq_cmd - g_freq_ref);
      float freq_track_err = fabsf(freq_ref_abs - freq_meas);
      float freq_err = (freq_track_err > freq_ramp_err) ? freq_track_err : freq_ramp_err;
      float speed_tol = MIC_FREQ_TOL_HZ;
      float rel_tol = fabsf(g_freq_ref) * MIC_FREQ_TOL_REL;
      if (rel_tol > speed_tol) {
        speed_tol = rel_tol;
      }
      if (enc_used) {
        float slip_tol = MIC_SLIP_GATE_HZ + (fabsf(g_freq_ref) * MIC_SLIP_GATE_REL);
        if (slip_tol > speed_tol) {
          speed_tol = slip_tol;
        }
      }
      int16_t speed_err_q10 = (int16_t)(freq_err * 1024.0f);
      int16_t speed_tol_q10 = (int16_t)(speed_tol * 1024.0f);
      int16_t id_ref_cmd_q10 = (int16_t)unoq_motor1_id_ref_query(g_omega_ref, load_pu);
      int16_t id_ref_base_q10 = (int16_t)(RUN_ID_REF_A * 1024.0f);
      uint16_t status = (uint16_t)g_fault;
      uint16_t link_flags = mic_link_flags(now_ms);
      unoq_gate_result_t gate = unoq_apply_gates(
          speed_err_q10,
          speed_tol_q10,
          status,
          link_flags,
          id_ref_base_q10,
          id_ref_cmd_q10,
          1u,
          1u);
      g_mic_enc_used = enc_used;
      g_mic_freq_meas_hz = freq_meas;
      g_mic_speed_err_hz = freq_err;
      g_mic_speed_tol_hz = speed_tol;
      g_mic_link_flags = link_flags;
      g_mic_status_flags = status;
      g_mic_gated = gate.gated;
      g_mic_enable_ai = gate.enable_ai;
      int16_t id_ref_target_q10 = gate.id_ref_q10;
      int16_t step_q10 = (int16_t)(MIC_ID_RATE_LIMIT_A_PER_S * CONTROL_DT * 1024.0f);
      if (step_q10 < 1) step_q10 = 1;
      g_mic_id_ref_q10 = unoq_rate_limit(g_mic_id_ref_q10, id_ref_target_q10, step_q10);
      float id_ref_cmd = (float)g_mic_id_ref_q10 / 1024.0f;
      id_ref_cmd = clampf(id_ref_cmd, MIC_ID_MIN_A, MIC_ID_MAX_A);
      g_mic_id_ref = id_ref_cmd;
      g_mic_active = (gate.enable_ai != 0u) && (gate.gated == 0u) && (fabsf(g_freq_ref) >= MIC_FREQ_MIN_HZ);
      g_id_target = id_ref_cmd;
      g_iq_target = RUN_IQ_REF_A;
    } else {
      mic_diag_reset();
      g_id_target = RUN_ID_REF_A;
      g_iq_target = RUN_IQ_REF_A;
    }
    g_id_ref = ramp_toward(g_id_ref, g_id_target, IQ_RAMP_STEP);
    g_iq_ref = ramp_toward(g_iq_ref, g_iq_target, IQ_RAMP_STEP);
    g_theta += g_omega_ref * CONTROL_DT;
    if (g_theta > CTRL_TWO_PI) g_theta -= CTRL_TWO_PI;
    if (g_theta < 0.0f) g_theta += CTRL_TWO_PI;
    if (g_stop_requested) {
      if (fabsf(g_iq_ref) < 0.05f && g_freq_ref < 0.5f) {
        g_state = STATE_SAFE;
        g_stop_requested = false;
        g_pwm_enabled = false;
        g_id_ref = 0.0f;
        g_iq_ref = 0.0f;
        g_theta = 0.0f;
      }
    }
    vd = pi_run(&g_pi_id, g_id_ref - id, CONTROL_DT);
    vq = pi_run(&g_pi_iq, g_iq_ref - iq, CONTROL_DT);
    float v_mag = sqrtf(vd * vd + vq * vq);
    if (v_mag > g_v_limit && v_mag > 0.0f) {
      float scale = g_v_limit / v_mag;
      vd *= scale;
      vq *= scale;
    }
    v_alpha = (vd * cos_t) - (vq * sin_t);
    v_beta = (vd * sin_t) + (vq * cos_t);
  } else if (g_state == STATE_VF_RUN) {
    mic_diag_reset();
    g_freq_ref = ramp_toward(g_freq_ref, g_freq_cmd,
        g_manual_scalar_mode ? ((g_freq_cmd >= g_freq_ref ? g_manual_accel_centi : g_manual_decel_centi)*0.01f*CONTROL_DT) : FREQ_RAMP_STEP);
    g_omega_ref = CTRL_TWO_PI * g_freq_ref;
    g_theta += g_omega_ref * CONTROL_DT;
    if (g_theta > CTRL_TWO_PI) g_theta -= CTRL_TWO_PI;
    if (g_theta < 0.0f) g_theta += CTRL_TWO_PI;
    float freq_abs = fabsf(g_freq_ref);
    float boost_v = 0.0f;
    if (freq_abs >= VF_START_BOOST_MIN_FREQ_HZ) {
      float boost_taper = 1.0f - clampf(freq_abs / VF_START_BOOST_TAPER_HZ, 0.0f, 1.0f);
      boost_v = g_vf_start_boost_v * boost_taper;
    }
    float v_mag = (g_vf_v_per_hz * g_freq_ref) + boost_v;
    v_mag = clampf(v_mag, 0.0f, g_v_limit);
    v_alpha = v_mag * cos_t;
    v_beta = v_mag * sin_t;
    if (g_stop_requested && g_freq_ref < 0.5f) {
      g_state = STATE_SAFE;
      g_stop_requested = false;
      g_pwm_enabled = false;
      g_theta = 0.0f;
      g_omega_ref = 0.0f;
    }
  } else if (g_state == STATE_SAFE) {
    mic_diag_reset();
    g_id_ref = 0.0f;
    g_iq_ref = 0.0f;
    g_omega_ref = 0.0f;
    g_theta = 0.0f;
    g_freq_ref = 0.0f;
  }
  float d_a = 0.5f, d_b = 0.5f, d_c = 0.5f;
  if (g_state == STATE_FOC_ALIGN || g_state == STATE_FOC_RUN || g_state == STATE_VF_RUN) {
    svm(v_alpha, v_beta, g_vdc, &d_a, &d_b, &d_c);
  }
  if (g_stop_requested && g_freq_ref < 1.0f) {
    d_a = 0.5f;
    d_b = 0.5f;
    d_c = 0.5f;
  }
  if (g_pwm_enabled && (g_state == STATE_FOC_ALIGN || g_state == STATE_FOC_RUN || g_state == STATE_VF_RUN)) {
    pwm_write(d_a, d_b, d_c);
  } else {
    pwm_write(0, 0, 0);
  }
  g_last_vd = vd;
  g_last_vq = vq;
  (void)ic;
}
static void update_led() {
  bool running = g_pwm_enabled && (fabsf(g_freq_ref) >= 0.5f) && !g_estop_latched;
  if (!running) {
    if (g_led_on) {
      g_led_on = false;
      digitalWrite(LED_PIN, LOW);
    }
    return;
  }
  uint32_t now = millis();
  uint32_t period_ms = 250; // run blink only
  if ((uint32_t)(now - g_led_tick) >= period_ms) {
    g_led_tick = now;
    g_led_on = !g_led_on;
    digitalWrite(LED_PIN, g_led_on ? HIGH : LOW);
  }
}
static bool matrix_test_active() {
  if (g_matrix_test_until_ms == 0U) return false;
  if ((int32_t)(g_matrix_test_until_ms - millis()) <= 0) {
    g_matrix_test_until_ms = 0U;
    return false;
  }
  return true;
}
static void matrix_start_test(uint32_t duration_ms) {
  g_matrix_test_until_ms = millis() + duration_ms;
  // Zero is the inactive sentinel, including at the millis rollover boundary.
  if (g_matrix_test_until_ms == 0U) g_matrix_test_until_ms = 1U;
}
static void matrix_init() {
  if (g_matrix_ready) {
    return;
  }
  g_matrix.begin();
  memset(g_matrix_pixels, 0, sizeof(g_matrix_pixels));
  memset(g_matrix_frame, 0, sizeof(g_matrix_frame));
  g_matrix.loadFrame(g_matrix_frame);
  g_matrix_ready = true;
}
static void matrix_update() {
  if (!g_matrix_ready) {
    return;
  }
  uint32_t now = millis();
  if ((uint32_t)(now - g_matrix_last_ms) < 200U) {
    return;
  }
  g_matrix_last_ms = now;
  // Keep the display self-test independent from the custom digit renderer.
  // Alternating every LED makes a stale/failed matrix update unmistakable.
  const bool matrix_test = matrix_test_active();
  if (matrix_test) {
    static const uint32_t all_on[4] = {
      0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU
    };
    static const uint32_t all_off[4] = {
      0x00000000U, 0x00000000U, 0x00000000U, 0x00000000U
    };
    g_matrix.loadFrame(((now / 500U) & 1U) ? all_on : all_off);
    return;
  }
  // Stopped: DC bus in whole volts with a V marker, or --- if stale.
  // Running: retain the existing alternating electrical Hz / calculated RPM.
  float freq = g_pwm_enabled ? g_freq_ref : g_freq_cmd;
  if (fabsf(freq) < 0.05f) freq = 0.0f;
  if (freq < 0.0f) freq = 0.0f;
  bool show_rpm = g_pwm_enabled && !g_estop_latched && (((now / 1000U) & 1U) != 0U);
  memset(g_matrix_pixels, 0, sizeof(g_matrix_pixels));
  int x0 = 1;
  int y0 = 1;
  if (!g_pwm_enabled) {
    // Display the accepted Nucleo bus measurement even at zero Hz, ESTOP
    // or an idle fault. Never use the default/stale g_vdc as a zero indication.
    const bool voltage_fresh = NUCLEO_MCSDK_ACIM_BACKEND && g_bp_mcsdk_telemetry &&
      g_bp_fw_build == 2026120102U && g_bp_vbus_valid &&
      g_bp_vbus_ms != 0U && g_bp_last_rsp_ms != 0U &&
      (uint32_t)(now - g_bp_vbus_ms) <= BP_VBUS_STALE_MS &&
      (uint32_t)(now - g_bp_last_rsp_ms) <= BP_REPLY_TIMEOUT_MS &&
      isfinite(g_bp_vdc) && g_bp_vdc >= 0.0f && g_bp_vdc <= 999.0f;
    if (voltage_fresh) {
      const int volts = (int)(g_bp_vdc + 0.5f);
      if (volts >= 100) matrix_draw_digit(x0, y0, volts / 100);
      if (volts >= 10) matrix_draw_digit(x0 + 4, y0, (volts / 10) % 10);
      matrix_draw_digit(x0 + 8, y0, volts % 10);
    } else {
      // Three dashes mean unavailable, never a measured zero.
      for (int digit = 0; digit < 3; ++digit)
        for (int x = 0; x < 3; ++x) matrix_set_pixel(x0 + 4*digit + x, y0 + 2);
    }
    // Small V below the digits identifies DC-bus volts, without a decimal.
    matrix_set_pixel(0, 6);
    matrix_set_pixel(2, 6);
    matrix_set_pixel(1, 7);
  } else if (show_rpm) {
    int rpm = (int)((freq * 60.0f) / POLE_PAIRS + 0.5f);
    if (rpm < 0) rpm = 0;
    if (rpm > 999) rpm = 999;
    if (rpm >= 100) matrix_draw_digit(x0, y0, (rpm / 100) % 10);
    if (rpm >= 10) matrix_draw_digit(x0 + 4, y0, (rpm / 10) % 10);
    matrix_draw_digit(x0 + 8, y0, rpm % 10);
    // Bottom marker distinguishes RPM from the alternating frequency value.
    matrix_set_pixel(MATRIX_W - 3, MATRIX_H - 1);
    matrix_set_pixel(MATRIX_W - 2, MATRIX_H - 1);
    matrix_set_pixel(MATRIX_W - 1, MATRIX_H - 1);
  } else {
    int freq10 = (int)(freq * 10.0f + 0.5f);
    if (freq10 < 0) freq10 = 0;
    if (freq10 > 999) freq10 = 999;
    int tens = (freq10 / 100) % 10;
    int ones = (freq10 / 10) % 10;
    int tenths = freq10 % 10;
    if (freq10 >= 100) matrix_draw_digit(x0, y0, tens);
    matrix_draw_digit(x0 + 4, y0, ones);
    matrix_draw_digit(x0 + 8, y0, tenths);
    matrix_set_pixel(x0 + 7, y0 + 4);
    matrix_set_pixel(x0 + 7, y0 + 5);
  }
  // Left marker confirms that the autonomous AC soft-start has produced a
  // stable DC bus; right marker follows actual MCSDK PWM feedback.
  if (g_bp_softstart_ready) {
    matrix_set_pixel(0, 0);
    matrix_set_pixel(0, 1);
  }
  bool pwm_feedback = NUCLEO_MCSDK_ACIM_BACKEND
                        ? ((g_bp_status & BP_STATUS_PWM_ACTIVE) != 0U)
                        : g_pwm_enabled;
  if (pwm_feedback && !g_estop_latched) {
    matrix_set_pixel(MATRIX_W - 1, 0);
    matrix_set_pixel(MATRIX_W - 1, 1);
  }
  Arduino_LED_Matrix::loadPixelsToBuffer(g_matrix_pixels, sizeof(g_matrix_pixels), g_matrix_frame);
  // Use the core wrapper so the sketch stays ABI-compatible with the Zephyr
  // image installed on UNO Q. Direct matrixWrite() addresses differ by core.
  g_matrix.loadFrame(g_matrix_frame);
}
static void matrix_set_pixel(int x, int y) {
  if (x < 0 || x >= MATRIX_W || y < 0 || y >= MATRIX_H) {
    return;
  }
  // Compensate both axes for the inverted bench mounting. The previous
  // Y-only mapping was physically reported as 10 -> 01. Keep the Y flip
  // and add X compensation to the whole image, including glyphs/markers.
  g_matrix_pixels[(MATRIX_H - 1 - y) * MATRIX_W + (MATRIX_W - 1 - x)] = 1;
}
static void matrix_draw_digit(int x0, int y0, int digit) {
  if (digit < 0 || digit > 9) {
    return;
  }
  for (int y = 0; y < 5; y++) {
    uint8_t row = DIGIT_3X5[digit][y];
    for (int x = 0; x < 3; x++) {
      if (row & (1 << (2 - x))) {
        matrix_set_pixel(x0 + x, y0 + y);
      }
    }
  }
}
static void handle_button() {
  bool pressed = (digitalRead(BUTTON_PIN) == LOW);
  uint32_t now = millis();
  if (pressed && (now - g_last_button_ms) > 150) {
    g_last_button_ms = now;
    g_toggle_req = true;
    bridge_notify_line(String("LOG BUTTON"));
  }
}
// ----------------------- Setup / Loop -----------------------
#if UART_ECHO_TEST
void setup() {
#if PIN_TOGGLE_TEST
  pinMode(0, OUTPUT);   // D0 / PB7
  pinMode(1, OUTPUT);   // D1 / PB6
  pinMode(3, OUTPUT);   // D3 / PB0
  pinMode(6, OUTPUT);   // D6 / PB1
  pinMode(9, OUTPUT);   // D9 / PB8
  pinMode(10, OUTPUT);  // D10 / PB9
  pinMode(13, OUTPUT);  // D13 / PB13
  pinMode(LED3_R, OUTPUT);
  pinMode(LED3_G, OUTPUT);
  pinMode(LED3_B, OUTPUT);
  pinMode(LED4_R, OUTPUT);
  pinMode(LED4_G, OUTPUT);
  pinMode(LED4_B, OUTPUT);
#else
  Serial.begin(RPC_BAUD);
#endif
#if UART_TEST_SERIAL1
  NUCLEO_SERIAL.begin(NUCLEO_UART_BAUD);
#endif
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
}
void loop() {
  static uint32_t last_ping = 0;
  static uint32_t last_uart1 = 0;
  static uint32_t last_blink = 0;
  static bool led_state = false;
  static uint32_t last_d1 = 0;
  static uint32_t last_d3 = 0;
  static uint32_t last_d6 = 0;
  static uint32_t last_d9 = 0;
  static uint32_t last_d10 = 0;
  static uint32_t last_d0 = 0;
  static uint32_t last_d13 = 0;
  static bool d0_state = false;
  static bool d1_state = false;
  static bool d3_state = false;
  static bool d6_state = false;
  static bool d9_state = false;
  static bool d10_state = false;
  static bool d13_state = false;
  static uint32_t last_rgb = 0;
  static uint8_t rgb_idx = 0;
  uint32_t now = millis();
#if UART_TEST_SERIAL1
  if ((uint32_t)(now - last_uart1) >= 1000U) {
    last_uart1 = now;
    NUCLEO_SERIAL.println("S1");
  }
#endif
#if !PIN_TOGGLE_TEST
  if ((uint32_t)(now - last_ping) >= 1000U) {
    last_ping = now;
    Serial.println("S0");
  }
#endif
  if ((uint32_t)(now - last_blink) >= 500U) {
    last_blink = now;
    led_state = !led_state;
    digitalWrite(LED_PIN, led_state ? HIGH : LOW);
  }
#if PIN_TOGGLE_TEST
  if ((uint32_t)(now - last_d1) >= 200U) {
    last_d1 = now;
    d1_state = !d1_state;
    digitalWrite(1, d1_state ? HIGH : LOW);
  }
  if ((uint32_t)(now - last_d0) >= 150U) {
    last_d0 = now;
    d0_state = !d0_state;
    digitalWrite(0, d0_state ? HIGH : LOW);
  }
  if ((uint32_t)(now - last_d3) >= 300U) {
    last_d3 = now;
    d3_state = !d3_state;
    digitalWrite(3, d3_state ? HIGH : LOW);
  }
  if ((uint32_t)(now - last_d6) >= 800U) {
    last_d6 = now;
    d6_state = !d6_state;
    digitalWrite(6, d6_state ? HIGH : LOW);
  }
  if ((uint32_t)(now - last_d9) >= 650U) {
    last_d9 = now;
    d9_state = !d9_state;
    digitalWrite(9, d9_state ? HIGH : LOW);
  }
  if ((uint32_t)(now - last_d10) >= 900U) {
    last_d10 = now;
    d10_state = !d10_state;
    digitalWrite(10, d10_state ? HIGH : LOW);
  }
  if ((uint32_t)(now - last_d13) >= 1000U) {
    last_d13 = now;
    d13_state = !d13_state;
    digitalWrite(13, d13_state ? HIGH : LOW);
  }
  if ((uint32_t)(now - last_rgb) >= 300U) {
    last_rgb = now;
    digitalWrite(LED3_R, LOW);
    digitalWrite(LED3_G, LOW);
    digitalWrite(LED3_B, LOW);
    digitalWrite(LED4_R, LOW);
    digitalWrite(LED4_G, LOW);
    digitalWrite(LED4_B, LOW);
    switch (rgb_idx % 6) {
      case 0: digitalWrite(LED3_R, HIGH); break;
      case 1: digitalWrite(LED3_G, HIGH); break;
      case 2: digitalWrite(LED3_B, HIGH); break;
      case 3: digitalWrite(LED4_R, HIGH); break;
      case 4: digitalWrite(LED4_G, HIGH); break;
      default: digitalWrite(LED4_B, HIGH); break;
    }
    rgb_idx++;
  }
#else
  if (Serial.available() > 0) {
    int c = Serial.read();
    Serial.write((uint8_t)c);
  }
#endif
}
#else
// ----------------------- Setup / Loop -----------------------
void setup() {
#if USE_ROUTER_BRIDGE
    if (k_mutex_init(&g_control_mutex) != 0) k_panic();
    if (NUCLEO_MCSDK_ACIM_BACKEND) k_thread_priority_set(k_sched_current_thread_query(), 4);
    delay(6000);
    (void)Bridge.begin(RPC_BAUD); // Bounded failure; idle bridge_tick retries without resetting control.
    LOG_SERIAL.begin(RPC_BAUD);
    LOG_SERIAL.println("LOG BOOT");
#else
    LOG_SERIAL.begin(RPC_BAUD);
#if USE_MSGPACK_RPC
    rpc_send_reset();
    rpc_send_register("cmd");
    rpc_send_register("get");
    rpc_send_mon_write("LOG BOOT");
#endif
#endif
  // The internal router serial is owned by RouterBridge. Do not re-init it here.
  // When RouterBridge is disabled, we can use UI_SERIAL as a plain-text command port.
#if !USE_ROUTER_BRIDGE && !USE_MSGPACK_RPC
    UI_SERIAL.begin(RPC_BAUD);
#endif
    nucleo_uart_init();
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  // Kick a first SPI TX so we can see activity immediately.
  if (USE_EXTERNAL_PWM) {
    nucleo_send_pwm(0.0f, 0.0f, 0.0f, false);
    g_nucleo_last_tx_ms = millis();
  }
  if (NUCLEO_MCSDK_ACIM_BACKEND) {
    pinMode(BRAKE_PIN, INPUT);
    g_brake_on = false;
  } else {
    pinMode(BRAKE_PIN, OUTPUT);
    brake_set(true);
  }
  pinMode(BUTTON_PIN, INPUT_PULLUP);
#if defined(ARDUINO_ARCH_ZEPHYR)
  analogReadResolution(12);
  analogWriteResolution(8);
#endif
  matrix_init();
  matrix_start_test(5000U);
  pwm_force_off(true);
  g_vdc = VDC_NOMINAL;
  g_v_limit = 0.577f * g_vdc;
  g_vf_v_per_hz = (g_vdc * g_vf_volt_per_hz_ratio) / VF_BASE_FREQ_HZ;
  pi_init(&g_pi_id, 2.0f, 200.0f, -g_v_limit, g_v_limit);
  pi_init(&g_pi_iq, 2.0f, 200.0f, -g_v_limit, g_v_limit);
  // MCSDK supervision outranks bulk RPC TX, but sleeps each tick so RPC can progress.
#if USE_ROUTER_BRIDGE
  if (NUCLEO_MCSDK_ACIM_BACKEND) k_thread_priority_set(k_sched_current_thread_query(), 4);
#endif
  g_last_control_us = micros();
  // Nucleo owns AS5600. Do not start the Uno I2C worker.
#if USE_ROUTER_BRIDGE
  bridge_service_begin();
#endif
}
#if USE_ROUTER_BRIDGE
void __loopHook() {
  if (!NUCLEO_MCSDK_ACIM_BACKEND) mic_router_compat_hook();
}
#endif
void loop() {
#if USE_ROUTER_BRIDGE
  // Router callbacks run on another Zephyr thread. Own state and the complete
  // UART transaction together; IRQs and Nucleo's protection remain independent.
  ScopedControlLock<ControlMutex> owner(g_control_owner);
#endif
  const unsigned int timing_loop_key = irq_lock();
  g_link_timing.loop(micros(), g_pwm_enabled);
  irq_unlock(timing_loop_key);
  // Service SAFE before optional display/control work, not only after it.
  if (NUCLEO_MCSDK_ACIM_BACKEND && USE_EXTERNAL_PWM && !USE_NUCLEO_SPI && !g_pwm_enabled) {
    nucleo_uart_poll();
    nucleo_send_stop(false);
  }
  handle_button();
  if (NUCLEO_MCSDK_ACIM_BACKEND) {
    // No sensor speed is available in this profile. RPC legacy slots stay invalid.
    g_as5600 = As5600Sample{};
    g_bp_enc_raw = 0; g_bp_enc_ok = false; g_bp_enc_ms = 0;
    g_enc_speed_valid = false; g_enc_rpm = 0.0f;
    g_enc_mech_hz = 0.0f; g_enc_elec_hz = 0.0f;
  }
  if (USE_EXTERNAL_PWM && !USE_NUCLEO_SPI && USE_NUCLEO_UART_FALLBACK) {
    nucleo_uart_poll();
  }
  // One-shot selftest: VF -> FOC -> STOP
  if (SELFTEST_ON_BOOT && g_selftest_step < 3) {
    uint32_t now = millis();
    if (g_selftest_step == 0) {
      g_estop_latched = false;
      g_mode = MODE_VF;
      g_freq_cmd = 10.0f;
      g_io_test_mode = false;
      g_pwm_enabled = true;
      g_state = STATE_VF_RUN;
      g_selftest_ms = now;
      g_selftest_step = 1;
    } else if (g_selftest_step == 1 && (uint32_t)(now - g_selftest_ms) > 1500U) {
      g_mode = MODE_FOC;
      g_state = STATE_FOC_ALIGN;
      g_align_ticks = (uint32_t)((ALIGN_TIME_MS * CONTROL_HZ) / 1000.0f);
      g_id_target = ALIGN_ID_REF_A;
      g_iq_target = 0.0f;
      g_id_ref = 0.0f;
      g_iq_ref = 0.0f;
      g_selftest_ms = now;
      g_selftest_step = 2;
    } else if (g_selftest_step == 2 && (uint32_t)(now - g_selftest_ms) > 1500U) {
      g_pwm_enabled = false;
      g_state = STATE_SAFE;
      g_selftest_step = 3;
    }
  }
  // Link LED: fast blink on valid RX, slow blink on TX only.
  uint32_t now_ms = millis();
  if ((uint32_t)(now_ms - g_nucleo_last_rx_ms) < 500U) {
    if ((uint32_t)(now_ms - g_led_tick) >= 150U) {
      g_led_tick = now_ms;
      g_link_led_state = !g_link_led_state;
      digitalWrite(LED_PIN, g_link_led_state ? HIGH : LOW);
    }
  } else if ((uint32_t)(now_ms - g_nucleo_last_tx_ms) < 500U) {
    if ((uint32_t)(now_ms - g_led_tick) >= 500U) {
      g_led_tick = now_ms;
      g_link_led_state = !g_link_led_state;
      digitalWrite(LED_PIN, g_link_led_state ? HIGH : LOW);
    }
  } else {
    digitalWrite(LED_PIN, LOW);
  }
  if (g_pwm_test) {
    g_io_test_mode = false;
    g_pwm_enabled = true;
    pwm_write(g_pwm_test_duty, g_pwm_test_duty, g_pwm_test_duty);
  } else if (!g_scope_test) {
    uint32_t now_us = micros();
    if ((uint32_t)(now_us - g_last_control_us) >= CONTROL_US) {
      g_last_control_us += CONTROL_US;
      g_vdc = read_vdc();
      g_v_limit = 0.577f * g_vdc;
      g_vf_v_per_hz = (g_vdc * g_vf_volt_per_hz_ratio) / VF_BASE_FREQ_HZ;
      control_step();
    }
    }
    update_led();
    matrix_update();
    if (USE_EXTERNAL_PWM) {
      uint32_t now = millis();
      if (!g_pwm_enabled && (uint32_t)(now - g_nucleo_keepalive_ms) >=
          (NUCLEO_MCSDK_ACIM_BACKEND ? NUCLEO_HEARTBEAT_MS : 100U)) {
        g_nucleo_keepalive_ms = now;
        // Keepalive only when PWM disabled (do not spam disable while running).
        nucleo_send_pwm(0.0f, 0.0f, 0.0f, g_io_test_mode);
      }
      if (!USE_NUCLEO_SPI && USE_NUCLEO_UART_FALLBACK) {
        nucleo_uart_poll();
      }
    }
    if (g_scope_test) {
      scope_tick();
    }
  #if !USE_ROUTER_BRIDGE
#if USE_MSGPACK_RPC
  rpc_poll();
  rpc_service();
#else
  rpc_service();
  serial_poll();
#endif
  #endif
  send_telemetry();
#if USE_ROUTER_BRIDGE
  owner.release();
#endif
#if defined(ARDUINO_ARCH_ZEPHYR)
  if (NUCLEO_MCSDK_ACIM_BACKEND) k_msleep(1);
  else k_yield();
#endif
}
#endif
