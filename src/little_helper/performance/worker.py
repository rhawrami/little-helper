"""Standalone worker: intentionally standard-library-only until target library import.

Executed by the selected historical Python (3.10+), not the orchestrator's interpreter.
Only native in-memory operations; data preparation, one warm-up, reference verification
and JSON serialization are excluded from the measured operation.
"""
from __future__ import annotations

import array
import hashlib
import contextlib
import io
import importlib.metadata
import json
import os
import random
import resource
import sys
import time
from collections import defaultdict
from pathlib import Path


def int_hash(*columns):
    h = hashlib.sha256()
    for col in columns:
        a = array.array('q', col)
        if sys.byteorder != 'little':
            a.byteswap()
        h.update(len(a).to_bytes(8, 'little'))
        h.update(a.tobytes())
    return h.hexdigest()


def table_data(n, groups, seed):
    rng = random.Random(seed)
    ids = range(n)
    keys = [rng.getrandbits(32) % groups for _ in ids]
    values = [rng.getrandbits(32) % 20001 - 10000 for _ in ids]
    return ids, keys, values, int_hash(ids, keys, values)


def reference_table(task, ids, keys, values, limit=1000):
    if task == 'filter_reduce':
        return (sum(v for v in values if v > 100), sum(v > 100 for v in values))
    if task == 'filter_group':
        groups = defaultdict(lambda: [0, 0])
        for k, v in zip(keys, values):
            if v > 100:
                groups[k][0] += v
                groups[k][1] += 1
        return [(k, *groups[k]) for k in sorted(groups)]
    if task == 'filter_top':
        return sorted(((i, v) for i, v in zip(ids, values) if v > 100),
                      key=lambda x: (-x[1], x[0]))[:limit]
    raise ValueError(task)


def table_case(case, seed, threads):
    task, project = case['task'], case['project']
    ids, keys, values, digest = table_data(case['rows'], case['groups'], seed)
    limit = case.get('limit', 1000)
    expected = reference_table(task, ids, keys, values, limit)
    details = {}
    if project == 'numpy':
        import numpy as np
        v = np.array(values, dtype=np.int64)

        def call():
            selected = v[v > 100]
            return (selected.sum(dtype=np.int64), selected.size)

        def normalize(out):
            return tuple(int(x) for x in out)

    elif project in ('polars', 'pandas'):
        if project == 'polars':
            import polars as pl
            df = pl.DataFrame({'id': list(ids), 'group_id': keys, 'value': values},
                              schema={'id': pl.Int64, 'group_id': pl.Int64, 'value': pl.Int64})
            # Support native equivalent old naming without reimplementing group-by.
            group = getattr(pl.DataFrame, 'group_by', None) or getattr(pl.DataFrame, 'groupby', None)
            if group is None:
                raise NotImplementedError('native group-by unavailable')
            if task == 'filter_group':
                def call():
                    filtered = df.filter(pl.col('value') > 100)
                    return group(filtered, 'group_id').agg(
                        pl.col('value').sum().alias('total'),
                        pl.col('value').count().alias('n')).sort('group_id')
            else:
                def call():
                    return (df.filter(pl.col('value') > 100).select('id', 'value')
                            .sort(['value', 'id'], descending=[True, False]).head(limit))

            def normalize(out):
                return out.rows()

            details['polars_thread_pool_size'] = pl.thread_pool_size() if hasattr(pl, 'thread_pool_size') else None
        else:
            import pandas as pd
            df = pd.DataFrame({'id': list(ids), 'group_id': keys, 'value': values}, dtype='int64')
            if task == 'filter_group':
                def call():
                    return (df.loc[df['value'] > 100].groupby('group_id', sort=True)['value']
                            .agg(['sum', 'count']).reset_index())
            else:
                def call():
                    return (df.loc[df['value'] > 100, ['id', 'value']]
                            .sort_values(['value', 'id'], ascending=[False, True]).head(limit))

            def normalize(out):
                return list(out.itertuples(index=False, name=None))
    elif project == 'duckdb':
        import duckdb
        import tempfile
        con = duckdb.connect(':memory:')
        con.execute('SET threads = ' + str(threads))
        # Load outside timed region; CSV is generated from the same integer inputs.
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'table.csv'
            with p.open('w') as f:
                f.write('id,group_id,value\n')
                f.writelines(f'{i},{k},{v}\n' for i, k, v in zip(ids, keys, values))
            con.execute('CREATE TABLE t(id BIGINT, group_id BIGINT, value BIGINT)')
            con.execute('COPY t FROM ? (HEADER, DELIMITER \',\')', [str(p)])
        if task == 'filter_group':
            query = ('SELECT group_id, sum(value), count(*) FROM t WHERE value > 100 '
                     'GROUP BY group_id ORDER BY group_id')
        else:
            query = ('SELECT id,value FROM t WHERE value > 100 '
                     'ORDER BY value DESC,id ASC LIMIT ' + str(limit))
        def call():
            return con.execute(query).fetchall()
        def normalize(out):
            return out
        details['query'] = query
    else:
        raise ValueError(project)

    def validate(out):
        canonical = normalize(out)
        if canonical != expected:
            raise ValueError('output differs from independent Python reference')
        return hashlib.sha256(json.dumps(canonical, separators=(',', ':')).encode()).hexdigest()

    return call, validate, digest, details


def matrix_case(case, seed):
    import numpy as np
    n = case['size']
    rng = random.Random(seed)
    # Exactly representable scaled integers, sufficiently heterogeneous for dense GEMM.
    av = [int(rng.getrandbits(8)) - 128 for _ in range(n*n)]
    bv = [int(rng.getrandbits(8)) - 128 for _ in range(n*n)]
    a = np.array(av, dtype=np.float64).reshape(n, n) / 128
    b = np.array(bv, dtype=np.float64).reshape(n, n) / 128
    digest = int_hash(av, bv)
    # Independent spot checks and exact row checksums, all entries are binary rationals.
    locations = [(rng.randrange(n), rng.randrange(n)) for _ in range(32)]
    expected = [sum(av[i*n+k]*bv[k*n+j] for k in range(n))/16384 for i, j in locations]
    b_row_sums = [sum(bv[k*n:(k+1)*n]) for k in range(n)]
    row_sums = [sum(av[i*n+k]*b_row_sums[k] for k in range(n))/16384 for i in range(n)]

    def call():
        return a @ b

    def validate(out):
        if out.shape != (n,n) or not np.isfinite(out).all():
            raise ValueError('invalid matrix output')
        if any(float(out[i,j]) != e for (i,j), e in zip(locations, expected)):
            raise ValueError('matrix product spot check failed')
        if not np.array_equal(out.sum(axis=1), row_sums):
            raise ValueError('matrix product row checksums failed')
        return hashlib.sha256(out.astype('<f8', copy=False).tobytes()).hexdigest()

    config = io.StringIO()
    with contextlib.redirect_stdout(config):
        np.show_config()
    return call, validate, digest, {'numpy_build_configuration': config.getvalue()}


def environment(project):
    dists = []
    for d in importlib.metadata.distributions():
        record = d.read_text('RECORD')
        dists.append({'name': d.metadata['Name'], 'version': d.version,
                      'record_sha256': hashlib.sha256(record.encode()).hexdigest() if record else None})
    return {'python': sys.version, 'python_executable': sys.executable,
            'project_version': importlib.metadata.version(project),
            'python_binary_sha256': hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest(),
            'distributions': sorted(dists, key=lambda d: d['name'].lower())}


def run(request):
    case = request['case']
    os.sched_setaffinity(0, set(request['cpus']))
    actual = environment(case['project'])
    if actual['project_version'] != request['expected_version']:
        raise RuntimeError('installed project version does not match requested version')
    setup_start = time.perf_counter_ns()
    if case['task'] == 'matmul':
        call, validate, digest, details = matrix_case(case, request['seed'])
    else:
        call, validate, digest, details = table_case(case, request['seed'], len(request['cpus']))
    setup_ns = time.perf_counter_ns() - setup_start
    for _ in range(request['warmups']):
        try:
            validate(call())
        except ValueError as exc:
            return {'status': 'incorrect_output', 'error': f'warmup validation: {exc}',
                    'input_sha256': digest, 'environment': actual, 'details': details}
    cpu_before = resource.getrusage(resource.RUSAGE_SELF)
    start = time.perf_counter_ns()
    out = call()
    elapsed = time.perf_counter_ns() - start
    cpu_after = resource.getrusage(resource.RUSAGE_SELF)
    metrics = {'wall_ns': elapsed,
               'user_cpu_seconds': cpu_after.ru_utime - cpu_before.ru_utime,
               'system_cpu_seconds': cpu_after.ru_stime - cpu_before.ru_stime,
               'lifetime_peak_rss_kib': cpu_after.ru_maxrss,
               'minor_faults': cpu_after.ru_minflt - cpu_before.ru_minflt,
               'major_faults': cpu_after.ru_majflt - cpu_before.ru_majflt,
               'hardware_cycles': None, 'retired_instructions': None}
    result = {'status': 'valid', 'metrics': metrics, 'setup_ns': setup_ns,
              'input_sha256': digest, 'environment': actual, 'details': details,
              'affinity': sorted(os.sched_getaffinity(0))}
    try:
        result['output_sha256'] = validate(out)
    except ValueError as exc:
        result.update(status='incorrect_output', error=str(exc))
    return result


if __name__ == '__main__':
    # Separate result file makes unrelated library stdout and stderr harmless to parsing.
    request = json.load(sys.stdin)
    try:
        result = run(request)
    except importlib.metadata.PackageNotFoundError as exc:
        result = {'status': 'environment_unavailable', 'error': str(exc)}
    except NotImplementedError as exc:
        result = {'status': 'unsupported_workload', 'error': str(exc)}
    except MemoryError as exc:
        result = {'status': 'out_of_memory', 'error': str(exc)}
    except Exception as exc:
        import traceback
        traceback.print_exc()
        result = {'status': 'worker_failure', 'error': f'{type(exc).__name__}: {exc}'}
    Path(sys.argv[1]).write_text(json.dumps(result, allow_nan=False))
