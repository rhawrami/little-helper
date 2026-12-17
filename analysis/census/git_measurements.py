"""Measurement corrections shared by the frozen Git analyses."""

import polars as pl

from little_helper.classify.trailers import SVN_FOOTER, parse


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
