"""Immutable synthetic fixtures with independent SQLite result oracle.

Only the generator imports pinned PyArrow; no target libraries or timers.
Run using the dedicated generator interpreter/container, not the orchestrator's
changing dependency environment.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sqlite3
import sys
from pathlib import Path

# Also works as a standalone script in the OCI build context.
if __package__:
    from .df_contract import FACT,DIM,CASES,names,arrow_schema,row_digest
else:
    from df_contract import FACT,DIM,CASES,names,arrow_schema,row_digest

GENERATOR_VERSION="splitmix64-affine-v1"
MASK=(1<<64)-1
GOLDEN=0x9E3779B97F4A7C15
REGIONS=("north","south","east","west","central")
SEGMENTS=("retail","business","public")


def splitmix64(state):
    z=(state+GOLDEN)&MASK
    z=((z^(z>>30))*0xBF58476D1CE4E5B9)&MASK
    z=((z^(z>>27))*0x94D049BB133111EB)&MASK
    return z^(z>>31)


def fact_row(i,n,dimensions,seed):
    # Counter-based field draw: separate domain for dimension; fixed field order.
    r=[splitmix64((seed + GOLDEN*(8*i+j))&MASK) for j in range(8)]
    status=r[5]%100;channel=r[6]%100
    return ((104729*i+731)%n,r[0]%(dimensions+max(1,dimensions//50)),r[1]%10000,
            r[2]%365,r[3]%10+1,r[4]%99901+100,
            "paid" if status<75 else "pending" if status<85 else "returned" if status<95 else "cancelled",
            "web" if channel<50 else "store" if channel<75 else "mobile" if channel<90 else "partner",
            r[7]%2,i)


def dim_row(i,seed):
    domain=seed^0xD1B54A32D192ED03
    return (i,REGIONS[splitmix64((domain+GOLDEN*(2*i))&MASK)%len(REGIONS)],
            SEGMENTS[splitmix64((domain+GOLDEN*(2*i+1))&MASK)%len(SEGMENTS)])


def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


REFERENCE_SQL={
    "read_csv":"SELECT * FROM fact ORDER BY sequence",
    "read_parquet":"SELECT * FROM fact ORDER BY sequence",
    "filter_project":"SELECT order_id,customer_id,price_cents FROM fact WHERE day<37 ORDER BY sequence",
    "filter_topn":"SELECT order_id,quantity*price_cents AS gross_cents FROM fact WHERE status='paid' ORDER BY gross_cents DESC,order_id ASC LIMIT 1000",
    "group_low":"SELECT channel,SUM(quantity*price_cents) AS gross_cents,COUNT(*) AS n FROM fact WHERE status='paid' GROUP BY channel ORDER BY channel,gross_cents,n",
    "group_high":"SELECT customer_id,SUM(quantity*price_cents) AS gross_cents,COUNT(*) AS n FROM fact WHERE status='paid' GROUP BY customer_id ORDER BY customer_id,gross_cents,n",
    "join":"SELECT f.order_id,f.customer_id,d.region,f.price_cents FROM fact f JOIN dimension d ON f.customer_id=d.customer_id ORDER BY f.order_id,f.customer_id,d.region,f.price_cents",
    "distinct":"SELECT DISTINCT customer_id,product_id FROM fact ORDER BY customer_id,product_id",
    "report":"SELECT f.day,d.region,f.channel,SUM(f.quantity*f.price_cents) AS gross_cents,COUNT(*) AS n,SUM(f.quantity) AS units FROM fact f JOIN dimension d ON f.customer_id=d.customer_id WHERE f.status='paid' AND f.day>=90 AND f.day<180 GROUP BY f.day,d.region,f.channel ORDER BY f.day ASC,gross_cents DESC,d.region ASC,f.channel ASC"
}


def generate(out,n,dimensions=250000,seed=24301,shards=10,row_group=100000):
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!="18.1.0":raise ValueError("generator requires pinned PyArrow 18.1.0")
    if n<=0 or dimensions<=0 or shards<=0 or n%shards or math.gcd(104729,n)!=1 or row_group<=0:
        raise ValueError("invalid fixture dimensions")
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    (out/"shards").mkdir()
    schema=arrow_schema(FACT)
    dbfile=out/".oracle.sqlite"
    con=sqlite3.connect(dbfile)
    # These settings are for the disposable oracle DB, not the system.
    con.execute("PRAGMA journal_mode=OFF");con.execute("PRAGMA synchronous=OFF");con.execute("PRAGMA temp_store=FILE")
    con.execute("CREATE TABLE fact ("+",".join(nm+" "+("TEXT" if typ=="string" else "INTEGER")+" NOT NULL" for nm,typ in FACT)+")")
    con.execute("CREATE TABLE dimension (customer_id INTEGER PRIMARY KEY,region TEXT NOT NULL,segment TEXT NOT NULL)")
    try:
        with (out/"customers.csv").open("w",encoding="utf8",newline="") as f:
            writer=csv.writer(f,lineterminator="\n");writer.writerow(names(DIM))
            for i in range(0,dimensions,row_group):
                rows=[dim_row(j,seed) for j in range(i,min(i+row_group,dimensions))]
                writer.writerows(rows);con.executemany("INSERT INTO dimension VALUES (?,?,?)",rows)
        with (out/"fact.csv").open("w",encoding="utf8",newline="") as f, pq.ParquetWriter(
            out/"fact.parquet",schema,compression="snappy",version="2.6",use_dictionary=True,write_statistics=True) as full:
            writer=csv.writer(f,lineterminator="\n");writer.writerow(names(FACT))
            per=n//shards
            for k in range(shards):
                with pq.ParquetWriter(out/"shards"/f"fact-{k:02d}.parquet",schema,compression="snappy",
                                     version="2.6",use_dictionary=True,write_statistics=True) as shard:
                    for i in range(k*per,(k+1)*per,row_group):
                        rows=[fact_row(j,n,dimensions,seed) for j in range(i,min(i+row_group,(k+1)*per))]
                        writer.writerows(rows)
                        con.executemany("INSERT INTO fact VALUES (?,?,?,?,?,?,?,?,?,?)",rows)
                        table=pa.Table.from_arrays([pa.array(col,type=field.type) for col,field in zip(zip(*rows),schema)],schema=schema)
                        full.write_table(table,row_group_size=row_group);shard.write_table(table,row_group_size=row_group)
                    con.commit()
        print(f"fixture files generated ({n:,} rows); building independent reference digests",flush=True)
        by_task={}
        for case,(task,result_schema,_) in CASES.items():
            if task not in by_task:
                by_task[task]=row_digest(con.execute(REFERENCE_SQL[task]),result_schema)
                print(f"reference {task}: {by_task[task]['rows']:,} rows",flush=True)
        reference={case:by_task[task] for case,(task,_,_) in CASES.items()}
        counts=dict(con.execute("SELECT status,COUNT(*) FROM fact GROUP BY status"))
        selectivity={"status_counts":counts,"day_lt_37":reference["filter-project"]["rows"],
                     "join_matched":reference["join-dimension"]["rows"]}
    finally:
        con.close()
        dbfile.unlink(missing_ok=True)
    files={}
    for p in sorted(out.rglob("*")):
        if p.is_file():
            # Flush our own fixture files once at acquisition; never global sync.
            with p.open("rb") as f:os.fsync(f.fileno())
            files[p.relative_to(out).as_posix()]={"bytes":p.stat().st_size,"sha256":sha(p)}
    manifest={"schema_version":1,"generator":GENERATOR_VERSION,"rows":n,"dimensions":dimensions,"seed":seed,
              "shards":shards,"row_group_rows":row_group,"python":sys.version,"pyarrow":pa.__version__,
              "sqlite":sqlite3.sqlite_version,"reference_sql":REFERENCE_SQL,
              "generator_sha256":sha(Path(__file__)),"contract_sha256":sha(Path(__file__).with_name("df_contract.py")),
              "files":files,"reference":reference,"selectivity":selectivity,
              "test_vectors":{"splitmix64_0":splitmix64(0),"first_fact":fact_row(0,n,dimensions,seed),
                              "last_fact":fact_row(n-1,n,dimensions,seed),"first_dimension":dim_row(0,seed)}}
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    return manifest


if __name__=="__main__":
    p=argparse.ArgumentParser(description="Generate immutable fixtures and oracle, no timing")
    p.add_argument("--output",required=True);p.add_argument("--rows",type=int,required=True)
    p.add_argument("--dimensions",type=int,default=250000);p.add_argument("--seed",type=int,default=24301)
    p.add_argument("--shards",type=int,default=10);p.add_argument("--row-group",type=int,default=100000)
    a=p.parse_args();generate(a.output,a.rows,a.dimensions,a.seed,a.shards,a.row_group)
