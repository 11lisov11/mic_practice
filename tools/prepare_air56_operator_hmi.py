"""Assemble a separate, offline-only HMI candidate from the verified 1503 package."""
import json
import hashlib
from pathlib import Path

from air56_fault_panel import once, strict_sequences
from air56_release_guard import check_report

ROOT = Path(__file__).resolve().parents[1]
SEALED = ROOT / "artifacts/air56_live_faults_release"
PAIR = (2026121503, 2026121502)
WEB = "web_hmi/server.py"
OUT = SEALED.with_name("air56_operator_hmi_v2")


def server_source():
    check_report(json.loads((SEALED/"verification.json").read_text()), PAIR, SEALED)
    server = strict_sequences((SEALED/WEB).read_text(encoding="utf-8"))
    profile = Path(__file__).with_name("air56_operator_profile.py").read_text(encoding="utf-8")
    server = once(server, "def scalar_ramp50_requested(status, seconds):",
                  profile + "\n\ndef scalar_ramp50_requested(status, seconds):")
    server = once(server, '    if cfg.trial_gate is not None:\n        ok, reason = cfg.trial_gate.live_check(data, pair=cfg.trial_gate.pair,',
        '''    problem = air56_feedback_problem(data)
    if problem:
        return False, problem
    if cfg.trial_gate is not None:
        ok, reason = cfg.trial_gate.live_check(data, pair=cfg.trial_gate.pair,''')
    server = once(server, '        effective_limit = self.start_runlimit_sec\n        if (st_ok',
        '''        problem = air56_start_check(status if st_ok else None, runlimit_sec, expected_algorithm)
        if self._stop_requested.is_set():
            return False, "Остановка запрошена", status
        if not self.hv_arm.cfg.enabled or self.hv_arm.cfg.profile != ARM_PROFILE_HV:
            return False, "Профиль требует действующего разрешения HV", status
        if problem or manual_run:
            return False, problem or "Только ограниченный по времени опыт", status
        effective_limit = self.start_runlimit_sec
        if (st_ok''')
    server = once(server, '        manual_run: bool = False,\n    ) -> tuple',
                  '        manual_run: bool = False,\n        expected_algorithm: Optional[int] = None,\n    ) -> tuple')
    server = once(server, '''            if "manual" in request:
                ok, detail, status = app.start_sequence(manual_run=request["manual"],runlimit_sec=request.get("runlimit_s"))
            elif "runlimit_s" in request:
                ok, detail, status = app.start_sequence(runlimit_sec=request["runlimit_s"])
            else:
                ok, detail, status = app.start_sequence()''',
        '''            ok, detail, status = app.start_sequence(manual_run=request.get("manual", False),
                runlimit_sec=request.get("runlimit_s"), expected_algorithm=request.get("algorithm"))''')
    server = once(server, '        self.control_lock = threading.Lock()',
                  '        self.control_lock = threading.Lock()\n        self._stop_requested = threading.Event()')
    server = once(server, '        if parsed.path == "/api/algorithm":',
        '''        if parsed.path == "/api/clear-history":
            if not self._require_control_access():
                return
            self._read_json()
            app = self.server.app
            with app.control_lock:
                ok, state, err = app.rpc.get()
                if (not ok or not air56_clear_available(state) or app._stop_requested.is_set()
                        or app.hv_arm.snapshot()["hmi_hv_armed"]):
                    self._send_json({"ok": False, "error": "Сброс недоступен. Проверьте текущее состояние."}, 409)
                    return
                ok, err = app.rpc.cmd("CLEAR")
                app.logs.add(f"AIR56_HISTORY_CLEAR acknowledged={ok}")
            self._send_json({"ok": ok, "error": err or ""}, 200 if ok else 409)
            return
        if parsed.path == "/api/algorithm":''')
    server = once(server, '        with app.control_lock:\n            ok, detail, status = app.stop_sequence(emergency=emergency)',
        '''        app._stop_requested.set()
        with app.control_lock:
            ok, detail, status = app.stop_sequence(emergency=emergency)
            if ok:
                app._stop_requested.clear()''')
    server = once(server, '        start_ok, start_err = self.rpc.cmd("START")',
        '''        # Re-read after the RUNLIMIT RPC. A lost reply must never trigger a retry of START.
        read_ok, current, read_err = self.rpc.get()
        problem = air56_start_check(current if read_ok else None, effective_limit, initial_status["algorithm_selected"])
        if not problem and current.get("run_id") != initial_status.get("run_id"):
            problem = "Идентификатор опыта изменился"
        if not problem and self.hv_arm.cfg.enabled:
            allowed, reason = self.hv_arm.command_allowed(current)
            if not allowed:
                problem = reason or "Разрешение снято"
        if self._stop_requested.is_set():
            return False, "Остановка запрошена", current
        if problem:
            self.stop_sequence()
            return False, read_err or problem, current
        start_ok, start_err = self.rpc.cmd("START")''')
    server = once(server, '        while True:\n            read_ok, candidate, read_err = self.rpc.get()',
        '''        while True:
            if self._stop_requested.is_set():
                return False, "Остановка запрошена", run_status
            read_ok, candidate, read_err = self.rpc.get()''')
    server = once(server, '                run_status = candidate\n                run_ok, run_err = output_sequence_health_check(',
        '''                run_status = candidate
                problem = air56_feedback_problem(candidate)
                if problem:
                    self.stop_sequence(emergency=True)
                    return False, problem, candidate
                run_ok, run_err = output_sequence_health_check(''')
    server = once(server, '                    self.hv_arm.mark_started(bounded_run)',
        '''                    if (bounded_run is None or candidate.get("mc_diag_valid") != 1
                            or candidate.get("mc_confirmed_algorithm") != initial_status.get("mc_confirmed_algorithm")):
                        self.stop_sequence(emergency=True)
                        return False, "Не подтверждены таймер, диагностика или алгоритм", candidate
                    self.hv_arm.mark_started(bounded_run)''')
    server = once(server, '        self.server.app.maybe_log_status(data)  # type: ignore[attr-defined]',
        '''        self.server.app.maybe_log_status(data)  # type: ignore[attr-defined]
        data["air56_duration_s"], data["air56_profile_problem"] = air56_operator_profile(data)
        data["air56_operator_schema"] = 1
        data["air56_clear_available"] = data.get("hmi_hv_armed") == 0 and air56_clear_available(data)''')
    compile(server, WEB, "exec")
    return server


def prepare(destination=OUT):
    server = server_source()
    files = {WEB:server.encode("utf-8")}
    for name in ("app.js", "index.html", "style.css"):
        key = "web_hmi/static/" + name
        files[key] = (ROOT/key).read_bytes()
    for key, content in files.items():
        path = destination/key
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() != content:
                raise RuntimeError(f"Different build in {destination}, use another destination")
        else:
            with path.open("xb") as stream:
                stream.write(content)
    return {key:hashlib.sha256((destination/key).read_bytes()).hexdigest() for key in files}


if __name__ == "__main__":
    print(json.dumps(prepare(), indent=2))
