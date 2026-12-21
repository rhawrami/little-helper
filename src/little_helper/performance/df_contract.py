"""Frozen dataframe logical schemas and canonical output hashing.

This module stays CPython 3.11-compatible and imports no target libraries.
"""
from __future__ import annotations

import hashlib
import json
import struct

I64, I32, STR = "int64", "int32", "string"
FACT = (("order_id",I64),("customer_id",I64),("product_id",I64),("day",I32),
        ("quantity",I32),("price_cents",I64),("status",STR),("channel",STR),("promo",I32),("sequence",I64))
DIM = (("customer_id",I64),("region",STR),("segment",STR))
FILTER = (("order_id",I64),("customer_id",I64),("price_cents",I64))
TOP = (("order_id",I64),("gross_cents",I64))
GROUP_LOW = (("channel",STR),("gross_cents",I64),("n",I64))
GROUP_HIGH = (("customer_id",I64),("gross_cents",I64),("n",I64))
JOIN = (("order_id",I64),("customer_id",I64),("region",STR),("price_cents",I64))
DISTINCT = (("customer_id",I64),("product_id",I64))
REPORT = (("day",I32),("region",STR),("channel",STR),("gross_cents",I64),("n",I64),("units",I64))
CASES = {
    "csv-read-warm":("read_csv",FACT,True), "csv-read-cold":("read_csv",FACT,True),
    "parquet-read-warm":("read_parquet",FACT,True),"parquet-read-cold":("read_parquet",FACT,True),
    "filter-project":("filter_project",FILTER,True),"filter-topn":("filter_topn",TOP,True),
    "group-low":("group_low",GROUP_LOW,False),"group-high":("group_high",GROUP_HIGH,False),
    "join-dimension":("join",JOIN,False),"distinct-pairs":("distinct",DISTINCT,False),
    "sales-report-warm":("report",REPORT,True),"sales-report-cold":("report",REPORT,True)
}


def names(schema):
    return [name for name,_ in schema]


def arrow_schema(schema):
    import pyarrow as pa
    types={I64:pa.int64(),I32:pa.int32(),STR:pa.string()}
    return pa.schema([(n,types[t]) for n,t in schema])


def canonical_table(table, schema):
    """Timed materialization boundary: exact names, order and logical types."""
    import pyarrow as pa
    if not isinstance(table,pa.Table):
        raise TypeError("operation did not produce a materialized Arrow Table")
    if table.column_names != names(schema):
        raise ValueError(f"unexpected column order {table.column_names}; expected {names(schema)}")
    target=arrow_schema(schema)
    if table.schema != target:
        table=table.cast(target,safe=True)
    return table.replace_schema_metadata(None)


def row_digest(rows,schema):
    """SHA256 of exact schema, typed rows and row count, no delimiters ambiguity."""
    h=hashlib.sha256()
    h.update(b"little-helper-dataframe-canonical-v1\0")
    h.update(json.dumps(schema,separators=(",",":")).encode()+b"\0")
    n=0
    for row in rows:
        if len(row)!=len(schema):raise ValueError("row length mismatch")
        buf=bytearray()
        for value,(_,typ) in zip(row,schema):
            if typ==STR:
                if not isinstance(value,str):raise ValueError("expected non-null string")
                data=value.encode("utf8")
                buf.extend(struct.pack("<I",len(data)));buf.extend(data)
            else:
                if type(value) is not int:raise ValueError("expected non-null integer")
                buf.extend(struct.pack("<q" if typ==I64 else "<i",value))
        h.update(buf);n+=1
    h.update(struct.pack("<Q",n))
    return {"rows":n,"sha256":h.hexdigest()}


def validate_table(table,case):
    """Outside timed region: canonical lexicographic sorting of unordered results."""
    import pyarrow.compute as pc
    _,schema,ordered=CASES[case]
    if table.schema != arrow_schema(schema):
        raise ValueError("noncanonical result schema")
    if any(c.null_count for c in table.columns):
        raise ValueError("unexpected null in core result")
    if not ordered and table.num_rows:
        table=pc.take(table,pc.sort_indices(table,sort_keys=[(n,"ascending") for n in names(schema)]))
    def rows():
        for batch in table.to_batches(max_chunksize=65536):
            yield from zip(*(c.to_pylist() for c in batch.columns))
    return row_digest(rows(),schema)
