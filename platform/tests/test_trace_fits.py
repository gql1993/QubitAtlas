"""Uncalibrated, synthetic controls for every supported offline trace kind."""
from copy import deepcopy
import json

import numpy as np
import pytest

from scripts import fit_sq01_traces as traces


@pytest.mark.parametrize("kind,metric,truth,atol", [
    ("room_iv","resistance_kohm",9.,.01),
    ("switch_iv","switching_median_na",40.,1.),
    ("s21","fr_ghz",6.5,1.e-5),
    ("s21","linewidth_mhz",1.4,.01),
    ("s21","q_internal",6.5e3/(1.4*.12),200.),
    ("flux_spectrum","larger_ic_na",42.5,.02),
    ("flux_spectrum","smaller_ic_na",13.,.02),
    ("t1","t1_us",32.,.8),
    ("t2echo","t2echo_us",26.,.8),
    ("ramsey","t2star_us",23.,.8),
    ("ramsey","frequency_mhz",.17,.001),
    ("t2star","frequency_mhz",.17,.001),
    ("standard_rb","epc",.005,.0002),
])
def test_valid_trial(kind,metric,truth,atol):
    raw=traces.fixture(kind)
    report=traces.analyze(raw)
    assert report["origin"]=="synthetic" and report["status"]=="exploratory"
    assert report["values"][metric]==pytest.approx(truth,abs=atol)
    assert report["ci95"][metric][0]<=report["values"][metric]<=report["ci95"][metric][1]
    assert len(report["residuals"])==(24 if kind=="switch_iv" else report["samples"])
    assert traces.replay(raw,json.loads(json.dumps(report)))["status"]=="exploratory"


@pytest.mark.parametrize("kind",traces.HEADERS)
def test_every_kind_has_rejection(kind):
    with pytest.raises(ValueError):
        traces.analyze(traces.fixture(kind,True))


@pytest.mark.parametrize("bad",[
    lambda raw:raw.replace(b"synthetic=true",b"synthetic=false"),
    lambda raw:raw.replace(b"delay_us",b"delay_ns"),
    lambda raw:raw.replace(b"+08:00",b""),
    lambda raw:raw.replace(b"temperature_k=0.02",b"temperature_k=nan"),
    lambda raw:raw.replace(b"delay_us,p1",b"# kind=t2echo\ndelay_us,p1"),
    lambda raw:raw.replace(b"# reference_plane=",b"# unknown="),
    lambda raw:raw+b"1.0,not-a-number\n",
])
def test_context_and_input_validation(bad):
    with pytest.raises(ValueError):
        traces.analyze(bad(traces.fixture("t1")))


def test_replay_tampering():
    raw=traces.fixture("t1")
    doc=traces.analyze(raw)
    with pytest.raises(ValueError,match="Source mismatch"):
        traces.replay(raw.replace(b"temperature_k=0.02",b"temperature_k=0.03"),doc)
    forged=deepcopy(doc)
    forged["origin"]="validated"
    with pytest.raises(ValueError,match="Modified report"):
        traces.replay(raw,forged)
    del forged["sha256"]
    forged["sha256"]=traces.digest(forged)
    with pytest.raises(ValueError,match="origin"):
        traces.replay(raw,forged)
    doc["values"]["t1_us"]+=1
    del doc["sha256"]
    doc["sha256"]=traces.digest(doc)
    with pytest.raises(AssertionError):
        traces.replay(raw,doc)


def test_interval_and_condition_limits():
    data=traces.read_csv(traces.fixture("t1"))[1]
    y=.11+.86*np.exp(-data[:,0]/125)
    fit=traces.fit_delay(np.c_[data[:,0],y],"t1")
    assert fit["flags"]
    assert fit["values"]["t1_us"]==pytest.approx(125.,rel=1.e-5)


def test_switching_ramps_are_not_critical_currents():
    doc=traces.analyze(traces.fixture("switch_iv"))
    assert "ic_na" not in doc["values"] and doc["max_bracket_na"]==.5
    assert all(a<b for i,a,b in doc["crossings"])
    assert doc["ci95"]["switching_median_na"]==traces.analyze(traces.fixture("switch_iv"))["ci95"]["switching_median_na"]


def test_ramsey_grid_rejection():
    data=traces.read_csv(traces.fixture("ramsey"))[1]
    data[10,0]+=.01
    with pytest.raises(ValueError,match="evenly spaced"):
        traces.fit_delay(data,"ramsey")
