"""Measurement corrections shared by the frozen Git analyses."""

import subprocess
import re
import polars as pl

from little_helper.classify.trailers import SVN_FOOTER, parse

ADDR = re.compile(r"(.*?)\s*<([^<>]+)>")
VALID_NAME = re.compile(r"[^<>\r\n\x00]+")


def aliases(pairs, mailmap=None):
    """Group exact normalized emails and name aliases within a single project."""
    parent = list(range(len(pairs)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    mapped = {}
    if mailmap:
        valid = [(n, e) for n,e in pairs if VALID_NAME.fullmatch(n or " ") and VALID_NAME.fullmatch(e)]
        request = "".join(f"{n or ''} <{e}>\n" for n,e in valid)
        result = subprocess.run(["git","-c",f"mailmap.file={mailmap.resolve()}","check-mailmap","--stdin"],
                                input=request,capture_output=True,text=True,check=True)
        for pair, line in zip(valid,result.stdout.splitlines(),strict=True):
            match = ADDR.fullmatch(line)
            if match:
                mapped[pair] = match.groups()
    index = {}
    for i,(name,email) in enumerate(pairs):
        canonical_name, canonical_email = mapped.get((name,email),(name,email))
        for key in [("email",email),("email",canonical_email),("name",name),("name",canonical_name)]:
            kind,value = key
            value = " ".join((value or "").casefold().split())
            if not value or (kind == "name" and not mailmap and len(value.split()) < 2):
                continue
            previous = index.setdefault((kind,value), i)
            parent[root(i)] = root(previous)
    return [root(i) for i in range(len(pairs))]


def assisted_trailers(read, start, at):
    rows = read("trailers", ["sha", "key", "value"], pl.col("key").is_in(["assisted-by", "git-svn-id"]))
    if rows.is_empty():
        return pl.DataFrame(schema={"sha": pl.String, "value": pl.String})
    assisted = rows.filter(pl.col("key") == "assisted-by").select("sha", "value")
    if "git-svn-id" not in rows["key"].unique():
        return assisted
    recovered = recovered_svn_assistance(read, start, at)
    if recovered.is_empty():
        return assisted
    return pl.concat([assisted, recovered]).unique()


def recovered_svn_assistance(read, start, at):
    # Older canonical extracts indexed the SVN footer instead of the preceding block.
    clock = pl.coalesce("committer_time", "author_time")
    message = pl.col("message").str.replace_all("\r\n", "\n").str.strip_chars_end()
    archived = read("commits", ["sha", "message"], (
        pl.col("on_default") & clock.is_between(start, at, closed="left") &
        message.str.contains(SVN_FOOTER) & message.str.contains(r"(?im)^assisted-by:")
    ))
    recovered = [(sha, value) for sha, text in archived.iter_rows()
                 for key, value in parse(text) if key == "assisted-by"]
    return pl.DataFrame(recovered, schema={"sha": pl.String, "value": pl.String}, orient="row").unique()


def submodule_only_ids(read, pid):
    """Recognize Boost superproject pointer updates independently of the author name."""
    if pid != "boost":
        return pl.DataFrame(schema={"sha": pl.String})
    links = read("trees", ["path"], pl.col("type") == "commit")
    if links.is_empty():
        raise ValueError("Boost requires observed submodule paths from tree snapshots")
    files = read("commit_files", ["sha", "path"])
    return (files.group_by("sha").agg(pl.col("path").is_in(links["path"].unique().to_list()).all().alias("pointer_only"))
            .filter(pl.col("pointer_only")).select("sha"))
