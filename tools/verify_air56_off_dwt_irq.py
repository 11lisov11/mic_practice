"""Verify interrupt attribution and preserve the original OFF timing decision."""
import json

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

import verify_air56_dual_uw_adc as uw
from prepare_air56_off_dwt_irq import BASE, OUT, PAIR
from read_air56_off_dwt_irq import TRACE, decode_irq_trace
from verify_air56_lso_timing_aspep import DWT, SYSTICK_VAL, Firmware, TIM1

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
def trace(fw):
    return decode_irq_trace(bytes(fw.cpu.mem_read(fw.sym["air56_off_irq_trace"], TRACE.size)))


def profile_systick():
    fw = Firmware(ELF)
    s = fw.sym
    fw.put(s["bMCBootCompleted"], 1, "B")
    fw.put(s["air56_dwt_irq_active"], 1, "B")

    def stub_cycles(cycles):
        def finish(cpu, *_):
            fw.put(DWT, fw.get(DWT) + cycles)
            cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))
        return finish

    for symbol, amount in (("MC_Scheduler", 600), ("TSK_SafetyTask", 6800)):
        entry = s[symbol] & ~1
        fw.cpu.hook_add(UC_HOOK_CODE, stub_cycles(amount), begin=entry, end=entry)
    fw.call("SysTick_Handler")
    result = {key:fw.get(s["air56_dwt_" + key + "_cycles"]) for key in ("systick", "scheduler", "safety")}
    assert result == dict(systick=7400, scheduler=600, safety=6800)
    fw.put(s["air56_dwt_irq_active"], 0, "B")
    fw.call("SysTick_Handler")
    assert result == {key:fw.get(s["air56_dwt_" + key + "_cycles"]) for key in result}
    return result


def profile_failure(systick):
    fw = Firmware(ELF)
    s = fw.sym
    fw.put(s["pACIM_LSO"], s["ACIM_LSO_Component_M1"])
    fw.put(s["ACIM_LSO_Component_M1"] + 36, s["FOCVars"])
    fw.put(TIM1 + 0x44, 0x1000)
    fw.call("ACIM_LSO_Init", s["ACIM_LSO_Component_M1"], s["BusVoltageSensor_M1"])
    injected = []

    def interrupt_delay(cpu, *_):
        if not injected and fw.get(s["air56_dwt_irq_active"], "B"):
            injected.append(True)
            fw.instructions += systick["systick"]
            for name, value in systick.items():
                fw.put(s["air56_dwt_" + name + "_cycles"], value)

    observer = s["AIR56_ObserverStep"] & ~1
    fw.cpu.hook_add(UC_HOOK_CODE, interrupt_delay, begin=observer, end=observer)
    fw.calculate_dwt = True
    iterations = 8 if "AIR56_OffDwtIteration" in s else 1
    fw.put(SYSTICK_VAL, 60000)
    for tick in range(1, 64 * iterations + 1):
        fw.put(s["uwTick"], tick)
        fw.call("AIR56_OffDwtService")
    data = fw.words(s["air56_off_dwt"], 133)
    assert injected and data[1] == 64 and data[4] == 1 and data[2] == data[5] > 4000
    assert not fw.call("AIR56_OffDwtReady")
    evidence = trace(fw)
    assert evidence["omitted"] == 0 and len(evidence["rows"]) == 1
    assert evidence["rows"][0] == dict(case=0, iteration=0, path=1, total=data[2], **systick)
    return evidence


def main():
    assert trace(Firmware(ELF)) == dict(omitted=0, rows=[])
    profile = profile_systick()
    overrun = profile_failure(profile)
    uw.BASE, uw.OUT, uw.ELF, uw.PAIR = BASE, OUT, ELF, PAIR
    uw.main()
    path = OUT / "verification.json"
    report = json.loads(path.read_text())
    report.update(profile_systick_simulation=profile, attributed_overrun_rejected=overrun)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(overrun))


if __name__ == "__main__":
    main()
