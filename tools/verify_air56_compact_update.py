"""Isolated test of the static-only transaction, no SSH or bench operations."""
from pathlib import Path
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from install_air56_compact import source
from prepare_air56_start_notice import BASE
from stage_air56_compact import ROOT, OUT, ui


def check():
    original = ui.snapshot(BASE/"web_hmi")
    new = ui.snapshot(OUT/"web_hmi")
    fixture = next((ROOT/"artifacts/air56_idle_watch_1604").glob("usb*/after.json"))
    sample = json.loads(fixture.read_bytes())
    # Synthetic calibrated idle input for a transaction on temporary files.
    sample.update(hmi_vbus_hv_calibrated=1)
    with tempfile.TemporaryDirectory() as work:
        home = Path(work).resolve()
        folder = home/".air56-panel-fake"
        live = home/"test_panel"
        for root,files in ((folder/"original",original),(folder/"candidate",new),(live,original)):
            (root/"static").mkdir(parents=True)
            for name,data in files.items():
                (root/name).write_bytes(data)
        cal = home/"cal.json"
        cal.write_bytes(b"reference")
        Path(str(cal)+".1603-1604.json").write_bytes(b"sidecar")
        config = dict(folder=str(folder),original_sha256=ui.hashes(original),candidate_sha256=ui.hashes(new))
        (folder/"manifest.json").write_text(json.dumps(dict(before=config["original_sha256"],
            after=config["candidate_sha256"],active=False)),encoding="utf-8")
        ns = {}
        exec(source().replace('Path("/home/arduino")', 'Path.home()'), ns)
        fault = ""
        def get(url):
            if url=="api/status":
                sample["ts"]+=1
                seq = (sample["bp_seq"]+1)%256
                sample.update(mc_live_reply_sequence=seq,bp_seq=seq,mc_seq=seq)
                return json.dumps(dict(ok=True,data=sample))
            content = (live/"static"/(url or "index.html")).read_bytes()
            if fault=="http" and url=="app.js" and content==new["static/app.js"]:
                return b"wrong bytes"
            return content

        def write(path,data):
            if fault==path.name and data==new["static/"+path.name]:
                raise OSError("test write error")
            ui.replace_file(path,data)
        ns.update(ROOT=live,CAL=cal,get=get,service_pid=lambda:100,
                  replace_file=write,time=SimpleNamespace(sleep=lambda _:None))
        run = ns["apply_panel"]
        with patch.object(Path,"home",return_value=home):
            assert not run(config,False)["installed"]
            for change in (dict(pwm=1),dict(bp_vdc=25),dict(bp_vbus_raw=21),dict(hmi_hv_armed=1),
                           dict(mc_age_ms=300),dict(mc_sd_live={}),dict(hmi_vbus_hv_calibrated=0)):
                try:
                    ns["idle"](dict(sample,**change))
                    raise AssertionError(change)
                except RuntimeError:
                    pass
            for fault in ("style.css","app.js","index.html","http"):
                try:
                    run(config,True)
                    raise AssertionError(fault)
                except (OSError,RuntimeError) as err:
                    assert str(err) in ("test write error","HTTP readback static/app.js"),err
                assert ui.snapshot(live)==original
            fault = ""
            assert run(config,True)["installed"] and ui.snapshot(live)==new
            assert ui.snapshot(folder/"original")==original
        print("PASS: dry run, 7 rejected states, 3 write failures, HTTP rollback, success and backup")


if __name__=="__main__":
    check()
