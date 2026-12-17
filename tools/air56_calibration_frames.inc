def _air56_frame_problem(data, meter_vdc):
    for name in ("seq", "fw_build", "fault", "status", "vbus_raw"):
        value = data.get("bp_" + name)
        peer = data.get("mc_" + name)
        if type(value) is not int or type(peer) is not int or value != peer:
            return "inconsistent calibration frame"
    seq = data["bp_seq"]
    if (not 0 <= seq < 256 or type(data.get("mc_live_reply_sequence")) is not int
            or data["mc_live_reply_sequence"] != seq):
        return "unchanged or inconsistent calibration sequence"
    if any(type(data.get(k)) is not int or not 0 <= data[k] < 300
           for k in ("mc_rsp_age_ms", "bp_rsp_age_ms")):
        return "stale calibration telemetry"
    # Check each frame with the same 1 V tolerance as the original mean check.
    raw = data["bp_vbus_raw"]
    for field in ("bp_vdc", "mc_vdc", "vdc"):
        v = data.get(field)
        if (type(v) not in (int, float) or not 0 <= v <= 500
                or abs(v - raw * 0.1) > 1.0 or v != data["bp_vdc"]):
            return "MCSDK Vbus telemetry fields disagree"
    if (data.get("mc_fault_live_mask_available") is not True
            or data.get("mc_fault_mask_scope") != "live_and_occurred"
            or data.get("mc_diag_valid") != 1
            or type(data.get("mc_fault_current_mask")) is not int
            or type(data.get("mc_fault_occurred_mask")) is not int
            or type(data.get("bp_temp_flags")) is not int
            or data["bp_temp_flags"] & 0x9C != 0x9C):
        return "calibration diagnostics unavailable"
    fault = (data["bp_status"], data["bp_fault"], data["mc_fault_current_mask"],
             data["mc_fault_occurred_mask"], data.get("mc_fault_reason"))
    zero = meter_vdc is not None and 0 <= meter_vdc <= VBUS_CAL_ZERO_MAX_METER_V
    if fault != (1, 0, 0, 0, 0) and not (zero and fault == (9, 5, 4, 4, 8)):
        return "unexpected calibration fault"
    return ""
