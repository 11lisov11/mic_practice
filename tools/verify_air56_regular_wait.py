"""Offline A/B test of the ADC regular conversion wait. No device I/O."""
import difflib
import json
import tempfile
from pathlib import Path

import verify_air56_probe_freeze as checks
import verify_air56_regular_adc_slot as regular
from unicorn import arm_const as arm
from prepare_air56_regular_adc_slot import GUARD, RCM, stage_release
from prepare_air56_scalar_ramp50 import ROOT, digest
from prepare_air56_sd_edges import OUT as BASE, PAIR


def precheck(source):
    # This additional check can only reject an iteration. The authoritative
    # direction/count, queues and ADSTART checks stay inside the atomic region.
    needle = "    const uint32_t mask = __get_PRIMASK();"
    if source.count(GUARD) != 1 or GUARD.count(needle) != 1:
        raise ValueError("Unexpected regular conversion guard")
    fast = """    /* Do not repeatedly mask interrupts while waiting for the window.
     * This hint never authorizes ADSTART. Re-read all conditions atomically. */
    if (timed)
    {
      if (!(TIM1->CR1 & TIM_CR1_DIR)) { continue; }
      const uint32_t hint = TIM1->CNT;
      if (hint < AIR56_REG_BEFORE_BOTTOM || hint > top - AIR56_REG_AFTER_APEX ||
          adc->JSQR || ADC2->JSQR || (adc->CR & ADC_CR_ADSTART)) { continue; }
    }
"""
    return source.replace(GUARD, GUARD.replace(needle, fast + needle))


def survey(elf):
    # Unicorn advances the simulated timer once per instruction, NOT per cycle.
    # Report counts in this fixture only. Do not infer measured CPU latency.
    top, trigger = regular.TOP, regular.TRIGGER
    period = 2*top
    results = []
    for offset in range(0, 256, 8):
        masked = []
        def observe(phase, mask, started):
            if mask and not started:
                masked.append(phase)
        code, launches, _ = regular.regular_case(
            elf, trigger-400+offset, injected_ticks=296, observe=observe)
        assert code == 51040 and len(launches) == 1
        _, phase, q1, q2 = launches[0]
        assert not (q1 or q2) and top+256 <= phase <= period-742
        assert phase + regular.REGULAR < period
        results.append(sum(trigger <= p < trigger+296 for p in masked))
    return dict(cases=len(results), cases_masked_in_injected_window=sum(n > 0 for n in results),
                masked_instruction_counts=results)


def reject_races(elf):
    # Simulate a change between the hint and the authoritative register reads.
    # Once the atomic section starts, keep the injected condition present.
    cases = {"up": (regular.TIM1, 1), "near_bottom": (regular.TIM1+0x24, 50),
             "near_top": (regular.TIM1+0x24, regular.TOP-8),
             "queue1": (regular.ADC1+0x4c, 1), "queue2": (regular.ADC2+0x4c, 1),
             "busy": (regular.ADC1+8, 4)}
    for label, (addr, value) in cases.items():
        changed = False
        def inject(fw):
            nonlocal changed
            if changed or fw.cpu.reg_read(arm.UC_ARM_REG_PRIMASK):
                fw.put(addr, value)
                changed = True
        code, launches, _ = regular.regular_case(elf, regular.TOP+600, perturb=inject)
        assert changed and code == 65535 and not launches, label
    return list(cases)


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    old = BASE/"image/ACIM-AIR56B2-LSO_FOC.elf"
    release = BASE.with_name("air56_live_faults_release")
    manifest = json.loads((release/"verification.json").read_bytes())
    assert digest(old) == manifest["images_sha256"][old.name]
    with tempfile.TemporaryDirectory(dir=ROOT/"artifacts") as tmp:
        target = Path(tmp)/"offline"
        stage_release(BASE, target, PAIR)
        src = target/RCM
        before = src.read_text(encoding="utf-8")
        after = precheck(before)
        src.write_text(after, encoding="utf-8")
        checks.builder.OUT = target
        try:
            checks.builder.build()
        except Exception:
            print((target/"build_make.log").read_text(errors="replace")[-2000:])
            raise
        new = target/"image"/old.name
        assert digest(new.with_suffix(".bin")) != digest(old.with_suffix(".bin"))
        original, candidate = survey(old), survey(new)
        assert original["cases_masked_in_injected_window"] > 0
        assert candidate["cases_masked_in_injected_window"] == 0
        regular.ELF = new
        slots = regular.test_regular()
        rejected = reject_races(new)
        masks = checks.verify_fault_sources(new, 0x40)
        regression = checks.verify_candidate(new)
        diff = difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                    fromfile="a/"+RCM, tofile="b/"+RCM)
        folder = ROOT/"artifacts/air56_break_adc_review"
        (folder/"regular_wait.patch").write_bytes("".join(diff).encode())
        report = dict(original_sha256=digest(old), source_sha256=digest(BASE/RCM),
                      modified_source_sha256=digest(src), installed=False, hardware_commands=0,
                      unit="simulated instructions, not hardware ticks",
                      original=original, candidate=candidate, slots=slots,
                      rejected_races=rejected, fault_masks=masks, regression=regression)
        (folder/"regular_wait.json").write_text(json.dumps(report, indent=2))
        print(json.dumps(report))


if __name__ == "__main__":
    main()
