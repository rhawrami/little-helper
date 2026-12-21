"""Extract adapter API profiles from verified published wheel source/stubs.

No imports of targeted packages; every selected signature is checked explicitly.
The profiles qualify syntax only; runtime correctness remains mandatory.
"""
from __future__ import annotations

import argparse
import ast
import json
import pprint
from pathlib import Path
from zipfile import ZipFile

from .df_artifacts import sha256


def params(fn):
    return set(a.arg for a in fn.args.posonlyargs+fn.args.args+fn.args.kwonlyargs)


def choose(options, available, label):
    for option in options:
        if option in available:return option
    raise ValueError(f"{label}: expected one of {options}, found {sorted(available)}")


def polars_profile(wheel):
    functions={};classes={}
    with ZipFile(wheel) as z:
        for name in z.namelist():
            if not name.startswith("polars/") or not name.endswith(".py"):continue
            if not ("frame" in name or "/csv" in name or name=="polars/io.py"):continue
            tree=ast.parse(z.read(name),filename=name)
            for item in tree.body:
                if isinstance(item,ast.ClassDef) and item.name in ("DataFrame","LazyFrame"):
                    methods={m.name:params(m) for m in item.body if isinstance(m,ast.FunctionDef)}
                    if "sort" in methods:
                        if item.name in classes:raise ValueError(f"ambiguous {item.name} in {wheel}")
                        classes[item.name]=methods
                if isinstance(item,ast.FunctionDef) and item.name in ("read_csv","scan_csv"):
                    args=params(item)
                    if "source" not in args and "file" not in args and "path" not in args:
                        continue
                    if item.name not in functions or len(args)>len(functions[item.name]):functions[item.name]=args
    profile={}
    for fn in ("read_csv","scan_csv"):
        args=functions[fn]
        if "has_header" not in args or (fn=="read_csv" and "use_pyarrow" not in args):
            raise ValueError(f"{wheel}: {fn} missing required args: {args}")
        profile[fn]={"dtype":choose(("schema","dtypes","schema_overrides"),args,fn+" schema"),
                     "separator":choose(("separator","sep"),args,fn+" delimiter"),
                     "dates":choose(("try_parse_dates","parse_dates"),args,fn+" dates")}
    for cls in ("DataFrame","LazyFrame"):
        methods=classes[cls]
        profile[cls]={"group":choose(("group_by","groupby"),methods,cls+" grouping"),
                      "sort":choose(("descending","reverse"),methods["sort"],cls+" sort")}
    return profile


def duckdb_profile(wheel):
    classes={}
    with ZipFile(wheel) as z:
        for name in z.namelist():
            if not name.endswith((".pyi",".py")) or not any(x in name for x in ("stub","_connection","_relation")):continue
            tree=ast.parse(z.read(name),filename=name)
            for item in tree.body:
                if isinstance(item,ast.ClassDef) and item.name in ("DuckDBPyRelation","DuckDBPyConnection"):
                    methods={m.name for m in item.body if isinstance(m,ast.FunctionDef)}
                    if methods:classes.setdefault(item.name,set()).update(methods)
    conn=classes["DuckDBPyConnection"];relation=classes["DuckDBPyRelation"]
    if "to_arrow_table" not in relation:
        raise ValueError(f"{wheel}: cannot use common relation.to_arrow_table")
    return {"query":choose(("sql","query"),conn,"DuckDB relation construction"),"export":"to_arrow_table"}


def generate(lock_paths,wheel_dirs,output):
    wheels={}
    for d in wheel_dirs:
        wheels.update({p.name:p for p in Path(d).glob("*.whl")})
    targets={}
    for lock in lock_paths:
        for env in json.loads(Path(lock).read_text())["environments"]:
            if not env["pilot"]:continue
            p,v=env["package"],env["version"]
            a=next(a for a in env["artifacts"] if a["package"]==p)
            old=targets.setdefault((p,v),a)
            if old["sha256"]!=a["sha256"]:raise ValueError("conflicting version artifacts")
    profiles={};sources={}
    for (p,v),a in sorted(targets.items()):
        wheel=wheels[a["filename"]]
        if sha256(wheel)!=a["sha256"]:raise ValueError(f"wheel mismatch: {wheel}")
        if p=="polars":profile=polars_profile(wheel)
        elif p=="duckdb":profile=duckdb_profile(wheel)
        elif p=="pandas":profile={}
        else:raise ValueError(p)
        profiles.setdefault(p,{})[v]=profile
        sources.setdefault(p,{})[v]=a["sha256"]
    content=('"""Generated exact-release profiles from frozen, hash-verified wheels.\n'
             'Do not infer runtime correctness from signatures; validate every case.\n"""\n\n'
             'PROFILES = '+pprint.pformat(profiles,sort_dicts=True,width=110)+'\n\n'
             'SOURCE_WHEEL_SHA256 = '+pprint.pformat(sources,sort_dicts=True,width=110)+'\n')
    Path(output).write_text(content)
    return {p:len(v) for p,v in profiles.items()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lock",action="append",required=True)
    p.add_argument("--wheels",action="append",required=True)
    p.add_argument("--output",required=True)
    a=p.parse_args()
    print(generate(a.lock,a.wheels,a.output))


if __name__=="__main__":main()
