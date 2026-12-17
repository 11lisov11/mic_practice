"""Patch the pinned AIR56 HMI, keeping wire mode separate from algorithm identity."""

def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Unexpected HMI source at {old!r}")
    return text.replace(old, new)

CHECK = """
def apply_air56_live_faults(data):
    if data.get("fw_build") != 2026121503:
        return
    age = data.get("bp_age_ms")
    code = data.get("bp_fault")
    active = data.get("mc_fault_current_mask")
    history = data.get("mc_fault_occurred_mask")
    reason = {0:0, 2:16, 3:4, 5:8}.get(code)
    valid = (data.get("mc_fw_build") == 2026121502 and data.get("bp_mcsdk_telemetry") == 1
             and data.get("mc_diag_valid") == 1 and type(age) is int and 0 <= age < 300
             and reason is not None and data.get("mc_fault_reason") == reason
             and type(data.get("bp_status")) is int and bool(data["bp_status"] & 8) == bool(code)
             and all(type(v) is int and 0 <= v <= 65535 for v in (active, history))
             and (code != 5 or bool(active | history))
             and (code != 0 or not (active | history)))
    data["mc_diag_valid"] = int(valid)
    # UV3 sends a packet sequence, not a fault-event ID. Changing this value
    # must not create one new fault log per status update.
    data["mc_live_reply_sequence"] = data.get("mc_live_reply_sequence", data.get("mc_fault_sequence")) if valid else None
    data["mc_fault_sequence"] = 0
    data["mc_fault_live_mask_available"] = valid
    data["mc_fault_mask_scope"] = "live_and_occurred" if valid else "unavailable"
    if not valid:
        # Keep legacy integer fields for wire compatibility. Never present these as live.
        data["mc_fault_reason"] = -1
    data["mc_fault_active_names"] = air56_mask_names(active) if valid else None
    data["mc_fault_history_names"] = air56_mask_names(history) if valid else None


def air56_mask_names(mask):
    names = [name for bit, name in MCSDK_FAULT_BITS.items() if mask & bit]
    unknown = mask & ~sum(MCSDK_FAULT_BITS)
    return names + ([f"UNKNOWN_BITS_0x{unknown:04X}"] if unknown else [])


"""
DETAIL = """
    if data.get("fw_build") == 2026121503:
        if not data.get("mc_fault_live_mask_available"):
            return current + "Нет свежей диагностики MCSDK"
        label = MC_FAULT_REASONS.get(data.get("mc_fault_reason"), "UNKNOWN")
        active = "|".join(data["mc_fault_active_names"]) or "NONE"
        history = "|".join(data["mc_fault_history_names"]) or "NONE"
        state = data.get("mc_fault_motor_state")
        state = {10:"FAULT_NOW",11:"FAULT_OVER",255:"unavailable"}.get(state,state)
        return (current + f"{label} MCSDK сейчас 0x{data['mc_fault_current_mask']:04X}[{active}] "
                f"сохранено 0x{data['mc_fault_occurred_mask']:04X}[{history}] "
                f"state={state} UART=0x{data.get('mc_uart_error_flags',0):02X}")
"""


def strict_sequences(data):
    """Upgrade the 1503 server without rewriting the sealed installation."""
    data = once(data, '    reason = {0:0, 2:16, 3:4, 5:8}.get(code)', '''
    seq = data.get("mc_live_reply_sequence", data.get("mc_fault_sequence"))
    reason = {0:0, 2:16, 3:4, 5:8}.get(code)''')
    data = once(data, '             and reason is not None and data.get("mc_fault_reason") == reason',
        '''             and type(seq) is int and 0 <= seq <= 255
             and type(data.get("bp_seq")) is int and data["bp_seq"] == seq
             and type(code) is int and reason is not None and data.get("mc_fault_reason") == reason''')
    # Validate raw types before legacy integer coercions (including True and 1.5).
    data = once(data, '                data[field] = int(result[index]) if len(result) >= 87 else 0',
        '''                data[field] = int(result[index]) if len(result) >= 87 else 0
            if data.get("fw_build") == 2026121503 and (len(result) < 87 or
                    any(type(result[i]) is not int for i in (26,27,28,30,79,80,81,82,83,84,85))):
                data["mc_diag_valid"] = 0''')
    return once(data, 'all(k in kv for k in ("mc_fault_current_mask","mc_fault_occurred_mask","mc_fault_motor_state",',
        '''all(kv.get(k,"").isascii() and kv.get(k,"").isdecimal() for k in
                        ("bp_seq","mc_diag_valid","mc_fault_current_mask","mc_fault_occurred_mask","mc_fault_motor_state",''')


def update(data):
    data = data.replace("2026121501", "2026121503")
    data = once(
        data,
        '"controller_masks_are_first_fault_snapshot": True,',
        """"controller_masks_are_first_fault_snapshot": data.get("fw_build") != 2026121503,
                    "controller_mask_scope": data.get("mc_fault_mask_scope", "first_retained_diagnostic"),""",
    )
    data = once(
        data,
        "            key += (active, local_stop_latched(data))",
        """            retained = (_as_int(data, "mc_diag_valid", 0) == 1 and reason
                        and not data.get("mc_fault_live_mask_available"))
            key += (None if retained else active, local_stop_latched(data))""",
    )
    # The status string must not silently fill missing diagnostics with zeros.
    data = once(
        data,
        '"mc_diag_valid": int(float(kv.get("mc_diag_valid", "0"))),',
        """"mc_diag_valid": (int(float(kv.get("mc_diag_valid", "0"))) if kv.get("fw_build") != "2026121503" or
                    all(k in kv for k in ("mc_fault_current_mask","mc_fault_occurred_mask","mc_fault_motor_state",
                        "mc_fault_reason","mc_fault_sequence","mc_uart_error_flags","bp_fault","bp_status","bp_age_ms")) else 0),""",
    )
    data = once(
        data,
        "def with_motor_controller_aliases(data: dict) -> dict:",
        CHECK + "def with_motor_controller_aliases(data: dict) -> dict:",
    )
    data = once(
        data,
        '    """Publish mc_* as the canonical API while retaining bp_* compatibility."""',
        '    """Publish mc_* as the canonical API while retaining bp_* compatibility."""\n    apply_air56_live_faults(data)',
    )
    data = once(
        data, "MC_FAULT_REASONS = {", 'MC_FAULT_REASONS = {\n    16: "UART_LINK_LATCH",'
    )
    data = once(
        data,
        '    current = "current=LOCAL_STOP_PC13; " if local_stop_latched(data) else ""',
        '    current = "current=LOCAL_STOP_PC13; " if local_stop_latched(data) else ""'
        + DETAIL,
    )
    data = once(
        data,
        "    data['research_suite_version']=1",
        """    data['research_suite_version']=1
    data['mc_confirmed_algorithm'] = ({1:'V/f',2:'FOC'}.get(data.get('algorithm_selected'))
        if data.get('research_native_valid')==1 and 0 <= data.get('bp_age_ms',999999)<300 else None)""",
    )
    return data
