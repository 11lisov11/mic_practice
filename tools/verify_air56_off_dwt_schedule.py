"""Verify that scheduling defers work without suppressing an overrun."""
import json

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

import verify_air56_dual_uw_adc as uw
import verify_air56_off_dwt_irq as irq
from prepare_air56_off_dwt_schedule import BASE, OUT, PAIR
from verify_air56_lease_stack import compiler_frames
from verify_air56_lso_timing_aspep import SYSTICK_VAL, TIM1, Firmware

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
ICSR = 0xE000ED04


def schedule_cases():
    fw = Firmware(ELF)
    s = fw.sym
    address = s["air56_off_dwt"]
    fw.put(s["pACIM_LSO"], s["ACIM_LSO_Component_M1"])
    fw.put(s["ACIM_LSO_Component_M1"] + 36, s["FOCVars"])
    fw.call("ACIM_LSO_Init", s["ACIM_LSO_Component_M1"], s["BusVoltageSensor_M1"])
    fw.put(TIM1 + 0x44, 0x1000)
    fw.put(s["uwTick"], 1)
    scheduled, attempted = [], []
    entry = s["AIR56_OffDwtIteration"] & ~1
    def entry_args(cpu, *_):
        attempted.append((cpu.reg_read(arm.UC_ARM_REG_R0), cpu.reg_read(arm.UC_ARM_REG_R1)))

    fw.cpu.hook_add(UC_HOOK_CODE, entry_args, begin=entry, end=entry)
    fw.put(SYSTICK_VAL, 25999)
    fw.call("AIR56_OffDwtService")
    fw.put(SYSTICK_VAL, 60000)
    fw.put(ICSR, 1 << 26)
    fw.call("AIR56_OffDwtService")
    assert not attempted
    fw.put(ICSR, 0)
    fw.put(TIM1 + 0x44, 0x9000)
    fw.call("AIR56_OffDwtService")
    assert not attempted
    fw.put(TIM1 + 0x44, 0x1000)
    fw.calculate_dwt = True
    for tick in range(1, 513):
        fw.put(s["uwTick"], tick)
        fw.call("AIR56_OffDwtService")
        fw.call("AIR56_OffDwtService")  # Repeated foreground polling in the same tick.
        completed = fw.get(address + 4)
        assert completed == tick // 8
        if tick % 8 == 0:
            scheduled.append(completed)
    assert attempted == [(i, j) for i in range(64) for j in range(8)]
    assert fw.call("AIR56_OffDwtReady")
    return dict(cases=len(scheduled), iterations=len(attempted),
                deferred_for_short_slot=True, deferred_for_pending_systick=True, pwm_interlock=True)


def main():
    irq.ELF = ELF
    profile = irq.profile_systick()
    overrun = irq.profile_failure(profile)
    scheduled = schedule_cases()
    uw.BASE, uw.OUT, uw.ELF, uw.PAIR = BASE, OUT, ELF, PAIR
    uw.main()
    path = OUT / "verification.json"
    report = json.loads(path.read_text())
    frames = compiler_frames(OUT)
    reserve = frames["AIR56_OffDwtIteration"] + frames["SysTick_Handler"]
    adjusted_margin = report["nested"]["margin"] - reserve
    assert adjusted_margin > 0
    report.update(scheduled_off_test=scheduled, attributed_overrun_rejected=overrun,
                  stack_margin_after_iteration_and_systick=adjusted_margin)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"schedule": scheduled, "forced_overrun": overrun,
                      "adjusted_nested_stack_margin": adjusted_margin}))


if __name__ == "__main__":
    main()
