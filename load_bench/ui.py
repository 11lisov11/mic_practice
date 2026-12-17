"""Local-only operator console. Simulation is the default; no auto-start/arming."""
from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import webbrowser

from .control import PROFILES, readiness
from .observe import check_links, observe
from .runner import dump, probe, probe_red_controller, run_live
from .simulation import export_csv, simulate


def serve(config_path, port=8094, open_browser=True):
    config_path=Path(config_path).resolve()
    root=Path(__file__).resolve().parents[1]
    state={"busy":False,"mode":None,"message":"Готово к проверке подключения.","result":None}
    lock=threading.Lock()
    current_cancel=None
    worker_holder=[]

    def job(mode,profile,config,cancel):
        nonlocal current_cancel
        folder = None
        try:
            if mode=="red_probe":
                result=probe_red_controller(config)
            elif mode=="probe":result=probe(config)
            elif mode=="links":result=check_links(config)
            else:
                folder=root/"artifacts"/"t3d_runs"/(time.strftime("%Y%m%d_%H%M%S")+"_"+str(time.time_ns()%1000000)+"_"+mode)
                if mode=="observe":
                    result=observe(config,folder,cancel=cancel.is_set,wait_cancel=cancel.wait)
                else:
                    if mode=="simulate":result=simulate(config,profile,folder,cancel=cancel.is_set)
                    else:result=run_live(config,profile,folder,cancel=cancel.is_set,wait_cancel=cancel.wait)
                    export_csv(folder)
                    result={"completed":result["completed"],"simulation":result["simulation"],
                            "stop_results":result["stop_results"],"folder":str(folder)}
            message="Завершено" if mode!="observe" or result["completed"] else {
                "operator_stop":"Запись остановлена",
                "air_start_timeout":"Пуск АИР не зафиксирован",
                "read_failed":"Ошибка чтения во время записи",
            }.get(result["end_reason"],"Запись прервана")
        except BaseException as exc:
            message=f"{type(exc).__name__}: {exc}"
            result=None
            if folder is not None:
                try:
                    saved=json.loads((folder/"manifest.json").read_text(encoding="utf-8"))
                    result=dict(completed=False,simulation=mode=="simulate",folder=str(folder),
                                stop_results=saved.get("stop_results",{}))
                except (OSError,ValueError):
                    pass
        finally:
            with lock:
                current_cancel=None
                state.update(busy=False,mode=None,message=message,result=result)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send_json(self,value,code=200):
            data=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
            self.send_response(code);self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Cache-Control","no-store");self.send_header("Content-Length",str(len(data)))
            self.end_headers();self.wfile.write(data)
        def do_GET(self):
            if self.path=="/favicon.ico":
                self.send_response(204);self.end_headers()
            elif self.path=="/":
                data=(Path(__file__).parent/"console.html").read_bytes()
                self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
            elif self.path=="/api/status":
                config=json.loads(config_path.read_text(encoding="utf-8-sig"))
                with lock:value=dict(state)
                value.update(missing=readiness(config),kit=config["kit"],config=str(config_path),
                             red_board=config.get("red_board",{}),bench_url=config["bench_url"],
                             servo_port_configured=bool(config.get("servo_usb",{}).get("port")))
                self.send_json(value)
            else:self.send_json({"error":"not_found"},404)
        def do_POST(self):
            nonlocal current_cancel
            if self.headers.get("Origin") not in (None,f"http://127.0.0.1:{port}",f"http://localhost:{port}"):
                return self.send_json({"error":"origin"},403)
            if self.headers.get("Content-Type","").split(";")[0]!="application/json":
                return self.send_json({"error":"content_type"},415)
            try:
                length=int(self.headers.get("Content-Length",0))
                if not 0<length<=2048:raise ValueError("body_size")
                data=json.loads(self.rfile.read(length))
                if self.path=="/api/stop":
                    with lock:
                        if current_cancel is None:
                            message="Нет выполняющегося опыта"
                        else:
                            current_cancel.set()
                            message="Остановка запрошена. Ожидается подтверждение."
                            state["message"]=message
                    return self.send_json({"message":message})
                if self.path!="/api/job":return self.send_json({"error":"not_found"},404)
                mode,profile=data.get("mode"),data.get("profile","step")
                if mode not in ("simulate","probe","red_probe","links","observe","run") or profile not in PROFILES:raise ValueError("job")
                config=json.loads(config_path.read_text(encoding="utf-8-sig"))
                if mode=="run" and readiness(config):
                    return self.send_json({"error":"commissioning_incomplete","missing":readiness(config)},409)
                cancel=threading.Event()
                worker=threading.Thread(target=job,args=(mode,profile,config,cancel),daemon=False)
                with lock:
                    if state["busy"]:return self.send_json({"error":"busy"},409)
                    current_cancel=cancel if mode in ("run","simulate","observe") else None
                    message = "Начинается запись. Пуск АИР — на панели Uno Q." if mode=="observe" else "Выполняется "+mode
                    state.update(busy=True,mode=mode,message=message,result=None)
                    try:
                        worker.start()
                    except RuntimeError:
                        current_cancel=None
                        state.update(busy=False,mode=None,message="Не удалось запустить задачу")
                        raise
                    worker_holder[:]=[worker]
                self.send_json({"accepted":True},202)
            except Exception as exc:self.send_json({"error":str(exc)},400)
    server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    if open_browser:webbrowser.open(f"http://127.0.0.1:{port}/")
    try:server.serve_forever()
    finally:
        with lock:
            if current_cancel is not None:current_cancel.set()
        server.server_close()
        if worker_holder:worker_holder[0].join(timeout=3)
