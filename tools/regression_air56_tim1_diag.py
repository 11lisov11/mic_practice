"""Adapt the bench's offline regression suite to the diagnostic release."""

from unittest.mock import patch

import prepare_air56_tim1_diag as d
import verify_air56_vf_scurve as suite


def files(folder):
    return {**d.fingerprint(folder), d.INC: d.digest(folder / d.INC)}


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with patch.multiple(
        suite,
        OUT=d.OUT,
        PAIR=d.PAIR,
        ELF=d.ELF,
        BASE=d.BASE,
        OLD=d.OLD,
        tasks=d.transform_tasks,
        fingerprint=files,
    ):
        result = suite.regression(
            allowed_extra_changes=(
                d.INC,
                "UNOQ_MOTOR/research_wire.h",
                "web_hmi/static/style.css",
            )
        )
        result["cleared_at_start"] = suite.restart()
        suite.save("regression.json", result)
        print("PASS", d.PAIR, result["pwm_windows"], result["stack_fixture"]["margin"])
