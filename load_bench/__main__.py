from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .control import PROFILES, expected_parameters, readiness
from .observe import check_links, observe
from .runner import dump, probe, probe_encoder, probe_red_controller, run_live
from .simulation import export_csv, simulate

HERE=Path(__file__).parent


def main():
    parser=argparse.ArgumentParser(description="T3D load machine: simulator, read-only probe, qualified load run")
    parser.add_argument("command",choices=["check","links","ports","parameters","probe","encoder","red-probe","observe","simulate","run","ui"])
    parser.add_argument("--config",type=Path,default=HERE/"config.template.json")
    parser.add_argument("--profile",choices=PROFILES,default="step")
    parser.add_argument("--encoder-bits", type=int, choices=range(17, 24), default=17,
                        help="Effective absolute encoder resolution for the encoder command")
    parser.add_argument("--samples", type=int, default=1, help="Number of encoder readings")
    parser.add_argument("--interval", type=float, default=.1, help="Encoder polling interval in seconds")
    parser.add_argument("--with-air", action="store_true", help="Read AIR status alongside each encoder sample")
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    config=json.loads(args.config.read_text(encoding="utf-8-sig"))
    if args.command=="ports":
        from serial.tools import list_ports
        result=[dict(port=p.device,description=p.description,vid=p.vid,pid=p.pid,
            serial_number=p.serial_number,location=p.location) for p in list_ports.comports()]
    elif args.command=="check":
        result=dict(ready=not readiness(config),missing=readiness(config),device_commands=0)
    elif args.command=="links":
        result=check_links(config)
    elif args.command=="parameters":
        result={f"P-{k:03}":v for k,v in expected_parameters(config).items()}
        result["P-145"]=0
    elif args.command=="red-probe":
        result=probe_red_controller(config)
        if args.out:dump(args.out,result)
    elif args.command=="probe":
        result=probe(config)
        if args.out:dump(args.out,result)
    elif args.command=="encoder":
        result=probe_encoder(config,args.encoder_bits,sample_count=args.samples,
                             interval_s=args.interval,observe_air=args.with_air)
        if args.out:dump(args.out,result)
    elif args.command=="observe":
        if not args.out:parser.error("--out must name a new recording directory")
        result=observe(config,args.out,interval_s=args.interval)
    elif args.command in ("simulate","run"):
        if not args.out:parser.error("--out must name a new run directory")
        action=simulate if args.command=="simulate" else run_live
        result=action(config,args.profile,args.out)
        export_csv(args.out)
        result={k:result[k] for k in ("completed","simulation","hardware_validated","nonzero_commands","failure")}
    else:
        from .ui import serve
        serve(args.config)
        return
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    if args.command in ("encoder","observe") and not result["completed"]:
        raise SystemExit(2)


if __name__=="__main__":
    try:main()
    except KeyboardInterrupt:raise SystemExit(130)
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}",file=sys.stderr)
        raise SystemExit(2)
