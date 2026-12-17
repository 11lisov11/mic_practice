"""Disarmed web update, 1601/1602 to 1603/1604, with healthy OFF tests on both."""
import hashlib
import types
from air56_release_guard import require
from air56_vf_scurve_service import script as prior_script
from prepare_air56_vf_shadow import once

PREVIOUS = {
    "server.py": "37583e1ee12986c56da1aad95a66a550c60eeb7de408395662f54b4c3934ab05",
    "static/app.js": "745338b067f9a0f0f2bbc31e666505a1778d0fd5d12657fa13fbb9ab7d27afa8",
    "static/style.css": "e4e389026ace0dccf14d4ad49867b1edd7435401d6c222ff224982308941a55d",
    "static/index.html": "ca9ed9d5cd63dfff9d8d0be4d300f7c3e398ddf7fcbed3e424bb40237b1ec651",
}


def script():
    src = prior_script()
    require(hashlib.sha256(src.encode()).hexdigest() ==
            "632179bd6bfe9b86b58f574d51707d751e841d40e88e343078d2be3f232cac1e",
            "Source transaction changed")
    start = src.index("APPROVED = ")
    end = src.index("\nROOT =", start)
    src = src[:start] + "APPROVED = " + repr(PREVIOUS) + src[end:]
    src = once(src,"Service-only web transaction for 1601/1602","Service-only web transaction for 1603/1604")
    src = once(src,"if pair != (2026121601, 2026121602) or data.get('bp_fw_build') != 2026121602:",
               "if pair != (2026121603, 2026121604) or data.get('bp_fw_build') != 2026121604:")
    src = once(src,"fw_build=2026121511, mc_fw_build=2026121512, bp_fw_build=2026121512",
               "fw_build=2026121601, mc_fw_build=2026121602, bp_fw_build=2026121602")
    return once(src, """foc_experiment_flags=0, foc_timing_fault=1,
                    foc_timing_cases=64, algorithm_fast_cycles=4014, algorithm_observer_cycles=980,
                    foc_timing_ready=False)""", """foc_experiment_flags=1, foc_timing_fault=0,
                    foc_timing_cases=64, foc_timing_ready=True, hmi_hv_started=0)
    require(0 < d.get('algorithm_observer_cycles',0) <= d.get('algorithm_fast_cycles',0) <= 4000,
            'Source OFF timing')""")


def transaction_module():
    body, entry = script().rsplit("\nimport sys\nprint(json.dumps(deploy_service(",1)
    require(entry.startswith("json.loads(Path(sys.argv[1])"), "Deployment entry point")
    module = types.ModuleType("air56_cold_dwt_transaction")
    exec(compile(body, "air56_cold_dwt_transaction.py", "exec"), module.__dict__)
    module.script = script
    return module
