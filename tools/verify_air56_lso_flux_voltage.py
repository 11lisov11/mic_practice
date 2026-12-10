"""Verify the stationary flux release and its diagnostic export without hardware."""
import json
import math
import struct
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256

import verify_air56_lso_adc_window as adc
from prepare_air56_lso_adc_window import DRIVER
from prepare_air56_lso_flux_voltage import BASE, NEW, OLD, OUT, ROOT
from read_air56_lso_capture import AMP, decode, decode_field_fault, decode_flux_voltage, page_data

ELF = OUT / 'image/ACIM-AIR56B2-LSO_FOC.elf'
BENCH = OUT.parent / 'lso_2316_5hz_001424_590387/capture'


def voltage_page(link, summary):
    packet = link.send(8, 0, struct.pack('<BBIBB', 7, 0, 263, 1, 0xa6))
    ms = summary['start_ms']
    assert len(packet) == 3, (len(packet), link.fw.get(link.trace + 4),
                              link.fw.get(link.trace + 20), link.fw.get(link.trace + 28))
    raw = page_data(packet[2], 263, ms & 0xffff)[1]
    return decode_flux_voltage(raw, ms)


def modeled_start(loss):
    adc.startup.NEW = NEW
    diagnostic = {}
    field_fault = {}
    expected_fault = 0x20 if loss >= 12.46 else 0

    def collect(link):
        if expected_fault:
            link.fw.put(link.s['air56_uart_poll_cycles'], link.now * 170000)
            link.send()  # Commit the fault before requesting the stopped-only page.
        start = link.fw.get(link.trace + 12)
        diagnostic.update(voltage_page(link, {'start_ms': start}))
        if expected_fault:
            raw = bytes(link.fw.cpu.mem_read(link.s['air56_first_field_fault'], 32))
            field_fault.update(decode_field_fault(raw, start))

    report = adc.model_from_timer(ELF, OUT, 327, loss, startup_limit_V=26, output=collect,
                                 expected_fault=expected_fault)
    assert diagnostic['result'] == 'qualified'
    if loss:
        assert diagnostic['steps'] and abs(diagnostic['observer_pole_loss_V'] - loss) < .5
    else:
        assert not diagnostic['steps'] and diagnostic['observer_pole_loss_V'] < .5
    return dict(report, voltage_diagnostic=diagnostic, field_fault=field_fault or None)


def timeout_from_recorded_current():
    link, step, freeze = adc.startup.startup_fixture(ELF)
    fw, s = link.fw, link.s
    fw.put(link.mc + 25, 16, 'B')
    switch = s['R3_2_SwitchOnPWM'] & ~1

    def switch_on(cpu, address, size, _):
        fw.put(adc.TIM1 + 0x44, fw.get(adc.TIM1 + 0x44) | 0x8000)
        link.stub(cpu, address, size, 'bridge fixture')

    fw.cpu.hook_add(adc.UC_HOOK_CODE, switch_on, begin=switch, end=switch)
    fw.call('TSK_MediumFrequencyTaskM1')
    assert fw.get(link.mc + 25, 'B') == 4
    report, rows = decode((BENCH / 'capture.bin').read_bytes())
    peak = json.loads((BENCH / 'start_quadrature.json').read_text())
    assert report['elapsed_ms'] == 5000 and not report['first_fault']
    assert peak['vd_at_peak_command_counts'] == 2270 and peak['id_at_peak_counts'] == -629
    raw = peak['adc_jdr_pair'][0] | (peak['adc_jdr_pair'][1] << 16)
    base = link.now
    for ms in range(2, 401, 2):
        # The archive has a current vector per 10 ms. Hold it between rows.
        # Vd remains at the former ceiling. This replays the stall, not the revised plant response.
        _, a, b, *_ = rows[min(ms // 10, len(rows) - 1)]
        d = round(-(a + 2 * b) / math.sqrt(3))
        fw.cpu.mem_write(s['air56_start_latest'], struct.pack('<hhhhIHxx', a, d, 0, 2270, raw, 4))
        fw.put(s['air56_adc_stamp'], (base + ms) * 170000)
        step(ms, d)
        assert fw.get(link.mc + 25, 'B') != 6
    assert not (fw.get(adc.TIM1 + 0x44) & 0x8000)
    assert fw.get(link.trace + 28) == 0x10, (
        fw.get(link.trace + 28), fw.get(link.trace + 4),
        fw.get(s['air56_flux_checks'], 'H'), fw.get(link.mc + 25, 'B'))
    summary = freeze()
    assert summary['stop_reason'] == 4 and summary['terminal_faults'] & 0x10
    diagnostic = voltage_page(link, summary)
    assert diagnostic['result'] == 'timeout'
    return dict(archived_id_peak_A=peak['id_at_peak_counts'] * AMP, archived_Vd_counts=2270,
                pwm_disabled_at_ms=400, fault=0x10, voltage_diagnostic=diagnostic)


def main():
    adc.startup.NEW = OLD
    old = adc.model_from_timer(adc.ELF, BASE, 327, 10.9, 300, expect_run=False)
    adc.startup.NEW = adc.trip.NEW = adc.uart.NEW = NEW
    adc.ELF = ELF
    adc.field.ELF, adc.field.OUT, adc.field.NEW = ELF, OUT, NEW
    with ProcessPoolExecutor(max_workers=3) as pool:
        benchmarks = {loss: pool.submit(modeled_start, loss) for loss in (0.0, 10.9, 12.46)}
        timeout = timeout_from_recorded_current()
        prior_trip = json.loads((adc.CAPTURE / 'first_overcurrent.json').read_text())
        plan = adc.timer_cases(tuple(prior_trip['timer_at_fault_handler']['ccr'][:3]),
                               prior_trip['timer_at_fault_handler']['ccr'][3], prior_trip['sampling_sector'] - 1)
        replay = adc.overcurrent_replay(prior_trip)
        adc.field.firmware_fault_and_export(observer='ACIM_LSO_CalcAngleVoltage')
        adc.trip.verify_trip(ELF)
        adc.uart.prearm_errors(ELF)
        adc.uart.active_errors(ELF)
        adc.test_uart(ELF)
        guards, _ = adc.test_uno(ELF, NEW[1])
        fw = adc.Firmware(ELF)
        dwt, _ = fw.off_dwt_fixture()
        stack = fw.sym['_estack'] - fw.sym['_ebss']
        assert len(dwt) == 64 and max(dwt) < 4000 and stack >= 3072
        adc.test_ccm_startup(ELF)
        model = {loss: future.result() for loss, future in benchmarks.items()}
    hmi_path = OUT / 'web_hmi/server.py'
    hmi = adc.load('air56_flux_voltage_hmi', hmi_path)
    for index, valid in ((0, True), (262, True), (263, True), (264, False)):
        assert hmi.AppState.trial_command_check(None, f'LSO PAGE {index}')[0] == valid
    before, running, complete = (dict(s, fw_build=NEW[0], mc_fw_build=NEW[1]) for s in adc.replay_statuses())
    commands, messages, state = adc.run_watchdog(hmi, before, running, [complete], [True, False])
    assert not commands and state['hmi_hv_armed'] == 0
    assert any('WIFI_BOUNDED_COMPLETE' in msg for msg in messages)
    for name in ('air56_st_lso_limits.h', 'air56_lso_capture.h', 'air56_lso_field_guard.h',
                 'uart_v3_transport.h', 'drive_parameters.h'):
        assert (OUT / 'Inc' / name).read_bytes() == (BASE / 'Inc' / name).read_bytes()
    for name in (DRIVER, 'Inc/current_adc_window_plan.h'):
        assert (OUT / name).read_bytes() == (BASE / name).read_bytes()
    preserved = json.loads((OUT / 'preserved_inputs_sha256.json').read_text())
    for name, digest in preserved.items():
        assert sha256((ROOT / name).read_bytes()).hexdigest() == digest
    report = dict(passed=True, pair=NEW, hardware_commands=0, installed=False,
                  previous_plant_with_loss=old, recorded_current_replay=timeout,
                  adc_window_replay=plan, overcurrent_replay=replay, plant_models=model,
                  off_cases=len(dwt), off_max_emulator_instructions=max(dwt), actual_target_DWT_pending=True,
                  stack_headroom_bytes=stack, DWT_limit=4000, ADC_age_limit_us=2000, guards=guards,
                  preserved_files=len(preserved), web_hmi_sha256=sha256(hmi_path.read_bytes()).hexdigest(),
                  images_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in (OUT / 'image').iterdir()})
    (OUT / 'verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
