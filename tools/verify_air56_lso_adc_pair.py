"""Verify ADC pairing on compiled firmware and seal the candidate without hardware."""
import json
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

import verify_air56_lso_adc_window as adc
import verify_air56_lso_stationary_drive as stationary
from prepare_air56_lso_adc_pair import BASE, NEW, OUT, ROOT
from prepare_air56_lso_adc_window import DRIVER
from read_air56_lso_capture import decode_adc_pair, decode_field_fault
from verify_air56_lso_step_window import page

ELF = OUT / 'image/ACIM-AIR56B2-LSO_FOC.elf'
ADC1, ADC2 = 0x50000000, 0x50000100
JEOS, JQOVF = 0x40, 0x400


def make_fixture(caps=2):
    adc.startup.NEW = NEW
    link, _, _ = adc.startup.startup_fixture(ELF, caps=caps)
    fw, s = link.fw, link.s
    fw.cpu.mem_map(ADC1, 0x1000)
    pwm = s['PWM_Handle_M1']
    fw.put(s['pwmcHandle'], pwm)
    for suffix in ('Iq', 'Id'):
        fw.call('PID_HandleInit', s[f'PID{suffix}Handle_M1'])
    for offset in (0x88, 0x8c, 0x90):
        fw.put(pwm + offset, 32768)
    fw.put(pwm + 0x7a, 4, 'B')
    fw.put(adc.TIM1 + 0x24, 5200)
    fw.put(adc.TIM1 + 0x2c, 5312)
    for i, count in enumerate((2600, 2512, 2800, 5184)):
        fw.put(adc.TIM1 + 0x34 + 4 * i, count)
    fw.put(ADC1 + 0x80, 32768 - 16)
    fw.put(ADC2 + 0x80, 32768 + 32)
    fw.calculate_dwt = True
    fw.put(s['air56_adc_stamp'], 0)
    return link


def injected(case, *, caps=2):
    link = make_fixture(caps)
    fw, s = link.fw, link.s
    fw.put(ADC1, JEOS)
    fw.put(ADC2, 0 if case in ('late', 'missing', 'next_update') else JEOS)
    if case == 'overflow':
        fw.put(ADC2, JEOS | JQOVF)
    if case == 'uev_pending':
        fw.put(adc.TIM1 + 0x10, 1)
    if case == 'late':
        reads = []

        def arrives(cpu, access, address, size, value, _):
            reads.append(fw.instructions)
            if len(reads) == 2:
                fw.put(ADC2, JEOS)

        fw.cpu.hook_add(UC_HOOK_MEM_READ, arrives, begin=ADC2, end=ADC2)
    changes = []

    def cleared(cpu, access, address, size, value, _):
        changes.append((address, value))

    for address in (ADC1, ADC2):
        fw.cpu.hook_add(UC_HOOK_MEM_WRITE, cleared, begin=address, end=address)
    if case == 'next_update':
        irq = 'TIM1_UP_TIM16_IRQHandler'
    else:
        irq = 'ADC1_2_IRQHandler'
    fw.call(irq)
    assert changes == [(ADC1, 0x460), (ADC2, 0x460)]
    if case in ('complete', 'late'):
        assert fw.get(adc.TIM1 + 0x44) & 0x8000 and fw.get(link.trace + 28) == 0
        assert fw.get(s['air56_adc_stamp']) > 0
        return dict(outputs_remain_enabled=True, current_stamp_advanced=True)
    assert not fw.get(adc.TIM1 + 0x44) & 0x8000
    assert fw.get(s['air56_adc_stamp']) == 0
    assert fw.get(link.trace + 28) == 1 and fw.get(link.trace + 20) == 4
    fw.calculate_dwt = False
    start = fw.get(link.trace + 12)
    diagnostic = decode_adc_pair(page(link, 265, start), start)
    assert diagnostic['adc_jdr1'] == [32752, 32800]
    assert diagnostic['sector'] == 5
    assert diagnostic['origin'] == ('next_timer_update' if case == 'next_update' else 'pair_irq')
    assert diagnostic['injected_sequence_complete'] == [True, case not in ('missing','next_update')]
    assert diagnostic['injected_queue_overflow'] == [False, case == 'overflow']
    return dict(outputs_remain_enabled=False, current_stamp_advanced=False, diagnostic=diagnostic)


def run_model(loss):
    adc.startup.NEW = NEW
    diagnostic = {}
    expected_fault = 0x20 if loss == 12.46 else 0

    def collect(link):
        if expected_fault:
            link.fw.put(link.s['air56_uart_poll_cycles'], link.now * 170000)
            link.send()
            raw = bytes(link.fw.cpu.mem_read(link.s['air56_first_field_fault'], 32))
            diagnostic['field_fault'] = decode_field_fault(raw, link.fw.get(link.trace + 12))
        diagnostic.update(stationary.record(link))

    model = adc.model_from_timer(
        ELF, OUT, 325, loss, startup_limit_V=26, output=collect, settled_from_s=3,
        expected_fault=expected_fault, use_adc_irq=True)
    assert diagnostic['voltage']['result'] == 'qualified'
    assert diagnostic['stationary_drive']['polarity_response_tick'] is not None
    return dict(model, diagnostic=diagnostic)


def main():
    adc.startup.NEW = adc.trip.NEW = adc.uart.NEW = NEW
    adc.ELF = ELF
    adc.field.ELF, adc.field.OUT, adc.field.NEW = ELF, OUT, NEW
    with ProcessPoolExecutor(max_workers=3) as pool:
        models = {loss: pool.submit(run_model, loss) for loss in (0.0, 10.9, 12.46)}
        pairs = {case: injected(case) for case in ('complete','late','missing','overflow','uev_pending','next_update')}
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
        plants = {k: f.result() for k, f in models.items()}
    hmi_path = OUT / 'web_hmi/server.py'
    hmi = adc.load('air56_adc_pair_hmi', hmi_path)
    for index, valid in ((0,True), (264,True), (265,True), (266,False)):
        assert hmi.AppState.trial_command_check(None, f'LSO PAGE {index}')[0] == valid
    for name in ('Inc/air56_st_lso_limits.h', 'Inc/air56_lso_capture.h', 'Inc/air56_lso_field_guard.h',
                 'Inc/current_adc_window_plan.h', 'Inc/uart_v3_transport.h', 'Inc/drive_parameters.h',
                 DRIVER, 'Src/mc_interface.c'):
        assert (OUT / name).read_bytes() == (BASE / name).read_bytes()
    saved = json.loads((OUT / 'preserved_inputs_sha256.json').read_text())
    for name, digest in saved.items():
        assert sha256((ROOT / name).read_bytes()).hexdigest() == digest
    report = dict(passed=True, pair=NEW, hardware_commands=0, installed=False,
                  adc_irq_pair_tests=pairs, plant_models=plants, adc_window_replay=aperture,
                  overcurrent_replay=overcurrent, uart_guards=guards,
                  off_cases=len(dwt), off_max_emulator_instructions=max(dwt), actual_target_DWT_pending=True,
                  stack_headroom_bytes=stack, DWT_limit=4000, ADC_age_limit_us=2000,
                  adc_pair_wait_cycles=64, hardware_cause_of_2324_failure_confirmed=False,
                  preserved_files=len(saved), web_hmi_sha256=sha256(hmi_path.read_bytes()).hexdigest(),
                  images_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in (OUT / 'image').iterdir()})
    (OUT / 'verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(json.dumps({k: report[k] for k in ('passed','pair','off_cases','off_max_emulator_instructions',
                                           'adc_irq_pair_tests','preserved_files')}))


if __name__ == '__main__':
    main()
