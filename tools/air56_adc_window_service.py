"""USB maintenance upgrade from the calibrated compact screen. Preserve its sidecar."""
import hashlib
import types
from air56_tim1_service import script as prior
from prepare_air56_vf_shadow import once
from air56_release_guard import require

PREVIOUS = {'server.py': '87b68ed6320a6469f65954df181769e7e3fde630fdab6ec0edeaff57b45f1401', 'static/app.js': '55388ca1fd57d5a9161d991ca10e75007e29d6614fa02e2e65e2e5c856306228', 'static/style.css': 'ba144dff9fd883cd61e7f2d7498f915bf957c50b654f350f468fe43f1dfe8103', 'static/index.html': 'b7c3972a74dd14bf861ba191e628b42a252bd00761c295e6506a813b4faa898b'}


def script():
 src=prior()
 require(hashlib.sha256(src.encode()).hexdigest()=="1d0f730497ba179b7413c3bf6a377eb4faf0044deac71493aee1f42dff00351a","Source service")
 src=src[:src.index("APPROVED = ")]+"APPROVED = "+repr(PREVIOUS)+src[src.index("\nROOT ="):]
 src=once(src,"Service-only web transaction for 1605/1606","Service-only web transaction for 1607/1608")
 src=once(src,"if pair != (2026121605, 2026121606) or data.get('bp_fw_build') != 2026121606:","if pair != (2026121607, 2026121608) or data.get('bp_fw_build') != 2026121608:")
 src=once(src,"fw_build=2026121603, mc_fw_build=2026121604, bp_fw_build=2026121604","fw_build=2026121605, mc_fw_build=2026121606, bp_fw_build=2026121606")
 return src


def transaction_module():
 body, entry = script().rsplit("\nimport sys\nprint(json.dumps(deploy_service(",1)
 require(entry.startswith("json.loads(Path(sys.argv[1])"), "Deployment entry point")
 module=types.ModuleType("air56_adc_window_transaction")
 exec(compile(body,"air56_adc_window_transaction.py","exec"),module.__dict__)
 module.script=script
 return module
