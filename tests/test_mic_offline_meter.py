import math
import pytest
from tools.mic_offline_meter import audit


def series(offset):
    for n in range(100):
        a,b,c=[offset+math.sin(2*math.pi*(n/100+k/3)) for k in range(3)]
        yield dict(time_s=n*.001,i_a_a=a,i_b_a=b,i_c_a=c,valid="1")


@pytest.mark.parametrize("offset",[0., .15])
def test_zero_sequence(offset):
    r=audit(series(offset),.001,"open")
    assert r["rms_common_component_a"]==pytest.approx(offset,abs=1e-12)
    assert r["rms_samples_a"]==pytest.approx([math.sqrt(.5+offset**2)]*3)


@pytest.mark.parametrize("issue",["gap","nan","flag","units"])
def test_bad_data(issue):
    rows=list(series(0.))
    if issue=="gap":
        del rows[30]
    if issue=="nan":
        rows[26]["i_a_a"]=math.nan
    if issue=="flag":
        rows[75]["valid"]="0"
    with pytest.raises(ValueError):
        audit(rows,1 if issue=="units" else .001,"three_wire")


def test_unbalanced():
    rows=list(series(0.))
    for r in rows:
        r["i_a_a"]=0.
    assert audit(rows,.001,"three_wire")["rms_samples_a"][0]==0.
