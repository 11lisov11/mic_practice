"""Install sealed 2301/2302 and the matching HMI while physically J1 OFF."""
import argparse
import json
import shlex
import struct
import subprocess
import time
import uuid

import install_bkin_boot_armed_pair as io
from install_air56_lso_timing_aspep import (
    FLASH, RAM, SWD, images, inspect_layout, parse_registers, programmed_hex_image, read_dwt,
)
from install_sd_break_filter_usb_pair import tunneled
from prepare_air56_lso_uno_capture import LSO, NEW, OUT, ROOT, SUPERVISOR, release
from unoq_wifi_hmi_deploy import ssh_base, scp_base

REMOTE_ROOT = '/home/arduino/ArduinoApps/UNOQ_MOTOR/web_hmi'
CAL = '/home/arduino/.config/mic-ai/vbus_calibration.json'
ADB = ['adb', '-s', io.UNO_SERIAL]
OPENOCD = ['/opt/openocd/bin/openocd', '-s', '/opt/openocd', '-s',
           '/opt/openocd/share/openocd/scripts', '-f', '/opt/openocd/openocd_gpiod.cfg']

DEPLOY = '''import hashlib,importlib.util,json,os,pathlib,signal,subprocess,sys
cfg=json.loads(pathlib.Path(sys.argv[1]).read_text())
root=pathlib.Path(cfg['root'])
cal=pathlib.Path(cfg['cal'])
sha=lambda b:hashlib.sha256(b).hexdigest()
original=cal.read_bytes()
assert sha(original)==cfg['cal_sha']
source=pathlib.Path(cfg['candidate'])
data=source.read_bytes()
assert sha(data)==cfg['server_sha']
compile(data,str(source),'exec')
spec=importlib.util.spec_from_file_location('lso_candidate',source)
module=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=module
spec.loader.exec_module(module)
cal_ok=module.VbusCalibrationStore(str(cal)).is_valid(cfg['prospective_identity'])
if sys.argv[2]=='check':
    print(json.dumps(dict(server_verified=True,calibration_valid_for_pair=cal_ok)))
    raise SystemExit(0)
target=root/'server.py'
old=target.read_bytes()
assert sha(old)==cfg['old_server_sha']
pid=int(subprocess.check_output(['systemctl','show','-p','MainPID','--value','unoq-hmi.service'],text=True))
restart=subprocess.check_output(['systemctl','show','-p','Restart','--value','unoq-hmi.service'],text=True).strip()
proc=pathlib.Path('/proc')/str(pid)
assert pid>1 and restart=='always' and proc.stat().st_uid==os.geteuid()
assert (proc/'cwd').resolve()==root and 'server.py' in (proc/'cmdline').read_bytes().decode().split(chr(0))
backup=root/'backups'/cfg['backup']
backup.mkdir()
(backup/'server.py').write_bytes(old)
pending=root/('.server.py.'+cfg['backup'])
pending.write_bytes(data)
pending.chmod(target.stat().st_mode&0o777)
os.replace(pending,target)
assert target.read_bytes()==data and cal.read_bytes()==original
os.kill(pid,signal.SIGTERM)
print(json.dumps(dict(deployed=True,backup=str(backup),server_sha256=sha(data),
    calibration_unchanged=True,calibration_valid_for_pair=cal_ok)))
'''


def install(*, out=OUT, pair=NEW, previous_native=LSO,
            previous_uno=SUPERVISOR/'release/uno_2026112201_if_foc.elf-zsk.bin',
            previous_uno_build=2026112201, verification='uno_capture_PC.json',
            verify_uart_startup=False, expected_caps=2, flash_native=True):
    sha = release.base.sha
    approved = release.base.read_json(out/verification)
    if approved.get("pc_only"):
        raise RuntimeError("Offline test report is not an installation release")
    smooth_service = pair == (2026121601, 2026121602)
    cold_service = pair == (2026121603, 2026121604)
    adc_window_service = pair == (2026121607, 2026121608)
    tim1_service = pair == (2026121605, 2026121606) or adc_window_service
    start_guard = pair == (2026121511, 2026121512) or smooth_service or cold_service or tim1_service
    timing_service = pair == (2026121505, 2026121506) or start_guard
    if timing_service:
        import base64
        import air56_hmi_transaction as ui
        import air56_service_web as service
        if start_guard:
            if adc_window_service:
                from air56_adc_window_service import transaction_module
                transaction_sha = "693aa505133e4b7302fe53dad577e29e80860fb577e554ced253a754b89c4e00"
                if (approved.get("cold_dwt_verified") is not True or
                        approved.get("tim1_diag_verified") is not True or
                        approved.get("adc_window_verified") is not True or
                        approved.get("images_sha256",{}).get("ACIM-AIR56B2-LSO_FOC.bin") !=
                        "e0c6f6b8f46c1c961f136698b70087332336106b5e577d71c1284857d669fd88" or
                        approved.get("images_sha256",{}).get("UNOQ-LSO_CAPTURE.elf-zsk.bin") !=
                        "a89bd7c837e0829d56d58f0dfc3ba81631ab339442d45bacf00ef68f2f3c2e28"):
                    raise RuntimeError("Unexpected ADC window image")
            elif tim1_service:
                from air56_tim1_service import transaction_module
                transaction_sha = "1d0f730497ba179b7413c3bf6a377eb4faf0044deac71493aee1f42dff00351a"
                if (approved.get("cold_dwt_verified") is not True or
                        approved.get("tim1_diag_verified") is not True or
                        approved.get("images_sha256",{}).get("ACIM-AIR56B2-LSO_FOC.bin") !=
                        "e096c8d576b200cc6107d7be15a60c5fd6588eec7ea207d72735a55e333e1d44" or
                        approved.get("images_sha256",{}).get("UNOQ-LSO_CAPTURE.elf-zsk.bin") !=
                        "0bf3940ea87b1195c6629b48affc1bf14041822ca69159be67b2ec536d267356"):
                    raise RuntimeError("Unexpected TIM1 diagnostic image")
            elif cold_service:
                from air56_cold_dwt_service import transaction_module
                transaction_sha = "2b3dbee586f0647a74728dab63905820880bbc7c1eb99cc3a554f599840a2d96"
                if (approved.get("cold_dwt_verified") is not True or
                        approved.get("source_off_failure") is not None or
                        approved.get("images_sha256",{}).get("ACIM-AIR56B2-LSO_FOC.bin") !=
                        "576b0f2060622445333d7838bfd45546f4a1369ad685c525f45236685ecb0326" or
                        approved.get("images_sha256",{}).get("UNOQ-LSO_CAPTURE.elf-zsk.bin") !=
                        "236b2d60d8f2f41dd6361e865d97bf1e49e16db26c5beff154caa4a0d030be0d"):
                    raise RuntimeError("Missing verified cold DWT build")
            elif smooth_service:
                from air56_vf_scurve_service import transaction_module
                transaction_sha = "632179bd6bfe9b86b58f574d51707d751e841d40e88e343078d2be3f232cac1e"
                if approved.get("source_off_failure") != {"case":60,"cycles":4014,"failures":1}:
                    raise RuntimeError("Unexpected prior OFF test evidence")
            else:
                from air56_start_guard_service import transaction_module
                transaction_sha = "9c22e0d7f2c6f5aa4f6f777d7f2e7414bdfdb6112c213e160cacc0a03a538876"
            ui = service = transaction_module()
            if (not __debug__ or approved.get("startup_interlock_tested") is not True
                    or approved.get("calibration_transfer_authorized") is not False
                    or approved.get("deployment_sha256") != transaction_sha):
                raise RuntimeError("Missing startup guard verification")
        expected_previous = 2026121511 if smooth_service else (2026121505 if start_guard else 2026121503)
        if cold_service:
            expected_previous = 2026121601
        if tim1_service:
            expected_previous = 2026121605 if adc_window_service else 2026121603
        if not (approved.get("calibration_service_only") is True and previous_uno_build==expected_previous
                and flash_native and verify_uart_startup and expected_caps==3):
            raise RuntimeError("Missing disarmed timing service evidence")
    if pair[0] >= 2026121503:
        from air56_release_guard import check_report, diagnostic_blocker, verify_tick_interval, require_web_preflight
        check_report(approved, pair, out)
        if pair == (2026121503, 2026121502) and flash_native:
            raise RuntimeError("1503 is an Uno-only update")
    protected = release.base.read_json(out/'preserved_inputs_sha256.json')
    assert approved['passed'] and approved['pair'] == list(pair)
    assert (approved['DWT_limit'], approved['ADC_age_limit_us']) == (4000, 2000)
    assert not approved['hardware_commands']
    release.base.verify_inventory(approved['images_sha256'], out/'image')
    release.base.verify_inventory(protected, ROOT)
    server = out/'web_hmi/server.py'
    assert sha(server) == approved['web_hmi_sha256']
    old_elf, old_hex, old_bin = images(previous_native)
    new_elf, new_hex, new_bin = images(out)
    expected, _ = programmed_hex_image(new_hex, new_bin.read_bytes())
    old, _ = programmed_hex_image(old_hex, old_bin.read_bytes())
    if not flash_native:
        assert expected == old, 'Uno-only install requires the existing native image'
    uno = out/'image/UNOQ-LSO_CAPTURE.elf-zsk.bin'
    attempts = sorted(out.glob('hardware_install_r[0-9]*'))
    assert not any((path/'flash_intent.json').exists() for path in attempts), 'Review issued flash first'
    folder = out/f'hardware_install_r{len(attempts)+1}'
    folder.mkdir()
    report = dict(pair=pair, passed=False, START=0, CLEAR=0, ARM=0, uno_flash=0, nucleo_flash=0)
    label = f'lso_{pair[1]%10000:04d}_' + uuid.uuid4().hex
    prefix = '/tmp/' + label + '_'
    ssh, scp = (tunneled(factory)('192.168.1.138', 2222, 'arduino',
                 ROOT/'.unoq_ssh/id_ed25519', ROOT/'.unoq_ssh/known_hosts')
                 for factory in (ssh_base, scp_base))

    def save():
        (folder/'report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')

    def run(args, name, timeout=25):
        p = subprocess.run(args,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=timeout)
        (folder/(name+'.log')).write_text(p.stdout+p.stderr,encoding='utf8')
        p.check_returncode()
        return p.stdout

    def remote(code,name,timeout=25):
        return run(ssh+[code],name,timeout)

    def read(address,size,name):
        path = folder/(name+'.bin')
        run(SWD+['-u',hex(address),str(size),str(path)],name)
        data=path.read_bytes()
        assert len(data)==size
        return data

    def safety(elf, name):
        sym,layout=inspect_layout(elf)
        vbs,tick=sym['BusVoltageSensor_M1'],sym['uwTick']
        read_start_ms = time.monotonic_ns() // 1000000
        args=SWD+['-r32',hex(vbs),'12','-r32',hex(tick),'4',
          '-r32','0x40012c0c','12','-r32','0x40012c44','4','-r32','0x48000010','4']
        if start_guard:
            args += ['-r32','0x40012c60','4']
        log=run(args,name)
        reg=parse_registers(log)
        read_end_ms = time.monotonic_ns() // 1000000
        raw=struct.pack('<3I',*(reg[vbs+i] for i in (0,4,8)))
        scale=struct.unpack_from('<H',raw,layout['ConversionFactor'])[0]
        bus=struct.unpack_from('<H',raw,layout['AvBusVoltage_d'])[0]*scale/65536
        bdtr=reg[0x40012c44]
        if start_guard:
            assert io.STLINK_SERIAL in log and "Hot Plug" in log
            assert reg[0x40012c60]==0x201 and bdtr&0x2000 and not reg[0x40012c10]&0x100
            report.setdefault('break_readback',{})[name]=dict(bdtr=hex(bdtr),af1=hex(reg[0x40012c60]),
                sr=hex(reg[0x40012c10]),dier=hex(reg[0x40012c0c]))
        assert scale==416 and 0<=bus<20 and bdtr & 0x1000 and not bdtr & 0xc000
        if timing_service:
            assert bdtr>>16 & 15 == 9 and reg[0x40012c0c]&128 and not reg[0x40012c10]&128
            assert reg[0x48000010]&64
        return dict(tick=reg[tick],bus_V=bus,MOE=False,AOE=False,BKE=True,
            read_start_ms=read_start_ms,read_end_ms=read_end_ms,
            BIE=bool(reg[0x40012c0c]&128),SD_HIGH=bool(reg[0x48000010]&64),
            BKF=(bdtr>>16)&15),sym

    def dump_uno(areas,name):
        common=(ROOT/'tools/unoq_idle_rpc_RAM_readonly.cfg').read_text(encoding='utf8')
        functions='\n'.join(f'dump_image {prefix}{n}.bin {hex(address)} {hex(length)}' for n,address,length in areas)
        cfg=folder/(name+'.cfg')
        cfg.write_text(common.replace('dump_image /tmp/unoq_idle_rpc_RAM.bin 0x20000000 0xC0000',functions),encoding='utf8')
        run(ADB+['push',str(cfg),prefix+cfg.name],name+'_stage')
        run(ADB+['shell',*OPENOCD,'-f',prefix+cfg.name],name,120)
        log=(folder/(name+'.log')).read_text(encoding='utf8')
        assert 'CORE_AFTER: running' in log
        for n,_,length in areas:
            destination=folder/(n+'.bin')
            run(ADB+['pull',prefix+n+'.bin',str(destination)],n+'_pull',45)
            assert destination.stat().st_size==length

    def route(action):
        code="""import socket,msgpack
s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
s.settimeout(5);s.connect('/var/run/arduino-router.sock')
s.sendall(msgpack.packb([0,1,'$/serial/ACTION',['/dev/ttyHS1']],use_bin_type=True))
u=msgpack.Unpacker(raw=False)
while True:
 b=s.recv(65536);assert b;u.feed(b)
 for r in u:
  if r[0]==1 and r[1]==1:
   assert r[2] is None and r[3] is True,r
   print('route ACTION OK');raise SystemExit(0)
""".replace('ACTION',action)
        remote(REMOTE_ROOT+'/.venv/bin/python -c '+shlex.quote(code),'router_'+action)

    route_closed=False
    try:
        assert run(ADB+['get-state'],'adb_state').strip()=='device'
        for local,target in ((18080,8080),(12222,2222)):
            run(ADB+['forward',f'tcp:{local}',f'tcp:{target}'],f'forward_{local}')
        io.URL='http://127.0.0.1:18080'
        uno_port,_=io.board_ports()
        cached=io.live_status()
        if timing_service:
            ui.idle(cached)
        assert cached['fw_build']==previous_uno_build and cached['state']=='SAFE' and cached['pwm']==0
        assert not cached['hmi_hv_armed'] and not cached['bp_status']&0x22
        (folder/'before_cached_status.json').write_text(json.dumps(cached,indent=2),encoding='utf8')
        report['before_SWD'],prior_symbols=safety(old_elf,'before_SWD')
        if cold_service or tim1_service:
            raw=read(prior_symbols['air56_off_dwt'],532,'previous_air56_off_dwt')
            fmt,count,peak,obs,failures=struct.unpack_from('<5I',raw)
            assert (fmt,count,peak,obs,failures)==(0x414C5331,64,cached['algorithm_fast_cycles'],
                                                  cached['algorithm_observer_cycles'],0)
            assert max(struct.unpack_from('<64I',raw,20))==peak<=4000
            assert max(struct.unpack_from('<64I',raw,276))==obs
            report['prior_off_cycles']=peak
        if smooth_service:
            snapshot=ROOT/'artifacts/air56_prior_dwt_20261216_125621'
            for name in ('air56_off_dwt','air56_off_irq_trace'):
                data=(snapshot/(name+'.bin')).read_bytes()
                assert read(prior_symbols[name],len(data),'previous_'+name)==data, name
            report["source_off_failure"]=approved["source_off_failure"]
        native=read(FLASH,0x20000,'previous_nucleo_full_flash')
        assert native[:len(old)]==old
        read(RAM,0x8000,'previous_nucleo_RAM')
        dump_uno([('previous_uno_RAM',0x20000000,0xc0000),
                  ('previous_uno_sketch',0x08100000,previous_uno.stat().st_size)],'before_uno')
        assert (folder/'previous_uno_sketch.bin').read_bytes()==previous_uno.read_bytes()
        report['saved_previous_native_and_uno_memory']=True
        old_server=remote('sha256sum '+REMOTE_ROOT+'/server.py','previous_server').split()[0]
        if smooth_service or cold_service or tim1_service:
            for key,expected_hash in ui.APPROVED.items():
                assert remote('sha256sum '+REMOTE_ROOT+'/'+key,'before_web_'+key.replace('/','_')).split()[0]==expected_hash
                prior_file=(ROOT/'artifacts/air56_compact_pc' if tim1_service and not adc_window_service else previous_native)/'web_hmi'/key
                assert sha(prior_file)==expected_hash
                backup=folder/'previous_web'/key
                backup.parent.mkdir(parents=True,exist_ok=True)
                backup.write_bytes(prior_file.read_bytes())
                assert sha(backup)==expected_hash
            report["previous_web_verified"]=True
        # Older releases stage only the backend. The timing pair also changes JS.
        candidate=prefix+'server.py'
        run(scp+[str(server),'arduino@192.168.1.138:'+candidate],'stage_server')
        assert remote('sha256sum '+candidate,'staged_server').split()[0]==sha(server)
        cal_sha=remote('sha256sum '+CAL,'cal_before').split()[0]
        if tim1_service:
            sidecar=CAL+('.1605-1606.json' if adc_window_service else '.1603-1604.json')
            side_sha=remote('sha256sum '+sidecar,'prior_sidecar_hash').split()[0]
            for name,src,expected_sha in [('original_calibration',CAL,cal_sha),('prior_calibration',sidecar,side_sha)]:
                dst=folder/(name+'.json')
                run(scp+['arduino@192.168.1.138:'+src,str(dst)],'backup_'+name)
                assert sha(dst)==expected_sha
            report["prior_sidecar_sha256"]=side_sha
        cfg=dict(root=REMOTE_ROOT,cal=CAL,cal_sha=cal_sha,candidate=candidate,
              server_sha=sha(server),old_server_sha=old_server,backup=label,
              prospective_identity=dict(cached,fw_build=pair[0],mc_fw_build=pair[1]))
        script = DEPLOY
        if timing_service:
            cfg["prospective_identity"]["bp_fw_build"]=pair[1]
            files=ui.snapshot(out/"web_hmi")
            cfg["static_files"]={k:base64.b64encode(v).decode() for k,v in files.items() if k!="server.py"}
            cfg["new_hashes"]={k:approved["inputs"]["web_hmi/"+k] for k in files}
            assert ui.hashes(files)==cfg["new_hashes"] and cal_sha==approved["original_calibration_sha256"]
            script=service.script()
            import hashlib
            assert hashlib.sha256(script.encode('utf8')).hexdigest()==approved["deployment_sha256"]
        for name,data in (('deploy.json',json.dumps(cfg)),('deploy.py',script)):
            local=folder/name
            local.write_text(data,encoding='utf8')
            run(scp+[str(local),'arduino@192.168.1.138:'+prefix+name], 'stage_'+name)
            if timing_service:
                assert remote('sha256sum '+prefix+name,'verify_stage_'+name).split()[0]==sha(local)
        deploy='python3 '+prefix+'deploy.py '+prefix+'deploy.json'
        report['web_preflight']=json.loads(remote(deploy+' check','web_candidate_check'))
        if timing_service:
            service.require_service_check(report["web_preflight"])
            assert io.board_ports()[0]==uno_port
            ui.idle(io.live_status())
        elif pair[0] >= 2026121503:
            require_web_preflight(report['web_preflight'])
        final_old,_=safety(old_elf,'before_programming_SWD')
        assert final_old['tick']!=report['before_SWD']['tick']
        if pair[0] >= 2026121503:
            report["preflash_tick_delta"] = verify_tick_interval(report["before_SWD"], final_old)
            report["before_programming_SWD"] = final_old
        if start_guard:
            from air56_release_guard import passive_frame_progress
            assert io.board_ports()[0]==uno_port
            first = ui.idle(io.live_status())
            time.sleep(.2)
            last = ui.idle(io.live_status())
            report['prior_frame_progress']=passive_frame_progress(first,last)
            assert abs(last["bp_vdc"]-final_old["bus_V"]) <= 2
            assert sha(uno)==approved["images_sha256"][uno.name]
            assert sha(new_hex)==approved["images_sha256"][new_hex.name]
            save()
        route('close')
        route_closed=True
        upload=['arduino-cli','upload','-p',uno_port,'-b','arduino:zephyr:unoq','-i',str(uno),
              '--upload-property','upload.artifacts.sketch='+str(uno),
              '--upload-property','upload.port.properties.serialNumber='+io.UNO_SERIAL,
              '--upload-property','build.variant.path='+str(ROOT/'tools'),'--upload-property']
        (folder/'flash_intent.json').write_text(json.dumps(dict(pair=pair,physical_j1_off=True)),encoding='utf8')
        report['uno_flash']=1
        save()
        run(upload+['openocd_cfg=flash_verify_unoq_history_hold.cfg'],'program_uno_once',100)
        assert 'VERIFIED AND HELD' in (folder/'program_uno_once.log').read_text(encoding='utf8')
        if flash_native:
            if start_guard:
                assert io.board_ports()[0]==uno_port
                report['held_SWD'],_=safety(old_elf,'held_SWD')
                verify_tick_interval(final_old, report['held_SWD'])
                save()
            report['nucleo_flash']=1
            save()
            run([str(io.PROGRAMMER),'-c','port=SWD','mode=UR','sn='+io.STLINK_SERIAL,
                 '-w',str(new_hex),'-v','-rst'],'program_nucleo_once',75)
        native_name=f'nucleo_{pair[1]%10000:04d}_flash_readback'
        native=read(FLASH,len(expected),native_name)
        assert native==expected
        report['nucleo_hex_readback_sha256']=sha(folder/(native_name+'.bin'))
        report['after_SWD'],symbols=safety(new_elf,'after_SWD')
        ccm_start,ccm_end,ccm_flash=(symbols[k] for k in ('_sccmram','_eccmram','_siccmram'))
        ccm=read(ccm_start,ccm_end-ccm_start,'ccm_runtime')
        assert ccm==expected[ccm_flash-FLASH:ccm_flash-FLASH+len(ccm)]
        report['DWT']=read_dwt(read,symbols)
        save()
        run(upload+['openocd_cfg=verify_restart_unoq_sketch.cfg'],'verify_restart_uno',100)
        assert 'UNO Q verification PASSED' in (folder/'verify_restart_uno.log').read_text(encoding='utf8')
        uno_name=f'uno_{pair[0]%10000:04d}_flash_readback'
        dump_uno([(uno_name,0x08100000,uno.stat().st_size)],'after_uno')
        assert (folder/(uno_name+'.bin')).read_bytes()==uno.read_bytes()
        report['uno_flash_readback_sha256']=sha(folder/(uno_name+'.bin'))
        route('open')
        route_closed=False
        report['hmi']=json.loads(remote(deploy+' apply','deploy_web',85))
        if timing_service:
            service.require_service_check(report["hmi"])
            assert report["hmi"]["deployed"] and report["hmi"]["web_files"]==cfg["new_hashes"]
        assert remote('sha256sum '+CAL,'cal_after').split()[0]==cal_sha
        if tim1_service:
            assert remote('sha256sum '+sidecar,'prior_sidecar_after').split()[0]==side_sha
        end=time.monotonic()+(40 if verify_uart_startup else 22)
        uart_samples=[]
        while time.monotonic()<end:
            try:
                state=io.live_status()
                (folder/'after_status.json').write_text(json.dumps(state,indent=2),encoding='utf8')
                assert (state.get('fw_build'),state.get('mc_fw_build'))==pair
                if timing_service:
                    service.service_status(state)
                assert state['state']=='SAFE' and state['pwm']==0 and not state['bp_status']&0x22
                assert state['bp_vbus_valid'] == 1 and 0<=state['bp_vdc']<20 and 0<=state['mc_age_ms']<300
                assert state['research_native_caps']==expected_caps and state['research_native_valid']==1
                assert state['foc_timing_cases']==64
                if pair[0] >= 2026121503:
                    blocker = diagnostic_blocker(state)
                    if blocker:
                        if blocker in ("UART_LINK_LATCH", "ESTOP") and "first_blocker" not in report:
                            report["first_blocker"] = blocker
                            (folder/"first_blocker.json").write_text(json.dumps(state,indent=2),encoding="utf8")
                        raise RuntimeError(blocker)
                    report["live_diagnostic"] = {k: state[k] for k in (
                        "bp_fault", "mc_fault_current_mask", "mc_fault_occurred_mask",
                        "mc_fault_motor_state", "mc_confirmed_algorithm", "mc_age_ms")}
                if verify_uart_startup:
                    diagnostic=state.get('mc_uart_startup') or {}
                    assert diagnostic.get('available') and diagnostic.get('qualified'), 'new UART diagnostic absent or not qualified'
                    assert diagnostic.get('clean_off_frames')==3 and not diagnostic.get('fault_latched'), diagnostic
                    assert state['bp_status']&1 and state['mc_transport_fault']==state['mc_bad']==state['mc_uart_error_flags']==0
                    assert state['mc_sd_live']['level']=='HIGH' and state['mc_sd_live']['break_irq_enabled']
                    uart_samples.append({k:state[k] for k in ('mc_good','mc_age_ms','mc_uart_startup',
                                         'rpc_response_timeouts','rpc_send_timeouts')})
                    (folder/'cold_uart_samples.json').write_text(json.dumps(uart_samples,indent=2),encoding='utf8')
                    if len(uart_samples)<5:
                        time.sleep(.25)
                        continue
                    assert uart_samples[-1]['mc_good']>uart_samples[0]['mc_good']
                    assert all(uart_samples[-1][k]==uart_samples[0][k] for k in ('rpc_response_timeouts','rpc_send_timeouts'))
                    report['cold_uart']=dict(qualified=True, clean_off_frames=3, samples=len(uart_samples),
                                           new_uart_frames=uart_samples[-1]['mc_good']-uart_samples[0]['mc_good'],
                                           max_age_ms=max(row['mc_age_ms'] for row in uart_samples),
                                           diagnostic=diagnostic)
                report['uno_live']=True
                break
            except (OSError,AssertionError,RuntimeError,KeyError,ValueError) as ex:
                uart_samples.clear()
                report['runtime_pending']=repr(ex)
                time.sleep(1)
        report['final_SWD'],_=safety(new_elf,'final_SWD')
        if pair[0] >= 2026121503:
            if not flash_native:
                report["during_flash_tick_delta"] = verify_tick_interval(final_old, report["after_SWD"])
            report["postflash_tick_delta"] = verify_tick_interval(report["after_SWD"], report["final_SWD"])
            if report.get("first_blocker"):
                raise RuntimeError("Review first_blocker.json before accepting the installation")
        report['passed']=report['DWT']['passed'] and report.get('uno_live',False)
    except Exception as ex:
        report['error']=repr(ex)
    finally:
        if route_closed:
            try:
                route('open')
            except Exception as ex:
                report['router_reopen_error']=repr(ex)
        release.base.verify_inventory(protected,ROOT)
        report['preserved_files_verified']=len(protected)
        save()
    print(folder)
    print(json.dumps(report))
    return 0 if report['passed'] else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--confirmed-j1-off-both-usb',action='store_true',required=True)
    parser.parse_args()
    raise SystemExit(install())
