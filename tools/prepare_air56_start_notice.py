"""Build the 1603/1604 start diagnostics locally. No connection to the bench."""
import json
from pathlib import Path

from air56_hmi_transaction import hashes, require, snapshot
from prepare_air56_vf_shadow import once

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "artifacts/air56_cold_dwt_service"
OUT = ROOT / "artifacts/air56_start_notice_pc"


def prepare(folder=OUT):
    files = snapshot(BASE / "web_hmi")
    proof = json.loads((BASE / "hardware_install_r1/report.json").read_bytes())
    require(proof["passed"] and proof["hmi"]["web_files"] == hashes(files), "Installed panel source")
    html = files["static/index.html"].decode()
    html = once(html, 'id="startBtn" disabled', 'id="startBtn" aria-describedby="startNotice" disabled')
    marker = '        <div class="hv-arm-block" id="hvArmBlock" hidden>'
    html = once(html, marker, '        <p class="hv-arm-note" id="startNotice" role="status" hidden></p>\n' + marker)
    files["static/index.html"] = html.encode()

    js = files["static/app.js"].decode()
    helper = Path(__file__).with_name("air56_start_notice.js").read_text(encoding="utf-8")
    marker = "async function refreshStatus() {"
    js = once(js, marker, helper + "\n" + marker)
    marker = "      (boundedAir56 && (!air56Request || !standaloneHv || !hvArmed));"
    js = once(js, marker, marker + "\n    showStartNotice(data, standaloneHv);")
    js = once(js, '    lastUpdate.textContent = "Нет связи";',
              '''    showStartNotice(null);
    if (hvArmStatus) hvArmStatus.textContent = "Нет свежего статуса";
    if (hvArmTimer) hvArmTimer.textContent = "—";
    lastUpdate.textContent = "Нет связи";''')
    js = once(js, '`${profileName}-сеанс активен`',
              '(`${profileName}-сеанс активен` + (data.pwm === 0 ? " · ШИМ двигателя выключен" : ""))')
    files["static/app.js"] = js.encode()
    for name, body in files.items():
        dest = folder / "web_hmi" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            with dest.open("xb") as stream:
                stream.write(body)
        require(dest.read_bytes() == body, name)
    return hashes(files)


if __name__ == "__main__":
    print(json.dumps(prepare(), indent=2))
