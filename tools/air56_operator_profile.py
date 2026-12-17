"""Bounded profile selection shared by the status page and both START checks."""


def air56_feedback_problem(data):
    if not isinstance(data, dict) or (data.get("fw_build"), data.get("mc_fw_build")) != (2026121503, 2026121502):
        return "Нет подтверждения пары Uno 1503 и Nucleo 1502"
    for field in ("status", "fault", "seq", "age_ms", "fw_build", "transport_fault"):
        if data.get("mc_"+field) != data.get("bp_"+field):
            return "Противоречивый статус контроллера — " + field
    for key in ("mc_age_ms", "bp_age_ms", "mc_rsp_age_ms", "bp_rsp_age_ms", "bp_vbus_age_ms", "bp_temp_age_ms"):
        if type(data.get(key)) is not int or not 0 <= data[key] < 300:
            return "Устаревший ответ контроллера — " + key
    seq = data.get("mc_live_reply_sequence")
    if (data.get("mc_fault_live_mask_available") is not True
            or data.get("mc_fault_mask_scope") != "live_and_occurred"
            or type(seq) is not int or not 0 <= seq <= 255
            or type(data.get("bp_seq")) is not int or seq != data["bp_seq"]):
        return "Диагностика не соответствует текущему пакету"
    for key in ("mc_diag_valid", "research_native_valid"):
        if type(data.get(key)) is not int or data[key] != 1:
            return "Нет подтверждения — " + key
    for key in ("mc_fault_current_mask", "mc_fault_occurred_mask", "mc_fault_reason",
                "mc_transport_fault", "bp_fault", "hmi_local_stop_latched", "algorithm_fault",
                "foc_timing_fault", "estop"):
        if type(data.get(key)) is not int or data[key] != 0:
            return f"Проверка не пройдена — {key} = {data.get(key)}"
    return ""


def air56_operator_profile(data):
    """Return (duration in seconds, rejection). This does not arm the drive."""
    problem = air56_feedback_problem(data)
    if problem:
        return None, problem
    if data.get("state") != "SAFE" or data.get("state_code") != 0:
        return None, "Контроллер не в состоянии SAFE"
    if type(data.get("run_id")) is not int or not 0 <= data["run_id"] < 2**32:
        return None, "Нет идентификатора опыта"
    flags = data.get("bp_temp_flags")
    if type(flags) is not int or not 0 <= flags <= 255 or flags & 0x9C != 0x9C:
        return None, "Нет подтверждения SD HIGH, Break или конфигурации PA6"
    expected = dict(pwm=0, bp_status=1, mc_uart_error_flags=0, mc_bad=0,
                    research_native_caps=3, foc_timing_cases=64,
                    bp_vbus_valid=1, bp_temp_valid=1, bp_softstart_ready=1)
    for key, value in expected.items():
        if type(data.get(key)) is not int or data[key] != value:
            return None, f"Проверка не пройдена — {key} = {data.get(key)}"
    flags = data.get("foc_experiment_flags")
    if type(flags) is not int or flags not in (1, 13):
        return None, "Проверьте тест времени и сохранение последней записи"
    algorithm = data.get("algorithm_selected")
    if (type(algorithm) is not int or algorithm not in (1, 2)
            or type(data.get("algorithm_requested")) is not int
            or algorithm != data["algorithm_requested"]
            or data.get("mc_confirmed_algorithm") != {1:"V/f", 2:"FOC"}[algorithm]):
        return None, "Ожидается подтверждение алгоритма от Nucleo"
    hz = data.get("freq_cmd")
    if hz == 5:
        return 5, ""
    if hz == 50 and algorithm == 1:
        return 22, ""
    return None, "Выберите 5 Гц или 50 Гц для V/f" if algorithm == 1 else "Для FOC доступны только 5 Гц"


def air56_start_check(data, seconds, expected_algorithm=None):
    duration, problem = air56_operator_profile(data)
    if problem:
        return problem
    if type(seconds) not in (int, float) or seconds != duration:
        return f"Для выбранного режима нужен явный автостоп через {duration} с"
    if expected_algorithm is not None and (type(expected_algorithm) is not int
                                            or expected_algorithm != data["algorithm_selected"]):
        return "Алгоритм изменился после выбора профиля"
    return ""


def air56_clear_available(data):
    """Only acknowledge a retained MCSDK fault after its active cause disappeared."""
    if not isinstance(data, dict):
        return False
    seq = data.get("mc_live_reply_sequence")
    history = data.get("mc_fault_occurred_mask")
    return (data.get("fw_build") == 2026121503 and data.get("mc_fw_build") == 2026121502
            and data.get("state") == "SAFE" and data.get("pwm") == data.get("estop") == 0
            and data.get("bp_status") == data.get("mc_status") == 9
            and data.get("bp_fault") == data.get("mc_fault") == 5
            and data.get("mc_fault_motor_state") == 11 and data.get("mc_fault_current_mask") == 0
            and type(history) is int and 0 < history <= 65535
            and data.get("mc_diag_valid") == 1 and data.get("mc_fault_live_mask_available") is True
            and type(seq) is int and seq == data.get("bp_seq") and 0 <= seq < 256
            and data.get("mc_transport_fault") == data.get("hmi_local_stop_latched") == 0
            and type(data.get("mc_age_ms")) is int and 0 <= data["mc_age_ms"] < 300
            and type(data.get("bp_temp_flags")) is int and data["bp_temp_flags"] & 0x9C == 0x9C)
