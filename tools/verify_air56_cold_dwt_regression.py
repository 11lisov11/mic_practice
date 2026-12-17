"""Offline release checks, including the original V/f and interlock regression."""
import json
from unittest.mock import patch
import prepare_air56_cold_dwt as build
import verify_air56_vf_scurve as suite


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    expected = json.loads((build.OUT/"prebuild.json").read_bytes())
    for name, transform in ((build.GUARD,build.field), (build.LSO,build.observer),
                            (build.LINK,build.linker), (build.RX,build.receiver),
                            (build.WIRE,build.wire)):
        assert transform((build.BASE/name).read_text(encoding="utf-8")) == (build.OUT/name).read_text(encoding="utf-8")
    assert build.fingerprint(build.OUT) == expected
    with patch.multiple(suite, **{k:getattr(build,k) for k in (
            "OUT","PAIR","ELF","BASE","OLD","tasks","fingerprint")}):
        result = suite.regression(allowed_extra_changes=(build.LINK,build.GUARD,build.LSO,build.RX))
        result["cleared_at_start"] = suite.restart()
        suite.save("regression.json",result)
        print("PASS",build.PAIR,result["pwm_windows"],result["stack_fixture"]["margin"])


if __name__ == "__main__":
    main()
