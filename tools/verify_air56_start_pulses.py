"""Offline compiled-controller tests, including a narrow-pulse loss hypothesis."""
import json
from concurrent.futures import ProcessPoolExecutor, as_completed

import verify_air56_lso_adc_window as adc
import verify_air56_start_clamp as clamp
import verify_air56_bootstrap as boot
from prepare_air56_start_pulses import BASE, NEW, OUT, ROOT, RUN, digest, release
from read_air56_lso_capture import AMP, decode, decode_start_common_mode, page_data
from verify_air56_adc_zero import polarize
from verify_air56_lso_step_window import page
from verify_air56_lso_timing_aspep import Firmware, TIM1, test_ccm_startup

ELF = OUT / "image" / (release.NAME + ".elf")
CAP = RUN / "capture"


def simulate(name, legacy=False, narrow_us=0.0, duration_ms=5000, **params):
    image = BASE if legacy else OUT
    adc.startup.NEW = release.NEW if legacy else NEW
    common = {}
    def read(link):
        start = link.fw.get(link.trace + 12)
        raw = (page(link, 272, start) if duration_ms==5000 else
               bytes(link.fw.cpu.mem_read(link.s["air56_clamp_diag"], 32)))
        common.update(decode_start_common_mode(raw, start))

    def poles(duties, currents, bus):
        values = []
        for duty, current in zip(duties, currents):
            sign = max(-1., min(1., current / .012))
            time_us = duty * 62.5 / adc.TIMER_HALF
            # Sensitivity model: a switched pole loses additional high time
            # for short, low-duty commands. No added loss on a held pole.
            short = narrow_us * max(0., min(1., (16.-time_us)/8.))
            edge = 2.7 * sign + short if 0 < duty < adc.TIMER_HALF else 0.
            voltage = max(0., min(bus, bus*(time_us-edge)/62.5))
            values.append(voltage-.75*sign)
        return values

    if name == "archive":
        _, rows = decode((CAP / "capture.bin").read_bytes())
        vectors = [(a*AMP, b*AMP, (-a-b)*AMP) for _, a, b, *_ in rows]
        params["sample_currents"] = lambda t: vectors[min((t-1)//160, len(vectors)-1)]
    if name == "zero":
        params["sample_currents"] = lambda t: (0., 0., 0.)
    result = adc.model_from_timer(image/"image"/ELF.name, image, 321., caps=3, use_adc_irq=True,
        duration_ms=duration_ms, startup_limit_V=34., expect_run=None, expected_fault=None, settled_from_s=3,
        report_speed_deviation=True, inverter_poles=None if name=="ideal" else poles,
        prepare_feedback=polarize, output=read, **params)
    result.update(common=common, narrow_us=narrow_us)
    print(name, narrow_us, result["first_run_ms"], result["stop_ms"], result["first_fault"],
          common["clamped"], result["settled_rpm_range"], flush=True)
    return result


def registers():
    fw = Firmware(ELF)
    pwm = fw.sym["PWM_Handle_M1"]
    shift = pwm+boot.member(ELF, "StartClampEighths")
    req = pwm+boot.member(ELF, "StartPairRequest")
    def program(mode, pair, compares):
        for i, value in enumerate(compares):
            fw.put(pwm+80+2*i, value, "H")
        fw.put(shift, mode, "B")
        fw.put(req, pair, "B")
        return fw.call("R3_2_SetADCSampPointSectX", pwm)
    input_ccr = (2656, 2420, 2892)
    rows = []
    for mode, pair in zip((40, 24, 24, 40), (1, 3, 1, 3)):
        assert program(mode, pair, input_ccr) == 0
        a,b,c,trig = fw.words(TIM1+0x34, 4)
        sector = fw.get(pwm+boot.SECTOR,"B")
        assert adc.PHASE_PAIRS[sector] == ((0,1) if pair==1 else (1,2))
        assert adc.legal_window((a,b,c), trig, sector)
        rows.append([a,b,c])
    assert rows == [[0,0,0],[472,0,944],[472,0,944],[0,0,0]]
    assert program(24,1,(2656,2420,4000)) != 0
    assert list(fw.words(TIM1+0x34,3)) == rows[-1]
    assert program(24,0,input_ccr)==0 and tuple(fw.words(TIM1+0x34,3))==input_ccr
    return rows


if __name__=="__main__":
    cases = {"ideal":{}, "old_loss":{"legacy":True, "narrow_us":2.0}, "loss":{"narrow_us":2.4},
             "lower_loss":{"narrow_us":2.0}, "higher_loss":{"narrow_us":2.8},
             "zero":{}, "archive":{}, "locked":{"narrow_us":2.4, "rotor_locked":True},
             "jam":{"narrow_us":2.4, "lock_at_ms":3000}}
    verification = {}
    with ProcessPoolExecutor(max_workers=9) as pool:
        futures = {pool.submit(simulate, name, **args):name for name,args in cases.items()}
        for future in as_completed(futures):
            verification[futures[future]] = future.result()
    ccm_bytes = test_ccm_startup(ELF)
    clamp.ELF = ELF
    pwm_cases = clamp.pwm_tests()
    carrier = registers()
    counts,_ = Firmware(ELF).off_dwt_fixture()
    assert len(counts)==64 and max(counts)<4000
    boot.NEW = NEW
    event, before, zeros = boot.evidence()
    for bootstrap in (False,True):
        assert list(boot.replay(ELF,zeros,event,before,bootstrap)) == list(event["phase_counts"])
    hashes = json.loads((OUT/"preserved_inputs_sha256.json").read_text())
    assert all(digest(ROOT/path)==expected for path,expected in hashes.items())
    assert digest(CAP/"capture.bin")=="485d0976dccadd6ffeb36ec42d391338378cfd57e4b7cc201901f2ac6c492be9"
    for name in ("drive_parameters.h","air56_st_lso_limits.h","air56_lso_field_guard.h","air56_start_pairs.h"):
        assert digest(OUT/"Inc"/name)==digest(BASE/"Inc"/name)
    start, _ = page_data((CAP/"page_000.bin").read_bytes(), 0)
    _, common = page_data((CAP/"page_272.bin").read_bytes(), 272, start)
    recorded = decode_start_common_mode(common, int.from_bytes(common[4:8],"little"))
    ok = all(verification[k]["first_fault"]==0 and verification[k]["speed_band_pass"] and
             verification[k]["stop_ms"]==5000 for k in ("ideal","loss","lower_loss","higher_loss"))
    blocked = all(verification[k]["first_fault"] and verification[k]["first_run_ms"] is None
                  for k in ("archive","zero","old_loss"))
    stall = all(verification[k]["first_fault"] and verification[k]["stop_ms"]<5000 for k in ("jam","locked"))
    same_plant = verification["old_loss"]["common"]["clamped"]["vw_id_A"]
    assert abs(same_plant-recorded["clamped"]["vw_id_A"]) < .012
    report = dict(recorded=recorded, tests=verification, free_pass=ok, weak_signal_blocked=blocked,
        ccm_bytes_verified_after_reset=ccm_bytes, model_is_period_averaged=True,
        stall_pass=stall, protected_files=len(hashes), binary_sha256=digest(ELF.with_suffix(".bin")),
        timer_registers=carrier, regression_register_cases=pwm_cases, current_trip_replayed=True,
        emulator_cases=len(counts), max_emulator_instructions=max(counts), hardware_DWT_verified=False,
        powered_run=False)
    (OUT/"verification.json").write_text(json.dumps(report,indent=2))
    assert ok and blocked and stall, "See individual results in verification.json"
