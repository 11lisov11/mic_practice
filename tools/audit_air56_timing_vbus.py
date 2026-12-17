"""Compare digital Vbus processing and timing guards. No calibration edits, no board access."""
import hashlib
import json
import struct
from prepare_air56_timing_pair import BASE, ELF, OUT, PAIR, RELEASE, SKETCH, digest, versioned
from verify_air56_lso_uno_capture import UnoExchange
from verify_air56_lso_timing_aspep import Firmware
import verify_air56_adc_epoch as adc
import verify_air56_regular_adc_slot as slots


def wait_marker():
    cases = {}
    for mode in ("served", "queue_timeout", "result_timeout"):
        seen = []
        def watch(fw):
            active = fw.get(fw.sym["air56_regular_waiting"])
            if not seen or seen[-1] != active:
                seen.append(active)
        code, launches, _ = slots.regular_case(ELF, slots.TRIGGER-200,
            queue_stuck=mode=="queue_timeout", result_stuck=mode=="result_timeout",
            injected_ticks=296, perturb=watch)
        assert seen == [0,1,0] and len(launches) == int(mode!="queue_timeout")
        assert code == (51040 if mode=="served" else 65535)
        cases[mode] = seen
    return cases


def instructions(elf):
    task, observer = Firmware(elf).off_dwt_fixture()
    assert len(task) == len(observer) == 64
    return dict(task=[min(task),max(task)], observer=[min(observer),max(observer)])


def characterize(elf, build):
    fw = Firmware(elf)
    bus = fw.sym["BusVoltageSensor_M1"]
    assert fw.get(bus+2,"H") == 416
    fw.call("RVBS_Init",bus)
    response = hashlib.sha256()
    faults = set()
    for sequence in (range(4096), reversed(range(4096))):
        for raw in sequence:
            fault = fw.call("RVBS_CalcAvVbus",bus,raw<<4)
            avg = fw.get(bus+6,"H")
            value = fw.call("VBS_GetAvBusVoltage_V",bus)
            assert value == (416*avg)>>16
            faults.add(fault)
            response.update(struct.pack("<4H",raw,avg,value,fault))
    assert faults == {0,2,4}
    link = UnoExchange(elf,build,3)
    encoded = []
    for volts in (0,1,19,20,21,249,250,251,280,300,320,349,350,351,370,415):
        link.set_vbus(volts)
        p = link.send()[0]
        word = int.from_bytes(p[17:19],"little")
        assert word == volts*10
        encoded.append(word)
    return dict(response_sha256=response.hexdigest(), filtered_samples=8192,
                fault_flags=sorted(faults), bus_words=encoded)


def run():
    if not __debug__:
        raise RuntimeError("Enable validation assertions")
    old = RELEASE/"image"/ELF.name
    proof = json.loads((OUT/"pc_verification.json").read_bytes())
    assert proof["images_sha256"][ELF.name] == digest(ELF)
    assert digest(old) == json.loads((RELEASE/"verification.json").read_bytes())["images_sha256"][ELF.name]
    assert versioned((RELEASE/SKETCH).read_text(encoding="utf-8")) == (OUT/SKETCH).read_text(encoding="utf-8")
    for name in ("Src/mc_config.c", "Src/main.c", "Inc/parameters_conversion.h"):
        assert digest(BASE/name) == digest(OUT/name)
    prior = characterize(old,2026121502)
    new = characterize(ELF,PAIR[1])
    assert prior == new
    adc.ELF, adc.PAIR = ELF,PAIR
    overlap = adc.preempt_after_validation(ELF,PAIR)
    assert not overlap["pwm"] and overlap["queued"] == [0,0]
    queue = adc.pending_queue()
    assert queue == ["ADC1","ADC2"]
    return dict(old_elf_sha256=digest(old), new_elf_sha256=digest(ELF),
                equal_digital_response=True, calibration_changed=False,
                physical_adc_verified=False, regular_wait_code_changed=True,
                response=new, preemption=overlap, stale_queue_rejected=queue,
                wait_marker=wait_marker(), physical_dwt_measured=False,
                emulated_instructions=dict(original=instructions(old), candidate=instructions(ELF)))


if __name__ == "__main__":
    print(json.dumps(run(),indent=2))
