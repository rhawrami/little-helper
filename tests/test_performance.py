import os
import json
import sys
from types import SimpleNamespace

import pytest

from little_helper.performance import runner, worker


def test_reference_table():
    ids = range(5)
    keys = [2, 1, 2, 1, 3]
    values = [101, 200, -10, 200, 100]
    assert worker.reference_table('filter_group', ids, keys, values) == [(1, 400, 2), (2, 101, 1)]
    assert worker.reference_table('filter_top', ids, keys, values, 2) == [(1, 200), (3, 200)]
    assert worker.reference_table('filter_reduce', ids, keys, values) == (501, 3)


def test_table_data_hash():
    a = worker.table_data(100, 10, 42)
    b = worker.table_data(100, 10, 42)
    assert a == b
    assert a[-1] != worker.table_data(100, 11, 42)[-1]
    assert a[-1] != worker.table_data(100, 10, 43)[-1]


def test_random_schedule_and_matched_blocks():
    suite = runner.validate_suite(runner.read(runner.DEFAULT_SUITE))
    envs = [{'project':'numpy', 'id':'a'}, {'project':'numpy', 'id':'b'},
            {'project':'duckdb', 'id':'c'}]
    sched = list(runner.schedule(suite, envs, 3, 42))
    assert sched == list(runner.schedule(suite, envs, 3, 42))
    cells = [{(c['id'], e['id']) for b, _, c, e in sched if b == i} for i in range(3)]
    assert cells[0] == cells[1] == cells[2]
    assert len(cells[0]) == 11
    assert [(c['id'], e['id']) for b, _, c, e in sched if b == 0] != [
        (c['id'], e['id']) for b, _, c, e in sched if b == 1]


def test_version_manifest_keeps_venv_symlink(tmp_path):
    manifest = {'schema_version': 1, 'environments': [
        {'id':'one', 'project':'numpy', 'version':'1.26.4', 'python':'env/bin/python'}]}
    assert runner.validate_envs(manifest, tmp_path)[0]['python'] == str(tmp_path/'env/bin/python')


def test_summary_counts_failures_and_medians():
    base = {'case_id':'test', 'environment_id':'old', 'version':'1'}
    result = runner.summarize([
        {**base,'status':'valid','metrics':{'wall_ns':1_000_000},'input_sha256':'i','output_sha256':'o'},
        {**base,'status':'valid','metrics':{'wall_ns':3_000_000},'input_sha256':'i','output_sha256':'o'},
        {**base,'status':'timeout'}])[0]
    assert result['median_seconds'] == 0.002
    assert result['valid'] == 2 and result['n'] == 3
    assert result['statuses'] == {'timeout':1,'valid':2}


def test_probe_unavailable_environment(tmp_path):
    result = runner.execute({}, {'python':str(tmp_path/'missing')}, {'cpus':[0]}, tmp_path, 1)
    assert result['status'] == 'environment_unavailable'


@pytest.mark.skipif(not hasattr(os, "sched_getaffinity"), reason="Linux CPU affinity API is absent on macOS")
def test_missing_project_is_explicit(tmp_path):
    manifest = tmp_path/'env.json'
    manifest.write_text(json.dumps({'schema_version':1,'environments':[
        {'id':'a','project':'numpy','version':'1','python':'env/bin/python'}]}))
    args = SimpleNamespace(suite=str(runner.DEFAULT_SUITE), environments=str(manifest), threads=1, cpus=None,
                           blocks=1, warmups=1, timeout=1, project=None)
    with pytest.raises(ValueError, match='missing environments'):
        runner.run_campaign(args)


def test_child_env_does_not_inherit_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv('GITHUB_TOKEN','secret')
    monkeypatch.setenv('PYTHONPATH','/some/other/path')
    env = runner.child_env(tmp_path, 2)
    assert 'GITHUB_TOKEN' not in env and 'PYTHONPATH' not in env
    assert env['POLARS_MAX_THREADS'] == '2'


@pytest.mark.skipif(not hasattr(os, "sched_getaffinity"), reason="Linux CPU affinity API is absent on macOS")
def test_real_worker_small_polars(tmp_path):
    import importlib.metadata
    pytest.importorskip("polars")
    version = importlib.metadata.version("polars")
    cpus = runner.select_cpus(1)
    result = runner.execute(
        {"id":"tiny", "project":"polars", "task":"filter_group", "rows":500, "groups":25},
        {"python":sys.executable},
        {"case":{"id":"tiny","project":"polars","task":"filter_group","rows":500,"groups":25},
         "seed":42,"cpus":cpus,"warmups":1,"expected_version":version}, tmp_path, 30)
    assert result["status"] == "valid", result
    assert result["metrics"]["wall_ns"] > 0
    assert len(result["input_sha256"]) == 64 and len(result["output_sha256"]) == 64
    assert result["details"]["polars_thread_pool_size"] == 1
