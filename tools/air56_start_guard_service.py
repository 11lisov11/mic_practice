"""Bind the verified no-start web transaction to 1505/1506 -> 1511/1512."""
import hashlib
import types

from air56_release_guard import require
from air56_service_web import script as prior_script
from prepare_air56_vf_shadow import once

PREVIOUS = {
    "server.py": "4f564a90399e82070b496739b9b201f8b5dc82ea5b2365a74ad3c17f33cdd39b",
    "static/app.js": "f6d2dafd59a6fdd1d5925d849e8380ec0d928fb93f4deb93a28baeff1c9bd9b5",
    "static/style.css": "e4e389026ace0dccf14d4ad49867b1edd7435401d6c222ff224982308941a55d",
    "static/index.html": "f113946161caedffc8c4b3f059c6047caed4840358f03b08792e6d688bf3060b",
}


def script():
    src = prior_script()
    require(hashlib.sha256(src.encode()).hexdigest() ==
            "8ea4f3b471dcbd0ae36898383a80e97a8f351092d51a1833b7be1492bfce436c",
            "Source transaction changed")
    start = src.index("APPROVED = ")
    end = src.index("\nROOT =", start)
    src = src[:start] + "APPROVED = " + repr(PREVIOUS) + src[end:]
    src = once(src, "fw_build=2026121503, mc_fw_build=2026121502",
               "fw_build=2026121505, mc_fw_build=2026121506, bp_fw_build=2026121506")
    src = once(src, "hmi_vbus_hv_calibrated=1,",
               "hmi_vbus_hv_calibrated=0, hmi_vbus_reference_accepted=1,")
    src = once(src, "if pair != (2026121505, 2026121506):",
               "if pair != (2026121511, 2026121512) or data.get('bp_fw_build') != 2026121512:")
    src = once(src, "Service-only web transaction for 1505/1506", "Service-only web transaction for 1511/1512")
    return src


def transaction_module():
    # Use the exact same guards in the offline rehearsal, USB installer and remote script.
    body, entry = script().rsplit("\nimport sys\nprint(json.dumps(deploy_service(",1)
    require(entry.startswith("json.loads(Path(sys.argv[1])"), "Deployment entry point")
    module = types.ModuleType("air56_start_guard_transaction")
    exec(compile(body, "air56_start_guard_transaction.py", "exec"), module.__dict__)
    module.script = script
    return module

