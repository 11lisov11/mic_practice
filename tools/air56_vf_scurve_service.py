"""Bind the disarmed web transaction to 1511/1512 -> 1601/1602."""
import hashlib
import types

from air56_release_guard import require
from air56_start_guard_service import script as prior_script
from prepare_air56_vf_shadow import once

PREVIOUS = {
    "server.py": "b18dc7f3e0fdd95b94f99a28aa721c37265332ba4582245a9935ad0e787ea771",
    "static/app.js": "04ab4c966c33bee284244c6bfca784d6adb27af68cb50f1c56f06cf9c1e99460",
    "static/style.css": "e4e389026ace0dccf14d4ad49867b1edd7435401d6c222ff224982308941a55d",
    "static/index.html": "f113946161caedffc8c4b3f059c6047caed4840358f03b08792e6d688bf3060b",
}


def script():
    src = prior_script()
    require(hashlib.sha256(src.encode()).hexdigest() ==
            "9c22e0d7f2c6f5aa4f6f777d7f2e7414bdfdb6112c213e160cacc0a03a538876",
            "Source transaction changed")
    start = src.index("APPROVED = ")
    end = src.index("\nROOT =", start)
    src = src[:start] + "APPROVED = " + repr(PREVIOUS) + src[end:]
    src = once(src, "fw_build=2026121505, mc_fw_build=2026121506, bp_fw_build=2026121506",
               "fw_build=2026121511, mc_fw_build=2026121512, bp_fw_build=2026121512")
    # Source only: accept exactly the archived inhibited OFF state, with no
    # active, completed or acknowledged experiment (bits 1..3 all zero).
    # The target must independently pass all 64 DWT cases with no failures.
    src = once(src, "foc_experiment_flags=1)", """foc_experiment_flags=0, foc_timing_fault=1,
                    foc_timing_cases=64, algorithm_fast_cycles=4014, algorithm_observer_cycles=980,
                    foc_timing_ready=False)""")
    src = once(src, "if pair != (2026121511, 2026121512) or data.get('bp_fw_build') != 2026121512:",
               "if pair != (2026121601, 2026121602) or data.get('bp_fw_build') != 2026121602:")
    src = once(src, 'if (data.get("air56_duration_s") is not None',
               '''if (data.get("foc_timing_fault") != 0 or data.get("foc_experiment_flags") != 1
            or data.get("foc_timing_cases") != 64 or not 0 < data.get("algorithm_fast_cycles",0) <= 4000
            or not data.get("foc_timing_ready")):
        raise RuntimeError("New OFF timing verification failed")
    if (data.get("air56_duration_s") is not None''')
    return once(src, "Service-only web transaction for 1511/1512", "Service-only web transaction for 1601/1602")


def transaction_module():
    body, entry = script().rsplit("\nimport sys\nprint(json.dumps(deploy_service(",1)
    require(entry.startswith("json.loads(Path(sys.argv[1])"), "Deployment entry point")
    module = types.ModuleType("air56_vf_scurve_transaction")
    exec(compile(body, "air56_vf_scurve_transaction.py", "exec"), module.__dict__)
    module.script = script
    return module
