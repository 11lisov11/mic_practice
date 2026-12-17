"""Replay the captured currents, exercise each step gate, and verify both images."""
import json
import math
import struct
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256

import verify_air56_lso_adc_window as adc
from prepare_air56_lso_adc_window import DRIVER
from prepare_air56_lso_step_window import BASE, NEW, OLD, OUT, ROOT
from read_air56_lso_capture import AMP, decode, decode_flux_voltage, decode_step_window, page_data

ELF = OUT / 'image/ACIM-AIR56B2-LSO_FOC.elf'
OLD_ELF = BASE / 'image/ACIM-AIR56B2-LSO_FOC.elf'
CAPTURE = OUT.parent / 'lso_2320_5hz_20261127_114017_699037/capture'


def page(link, number, start):
    link.fw.put(link.s['air56_uart_poll_cycles'], link.now * 170000)
    packet = link.send(8, 0, struct.pack('<BBIBB', 7, 0, number, 1, 0xa6))
    assert len(packet) == 3, (number, len(packet))
    return page_data(packet[2], number, start & 0xffff)[1]


def diagnostics(link):
    fw = link.fw
    start = fw.get(link.trace + 12)
    checks = fw.get(link.s['air56_flux_checks'], 'H')
    return (decode_flux_voltage(page(link, 263, start), start),
            decode_step_window(page(link, 264, start), start, checks))


def modeled_start(loss):
    adc.startup.NEW = NEW
    diagnostic = {}

    def collect(link):
        diagnostic['voltage'], diagnostic['window'] = diagnostics(link)

    report = adc.model_from_timer(ELF, OUT, 325, loss, startup_limit_V=26, output=collect, settled_from_s=3)
    voltage = diagnostic['voltage']
    assert voltage['result'] == 'qualified'
    if loss:
        assert voltage['steps'] and abs(voltage['observer_pole_loss_V'] - loss) < .6
    else:
        assert not voltage['steps'] and voltage['observer_pole_loss_V'] < .6
    return dict(report, diagnostic=diagnostic)


def captured_currents(legacy):
    fw_report, rows = decode((CAPTURE / 'capture.bin').read_bytes())
    assert fw_report['first_fault'] == 0x10 and fw_report['elapsed_ms'] == 414
    pair, elf = (OLD, OLD_ELF) if legacy else (NEW, ELF)
    adc.startup.NEW = pair
    currents = [(ia * AMP, ib * AMP, (-ia - ib) * AMP) for _, ia, ib, *_ in rows]
    vd_checks = []
    result = {}

    def sample(tick):
        # Each saved row provides the coherent latest vector for a 10 ms block.
        return currents[min((tick - 1)//160, len(currents) - 1)]

    def inspect(link, ms):
        if ms < 60:
            return
        fw = link.fw
        q, d, _vq, vd = struct.unpack('<4h', fw.cpu.mem_read(link.s['air56_start_latest'], 8))
        stage = fw.get(link.s['air56_flux_step'], 'B')
        vd_checks.append(dict(time_ms=ms, id=d, iq=q, vd=vd, step=stage))

    def collect(link):
        start = link.fw.get(link.trace + 12)
        result['voltage'] = decode_flux_voltage(page(link, 263, start), start)
        if not legacy:
            _, result['window'] = diagnostics(link)

    report = adc.model_from_timer(elf, OUT, 325, duration_ms=500, expect_run=False,
                                  startup_limit_V=26, output=collect, expected_fault=0x10,
                                  sample_currents=sample, observe_command=inspect)
    assert result['voltage']['result'] == 'timeout'
    result.update(first_fault=report['first_fault'], stopped_ms=report['stop_ms'], points=vd_checks)
    return result


def step_gate(case):
    adc.startup.NEW = NEW
    link, step, freeze = adc.startup.startup_fixture(ELF)
    fw, symbols = link.fw, link.s
    switch = symbols['R3_2_SwitchOnPWM'] & ~1

    def switch_on(cpu, address, size, _):
        fw.put(adc.TIM1 + 0x44, fw.get(adc.TIM1 + 0x44) | 0x8000)
        link.stub(cpu, address, size, 'bridge fixture')

    fw.cpu.hook_add(adc.UC_HOOK_CODE, switch_on, begin=switch, end=switch)
    fw.put(link.mc + 25, 16, 'B')
    fw.call('TSK_MediumFrequencyTaskM1')
    assert fw.get(link.mc + 25, 'B') == 4
    _, rows = decode((CAPTURE / 'capture.bin').read_bytes())
    for ms in range(2, 401, 2):
        _, a, b, *_ = rows[min(ms//10, len(rows) - 1)]
        d = round(-(a + 2*b) / math.sqrt(3))
        stage = fw.get(symbols['air56_flux_step'], 'B')
        limit = int((14 + 2*stage)*math.sqrt(3)*32767 / 350)
        if case == 'brief_dips':
            # Each 20 ms window has 2 samples 25% below the ceiling.
            vd = limit*3//4 if (ms//2) % 5 == 0 else limit
        elif case == 'low_vd':
            vd = limit*4//5
        else:
            a, vd = 500, limit  # Iq = 0.300 A still breaks the sequence.
        raw = struct.pack('<hhhhIHxx', a, d, 0, vd, 0, 4)
        fw.cpu.mem_write(symbols['air56_start_latest'], raw)
        step(ms, d)
        assert fw.get(link.mc + 25, 'B') != 6
    summary = freeze()
    assert summary['terminal_faults'] & 0x10 and summary['stop_reason'] == 4
    assert fw.get(adc.TIM1 + 0x44) & 0x8000 == 0
    voltage, window = diagnostics(link)
    assert (voltage['result'], window['checks']) == ('timeout', 200)
    if case == 'brief_dips':
        assert len(voltage['steps']) == 5 and window['voltage_blocked_windows'] == 0
    elif case == 'low_vd':
        assert not voltage['steps'] and window['voltage_blocked_windows'] > 0
    else:
        assert not voltage['steps'] and window['iq_blocked_checks'] > 0 and not window['windows_evaluated']
    return dict(voltage=voltage, window=window, pwm_disabled_at_ms=400)


def main():
    adc.startup.NEW = adc.trip.NEW = adc.uart.NEW = NEW
    adc.ELF = ELF
    adc.field.ELF, adc.field.OUT, adc.field.NEW = ELF, OUT, NEW
    with ProcessPoolExecutor(max_workers=4) as pool:
        plant = {loss: pool.submit(modeled_start, loss) for loss in (0.0, 10.9, 12.46)}
        replays = {'2320': pool.submit(captured_currents, True), '2322': pool.submit(captured_currents, False)}
        step_tests = {case: step_gate(case) for case in ('brief_dips', 'low_vd', 'high_iq')}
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
        model = {loss: future.result() for loss, future in plant.items()}
        replay = {firmware: future.result() for firmware, future in replays.items()}
    hmi_path = OUT / 'web_hmi/server.py'
    hmi = adc.load('air56_step_window_hmi', hmi_path)
    for index, valid in ((0, True), (263, True), (264, True), (265, False)):
        assert hmi.AppState.trial_command_check(None, f'LSO PAGE {index}')[0] == valid
    before, running, complete = (dict(s, fw_build=NEW[0], mc_fw_build=NEW[1]) for s in adc.replay_statuses())
    commands, messages, state = adc.run_watchdog(hmi, before, running, [complete], [True, False])
    assert not commands and not state['hmi_hv_armed'] and any('WIFI_BOUNDED_COMPLETE' in m for m in messages)
    for name in ('Inc/air56_st_lso_limits.h', 'Inc/air56_lso_capture.h', 'Inc/air56_lso_field_guard.h',
                 'Inc/current_adc_window_plan.h', 'Inc/uart_v3_transport.h', 'Inc/drive_parameters.h', DRIVER,
                 'Src/mc_interface.c'):
        assert (OUT / name).read_bytes() == (BASE / name).read_bytes()
    preserved = json.loads((OUT / 'preserved_inputs_sha256.json').read_text())
    for name, digest in preserved.items():
        assert sha256((ROOT / name).read_bytes()).hexdigest() == digest
    report = dict(passed=True, pair=NEW, hardware_commands=0, installed=False,
                  capture_replay_scope='coherent current vectors held for 10 ms, true intra-window Vd unavailable',
                  current_replay=replay, gate_tests=step_tests, plant_models=model,
                  adc_window_replay=aperture, overcurrent_replay=overcurrent, uart_guards=guards,
                  off_cases=len(dwt), off_max_emulator_instructions=max(dwt), actual_target_DWT_pending=True,
                  stack_headroom_bytes=stack, DWT_limit=4000, ADC_age_limit_us=2000,
                  preserved_files=len(preserved), web_hmi_sha256=sha256(hmi_path.read_bytes()).hexdigest(),
                  images_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in (OUT / 'image').iterdir()})
    (OUT / 'verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(json.dumps({k: report[k] for k in ('passed', 'pair', 'off_cases', 'off_max_emulator_instructions',
                                           'preserved_files', 'plant_models')}))


if __name__ == '__main__':
    main()
