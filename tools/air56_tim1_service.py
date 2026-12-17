"""USB maintenance upgrade from the calibrated compact screen. Preserve its sidecar."""
import hashlib
import types
from air56_cold_dwt_service import script as prior
from prepare_air56_vf_shadow import once
from air56_release_guard import require

PREVIOUS = {'server.py': '64d4089e79429a531a95c1cda0f7f71925f716ddb71a5269fccc9d353c28b978', 'static/app.js': 'a6ced3b7b47d7ca9c97ee75150cf8e603ec90c0f6683bfaf36b152e40121ff42', 'static/style.css': 'ba144dff9fd883cd61e7f2d7498f915bf957c50b654f350f468fe43f1dfe8103', 'static/index.html': '2a3340417bbe58d780109d06edc15fa38785c04aee40399e9e453b5ed433a709'}
def script():
 src=prior()
 require(hashlib.sha256(src.encode()).hexdigest()=="2b3dbee586f0647a74728dab63905820880bbc7c1eb99cc3a554f599840a2d96","Source service")
 src=src[:src.index("APPROVED = ")]+"APPROVED = "+repr(PREVIOUS)+src[src.index("\nROOT ="):]
 src=once(src,"Service-only web transaction for 1603/1604","Service-only web transaction for 1605/1606")
 src=once(src,"if pair != (2026121603, 2026121604) or data.get('bp_fw_build') != 2026121604:","if pair != (2026121605, 2026121606) or data.get('bp_fw_build') != 2026121606:")
 src=once(src,"fw_build=2026121601, mc_fw_build=2026121602, bp_fw_build=2026121602","fw_build=2026121603, mc_fw_build=2026121604, bp_fw_build=2026121604")
 return once(src,"hmi_vbus_hv_calibrated=0, hmi_vbus_reference_accepted=1","hmi_vbus_hv_calibrated=1, hmi_vbus_reference_accepted=1, hmi_hv_enabled=1")
def transaction_module():
 body, entry = script().rsplit("\nimport sys\nprint(json.dumps(deploy_service(",1)
 require(entry.startswith("json.loads(Path(sys.argv[1])"), "Deployment entry point")
 module=types.ModuleType("air56_tim1_transaction")
 exec(compile(body,"air56_tim1_transaction.py","exec"),module.__dict__)
 module.script=script
 return module
