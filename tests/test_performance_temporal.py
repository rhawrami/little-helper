"""Offline tests for temporal change estimands."""
import importlib.util
import math
from pathlib import Path

import polars as pl

spec=importlib.util.spec_from_file_location("temporal",Path(__file__).resolve().parents[1]/"scripts/analyze-performance-temporal.py")
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_factor_threshold_symmetric():
    for t in (1.1,1.2,1.3):
        assert m.direction(t,t)==1
        assert m.direction(1/t,t)==-1
        assert m.direction(1,t)==0
    assert math.isclose(m.geo([2,0.5]),1)
    assert math.isclose(m.geo([max(x,1/x) for x in (2,0.5)]),2)


def test_window_aligns_and_is_case_local():
    # Two cases with an improvement and a regression; exactly one 15-run
    # window per case, anchored at j=5, no window can cross case boundaries.
    data=pl.DataFrame({"case_id":[0]*15+[1]*15,"j":list(range(15))*2,
                       "result":[2.0]*5+[1.0]*10+[1.0]*5+[2.0]*10})
    d=m.window_stats(data).sort("case_id")
    assert d["j"].to_list()==[5,5]
    assert d["stable"].to_list()==[True,True]
    assert d["ratio"].to_list()==[2,0.5]
    assert d["persist_ratio"].to_list()==[2,0.5]


def test_window_rejects_instability_and_detects_reversal():
    d=m.window_stats(pl.DataFrame({"case_id":[0]*15,"j":list(range(15)),
                         "result":[2.0]*5+[1.0]*5+[2.0]*4+[4.0]}))
    assert d["stable"].to_list()==[False]
    assert d["ratio"].to_list()==[2.0]
    assert d["persist_ratio"].to_list()==[1.0]
