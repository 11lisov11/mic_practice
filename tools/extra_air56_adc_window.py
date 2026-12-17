"""Run additional checks on the diagnostic pair, without connection to boards."""
from prepare_air56_adc_window import PRIOR,OUT,PAIR,ELF,digest
import verify_air56_start_guard as g
import verify_air56_cold_dwt as c
import json
from unittest.mock import patch
if __name__=="__main__":
 if not __debug__: raise RuntimeError("Enable assertions")
 g.bus.BASE=OUT
 for m in (g.tests,g.tests.diag,g.tests.regular):
  m.OUT,m.ELF,m.PAIR=OUT,ELF,PAIR
 extra=dict(pair=PAIR,masks=g.tests.diag.verify_fault_sources(ELF,0x400),regular_wait=g.tests.survey(ELF),voltage_sweeps=g.bus.compare_voltage())
 print(extra['masks'],flush=True)
 with patch.multiple(c,ELF=ELF,PRIOR_ELF=PRIOR,OUT=OUT,PAIR=PAIR):
  extra['wire']=c.verify_wire()
  extra['field']=c.compare_field()
  extra['observer']=c.test_observer_replay(PRIOR,ELF)
  a,first=c.profile(PRIOR)
  b,second=c.profile(ELF)
  assert first==second and not b['memset_calls']
  extra['profiles']=[a['max_by_path'],b['max_by_path']]
  extra['elf']=digest(ELF)
 print(extra['profiles'])
 (OUT/"service_extra_checks.json").write_text(json.dumps(extra,indent=2))
