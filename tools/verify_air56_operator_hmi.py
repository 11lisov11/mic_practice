"""Reproduce the candidate on the PC. No port selection, upload or installation."""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from prepare_air56_operator_hmi import OUT, PAIR, ROOT, SEALED, prepare


def verify(destination):
    if not __debug__:
        raise RuntimeError("Run verification without -O")
    sys.path.insert(0, str(ROOT))
    import verify_air56_live_faults as release
    import verify_air56_scalar_ramp50 as scalar
    from verify_air56_vf_reference import archived_peak

    with tempfile.TemporaryDirectory() as work:
        staged = Path(work)
        hashes = prepare(staged)
        subprocess.run(["node", ROOT/"tests/air56_operator_ui.cjs", staged/"web_hmi/static/app.js",
                        SEALED/"passive_status_20261215_195515/status0.json"], check=True)
        sealed = json.loads((SEALED/"verification.json").read_text())
        assert all(sealed[k] == v for k,v in release.release_checks().items())
        packet_tests = release.tests(staged)
        assert packet_tests == sealed["packet_tests"]
        replay = release.host_suite()
        assert all(sealed[k] == v for k,v in replay.items())
        scalar.OUT = release.BASE
        model = scalar.nominal_motor(archived_peak)
        assert hashes == prepare(staged)
        report = dict(pair=PAIR, inputs_sha256=hashes, source_images=sealed["images_sha256"],
                      pc_only=True, hardware_commands=0, hardware_validated=False,
                      ui_checks=True, packet_tests=packet_tests, extra_bad_sequences=6,
                      replay=replay, simulation=model)
        assert hashes == prepare(destination)
        target = destination/"pc_verification.json"
        content = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if target.exists():
            if target.read_text(encoding="utf-8") != content:
                raise RuntimeError("Existing report differs. Specify a new --out.")
        else:
            with target.open("x", encoding="utf-8") as stream:
                stream.write(content)
        print("Verified offline:", target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    verify(parser.parse_args().out)
