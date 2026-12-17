"""Verify fixed-angle acquisition, the positive-current interlock and the release."""
import json
import math
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256

import verify_air56_lso_adc_window as adc
from prepare_air56_lso_adc_window import DRIVER
from prepare_air56_lso_stationary_drive import BASE, NEW, OUT, ROOT
from read_air56_lso_capture import AMP, decode, decode_field_fault, decode_flux_voltage, decode_stationary_drive
from verify_air56_lso_step_window import page

ELF = OUT / 'image/ACIM-AIR56B2-LSO_FOC.elf'
RECORDED = OUT.parent / 'lso_2322_5hz_20261127_122258_992734/capture'


def record(link):
    start = link.fw.get(link.trace + 12)
    checks = link.fw.get(link.s['air56_flux_checks'], 'H')
    return dict(voltage=decode_flux_voltage(page(link, 263, start), start),
                stationary_drive=decode_stationary_drive(page(link, 264, start), start, checks))


def run_model(loss):
    adc.startup.NEW = NEW
    trace = {}
    expected_fault = 0x20 if loss == 12.46 else 0

    def collect(link):
        if expected_fault:
            link.fw.put(link.s['air56_uart_poll_cycles'], link.now * 170000)
            link.send()
            raw = bytes(link.fw.cpu.mem_read(link.s['air56_first_field_fault'], 32))
            trace['field_fault'] = decode_field_fault(raw, link.fw.get(link.trace + 12))
        trace.update(record(link))

    report = adc.model_from_timer(ELF, OUT, 325, loss, startup_limit_V=26,
                                  output=collect, settled_from_s=3, expected_fault=expected_fault)
    assert trace['voltage']['result'] == 'qualified'
    assert trace['stationary_drive']['polarity_response_tick'] is not None
    assert abs(trace['voltage']['observer_pole_loss_V'] - loss) < 1.0, (loss, trace)
    return dict(report, diagnostic=trace)


def run_without_response(kind):
    adc.startup.NEW = NEW
    baseline, rows = decode((RECORDED / 'capture.bin').read_bytes())
    assert baseline['first_fault'] == 0x10 and baseline['elapsed_ms'] in (413, 414)
    if kind == 'recorded':
        currents = [(ia * AMP, ib * AMP, (-ia - ib) * AMP) for _, ia, ib, *_ in rows]
    else:
        currents = [(0.0, .12, -.12)] if kind == 'opposite' else [(0.0, 0.0, 0.0)]
    trace = {}
    # The original independent q clamp is 14 V. Check the combined vector and
    # use the exported d-axis maximum to check the individual 18 V limit.
    limit_v = math.hypot(18, 14) * 325 / 350 + .07
    result = adc.model_from_timer(ELF, OUT, 325, duration_ms=500, expect_run=False,
                                  startup_limit_V=limit_v, expected_fault=0x10,
                                  sample_currents=lambda tick: currents[min((tick - 1)//160, len(currents) - 1)],
                                  output=lambda link: trace.update(record(link)))
    assert trace['voltage']['result'] == 'timeout'
    assert trace['stationary_drive']['polarity_response_tick'] is None
    assert trace['stationary_drive']['vd_max_counts'] <= 2918
    assert trace['stationary_drive']['at_unverified_cap_checks'] > 0 and not trace['stationary_drive']['at_full_cap_checks']
    return dict(no_RUN=True, first_fault=result['first_fault'], stopped_ms=result['stop_ms'], diagnostic=trace)


def main():
    adc.startup.NEW = adc.trip.NEW = adc.uart.NEW = NEW
    adc.ELF = ELF
    adc.field.ELF, adc.field.OUT, adc.field.NEW = ELF, OUT, NEW
    with ProcessPoolExecutor(max_workers=4) as pool:
        plants = {loss: pool.submit(run_model, loss) for loss in (0.0, 10.9, 12.46)}
        failures = {kind: pool.submit(run_without_response, kind) for kind in ('recorded', 'opposite', 'zero')}
        trip = json.loads((adc.CAPTURE / 'first_overcurrent.json').read_text())
        ccr = trip['timer_at_fault_handler']['ccr']
        aperture = adc.timer_cases(tuple(ccr[:3]), ccr[3], trip['sampling_sector'] - 1)
        overcurrent = adc.overcurrent_replay(trip)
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
        models = {k: f.result() for k, f in plants.items()}
        rejected = {k: f.result() for k, f in failures.items()}
    hmi_path = OUT / 'web_hmi/server.py'
    hmi = adc.load('air56_stationary_drive_hmi', hmi_path)
    for index, valid in ((0, True), (263, True), (264, True), (265, False)):
        assert hmi.AppState.trial_command_check(None, f'LSO PAGE {index}')[0] == valid
    before, running, complete = (dict(s, fw_build=NEW[0], mc_fw_build=NEW[1]) for s in adc.replay_statuses())
    commands, messages, state = adc.run_watchdog(hmi, before, running, [complete], [True, False])
    assert not commands and not state['hmi_hv_armed'] and any('WIFI_BOUNDED_COMPLETE' in m for m in messages)
    for name in ('Inc/air56_st_lso_limits.h', 'Inc/air56_lso_capture.h', 'Inc/air56_lso_field_guard.h',
                 'Inc/current_adc_window_plan.h', 'Inc/uart_v3_transport.h', 'Inc/drive_parameters.h',
                 DRIVER, 'Src/mc_interface.c'):
        assert (OUT / name).read_bytes() == (BASE / name).read_bytes()
    saved = json.loads((OUT / 'preserved_inputs_sha256.json').read_text())
    for name, digest in saved.items():
        assert sha256((ROOT / name).read_bytes()).hexdigest() == digest
    report = dict(passed=True, pair=NEW, hardware_commands=0, installed=False,
                  capture_replay_scope='latest coherent phase vector per saved 10 ms frame; intra-window samples unavailable',
                  no_positive_current_response=rejected, plant_models=models, adc_window_replay=aperture,
                  overcurrent_replay=overcurrent, uart_guards=guards,
                  off_cases=len(dwt), off_max_emulator_instructions=max(dwt), actual_target_DWT_pending=True,
                  stack_headroom_bytes=stack, DWT_limit=4000, ADC_age_limit_us=2000,
                  preserved_files=len(saved), web_hmi_sha256=sha256(hmi_path.read_bytes()).hexdigest(),
                  images_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in (OUT / 'image').iterdir()})
    (OUT / 'verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(json.dumps({k: report[k] for k in ('passed', 'pair', 'off_cases', 'off_max_emulator_instructions',
                                           'preserved_files', 'plant_models', 'no_positive_current_response')}))


if __name__ == '__main__':
    main()
