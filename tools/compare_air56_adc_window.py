"""Compare the executed timer/ADC code at equal steady reference. No device I/O."""
import json
import math
from collections import Counter
import audit_air56_tim1_1604 as audit
from prepare_air56_adc_window import OUT, ELF, PRIOR, digest


def compare():
    audit.elf.update({1606: PRIOR, 1608: ELF})
    result = {}
    for build in (2510, 1606, 1608):
        f = audit.simulate(build)
        duty = f.duties[1:]
        voltage = [(u-v)*320/5312 for u,v,w,_ in duty]
        result[build] = dict(elf=digest(audit.elf[build]), pins=f.pins,
            active=f.snapshots["active"], pairs=dict(Counter(str(c) for c in f.ch[1:])),
            rms_uv_ideal_V=math.sqrt(sum(v*v for v in voltage)/len(voltage)),
            trigger=sorted({d[3] for d in duty}), carriers=len(duty))
        if build == 1606:
            reference = f.duties, f.ch
        if build == 1608:
            assert reference == (f.duties, f.ch)
        print(build, result[build]['rms_uv_ideal_V'], result[build]['trigger'], flush=True)
    assert result[2510]['pins']==result[1606]['pins']==result[1608]['pins']
    for name in ('PSC','ARR','RCR','CCER','BDTR','AF1','CCMR1','CCMR2'):
        assert len({r['active'][name] for r in result.values()})==1, name
    for fault in ('break', 'late_adc'):
        result[1608][fault] = audit.simulate(1608, fault)
    (OUT/'timer_compare.json').write_text(json.dumps(result,indent=2))


if __name__ == '__main__':
    compare()
