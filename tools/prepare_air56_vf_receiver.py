"""Prepare the Uno receiver that accepts the two native motor modes."""
import json
import shutil
from hashlib import sha256

from prepare_air56_vf_comparison import NEW as OLD, OUT as BASE, ROOT, replace

OUT = BASE.with_name('air56_vf_receiver_r1')
NEW = (2026112329, OLD[1])


def stage():
    approved = json.loads((BASE / 'verification.json').read_text(encoding='utf8'))
    assert approved['passed'] and approved['pair'] == list(OLD)
    for name, digest in approved['images_sha256'].items():
        assert sha256((BASE / 'image' / name).read_bytes()).hexdigest() == digest
    saved = json.loads((BASE / 'preserved_inputs_sha256.json').read_text(encoding='utf8'))
    for path in (BASE / 'hardware_install_r1').rglob('*'):
        if path.is_file():
            saved[path.relative_to(ROOT).as_posix()] = sha256(path.read_bytes()).hexdigest()
    OUT.mkdir()
    shutil.copytree(BASE / 'UNOQ_MOTOR', OUT / 'UNOQ_MOTOR')
    for name in ('UNOQ_MOTOR/UNOQ_MOTOR.ino', 'web_hmi/server.py'):
        target = OUT / name
        target.parent.mkdir(exist_ok=True)
        target.write_text((BASE / name).read_text(encoding='utf8').replace(str(OLD[0]), str(NEW[0])), encoding='utf8')
    wire = OUT / 'UNOQ_MOTOR/research_wire.h'
    source = replace(wire.read_text(encoding='utf8'), 'p[4]==2&&p[5]>=1&&p[5]<=4',
        '(p[4]==XP_FOC||p[4]==(XP_VF|XP_FOC))&&\n  (p[5]==XP_VF||p[5]==XP_FOC)&&(p[4]&p[5])')
    wire.write_text(source, encoding='utf8')
    (OUT / 'image').mkdir()
    for path in (BASE / 'image').glob('ACIM*'):
        shutil.copyfile(path, OUT / 'image' / path.name)
    (OUT / 'preserved_inputs_sha256.json').write_text(json.dumps(saved, indent=2)+'\n', encoding='utf8')


def seal():
    from verify_air56_lso_adc_window import load

    approved = json.loads((BASE / 'verification.json').read_text())
    assert (OUT / 'receiver_test.log').read_text(encoding='utf8').strip() == 'V/f receiver cases passed'
    shutil.copyfile(OUT / 'build/uno/UNOQ_MOTOR.ino.elf-zsk.bin',
                    OUT / 'image/UNOQ-LSO_CAPTURE.elf-zsk.bin')
    hmi = OUT / 'web_hmi/server.py'
    server = load('vf_receiver_hmi', hmi)
    state = dict(zip(('fw_build', 'mc_fw_build'), NEW), research_native_valid=1,
        research_native_caps=3, algorithm_qualification=128, foc_experiment_flags=1, foc_timing_fault=0)
    assert [mode['id'] for mode in server.research_catalog(state) if mode['hardware_ready']] == ['VF_FIXED', 'FOC_FIXED']
    approved.update(pair=NEW, web_hmi_sha256=sha256(hmi.read_bytes()).hexdigest(),
        uno_receiver_test=True, images_sha256={p.name: sha256(p.read_bytes()).hexdigest()
        for p in (OUT / 'image').iterdir()})
    (OUT / 'verification.json').write_text(json.dumps(approved, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=('stage', 'seal'))
    {'stage': stage, 'seal': seal}[parser.parse_args().step]()
