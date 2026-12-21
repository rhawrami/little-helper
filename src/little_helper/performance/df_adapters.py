"""Native Python API adapters for exact pinned releases (no fallback execution)."""
from __future__ import annotations

import importlib.metadata
from pathlib import Path

if __package__:
    from .df_contract import FACT,DIM,CASES,names,canonical_table
    from .df_adapter_profiles import PROFILES
else:
    from df_contract import FACT,DIM,CASES,names,canonical_table
    from df_adapter_profiles import PROFILES

SUPPORTED={p:set(versions) for p,versions in PROFILES.items()}
REPORT_COLUMNS=["day","region","channel","gross_cents","n","units"]
REPORT_ORDER=["day","gross_cents","region","channel"]
REPORT_DESC=[False,True,False,False]
DUCKDB_MEMORY_LIMIT_BYTES=10*(1<<30)


def ensure_version(project,version):
    if version not in SUPPORTED.get(project,set()):
        raise NotImplementedError(f"unverified adapter version: {project} {version}")
    actual=importlib.metadata.version(project)
    if actual!=version:
        raise ValueError(f"wrong installed version: {actual}, expected {version}")


class PandasAdapter:
    def __init__(self,version,root,threads,scratch):
        import pandas as pd
        import pyarrow as pa
        self.pd=pd;self.pa=pa;self.version=version;self.root=root
        pa.set_cpu_count(threads);pa.set_io_thread_count(threads)

    def csv(self,path,schema):
        # Native pandas string representation can change by release; fixed logical dtype.
        dtype={c:(str if t=="string" else t) for c,t in schema}
        return self.pd.read_csv(path,dtype=dtype,engine="c",header=0,sep=",",keep_default_na=False)

    def parquet(self,path,columns=None):
        return self.pd.read_parquet(path,engine="pyarrow",columns=columns)

    def prepare(self,case):
        self.fact=None;self.dim=None
        if CASES[case][0] in ("filter_project","filter_topn","group_low","group_high","join","distinct"):
            self.fact=self.parquet(self.root/"fact.parquet")
            if CASES[case][0]=="join":self.dim=self.csv(self.root/"customers.csv",DIM)

    def gross(self,frame):
        return frame.assign(gross_cents=frame["quantity"].astype("int64")*frame["price_cents"])

    def run_native(self,task):
        pd=self.pd;f=self.fact
        if task=="read_csv":return self.csv(self.root/"fact.csv",FACT)
        if task=="read_parquet":return self.parquet(self.root/"fact.parquet")
        if task=="filter_project":return f.loc[f["day"]<37,["order_id","customer_id","price_cents"]]
        if task=="filter_topn":
            return self.gross(f.loc[f["status"]=="paid",["order_id","quantity","price_cents"]]).sort_values(
                ["gross_cents","order_id"],ascending=[False,True]).head(1000)[["order_id","gross_cents"]]
        if task in ("group_low","group_high"):
            key="channel" if task=="group_low" else "customer_id"
            g=self.gross(f.loc[f["status"]=="paid",[key,"order_id","quantity","price_cents"]])
            return g.groupby(key,sort=False).agg(gross_cents=("gross_cents","sum"),n=("order_id","size")).reset_index()
        if task=="join":
            return f.merge(self.dim,on="customer_id",how="inner",sort=False)[["order_id","customer_id","region","price_cents"]]
        if task=="distinct":return f[["customer_id","product_id"]].drop_duplicates()
        if task=="report":
            cols=["order_id","customer_id","day","quantity","price_cents","status","channel"]
            f=pd.concat([self.parquet(p,cols) for p in sorted((self.root/"shards").glob("fact-*.parquet"))],ignore_index=True)
            f=f.loc[(f["status"]=="paid") & (f["day"]>=90) & (f["day"]<180)]
            dim=self.csv(self.root/"customers.csv",DIM)
            f=self.gross(f.merge(dim,on="customer_id",how="inner",sort=False))
            out=f.groupby(["day","region","channel"],sort=False).agg(
                gross_cents=("gross_cents","sum"),n=("order_id","size"),units=("quantity","sum")).reset_index()
            return out.sort_values(REPORT_ORDER,ascending=[not x for x in REPORT_DESC])[REPORT_COLUMNS]
        raise ValueError(task)

    def run(self,case):
        task,schema,_=CASES[case]
        result=self.run_native(task)
        self.result_dtypes={str(k):str(v) for k,v in result.dtypes.items()}
        return canonical_table(self.pa.Table.from_pandas(result,preserve_index=False),schema)

    def diagnostics(self):
        return {"native_output_dtypes":self.result_dtypes,
                "native_input_dtypes":None if self.fact is None else {str(k):str(v) for k,v in self.fact.dtypes.items()},
                "arrow_cpu_count":self.pa.cpu_count(),"arrow_io_thread_count":self.pa.io_thread_count(),
                "route":"pandas-native C CSV/PyArrow Parquet and native operators -> Arrow"}

    def close(self):pass


class PolarsAdapter:
    def __init__(self,version,root,threads,scratch):
        import polars as pl
        import pyarrow as pa
        self.pl=pl; self.version=version;self.root=root;self.profile=PROFILES["polars"][version]
        pa.set_cpu_count(threads);pa.set_io_thread_count(threads)

    def csv_args(self,schema,lazy=False):
        pl=self.pl;dtype={k:{"int64":pl.Int64,"int32":pl.Int32,"string":pl.Utf8}[t] for k,t in schema}
        # Explicit per-wheel Python signature profile; no retries with alternative APIs.
        spec=self.profile["scan_csv" if lazy else "read_csv"]
        return {spec["dtype"]:dtype,spec["separator"]:",","has_header":True,spec["dates"]:False}

    def csv(self,path,schema,lazy=False):
        pl=self.pl
        if lazy:return pl.scan_csv(str(path),**self.csv_args(schema,True))
        return pl.read_csv(str(path),use_pyarrow=False,**self.csv_args(schema))

    def prepare(self,case):
        self.fact=None;self.dim=None
        if CASES[case][0] in ("filter_project","filter_topn","group_low","group_high","join","distinct"):
            self.fact=self.pl.read_parquet(str(self.root/"fact.parquet"),use_pyarrow=False)
            if CASES[case][0]=="join":self.dim=self.csv(self.root/"customers.csv",DIM)

    def frame_profile(self,f):
        return self.profile["LazyFrame" if isinstance(f,self.pl.LazyFrame) else "DataFrame"]

    def sort(self,f,cols,desc):
        return f.sort(cols,**{self.frame_profile(f)["sort"]:desc})

    def group(self,f,keys):
        return getattr(f,self.frame_profile(f)["group"])(keys)

    def gross(self):
        pl=self.pl
        return (pl.col("quantity").cast(pl.Int64)*pl.col("price_cents")).alias("gross_cents")

    def aggregates(self,units=False):
        pl=self.pl
        vals=[self.gross().sum().alias("gross_cents"),pl.col("order_id").count().alias("n")]
        if units:vals.append(pl.col("quantity").cast(pl.Int64).sum().alias("units"))
        return vals

    def run_native(self,task):
        pl=self.pl; f=self.fact
        if task=="read_csv":return self.csv(self.root/"fact.csv",FACT)
        if task=="read_parquet":return pl.read_parquet(str(self.root/"fact.parquet"),use_pyarrow=False)
        if task=="filter_project":return f.filter(pl.col("day")<37).select(["order_id","customer_id","price_cents"])
        if task=="filter_topn":
            f=f.filter(pl.col("status")=="paid").select([pl.col("order_id"),self.gross()])
            return self.sort(f,["gross_cents","order_id"],[True,False]).head(1000)
        if task in ("group_low","group_high"):
            key="channel" if task=="group_low" else "customer_id"
            return self.group(f.filter(pl.col("status")=="paid"),key).agg(self.aggregates())
        if task=="join":
            return f.join(self.dim,on="customer_id",how="inner").select(["order_id","customer_id","region","price_cents"])
        if task=="distinct":return f.select(["customer_id","product_id"]).unique()
        if task=="report":
            # Old scan_parquet accepts a glob (documented in 0.15.9 source).
            f=pl.scan_parquet(str(self.root/"shards"/"fact-*.parquet"))
            dim=self.csv(self.root/"customers.csv",DIM,lazy=True)
            f=f.filter((pl.col("status")=="paid")&(pl.col("day")>=90)&(pl.col("day")<180)).join(dim,on="customer_id",how="inner")
            return self.sort(self.group(f,["day","region","channel"]).agg(self.aggregates(True)),
                             REPORT_ORDER,REPORT_DESC).select(REPORT_COLUMNS).collect()
        raise ValueError(task)

    def run(self,case):
        task,schema,_=CASES[case]
        result=self.run_native(task)
        self.result_dtypes=[str(x) for x in result.dtypes]
        return canonical_table(result.to_arrow(),schema)

    def diagnostics(self):
        pl=self.pl
        # Old public helper was spelled threadpool_size, later thread_pool_size;
        # not required for a case, so unavailable remains null.
        size=getattr(pl,"thread_pool_size",None) or getattr(pl,"threadpool_size",None)
        return {"native_output_dtypes":self.result_dtypes,"native_input_dtypes":None if self.fact is None else [str(x) for x in self.fact.dtypes],
                "polars_thread_pool_size":size() if size else None,
                "route":"Polars native readers/operators; lazy report; to_arrow","api_profile":self.profile}

    def close(self):pass


def sql_string(value):
    return "'"+str(value).replace("'","''")+"'"


class DuckDBAdapter:
    def __init__(self,version,root,threads,scratch):
        import duckdb
        import pyarrow as pa
        self.duckdb=duckdb;self.version=version;self.root=root;self.con=duckdb.connect(":memory:")
        pa.set_cpu_count(threads);pa.set_io_thread_count(threads)
        self.con.execute("SET threads = "+str(int(threads)))
        # DuckDB 0.6.1 accepts bytes, but not IEC unit names such as GiB.
        # Use the exact same byte budget for every selected release.
        self.con.execute("SET memory_limit = "+sql_string(f"{DUCKDB_MEMORY_LIMIT_BYTES}B"))
        self.con.execute("SET temp_directory = "+sql_string(scratch/"spill"))
        self.fact=None

    def csv(self,path,schema):
        types={"int64":"BIGINT","int32":"INTEGER","string":"VARCHAR"}
        cols="{"+",".join(sql_string(k)+":"+sql_string(types[t]) for k,t in schema)+"}"
        return f"read_csv({sql_string(path)}, columns={cols}, header=true, delim=',', auto_detect=false)"

    def parquet(self,path):return "read_parquet("+sql_string(path)+")"

    def prepare(self,case):
        if CASES[case][0] in ("filter_project","filter_topn","group_low","group_high","join","distinct"):
            self.con.execute("CREATE TABLE fact AS SELECT * FROM "+self.parquet(self.root/"fact.parquet"))
            if CASES[case][0]=="join":
                self.con.execute("CREATE TABLE dimension AS SELECT * FROM "+self.csv(self.root/"customers.csv",DIM))
            self.fact=True

    def query(self,task):
        if task=="read_csv":return "SELECT * FROM "+self.csv(self.root/"fact.csv",FACT)
        if task=="read_parquet":return "SELECT * FROM "+self.parquet(self.root/"fact.parquet")
        if task=="filter_project":return "SELECT order_id,customer_id,price_cents FROM fact WHERE day<37"
        if task=="filter_topn":return "SELECT order_id,quantity*price_cents AS gross_cents FROM fact WHERE status='paid' ORDER BY gross_cents DESC,order_id ASC LIMIT 1000"
        if task in ("group_low","group_high"):
            key="channel" if task=="group_low" else "customer_id"
            return f"SELECT {key},SUM(quantity*price_cents) AS gross_cents,COUNT(*) AS n FROM fact WHERE status='paid' GROUP BY {key}"
        if task=="join":return "SELECT f.order_id,f.customer_id,d.region,f.price_cents FROM fact f JOIN dimension d ON f.customer_id=d.customer_id"
        if task=="distinct":return "SELECT DISTINCT customer_id,product_id FROM fact"
        if task=="report":
            return ("SELECT f.day,d.region,f.channel,SUM(f.quantity*f.price_cents) AS gross_cents,COUNT(*) AS n,SUM(f.quantity) AS units "
                    f"FROM {self.parquet(self.root/'shards'/'fact-*.parquet')} f "
                    f"JOIN {self.csv(self.root/'customers.csv',DIM)} d ON f.customer_id=d.customer_id "
                    "WHERE f.status='paid' AND f.day>=90 AND f.day<180 GROUP BY f.day,d.region,f.channel "
                    "ORDER BY f.day ASC,gross_cents DESC,d.region ASC,f.channel ASC")
        raise ValueError(task)

    def run(self,case):
        task,schema,_=CASES[case]
        query=self.query(task)
        # to_arrow_table is present on the relation in all three selected wheels.
        # The 0.6.1 fetch_arrow_table method exists on the connection, NOT the
        # relation. Use the shared relation export API for identical materialization.
        profile=PROFILES["duckdb"][self.version]
        rel=getattr(self.con,profile["query"])(query)
        result=rel.to_arrow_table()
        self.result_dtypes=[str(x.type) for x in result.schema]
        return canonical_table(result,schema)

    def diagnostics(self):
        return {"native_output_arrow_types":self.result_dtypes,"duckdb_engine_version":self.con.execute("SELECT version()").fetchone()[0],
                "route":"con."+PROFILES["duckdb"][self.version]["query"]+"/to_arrow_table",
                "memory_limit_bytes":DUCKDB_MEMORY_LIMIT_BYTES}

    def close(self):self.con.close()


def adapter(project,version,fixture,threads,scratch):
    ensure_version(project,version)
    return {"pandas":PandasAdapter,"polars":PolarsAdapter,"duckdb":DuckDBAdapter}[project](
        version,Path(fixture),threads,Path(scratch))
