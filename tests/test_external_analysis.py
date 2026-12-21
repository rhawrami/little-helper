"""Unit checks for external analysis helpers; no downloads or benchmark runs."""
import importlib.util
from pathlib import Path
import math
import polars as pl

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

def load(name):
    path = SCRIPTS / f"analyze-external-{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def test_h2o_checksum_not_string_equality():
    m = load("h2o")
    assert m.checksum("29998789.000;4999.767", "29998789;4999.766")
    assert not m.checksum("29998789;4999.767", "29998789;5010")
    assert not m.checksum("NA", "NA")
    assert not m.checksum("1;2", "1")
    assert not m.checksum("nan", "nan")
    assert math.isclose(m.geo([2, 8]), 4)

def test_legacy_env_excludes_pandas_only():
    m = load("pandas-legacy")
    baseline = "name: old\ndependencies:\n  - python=3.11=build\n  - numpy=2.3=abc\n  - pip:\n    - pandas==3.0\n"
    assert m.parse_env(baseline) == m.parse_env(baseline.replace("pandas==3.0", "pandas==3.1"))
    assert m.parse_env(baseline) != m.parse_env(baseline.replace("numpy=2.3=abc", "numpy=2.3=def"))
    assert m.parse_env(baseline) != m.parse_env(baseline.replace("python=3.11=build", "python=3.12=build"))

def test_pandas_case_identity_handles_reordered_grid(tmp_path):
    m = load("pandas")
    import json
    name = "example.time_compute"
    p = tmp_path / "benchmarks" / "week=2026-W01"
    p.mkdir(parents=True)
    pl.DataFrame({"name":[name,name,name],"version":["hash1","hash1","hash2"],
        "params":['[["a","b"]]','[["b","a"]]','[["a"]]']}).write_parquet(p/"data.parquet")
    pl.DataFrame({"name":[name,name],"version":["hash1","hash2"],
        "definition":[json.dumps({"type":"time","unit":"seconds"})]*2}).write_parquet(tmp_path/"benchmark_defs.parquet")
    grids,mapping,cases = m.grid_mapping(tmp_path)
    x = grids.join(mapping,on="grid").join(cases,on="case_id",suffix="_case")
    # Combo 0 and 1 refer to different parameter values in the two grids;
    # exact parameter tuple, not the positional index, determines case identity.
    a=x.filter((pl.col("version")=="hash1")&(pl.col("parameters")=='["a"]'))
    assert a["combo"].n_unique()==2 and a["case_id"].n_unique()==1
    assert x.filter(pl.col("parameters")=='["a"]')["case_id"].n_unique()==2
