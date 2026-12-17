"""Run in a separate process. No board access."""
from unittest.mock import patch
import prepare_air56_adc_window as d
import verify_air56_vf_scurve as suite


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with patch.multiple(suite, OUT=d.OUT, PAIR=d.PAIR, ELF=d.ELF, BASE=d.BASE, OLD=d.OLD,
                        tasks=d.tasks, fingerprint=d.files):
        result = suite.regression(allowed_extra_changes=(d.RCM,d.PINS,d.IRQ,"UNOQ_MOTOR/research_wire.h"))
        result["cleared_at_start"] = suite.restart()
        suite.save("regression.json",result)
        print("PASS",d.PAIR,result["pwm_windows"],result["stack_fixture"]["margin"])
