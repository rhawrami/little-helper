"""Pure setup/correctness primitives; no target-library imports or benchmark runs."""
import os
import base64
import csv
import hashlib
import io
import json
import sqlite3
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from little_helper.performance.df_artifacts import artifact_index,verify_wheel,verify_requirements,sha256
from little_helper.performance.df_contract import FACT,DIM,CASES,row_digest,names
from little_helper.performance.df_dataset import splitmix64,fact_row,dim_row,REFERENCE_SQL
from little_helper.performance.df_cache import input_files,open_fixture
from little_helper.performance.df_metrics import diff,io_diff,parse_cpus,verify_thread_affinity,verify_limits
from little_helper.performance.df_backend import container_command,inspect_mounts,run_campaign,stage_cells,isolated_podman_env
from little_helper.performance.dataframe_plan import DEFAULT_PROTOCOL,load_protocol
from little_helper.performance.df_summary import paired,summarize


def test_generator_vectors_and_schema():
    assert splitmix64(0)==0xE220A8397B1DCDAF
    rows=[fact_row(i,1000,50,24301) for i in range(1000)]
    assert rows==[fact_row(i,1000,50,24301) for i in range(1000)]
    assert set(r[0] for r in rows)==set(range(1000))
    assert all(len(r)==len(FACT) and r[9]==i for i,r in enumerate(rows))
    assert any(r[1]>=50 for r in rows)
    assert len(dim_row(0,24301))==len(DIM)
    assert row_digest(rows,FACT)==row_digest(iter(rows),FACT)
    assert row_digest(rows,FACT)!=row_digest(rows[::-1],FACT)
    with pytest.raises(ValueError):row_digest([(None,)],(("a","string"),))


def test_independent_sql_reference_known_values():
    con=sqlite3.connect(":memory:")
    con.execute("CREATE TABLE fact ("+",".join(n+" "+("TEXT" if t=="string" else "INTEGER") for n,t in FACT)+")")
    con.execute("CREATE TABLE dimension (customer_id INTEGER PRIMARY KEY,region TEXT,segment TEXT)")
    con.executemany("INSERT INTO fact VALUES (?,?,?,?,?,?,?,?,?,?)",[
        (3,0,5,100,2,10,"paid","web",0,0),
        (1,0,5,100,1,20,"paid","web",1,1), # tied, order_id breaks tie
        (2,1,7,100,3,20,"paid","store",0,2), # unmatched
        (4,0,7,1,1,100,"returned","web",0,3)])
    con.execute("INSERT INTO dimension VALUES (0,'north','retail')")
    assert con.execute(REFERENCE_SQL["filter_topn"]).fetchall()==[(2,60),(1,20),(3,20)]
    assert con.execute(REFERENCE_SQL["report"]).fetchall()==[(100,"north","web",40,2,3)]
    assert con.execute(REFERENCE_SQL["distinct"]).fetchall()==[(0,5),(0,7),(1,7)]
    assert con.execute(REFERENCE_SQL["filter_project"]).fetchall()==[(4,0,100)]


def test_wheel_record_and_requirements(tmp_path):
    path=tmp_path/"demo-1.0-py3-none-any.whl"
    prefix="demo-1.0.dist-info/"
    files={"demo/__init__.py":b"# no execution\n",
           prefix+"METADATA":b"Metadata-Version: 2.1\nName: demo\nVersion: 1.0\nRequires-Python: >=3.10\nRequires-Dist: other>=1\n\n",
           prefix+"WHEEL":b"Wheel-Version: 1.0\nTag: py3-none-any\n"}
    record=io.StringIO(newline="");writer=csv.writer(record)
    for k,v in files.items():
        digest=base64.urlsafe_b64encode(hashlib.sha256(v).digest()).decode().rstrip("=")
        writer.writerow((k,"sha256="+digest,len(v)))
    writer.writerow((prefix+"RECORD","",""))
    with zipfile.ZipFile(path,"w") as z:
        for k,v in files.items():z.writestr(k,v)
        z.writestr(prefix+"RECORD",record.getvalue())
    a={"package":"demo","version":"1.0","filename":path.name,"size_bytes":path.stat().st_size,"sha256":sha256(path)}
    r=verify_wheel(path,a)
    assert r["record_entries"]==4
    report={path.name:r}
    verify_requirements({"id":"a","pins":{"demo":"1.0","other":"1.2"},"artifacts":[a]},report,"3.11.16")
    with pytest.raises(ValueError):verify_requirements({"id":"a","pins":{"demo":"1.0"},"artifacts":[a]},report,"3.11.16")
    with pytest.raises(ValueError):verify_wheel(path,{**a,"sha256":"0"*64})
    with pytest.raises(ValueError):artifact_index([{"artifacts":[{**a,"filename":"../bad.whl"}]}])


def test_cache_file_scope(tmp_path):
    (tmp_path/"fixture").mkdir()
    f=tmp_path/"fixture"/"fact.csv";f.write_text("a\n1\n")
    fd,size=open_fixture(tmp_path/"fixture","fact.csv")
    import os
    os.close(fd);assert size==4
    with pytest.raises(ValueError):open_fixture(tmp_path/"fixture","../unsafe")
    (tmp_path/"fixture"/"linked").symlink_to(f)
    with pytest.raises(ValueError):open_fixture(tmp_path/"fixture","linked")
    assert input_files({"files":{"shards/fact-01.parquet":{},"shards/fact-00.parquet":{}}},"sales-report-warm")==[
        "customers.csv","shards/fact-00.parquet","shards/fact-01.parquet"]


def test_metric_scope_helpers():
    assert parse_cpus("0-2,5")=={0,1,2,5}
    assert diff({"usage":1},{"usage":9})=={"usage":8}
    assert diff(None,{}) is None
    assert io_diff({"8:1":{"rbytes":2}},{"8:1":{"rbytes":9},"8:2":{"wbytes":3}})=={
        "8:1":{"rbytes":7},"8:2":{"wbytes":3}}


def test_container_command_and_inspect(tmp_path):
    fixture=tmp_path/"fixture";scratch=tmp_path/"scratch";fixture.mkdir();scratch.mkdir()
    req={"cpus":[2],"threads":1,"pids_limit":256,"memory_cap_bytes":12884901888,"mode":"validate","cpu_binding":"process-affinity"}
    cmd=container_command("sha256:"+"a"*64,fixture,scratch,req,"lh-df-test")
    assert cmd[:2]==["podman","create"] and "--network=none" in cmd and "--http-proxy=false" in cmd
    assert "--cap-drop=ALL" in cmd and "--read-only" in cmd
    assert "--cpuset-cpus" not in cmd
    hard=container_command("a"*64,fixture,scratch,{**req,"cpu_binding":"cgroup-cpuset"},"lh-df-test")
    assert hard[hard.index("--cpuset-cpus")+1]=="2"
    with pytest.raises(ValueError):container_command("a"*64,fixture,scratch,{**req,"cpu_binding":"unknown"},"lh-df-test")
    assert not any("LH_BENCH_AUTHORIZE_TIMING" in x for x in cmd)
    info={"HostConfig":{"NetworkMode":"none","Privileged":False,"ReadonlyRootfs":True},
          "Mounts":[{"Type":"bind","Source":str(fixture),"Destination":"/fixture","RW":False},
                    {"Type":"bind","Source":str(scratch),"Destination":"/scratch","RW":True}],
          "Config":{"Env":["PATH=/usr/bin","POLARS_MAX_THREADS=1"]}}
    inspect_mounts(info,fixture,scratch)
    with pytest.raises(ValueError):inspect_mounts({**info,"Mounts":info["Mounts"]+[{"Destination":"/run/secrets"}]},fixture,scratch)
    with pytest.raises(ValueError):inspect_mounts({**info,"Config":{"Env":["AWS_SECRET_ACCESS_KEY=bad"]}},fixture,scratch)
    with pytest.raises(ValueError):container_command("unlocked:latest",fixture,scratch,req,"lh-df-test")


def test_isolated_podman_environment(tmp_path,monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY","not-propagated")
    ctx=tmp_path/"context";ctx.mkdir()
    env=isolated_podman_env(ctx)
    assert "AWS_SECRET_ACCESS_KEY" not in env and "HTTP_PROXY" not in env
    assert Path(env["HOME"]).parent==tmp_path
    assert (Path(env["XDG_CONFIG_HOME"])/"containers/mounts.conf").exists()


def test_timing_refused_before_any_container_call():
    with pytest.raises(ValueError,match="timing blocked"):
        run_campaign(SimpleNamespace(execute=False,protocol=DEFAULT_PROTOCOL))
    protocol,grid=load_protocol(DEFAULT_PROTOCOL)
    assert len(stage_cells(protocol,grid,"qualification"))==6
    assert len(stage_cells(protocol,grid,"pilot"))==9


def test_paired_summary_synthetic_only():
    assert paired({1:(2,"i","o"),2:(2,"i","o")},{1:(1,"i","o"),2:(1,"i","o")})["geometric_speedup"]==2
    assert paired({1:(2,"i","o")},{1:(1,"i","wrong")})["paired_blocks"]==0
    schedule=[];rows=[]
    for label,ns in [("pandas-1.5.2-A",2_000_000),("pandas-3.1.2-A",1_000_000),("pandas-3.1.2-B",1_000_000)]:
        for block in (1,2):
            r={"package":"pandas","case_id":"group-high","environment_label":label,"block":block}
            schedule.append(r)
            rows.append({**r,"status":"valid","worker":{"results":[{"status":"valid","input_dataset_sha256":"i",
                "canonical_output_sha256":"o","metrics":{"wall_ns":ns}}]}})
    x=summarize(rows,schedule)
    assert x["adjacent_release_effects"][0]["geometric_speedup"]==2
    assert x["aa_controls"][0]["geometric_speedup"]==1


@pytest.mark.skipif(not hasattr(os, "sched_getaffinity"), reason="Linux CPU affinity API is absent on macOS")
def test_process_affinity_without_delegated_cpuset(tmp_path,monkeypatch):
    import little_helper.performance.df_metrics as metrics
    for file,value in {"memory.max":"1000","memory.swap.max":"0","pids.max":"256","cpu.max":"max 100000"}.items():
        (tmp_path/file).write_text(value)
    monkeypatch.setattr(metrics,"find_cgroup",lambda:tmp_path)
    monkeypatch.setattr(metrics.os,"sched_getaffinity",lambda tid:{2})
    assert verify_thread_affinity([2])
    actual=verify_limits([2],1000,0,256,"process-affinity")
    assert actual["cpuset_effective"] is None and actual["cpu_binding"]=="process-affinity"
    with pytest.raises(RuntimeError,match="cpuset mismatch"):verify_limits([2],1000,0,256,"cgroup-cpuset")
    with pytest.raises(RuntimeError,match="affinity"):verify_thread_affinity([3])
    (tmp_path/"memory.swap.max").write_text("max")
    with pytest.raises(RuntimeError,match="limits mismatch"):verify_limits([2],1000,0,256,"process-affinity")


def test_duckdb_limit_same_exact_bytes_for_all_releases(monkeypatch, tmp_path):
    import sys
    from little_helper.performance.df_adapters import DuckDBAdapter, DUCKDB_MEMORY_LIMIT_BYTES
    calls=[]
    connection=SimpleNamespace(execute=lambda sql:calls.append(sql),close=lambda:None)
    monkeypatch.setitem(sys.modules,"duckdb",SimpleNamespace(connect=lambda _:connection))
    monkeypatch.setitem(sys.modules,"pyarrow",SimpleNamespace(set_cpu_count=lambda _:None,set_io_thread_count=lambda _:None))
    for version in ("0.6.1","1.1.3","2.0.1"):
        a=DuckDBAdapter(version,tmp_path,1,tmp_path)
        a.close()
    assert DUCKDB_MEMORY_LIMIT_BYTES==10737418240
    assert [c for c in calls if "memory_limit" in c]==["SET memory_limit = '10737418240B'"]*3



def test_shared_duckdb_relation_materialization(monkeypatch):
    from little_helper.performance import df_adapters
    # Stub exposing the actual shared relation method, not a connection-only alias.
    table=SimpleNamespace(schema=[])
    exported=[]
    relation=SimpleNamespace(to_arrow_table=lambda:exported.append("to_arrow_table") or table)
    queries=[]
    connection=SimpleNamespace(query=lambda sql:queries.append(("query",sql)) or relation,
                               sql=lambda sql:queries.append(("sql",sql)) or relation)
    monkeypatch.setattr(df_adapters,"canonical_table",lambda result,schema:result)
    for version in ("0.6.1","1.1.3","2.0.1"):
        a=object.__new__(df_adapters.DuckDBAdapter)
        a.version=version
        a.con=connection
        a.query=lambda task:"SELECT 1"
        assert a.run("group-high") is table
    assert exported==["to_arrow_table"]*3
    assert queries==[("query","SELECT 1"),("sql","SELECT 1"),("sql","SELECT 1")]


def test_readiness_retries_without_relaxing_thresholds(monkeypatch):
    from little_helper.performance import df_backend as b
    monkeypatch.setattr(b,"topology",lambda:[[0,8],[1,9]])
    samples=iter([{"pswpin":1,"pswpout":0},{"pswpin":2,"pswpout":0},
                  {"pswpin":2,"pswpout":0},{"pswpin":2,"pswpout":0}])
    monkeypatch.setattr(b,"kv",lambda _:next(samples))
    monkeypatch.setattr(b,"readiness",lambda cpus,seconds:{
        "timestamp":"start","timestamp_end":"end","sample_seconds":seconds,
        "meminfo":{"MemAvailable":str(20*(1<<20))+" kB"},
        "cpu_busy_fraction":{"0":.02,"8":.01}})
    ready=b.check_readiness([0],attempts=2)
    assert [x["status"] for x in ready["readiness_attempts"]]==["failed","passed"]
    assert ready["readiness_attempts"][0]["swap_activity"]=={"pswpin":1,"pswpout":0}
    assert ready["swap_activity"]=={"pswpin":0,"pswpout":0}
    samples=iter([{"pswpin":1,"pswpout":0},{"pswpin":2,"pswpout":0}])
    with pytest.raises(RuntimeError,match="swap activity"):b.check_readiness([0],attempts=1)


def test_polars_exact_signature_profiles():
    from little_helper.performance.df_adapter_profiles import PROFILES
    assert PROFILES["polars"]["0.14.28"]["read_csv"]=={"dtype":"dtypes","separator":"sep","dates":"parse_dates"}
    assert PROFILES["polars"]["0.16.13"]["LazyFrame"]=={"group":"groupby","sort":"descending"}
    assert PROFILES["polars"]["0.17.3"]["scan_csv"]["separator"]=="separator"
    assert PROFILES["polars"]["0.19.3"]["DataFrame"]["group"]=="group_by"
    assert PROFILES["polars"]["2.2.0"]["read_csv"]=={"dtype":"schema","separator":"separator","dates":"try_parse_dates"}
    assert PROFILES["duckdb"]["0.6.0"]["query"]=="query"
    assert PROFILES["duckdb"]["0.7.0"]["query"]=="sql"
