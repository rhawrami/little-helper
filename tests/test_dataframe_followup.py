"""Follow-up design and mocked worker tests only; no target-package benchmarks."""
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
import json

import pytest

from little_helper.performance.dataframe_plan import DEFAULT_PROTOCOL,load_protocol,plan,runtime_conditions
from little_helper.performance.df_backend import request_for,valid_case_results,stage_cells
from little_helper.performance.df_metrics import parse_smaps,mapping_class,mapping_delta
from little_helper.performance.df_summary import conditioned_summary
from little_helper.performance import df_worker

PROTOCOL=Path(DEFAULT_PROTOCOL).parent/"dataframe-followup/protocol.json"


def test_followup_protocol_arms_balanced():
    p,g=load_protocol(PROTOCOL)
    for stage,count,arms in [
        ("runtime-probe",432,{"first-use","hot-runtime"}),
        ("expanded-first-use",918,{"first-use"}),
        ("expanded-hot-runtime",918,{"hot-runtime"}),
        ("expanded-5m-first-use",918,{"first-use"}),
        ("expanded-5m-hot-runtime",918,{"hot-runtime"}),
    ]:
        jobs=list(plan(p,g,stage))
        assert len(jobs)==count
        assert jobs==list(plan(p,g,stage))
        assert {r["runtime_condition"] for r in jobs}==arms
        counts=Counter((r["block"],r["case_id"],r["package"],r["version"],r["runtime_condition"],r["is_duplicate_anchor"]) for r in jobs)
        assert set(counts.values())=={1}
        assert len(stage_cells(p,g,stage))==12
        assert sum(j["is_duplicate_anchor"] for j in jobs)==(0 if stage=="runtime-probe" else 54)
        assert {r["cache"] for r in jobs}==({"warm-file","resident-input"} if stage=="runtime-probe" else {"warm-file","cold-file","resident-input"})
    assert len(g["pilot_cutoffs"])==4
    with pytest.raises(ValueError):runtime_conditions({"runtime_conditions":["hot-runtime","hot-runtime"]})


def test_gate_requests_and_runtime_validation():
    p,g=load_protocol(PROTOCOL);s=p["stages"][0]
    img={"package":"pandas","version":"1.5.1","pins":{"pandas":"1.5.1"}}
    cases=["csv-read-warm"]
    req=request_for(p,img,[0],"hash",cases,"validate",stage=s)
    assert req["runtime_conditions"]==["first-use","hot-runtime"]
    assert req["case_caches"]=={"csv-read-warm":"warm-file"}
    with pytest.raises(ValueError):request_for(p,img,[0],"hash",cases,"measure","warm-file",stage=s)
    assert request_for(p,img,[0],"hash",cases,"measure","warm-file",stage=s,condition="hot-runtime")["runtime_conditions"]==["hot-runtime"]
    expected={"rows":1000,"sha256":"digest"}
    x={"case_id":cases[0],"runtime_condition":"first-use","status":"valid","expected":expected,"cache_state_before":{"verified":True,"state":"warm-file"}}
    y={**x,"runtime_condition":"hot-runtime","runtime_warmup":{"correctness":expected}}
    conditions=req["runtime_conditions"];cache=req["case_caches"]
    assert valid_case_results({"mode":"validate","results":[x,y]},cases,conditions,cache)
    assert not valid_case_results({"mode":"validate","results":[x]},cases,conditions,cache)
    assert not valid_case_results({"mode":"validate","results":[x,{**y,"runtime_warmup":{}}]},cases,conditions,cache)
    assert not valid_case_results({"mode":"validate","results":[x,{**y,"cache_state_before":{"verified":True,"state":"cold-file"}}]},cases,conditions,cache)


def test_hot_runtime_warmup_then_final_cold_eviction(tmp_path,monkeypatch):
    case="csv-read-cold";expected={"rows":1000,"sha256":"digest"};events=[]
    manifest={"rows":1000,"dimensions":50,"files":{"fact.csv":{"bytes":50}},"reference":{case:expected}}
    class Adapter:
        def prepare(self,c):events.append("prepare")
        def run(self,c):events.append("run");return SimpleNamespace(num_rows=1000)
        def close(self):events.append("close")
        def diagnostics(self):return {}
    def cache(root,files,state,*args):
        events.append(state);return {"state":state,"verified":True}
    monkeypatch.setattr(df_worker,"SCRATCH",tmp_path)
    monkeypatch.setattr(df_worker,"adapter",lambda *args:Adapter())
    monkeypatch.setattr(df_worker,"verify_thread_affinity",lambda *args:{})
    monkeypatch.setattr(df_worker,"prepare_cache",cache)
    monkeypatch.setattr(df_worker,"validate_table",lambda *args:expected)
    req={"project":"pandas","version":"1.5.1","threads":1,"cpus":[0],"case_caches":{case:"cold-file"},
         "warm_file_min":.99,"cold_file_max":.01}
    x=df_worker.check_case(req,case,manifest,False,"hot-runtime")
    assert x["status"]=="valid" and "metrics" not in x
    assert x["runtime_warmup"]["correctness"]==expected
    assert events==["prepare","warm-file","run","cold-file","run","close"]
    events.clear()
    x=df_worker.check_case(req,case,manifest,False,"first-use")
    assert x["status"]=="valid" and events==["prepare","cold-file","run","close"]
    assert "runtime_warmup" not in x


def test_failed_final_cache_prevents_second_call(tmp_path,monkeypatch):
    case="csv-read-cold";calls=[]
    expected={"rows":1,"sha256":"digest"}
    manifest={"rows":1,"dimensions":1,"files":{"fact.csv":{"bytes":1}},"reference":{case:expected}}
    class Adapter:
        def prepare(self,c):pass
        def run(self,c):calls.append(c);return SimpleNamespace(num_rows=1)
        def close(self):pass
    monkeypatch.setattr(df_worker,"SCRATCH",tmp_path)
    monkeypatch.setattr(df_worker,"adapter",lambda *args:Adapter())
    monkeypatch.setattr(df_worker,"verify_thread_affinity",lambda *args:{})
    monkeypatch.setattr(df_worker,"prepare_cache",lambda root,files,state,*a:{"state":state,"verified":state=="warm-file"})
    monkeypatch.setattr(df_worker,"validate_table",lambda *args:expected)
    x=df_worker.check_case({"project":"pandas","version":"1.5.1","threads":1,"cpus":[0],"case_caches":{case:"cold-file"},"warm_file_min":.99,"cold_file_max":.01},case,manifest,False,"hot-runtime")
    assert x["status"]=="cache_state_unverified" and calls==[case]


def test_smaps_aggregation_and_delta():
    before=parse_smaps("1000-2000 r-xp 00000000 00:01 12 /opt/bench-env/lib/libtest.so\nSize: 4 kB\nRss: 2 kB\nAnonymous: 0 kB\n2000-3000 rw-p 00001000 00:01 12 /opt/bench-env/lib/libtest.so\nSize: 4 kB\nRss: 1 kB\nAnonymous: 1 kB\n")
    p="/opt/bench-env/lib/libtest.so"
    assert before[p]=={"size_bytes":8192,"rss_bytes":3072,"anonymous_bytes":1024}
    assert mapping_class(p)=="target_environment"
    after={p:{**before[p],"rss_bytes":4096}}
    b={"available":True,"paths":before,"classes":{"target_environment":before[p]}}
    a={"available":True,"paths":after,"classes":{"target_environment":after[p]}}
    assert mapping_delta(b,a)["paths"][p]["rss_bytes"]==1024
    assert not mapping_delta(b,{"available":False})["available"]


def test_conditioned_summary_pairs_arms():
    rows=[]
    for block in (1,2):
        for arm,ns in (("first-use",100),("hot-runtime",50)):
            rows.append({"status":"valid","block":block,"package":"pandas","version":"1.5.1","case_id":"csv-read-warm",
                         "runtime_condition":arm,"is_duplicate_anchor":False,"environment_label":"pandas-1.5.1-A-"+arm,
                         "worker":{"results":[{"status":"valid","input_dataset_sha256":"a","canonical_output_sha256":"b",
                                               "metrics":{"wall_ns":ns,"cpu_user_ns":ns,"cpu_system_ns":0,"major_faults":0}}]}})
    report=conditioned_summary(rows,rows)
    assert set(report["by_runtime_condition"])=={"first-use","hot-runtime"}
    assert report["first_use_vs_hot_runtime"][0]["geometric_speedup"]==pytest.approx(2)
