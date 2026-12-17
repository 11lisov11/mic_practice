"""Reproduce the installed 1505/1506 HMI with stricter calibration checks, offline only."""
import json
from pathlib import Path

from air56_hmi_transaction import hashes, snapshot, require
from prepare_air56_calibration_hmi import ROOT
from prepare_air56_vf_shadow import once

BASE = ROOT/"artifacts/air56_calibration_service"
OUT = ROOT/"artifacts/air56_calibration_frames_pc"


def server(text):
    helper = Path(__file__).with_name("air56_calibration_frames.inc").read_text(encoding="utf-8")
    marker = "def vbus_capture_precheck("
    text = once(text,marker,helper+"\n\n"+marker)
    prefix, function, tail = text.partition(marker)
    text, end, rest = tail.partition("def vbus_capture_summary(")
    text = once(text,'        return False, f"not SAFE: state={data.get(\'state\')}"\n    if _as_int(data, "pwm", 1) != 0:',
                '''    problem = _air56_frame_problem(data, meter_vdc)
    if problem:
        return False, problem
    if _as_int(data, "pwm", 1) != 0:''')
    text = prefix + function + text + end + rest
    text = once(text,"    def accepts_reference(self, status):\n        return self._source_ok and _air56_bus_peer(status)",
                '''    def _reference_current(self):
        if not self._source_ok:
            return False
        try:
            with open(self._reference.path, "rb") as stream:
                return hashlib.sha256(stream.read(65536)).hexdigest() == _AIR56_REFERENCE_SHA
        except OSError:
            return False

    def accepts_reference(self, status):
        return _air56_bus_peer(status) and self._reference_current()''')
    text = once(text,"        if not self._load_error and not self._record and self._source_ok:",
                '''        if self._source_ok and not self._record and not self._reference_current():
            return False, "reference provenance mismatch"
        if not self._load_error and not self._record and self._source_ok:''')
    text = once(text,"if (not self._source_ok or not isinstance(self._record.get(",
                "if (not self._reference_current() or not isinstance(self._record.get(")
    compile(text,"server.py","exec")
    return text


def javascript(text):
    marker = '    "zero-point capture is required":'
    text = once(text,marker,'''    "unexpected calibration fault": "проверьте активные и сохранённые ошибки привода",
    "calibration diagnostics unavailable": "нет подтверждения диагностики и состояния защиты",
    "inconsistent calibration frame": "данные одного кадра не согласованы",
    "unchanged or inconsistent calibration sequence": "кадр повторился или нарушен порядок ответов",
    "reference provenance mismatch": "исходный файл калибровки изменился или недоступен",
    "stale calibration telemetry": "отсчёт устарел",
'''+marker)
    text = once(text,'    if (meterText !== "" && !Number.isFinite(meterVdc)) {',
                '    if (vbusMeterInput?.validity?.badInput || (meterText !== "" && !Number.isFinite(meterVdc))) {')
    return once(text,'`Записано: raw ${raw.mean.toFixed(1)}',
                '`${capture.meter_vdc == null ? "Только измерение, калибровка не записана" : "Точка записана"}: raw ${raw.mean.toFixed(1)}')


def prepare(folder=OUT):
    files = snapshot(BASE/"web_hmi")
    proof = json.loads((BASE/"hardware_install_r1/report.json").read_bytes())
    require(proof["passed"] and proof["hmi"]["web_files"] == hashes(files),"Installed web source")
    for name,edit in (("server.py",server),("static/app.js",javascript)):
        files[name] = edit(files[name].decode("utf-8")).encode("utf-8")
    for name,content in files.items():
        path = folder/"web_hmi"/name
        path.parent.mkdir(exist_ok=True,parents=True)
        if not path.exists():
            with path.open("xb") as file:
                file.write(content)
        require(path.read_bytes()==content,name)
    return hashes(files)


if __name__=="__main__":
    print(json.dumps(prepare(),indent=2))
