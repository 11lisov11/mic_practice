"""Download a frozen AIR56 LSO capture through the Uno. Telemetry commands only."""
import argparse
import csv
import hashlib
import json
import math
import struct
import time
from pathlib import Path
from urllib.request import Request, ProxyHandler, build_opener

HEADER = struct.Struct('<8I')
ROW = struct.Struct('<IhhHHHH')
PAIR = (2026112301, 2026112302)
TRIP_PAIR = (2026112305, 2026112306)
START_PAIR = (2026112307, 2026112308)
FLUX_PAIR = (2026112309, 2026112310)
FIELD_PAIR = (2026112311, 2026112312)
HANDOFF_PAIR = (2026112313, 2026112314)
ADC_WINDOW_PAIR = (2026112315, 2026112316)
FLUX_VOLTAGE_PAIR = (2026112317, 2026112318)
CLEAR_ACK_PAIR = (2026112319, 2026112320)
STEP_WINDOW_PAIR = (2026112321, 2026112322)
STATIONARY_DRIVE_PAIR = (2026112323, 2026112324)
ADC_PAIR_RELEASE = (2026112325, 2026112326)
VF_COMPARISON_PAIR = (2026112327, 2026112328)
VF_RECEIVER_PAIR = (2026112329, 2026112328)
FOC_WINDOW_PAIR = (2026112331, 2026112332)
ADC_ZERO_PAIR = (2026112333, 2026112334)
BOOTSTRAP_PAIR = (2026112335, 2026112336)
START_SHUNT_PAIR = (2026112337, 2026112338)
START_CLAMP_PAIR = (2026112339, 2026112340)
TORQUE_OBSERVER_PAIR = (2026112341, 2026112342)
START_PULSES_PAIR = (2026112343, 2026112344)
START_QUADRATURE_PAIR = (2026112345, 2026112346)
PAIRED_START_RELEASES = (START_SHUNT_PAIR, START_CLAMP_PAIR, TORQUE_OBSERVER_PAIR, START_PULSES_PAIR, START_QUADRATURE_PAIR)
AXIS_PAIRS = (ADC_ZERO_PAIR, BOOTSTRAP_PAIR, *PAIRED_START_RELEASES)
FLUX_VOLTAGE_PAIRS = (FLUX_VOLTAGE_PAIR, CLEAR_ACK_PAIR, STEP_WINDOW_PAIR, STATIONARY_DRIVE_PAIR,
                      ADC_PAIR_RELEASE, VF_COMPARISON_PAIR, VF_RECEIVER_PAIR, FOC_WINDOW_PAIR, *AXIS_PAIRS)
START_PAIRS = (START_PAIR, FLUX_PAIR, FIELD_PAIR, HANDOFF_PAIR, ADC_WINDOW_PAIR, *FLUX_VOLTAGE_PAIRS)
SUPPORTED_PAIRS = (PAIR, (2026112303, 2026112304), TRIP_PAIR, *START_PAIRS)
AMP = 3.3 / (65536 * .04 * 2.1)
MAGIC = 0x324F534C


def crc32c(data):
    crc = 0xffffffff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82f63b78 if crc & 1 else 0)
    return crc ^ 0xffffffff


def page_data(packet, index, run=None):
    if len(packet) != 43 or packet[:3] != b'\x55\xaa\xb6':
        raise ValueError('Invalid LSO page header')
    number, epoch = struct.unpack_from('<HH', packet, 3)
    if number != index or (run is not None and epoch != run):
        raise ValueError('Wrong page number or run')
    if struct.unpack_from('<I', packet, 39)[0] != crc32c(packet[:39]):
        raise ValueError('LSO page CRC32C mismatch')
    return epoch, packet[7:39]


def decode(raw):
    magic, start, end, size, reason, worst, first_fault, samples = HEADER.unpack_from(raw)
    if magic != MAGIC or size > 512 or not 1 <= reason <= 5 or len(raw) != HEADER.size + size * ROW.size:
        raise ValueError('Invalid frozen capture')
    rows = list(ROW.iter_unpack(raw[HEADER.size:]))
    assert all(b[0] >= a[0] for a, b in zip(rows, rows[1:]))
    assert not rows or max(row[-1] for row in rows) == min(worst, 65535)
    return dict(start_ms=start, end_ms=end, elapsed_ms=(end - start) % (1 << 32),
                rows=size, stop_reason=reason, max_cycles=worst, first_fault=first_fault,
                injected_samples=samples, dwt_budget_pass=worst <= 4000, sha256=hashlib.sha256(raw).hexdigest()), rows


def decode_trip(raw, start_ms):
    words = struct.unpack('<16I', raw)
    if words[:2] != (0x3150434C, start_ms) or words[10] >= 6 or not words[4]:
        raise ValueError('Invalid first-overcurrent record identity')

    def halves(word):
        return word & 0xffff, word >> 16

    ia, ib = struct.unpack('<hh', raw[36:40])
    phase_counts = (ia, ib, -ia - ib)
    phases = ('U', 'V', 'W')
    trip_phases = [phase for phase, value in zip(phases, phase_counts) if abs(value) > 2252]
    vector_trip = 4 * (ia * ia + ia * ib + ib * ib) > 3 * 2252 * 2252
    if not (trip_phases or vector_trip):
        raise ValueError('Captured current does not meet the first-overcurrent predicate')
    sector = words[10]
    pairs = (('V', 'W'), ('U', 'W'), ('U', 'W'), ('U', 'V'), ('U', 'V'), ('V', 'W'))
    cnt, arr = halves(words[11])
    cr1, sr = halves(words[12])
    return dict(start_ms=start_ms, tick_ms=words[2], cycles_since_start=words[3], sample_index=words[4],
                sampling_sector=sector + 1, adc_phases=pairs[sector], jdr1=halves(words[5]),
                offset_counts=words[6:9], phase_counts=phase_counts,
                phase_nominal_A=[count * AMP for count in phase_counts],
                phase_threshold_crossings=trip_phases, vector_threshold_crossed=vector_trip,
                timer_at_adc_read=dict(cnt=cnt, counting_down=bool(cr1 & 16), cr1=cr1),
                timer_at_fault_handler=dict(arr=arr, sr=sr, ccr=halves(words[13]) + halves(words[14])),
                adc_isr_at_fault_handler=halves(words[15]))


def decode_start(raw, start_ms, end_ms, stop_reason):
    (magic, start, first_check, run_enter, checks, in_band,
     id_min, id_max, id_last, iq_last, id_ref, iq_ref, id_low, id_high,
     speed_ref, speed_target, max_speed_ref, iq_ref_max, last_streak, max_streak,
     terminal_state, ramp_command, run_checks, stages, reserved,
     end, last_run_id, last_run_iq, faults, reason) = struct.unpack('<4I2H12h4BH2BI2h2H', raw)
    if ((magic, start, end, reason) != (0x3154534C, start_ms, end_ms, stop_reason)
        or reserved & ~0x7f or (reserved and reason != 4)
        or stages & ~3 or bool(stages & 1) != bool(checks)
        or in_band > checks or last_streak > max_streak or max_streak > min(in_band, 10)
        or (bool(stages & 2) and max_streak != 10) or (run_checks and not stages & 2)
        or (checks and not id_min <= id_last <= id_max)):
        raise ValueError('Invalid LSO start record')
    magnetization = None
    if checks:
        magnetization = dict(first_check_ms=first_check, checks=checks, in_band=in_band,
            id_counts=dict(min=id_min,max=id_max,last=id_last,reference=id_ref,low=id_low,high=id_high),
            last_iq_counts=iq_last, iq_ref_counts=iq_ref, final_streak=last_streak, max_streak=max_streak)
    report = dict(start_ms=start, end_ms=end, magnetization=magnetization, entered_run=bool(stages & 2),
        run_enter_ms=run_enter if stages & 2 else None, run_checks=run_checks, ramp_command_state=ramp_command,
        speed_target_hz=speed_target / 10, speed_ref_hz=speed_ref / 10, max_speed_ref_hz=max_speed_ref / 10,
        iq_ref_max_counts=iq_ref_max, last_run_id_counts=last_run_id, last_run_iq_counts=last_run_iq,
        terminal_state=terminal_state, terminal_faults=faults, stop_reason=reason)
    if reserved:
        causes = ('current_fault', 'occurred_fault', 'break_configuration', 'sd_low',
                  'break_irq_disabled', 'break_flag', 'bus_out_of_range')
        report['motor_guard_causes'] = [name for i, name in enumerate(causes) if reserved & (1 << i)]
    return report


def decode_field_fault(raw, start_ms):
    magic, start, reason, samples, field, rotor, reference, slip, flux = struct.unpack('<IIHH5f', raw)
    if reason == 6 and (magic, start) == (0x3144464c, start_ms) and 1 <= samples <= 200:
        return dict(start_ms=start, reason='reactive_flux', samples=samples, field_hz=field,
                    rotor_hz=rotor, reference_hz=reference, reactive_ratio=slip, minimum_ratio=flux)
    reasons = ('nonfinite', 'rotor_rate', 'no_slip_evidence', 'slip_disagreement', 'compensated_rate')
    if ((magic, start) != (0x3144464c, start_ms) or not 1 <= reason <= len(reasons)
            or not 1 <= samples <= 256 or (reason != 1 and samples != 256)):
        raise ValueError('Invalid first field fault record')
    values = [x if math.isfinite(x) else None for x in (field, rotor, reference, slip, flux)]
    return dict(start_ms=start, reason=reasons[reason - 1], samples=samples,
                field_hz=values[0], rotor_hz=values[1], reference_hz=values[2],
                measured_slip_hz=values[3], current_equivalent_flux_counts=values[4])


def decode_axis_sample(raw, start_ms):
    magic, epoch, pair, *values = struct.unpack('<3I8H2Bh', raw)
    ccr, zeros = values[:4], values[4:6]
    ccer, bdtr, sector, present, vd = values[6:]
    if (magic, epoch) != (0x31535841, start_ms) or present not in (0, 1):
        raise ValueError('Invalid startup timer/current record')
    if not present:
        return dict(present=False)
    if not 1 <= sector <= 6:
        raise ValueError('Invalid current sampling sector')
    phases = ('VW', 'UW', 'UW', 'UV', 'UV', 'VW')[sector - 1]
    adc = [pair & 0xffff, pair >> 16]
    currents = {phase: (zero - sample) * AMP for phase, zero, sample in zip(phases, zeros, adc)}
    return dict(present=True, sector=sector, raw_jdr=adc, used_offsets=zeros,
                measured_A=currents, programmed_ccr=ccr, ccer=ccer, bdtr=bdtr,
                moe=bool(bdtr & 0x8000), six_outputs_enabled=(ccer & 0x555) == 0x555,
                previous_vd_counts=vd)


def decode_start_q(raw, start_ms, checks):
    magic, start, tick, adc, blocks, limit, sector, samples, iq, id_, vq, vd = struct.unpack('<4I4H4h', raw)
    if ((magic, start, samples) != (0x3151534c, start_ms, checks) or not 0 < limit or
            not 0 < samples or blocks > samples or sector >= 6):
        raise ValueError('Invalid START quadrature record')
    return dict(start_ms=start, peak_time_ms=tick, samples=samples, iq_blocked_checks=blocks,
                iq_limit_counts=limit, iq_peak_counts=iq, id_at_peak_counts=id_,
                adc_jdr_pair=[adc & 0xffff, adc >> 16], adc_sampling_sector=sector + 1,
                vq_at_peak_command_counts=vq, vd_at_peak_command_counts=vd)


def decode_flux_voltage(raw, start_ms):
    magic, start, *values = struct.unpack('<II10hBBH', raw)
    steps, result, loss_mv = values[10:]
    if ((magic, start) != (0x3156464c, start_ms) or
            not 0 <= steps <= 5 or result not in (0, 1, 2) or loss_mv > 14000):
        raise ValueError('Invalid stationary voltage record')
    return dict(start_ms=start, observer_pole_loss_V=loss_mv / 1000,
                result=('interrupted', 'qualified', 'timeout')[result],
                steps=[dict(limit_at_350_V_DC=14 + i * 2, mean_id_A=values[i] * AMP,
                            mean_iq_A=values[i + 5] * AMP) for i in range(steps)])


def decode_step_window(raw, start_ms, checks):
    (magic, start, total, ramp, iq, id_, max_cap, windows, vd_blocks,
     ticks, vmin, vmax, mean, cap) = struct.unpack('<2I8H4h', raw)
    eligible = total - (ramp + iq + id_ + max_cap)
    if ((magic, start, total) != (0x3157534c, start_ms, checks) or not 0 < total <= 200
            or not 0 <= vd_blocks <= windows <= eligible // 10 or not 0 <= ticks <= min(eligible, 10)
            or (eligible and not (-3892 <= vmin <= vmax <= 3892))
            or (windows and not (vmin <= mean <= vmax and 2269 <= cap <= 3892))):
        raise ValueError('Invalid stationary voltage window record')
    return dict(start_ms=start, checks=total, ramp_checks=ramp, iq_blocked_checks=iq,
                id_qualified_checks=id_, maximum_cap_checks=max_cap, eligible_checks=eligible,
                windows_evaluated=windows, voltage_blocked_windows=vd_blocks, max_window_ticks=ticks,
                vd_min_counts=vmin if eligible else None, vd_max_counts=vmax if eligible else None,
                last_window_mean_vd_counts=mean if windows else None, last_window_cap_counts=cap if windows else None)


def decode_stationary_drive(raw, start_ms, checks):
    (magic, start, total, iq_blocked, streak, longest, plateau, qualified,
     no_response, at_full_cap, vd_min, vd_max, id_min, id_max) = struct.unpack('<2I8H4h', raw)
    if ((magic, start, total) != (0x3257534c, start_ms, checks) or not 0 < total <= 200
            or not 0 <= iq_blocked <= total or not 0 <= streak <= longest <= 10
            or plateau != no_response + at_full_cap or not 0 <= plateau <= total
            or not 0 <= qualified <= total or (qualified > 0) != (longest == 10)
            or not 0 <= vd_min <= vd_max <= (3891 if qualified else 2918) or id_min > id_max):
        raise ValueError('Invalid stationary drive record')
    return dict(start_ms=start, checks=total, iq_blocked_checks=iq_blocked,
                polarity_response_tick=qualified or None, max_response_streak=longest, final_response_streak=streak,
                at_unverified_cap_checks=no_response, at_full_cap_checks=at_full_cap,
                vd_min_counts=vd_min, vd_max_counts=vd_max, id_filtered_min_A=id_min*AMP, id_filtered_max_A=id_max*AMP)


def decode_adc_pair(raw, start_ms):
    magic, start, isr1, isr2, jdr1, jdr2, cnt, c1, c2, c3, c4, detail = struct.unpack('<4I8H', raw)
    sector, origin = detail & 255, detail >> 8
    if (magic, start) != (0x31504441, start_ms) or sector >= 6 or origin not in (1, 2, 3, 4):
        raise ValueError('Invalid ADC pair record')
    return dict(start_ms=start, origin=('pair_irq', 'next_timer_update', 'whole_irq_budget', 'adc_stale')[origin - 1],
                adc_isr=[isr1, isr2], adc_jdr1=[jdr1, jdr2],
                injected_sequence_complete=[bool(s & 0x40) for s in (isr1, isr2)],
                injected_queue_overflow=[bool(s & 0x400) for s in (isr1, isr2)],
                sector=sector + 1, timer_counter=cnt, timer_compare=[c1, c2, c3, c4])


def decode_start_pairs(raw, start_ms):
    magic, start, complete, plateau, uv, vw, sum_uv, sum_vw, last_uv, last_vw, gap, rejected = (
        struct.unpack('<2I4H2i2h2H', raw))
    if ((magic, start) != (0x31524449, start_ms) or not plateau <= complete <= 200
            or complete + rejected > 200 or min(uv, vw) < 12 * complete
            or max(uv, vw) > 41 * (complete + rejected)
            or abs(sum_uv) > 32768 * plateau or abs(sum_vw) > 32768 * plateau):
        raise ValueError('Invalid stationary Id pair record')
    return dict(start_ms=start, complete_windows=complete, rejected_windows=rejected,
                uv_samples=uv, vw_samples=vw, plateau_windows=plateau,
                plateau_reconstructed_id_A=sum_uv * AMP / plateau if plateau else None,
                plateau_direct_id_A=sum_vw * AMP / plateau if plateau else None,
                last_reconstructed_id_A=last_uv * AMP if complete else None,
                last_direct_id_A=last_vw * AMP if complete else None,
                max_window_difference_A=gap * AMP if complete else None)


def decode_start_balance(raw, start_ms):
    magic, epoch, windows, corrected, disagree, reserved, uv, vw, vd, vq, lo, hi, id_, iq = struct.unpack('<2I4H8h',raw)
    if (magic != 0x31425153 or epoch != start_ms or reserved or lo > vq or vq > hi or
            windows > 200 or corrected > windows + 1 or disagree > windows + 1):
        raise ValueError('Invalid stationary quadrature record')
    return dict(full_clamp_windows=windows, correction_commands=corrected, opposite_sign_windows=disagree,
                latest_uv_iq_A=uv*AMP, latest_vw_iq_A=vw*AMP, last_probe_id_A=id_*AMP, last_probe_iq_A=iq*AMP,
                last_probe_vd_counts=vd,last_probe_vq_counts=vq,min_probe_vq_counts=lo,max_probe_vq_counts=hi)


def decode_start_common_mode(raw, start_ms):
    magic, start, centered, clamped, cu, cv, lu, lv, v_ccr, w_ccr = struct.unpack('<2I2H4i2H', raw)
    if ((magic, start) != (0x31504D43, start_ms) or centered + clamped > 200
            or max(abs(cu), abs(cv)) > 32768 * centered
            or max(abs(lu), abs(lv)) > 32768 * clamped
            or max(v_ccr, w_ccr) > 5312 or (not clamped and (v_ccr or w_ccr))):
        raise ValueError('Invalid startup common-mode record')

    def group(n, uv, vw):
        return dict(windows=n, uv_id_A=uv * AMP / n if n else None, vw_id_A=vw * AMP / n if n else None)

    return dict(start_ms=start, centered=group(centered, cu, cv), clamped=group(clamped, lu, lv),
                clamped_vw_ccr=[v_ccr, w_ccr] if clamped else None)


def decode_start_windows(raw, start_ms):
    magic, start, accepted, rejected, samples, neutral, lo, hi, min_id, max_id = struct.unpack('<6I2H2h', raw)
    if (magic != 0x31574d46 or start != start_ms or neutral > samples or
        (accepted and not (24 <= lo <= hi <= 40 and accepted*lo <= samples <= accepted*hi and min_id <= max_id)) or
        (not accepted and (samples or lo != 65535 or hi))):
        raise ValueError('Invalid FOC current window record')
    return dict(accepted=accepted, rejected=rejected, samples=samples, neutral_q_samples=neutral,
                min_samples=lo if accepted else None, max_samples=hi if accepted else None,
                min_id_A=min_id*AMP if accepted else None, max_id_A=max_id*AMP if accepted else None)


def download(url, token_path, out, *, resume=False, acknowledge=True):
    token = token_path.read_text(encoding='utf-8').strip()
    opener = build_opener(ProxyHandler({}))

    def rpc(path, body=None):
        request = Request(url.rstrip('/') + path, data=None if body is None else json.dumps(body).encode(),
                          headers={'Content-Type':'application/json', 'X-UNOQ-Control-Token':token})
        with opener.open(request, timeout=5) as handle:
            reply = json.load(handle)
        if reply.get('ok') is not True:
            raise RuntimeError('Uno rejected LSO telemetry')
        return reply.get('data')

    return download_pages(rpc, out, resume=resume, acknowledge=acknowledge)


def download_pages(rpc, out, *, resume=False, acknowledge=True):
    from air56_break_adc_timeline import BREAK_ENTRY_PAIRS, PAIR as TIMELINE_PAIR, TIM1_PAIRS

    initial = rpc('/api/status')
    pair = (initial.get('fw_build'), initial.get('mc_fw_build'))
    if not acknowledge:
        from air56_capture_archive import archive_capture
        boot = initial.get('linux_boot_id')
        run = initial.get('run_id')
        if pair not in TIM1_PAIRS or not boot or type(run) is not int or run <= 0:
            raise RuntimeError("Need a TIM1 capture with known boot and run")

        def pages_only(path, body=None):
            if path == '/api/status' and body is None:
                s = rpc(path)
                if (s.get('linux_boot_id') != boot or s.get('run_id') != run
                        or s.get('foc_experiment_flags') != 5 or s.get('hmi_hv_armed') != 0
                        or s.get('hmi_hv_started') != 0):
                    raise RuntimeError("Need the same frozen, disarmed capture")
                return s
            if path == '/api/cmd' and body and body.get('cmd') in page_commands:
                return rpc(path, {'cmd': body['cmd']})
            raise RuntimeError("Only page reads are allowed")

        page_commands = {f'LSO PAGE {n}' for n in range(316)}
        return archive_capture(pages_only, out, page_data, decode, resume=resume,
                               pair=pair, acknowledge=False)
    if pair in ((2026120101, 2026120102), (2026120103, 2026120104), (2026120105, 2026120106),
                (2026121201, 2026121202), (2026121203, 2026121204), (2026121205, 2026121206),
                (2026121207, 2026121208), (2026121209, 2026121210), (2026121211, 2026121212),
                (2026121213, 2026121214), (2026121215, 2026121216), (2026121217, 2026121218),
                TIMELINE_PAIR, *BREAK_ENTRY_PAIRS):
        from air56_capture_archive import archive_capture
        return archive_capture(rpc, out, page_data, decode, resume=resume, pair=pair)
    if pair not in SUPPORTED_PAIRS:
        raise RuntimeError('Unsupported firmware pair')

    checked_off_at = float('-inf')

    def assert_off(s):
        nonlocal checked_off_at
        if ((s.get('fw_build'), s.get('mc_fw_build')) != pair or s.get('state') != 'SAFE' or
            s.get('pwm') != 0 or s.get('bp_status', 0x22) & 0x22 or not 0 <= s.get('mc_age_ms', 9999) < 300):
            raise RuntimeError('Wrong peer or fresh PWM-OFF evidence unavailable')
        checked_off_at = time.monotonic()

    def read_page(index, run=None):
        path = out / f'page_{index:03}.bin'
        if resume and index != 0 and path.exists():
            return page_data(path.read_bytes(), index, run)
        if time.monotonic() - checked_off_at >= .2:
            assert_off(rpc('/api/status'))
        rpc('/api/cmd', {'cmd':f'LSO PAGE {index}'})
        end = time.monotonic() + 4
        while time.monotonic() < end:
            s = rpc('/api/status')
            assert_off(s)
            try:
                packet = bytes.fromhex(s.get('mc_lso_page_hex', '-'))
                page = page_data(packet, index, run)
            except ValueError:
                time.sleep(.05)
                continue
            if resume and path.exists() and path.read_bytes() != packet:
                raise RuntimeError(f'LSO page {index} changed while resuming')
            path.write_bytes(packet)
            return page
        raise RuntimeError(f'LSO page {index} unavailable')

    assert_off(initial)
    epoch, header = read_page(0)
    magic, start, end, count, reason, _, first_fault, _ = HEADER.unpack(header)
    if magic != MAGIC or start & 0xffff != epoch or count > 512 or not 1 <= reason <= 5:
        raise ValueError('No matching completed LSO record')
    if pair in START_PAIRS:
        diagnostic = b''.join(read_page(index, epoch)[1] for index in (259, 260))
        (out / 'start_diagnostic.bin').write_bytes(diagnostic)
        startup = decode_start(diagnostic, start, end, reason)
        (out / 'start_diagnostic.json').write_text(
            json.dumps(startup, indent=2) + '\n', encoding='utf8')
        if pair in (HANDOFF_PAIR, ADC_WINDOW_PAIR, *FLUX_VOLTAGE_PAIRS) and startup['magnetization']:
            start_q = read_page(262, epoch)[1]
            (out / 'start_quadrature.bin').write_bytes(start_q)
            (out / 'start_quadrature.json').write_text(json.dumps(decode_start_q(start_q, start,
                startup['magnetization']['checks']), indent=2) + '\n', encoding='utf8')
            if pair in FLUX_VOLTAGE_PAIRS:
                voltage = read_page(263, epoch)[1]
                (out / 'start_voltage.bin').write_bytes(voltage)
                (out / 'start_voltage.json').write_text(json.dumps(decode_flux_voltage(voltage, start),
                    indent=2) + '\n', encoding='utf8')
            if pair == STEP_WINDOW_PAIR:
                window = read_page(264, epoch)[1]
                (out / 'start_step_window.bin').write_bytes(window)
                (out / 'start_step_window.json').write_text(json.dumps(decode_step_window(
                    window, start, startup['magnetization']['checks']), indent=2) + '\n', encoding='utf8')
            if pair in (STATIONARY_DRIVE_PAIR, ADC_PAIR_RELEASE, VF_COMPARISON_PAIR, VF_RECEIVER_PAIR, FOC_WINDOW_PAIR, *AXIS_PAIRS):
                drive = read_page(264, epoch)[1]
                (out / 'start_stationary_drive.bin').write_bytes(drive)
                (out / 'start_stationary_drive.json').write_text(json.dumps(decode_stationary_drive(
                    drive, start, startup['magnetization']['checks']), indent=2) + '\n', encoding='utf8')
        if pair in (FOC_WINDOW_PAIR, *AXIS_PAIRS) and (startup['magnetization'] or first_fault & 0x10):
            windows = read_page(266, epoch)[1]
            (out / 'start_windows.bin').write_bytes(windows)
            (out / 'start_windows.json').write_text(json.dumps(decode_start_windows(windows, start),
                indent=2) + '\n', encoding='utf8')
        if pair in AXIS_PAIRS:
            samples = {label: decode_axis_sample(read_page(page, epoch)[1], start)
                       for page, label in ((267, 'zero_command'), (268, 'stationary_plateau'),
                                           (269, 'next_period_vw'))}
            if pair in (BOOTSTRAP_PAIR, *PAIRED_START_RELEASES):
                samples['last_bootstrap_below_trip'] = decode_axis_sample(read_page(270, epoch)[1], start)
            (out / 'axis_samples.json').write_text(json.dumps(samples, indent=2) + '\n', encoding='utf8')
            if pair in PAIRED_START_RELEASES:
                comparison = decode_start_pairs(read_page(271, epoch)[1], start)
                (out / 'start_pairs.json').write_text(json.dumps(comparison, indent=2) + '\n', encoding='utf8')
            if pair in (START_CLAMP_PAIR, TORQUE_OBSERVER_PAIR, START_PULSES_PAIR, START_QUADRATURE_PAIR):
                raw_mode = read_page(272, epoch)[1]
                comparison = decode_start_common_mode(raw_mode, start)
                (out / 'start_common_mode.bin').write_bytes(raw_mode)
                (out / 'start_common_mode.json').write_text(json.dumps(comparison, indent=2) + '\n', encoding='utf8')
            if pair == START_QUADRATURE_PAIR:
                balance = decode_start_balance(read_page(273, epoch)[1], start)
                (out / 'start_balance.json').write_text(json.dumps(balance, indent=2)+'\n',encoding='utf8')
    if pair in (ADC_PAIR_RELEASE, VF_COMPARISON_PAIR, VF_RECEIVER_PAIR, FOC_WINDOW_PAIR, *AXIS_PAIRS) and first_fault & 1:
        try:
            adc_pair = read_page(265, epoch)[1]
        except RuntimeError as exc:
            # MC_DURATION also has sources outside acquisition.
            (out / 'adc_pair_fault_unavailable.txt').write_text(str(exc) + '\n', encoding='utf8')
        else:
            (out / 'adc_pair_fault.bin').write_bytes(adc_pair)
            (out / 'adc_pair_fault.json').write_text(json.dumps(decode_adc_pair(adc_pair, start),
                indent=2) + '\n', encoding='utf8')
    if pair in (TRIP_PAIR, *START_PAIRS) and first_fault & 0x40:
        trip = b''.join(read_page(index, epoch)[1] for index in (257, 258))
        (out / 'first_overcurrent.bin').write_bytes(trip)
        (out / 'first_overcurrent.json').write_text(json.dumps(decode_trip(trip, start), indent=2) + '\n',
                                                    encoding='utf8')
    if pair in (FIELD_PAIR, HANDOFF_PAIR, ADC_WINDOW_PAIR, *FLUX_VOLTAGE_PAIRS) and first_fault & 0x20:
        field = read_page(261, epoch)[1]
        (out / 'field_fault.bin').write_bytes(field)
        (out / 'field_fault.json').write_text(json.dumps(decode_field_fault(field, start), indent=2) + '\n',
                                              encoding='utf8')
    samples = b''.join(read_page(i, epoch)[1] for i in range(1, (count + 1) // 2 + 1))
    return header + samples[:count * ROW.size]


def save_capture(raw, out):
    report, rows = decode(raw)
    (out/'capture.bin').write_bytes(raw)
    with (out/'currents_dwt.csv').open('w', newline='', encoding='utf8') as handle:
        writer = csv.writer(handle)
        writer.writerow(('time_ms','ia_A','ib_A','ic_A','peak_ia_A','peak_ib_A','peak_ic_A','max_dwt_cycles'))
        for tick, ia, ib, pa, pb, pc, dwt in rows:
            writer.writerow((tick/170000,ia*AMP,ib*AMP,(-ia-ib)*AMP,pa*AMP,pb*AMP,pc*AMP,dwt))
    (out/'report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--url', required=True)
    p.add_argument('--token-file', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    p.add_argument("--resume", action="store_true", help="Resume a capture in its existing directory")
    p.add_argument("--no-ack", action="store_true", help="TIM1 pairs only. Verify and leave the capture frozen")
    a = p.parse_args()
    a.output.mkdir(exist_ok=a.resume)
    save_capture(download(a.url, a.token_file, a.output, resume=a.resume,
                          acknowledge=not a.no_ack), a.output)


if __name__ == '__main__':
    main()
