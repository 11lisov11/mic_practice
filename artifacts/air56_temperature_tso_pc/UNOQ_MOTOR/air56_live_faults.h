#pragma once
#include "nucleo_fault_diagnostics.h"
#include "uart_v3_transport.h"

// UV3 reply from AIR56 1502. The caller has accepted CRC and sequence.
// 0x91 is a packet tag here. Its low nibble is NOT a CRC fault reason.
// This frame is a live snapshot, not the older first-fault diagnostic.
inline NucleoFaultDiagnostics decode_air56_live_faults(
    const uint8_t *p, bool mcsdk, uint32_t peer) {
  static_assert(UV3_FRAME == 43 && UV3_VERSION == 3, "Review AIR56 wire format");
  NucleoFaultDiagnostics d;
  if (!p || !mcsdk || peer != 2026121610U ||
      p[0] != 0x55 || p[1] != 0xaa || p[2] != UV3_VERSION ||
      (p[29] & 0xdfU) != 0xd0U) return d;
  const uint32_t build = uint32_t(p[23]) | (uint32_t(p[24]) << 8) |
                         (uint32_t(p[25]) << 16) | (uint32_t(p[26]) << 24);
  if (build != peer) return d;
  const bool fault = (p[3] & 8U) != 0;
  const uint16_t active = uint16_t(p[15] | (uint16_t(p[16]) << 8));
  const uint16_t occurred = uint16_t(p[27] | (uint16_t(p[28]) << 8));
  if (fault) {
    if (p[11] != 0x91 || (p[9] != 2 && p[9] != 3 && p[9] != 5) ||
        ((p[3] & 4U) != 0) != (p[9] == 3) ||
        (p[9] == 5 && !(active | occurred))) return d;
    // 16 is the HMI transport latch, distinct from a specific UART/CRC cause.
    d.reason = p[9] == 5 ? 8 : p[9] == 3 ? 4 : 16;
    d.motor_state = p[13];
  } else {
    if (p[11] != 0xa0 || p[9] || (p[3] & 4U) || active || occurred) return d;
    d.motor_state = 0xff; // p[12:14] carries the reference in normal frames.
  }
  d.current_faults = active;
  d.occurred_faults = occurred;
  d.sequence = p[4];
  d.uart_errors = p[37] & 0x0fU;
  d.valid = true;
  return d;
}
