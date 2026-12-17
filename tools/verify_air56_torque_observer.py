"""Compare the actual compiled startup against the independent simulated shaft."""
import json
import math
from concurrent.futures import ProcessPoolExecutor

import verify_air56_lso_adc_window as adc
from prepare_air56_torque_observer import BASE, NAME, NEW, OUT
from prepare_air56_start_pairs import digest, ROOT
import verify_air56_start_clamp as clamp
import verify_air56_bootstrap as boot
import verify_air56_vf_comparison as vf
from read_air56_lso_capture import decode_field_fault
from read_air56_lso_capture import AMP
from verify_air56_adc_zero import polarize
from verify_air56_lso_timing_aspep import Firmware

ELF = OUT / "image" / (NAME + ".elf")
CASES = {"ideal": (0., 0.), "timer_smooth": (228/170, .035), "timer_sharp": (228/170, .004),
         "loss_smooth": (2.6, .035), "loss_sharp": (2.6, .004)}


def test(name, **plant):
    adc.startup.NEW = NEW
    delay, width = CASES[name]
    def poles(duties, currents, bus):
        voltage = []
        for duty, current in zip(duties, currents):
            sign = max(-1., min(1., current / width))
            drop = bus * delay * .016 if 0 < duty < adc.TIMER_HALF else 0.
            pole = max(0., min(bus, bus*duty/adc.TIMER_HALF - sign*drop))
            voltage.append(pole - sign*.75)
        return voltage

    diagnostic = {}
    turns = []
    angle = reactive = rated = 0.
    def observe(link, ms):
        nonlocal angle, reactive, rated
        fw, foc = link.fw, link.s["FOCVars"]
        hz = fw.get(link.s["ACIM_LSO_Component_M1"]+72,"f") / math.tau
        if fw.get(link.mc+25,"B") != 6 or hz < 3.5:
            angle = reactive = rated = 0.
            return
        iq, id_ = (fw.get(foc+i,"h")*AMP for i in (8,10))
        vq, vd = (fw.get(foc+i,"h")*326/(32767*math.sqrt(3)) for i in (18,20))
        angle += .002*hz
        reactive += vq*id_ - vd*iq
        rated += math.tau*hz*.5280939*(iq*iq+id_*id_)
        if angle >= 1.:
            turns.append([ms,reactive/rated])
            angle = reactive = rated = 0.
    def read(link):
        raw = bytes(link.fw.cpu.mem_read(link.s["air56_first_field_fault"],32))
        if any(raw):
            diagnostic.update(decode_field_fault(raw, link.fw.get(link.trace+12)))

    result = adc.model_from_timer(ELF, OUT, 326., duration_ms=5000, expected_fault=None,
        expect_run=None, startup_limit_V=26, prepare_feedback=polarize, output=read, observe_command=observe,
        use_adc_irq=True, caps=3, settled_from_s=3, report_speed_deviation=True,
        inverter_poles=poles if delay else None, **plant)
    result["field_diagnostic"] = diagnostic
    result["reactive_flux_by_turn"] = turns
    print(name, plant, result["first_run_ms"], result["stop_ms"], result["first_fault"],
          result["speed_band_pass"], flush=True)
    return result


if __name__ == "__main__":
    models = {}
    with ProcessPoolExecutor(max_workers=8) as pool:
        jobs = {name:pool.submit(test, name) for name in CASES}
        for name in CASES:
            jobs["locked_"+name] = pool.submit(test, name, rotor_locked=True)
        jobs["jam_after_acceleration"] = pool.submit(test,"loss_sharp",lock_at_ms=3000)
        for scale in (.5,2.):
            jobs["inertia_"+str(scale)] = pool.submit(test, "loss_sharp",inertia_scale=scale)
        for name, job in jobs.items():
            models[name] = job.result()
    counts, _ = Firmware(ELF).off_dwt_fixture()
    assert len(counts) == 64 and max(counts) < 4000
    clamp.ELF,clamp.OUT,clamp.NEW = ELF,OUT,NEW
    cases = clamp.pwm_tests()
    boot.NEW = NEW
    event,before,zeros = boot.evidence()
    for bootstrap in (False,True):
        assert list(boot.replay(ELF,zeros,event,before,bootstrap))==list(event["phase_counts"])
    vf.ELF,vf.NEW = ELF,NEW
    wire = vf.wire_checks()
    records = json.loads((BASE/"preserved_inputs_sha256.json").read_text())
    for path, expected in records.items():
        assert digest(ROOT/path)==expected,path
    for name in ("air56_lso_field_guard.h","air56_st_lso_limits.h","drive_parameters.h","air56_adc_pair.h"):
        assert digest(BASE/"Inc"/name) == digest(OUT/"Inc"/name)
    for name in ("archive_rows","zero_feedback"):
        models[name] = clamp.model(name)["simulation"]
        assert models[name]["stop_ms"] < 400 and models[name]["current_vector_peak_A"] < 1.35
    free_ok = all(models[n]["first_fault"] == 0 and models[n]["stop_ms"] == 5000
                  and 285 <= models[n]["settled_rpm_range"][0] <= models[n]["settled_rpm_range"][1] <= 315
                  for n in CASES)
    stall_ok = all(models["locked_"+n]["first_fault"] == 32 and models["locked_"+n]["stop_ms"] < 5000 for n in CASES)
    jam = models["jam_after_acceleration"]
    stall_ok = stall_ok and jam["first_fault"] != 0 and 3000 < jam["stop_ms"] < 5000
    report = dict(models=models, pair=NEW, emulator_instruction_max=max(counts),emulator_cases=len(counts),
                  pwm_cases=cases, unchanged_archive_files=len(records), current_trip_replayed=True,
                  wire=wire, free_pass=free_ok, stall_pass=stall_ok, hardware_DWT_verified=False,
                  powered_run=False, images_sha256={f.name:digest(f) for f in (OUT/"image").iterdir()})
    (OUT / "verification.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    assert free_ok and stall_ok,"Review model acceptance in verification.json"
