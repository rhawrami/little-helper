import json
import subprocess
from pathlib import Path

import polars as pl
import pytest

from little_helper import config, paths, store
from little_helper.collect import git as gitc
from little_helper.normalize import git as gitn
from little_helper.normalize import read_table


@pytest.fixture
def project(tiny_repo, monkeypatch):
    s = dict(config.study()["git"])
    s["reserve_free_gb"] = 0
    monkeypatch.setattr(gitc, "settings", lambda: s)
    repo = config.Repo(key="example.org/demo/tiny", clone_urls=["/nonexistent/first-url-fails", str(tiny_repo)],
                       size_mb=1)
    return config.Project(id="demo", name="Demo", regime="A", repos=[repo], collect={"git": True})


def test_collect_extracts_everything_and_deletes_clone(lh_env, project):
    rows = gitc.run([project], jobs=2, log=lambda m: None)
    assert [r["status"] for r in rows] == ["ok"], rows
    runs = gitc.successful_runs("example.org/demo/tiny")
    assert len(runs) == 1
    meta = json.loads((runs[0] / "meta.json").read_text())
    assert meta["commits"] == 6 and meta["extractor_version"] == gitc.EXTRACTOR_VERSION
    assert meta["clone_url"].endswith("src-repo")  # fell back past the failing URL
    assert not (paths.work_dir() / "git" / "example.org").exists()  # clone and empty parents removed

    commits = pl.read_parquet(runs[0] / "commits-*.parquet")
    by_subject = {m.split("\n")[0]: r for m, r in zip(commits["message"], commits.iter_rows(named=True))}
    assert by_subject["Drop old test"]["on_default"] and not by_subject["Drop old test"]["first_parent"]
    assert by_subject["Fix overflow in a"]["author_date"] == "2021-03-01T09:30:00-05:00"
    assert len(by_subject["Merge branch 'feature'"]["parents"]) == 2

    files = pl.read_parquet(runs[0] / "files-*.parquet")
    init = files.filter(pl.col("sha") == by_subject["Initial import"]["sha"])
    assert set(init["change"]) == {"A"}
    png = init.filter(pl.col("path") == "logo.png").row(0, named=True)
    assert png["added"] is None and png["deleted"] is None  # binary
    assert {"weird\tname.txt", "dócs/ñ.md"} <= set(files["path"])  # quoted and non-ASCII paths decoded
    fix = files.filter((pl.col("sha") == by_subject["Fix overflow in a"]["sha"]) & (pl.col("path") == "src/a.c"))
    assert fix.select("added", "deleted", "change").row(0) == (2, 1, "M")
    drop = files.filter(pl.col("sha") == by_subject["Drop old test"]["sha"]).row(0, named=True)
    assert drop["change"] == "D" and drop["path"] == "tests/test_a.py"
    assert files.filter(pl.col("sha") == by_subject["Merge branch 'feature'"]["sha"]).height == 0

    refs = pl.read_parquet(runs[0] / "refs.parquet")
    v10 = refs.filter(pl.col("ref") == "refs/tags/v1.0").row(0, named=True)
    assert v10["object_type"] == "tag" and v10["peeled"] == by_subject["Fix overflow in a"]["sha"]

    trees = pl.read_parquet(runs[0] / "trees.parquet")
    assert {"2020-01-01", "2021-01-01", "2022-01-01", "2023-01-01", "head"} <= set(trees["snapshot"])
    assert trees.filter(pl.col("snapshot") == "2020-01-01")["path"].to_list().count("CONTRIBUTING.md") == 1

    pol = pl.read_parquet(runs[0] / "policy_files.parquet")
    assert set(pol["path"]) == {"CONTRIBUTING.md", "AGENTS.md"}
    assert pol.filter(pl.col("path") == "CONTRIBUTING.md").height == 2  # two versions
    assert any("must be disclosed" in c for c in pol["content"])

    entries = [json.loads(line) for f in paths.manifest_dir().glob("git/*.jsonl") for line in f.read_text().splitlines()]
    assert {e["file"].split("/")[-1] for e in entries} >= {"meta.json", "refs.parquet", "commits-00000.parquet"}
    for e in entries:
        assert store.sha256_file(paths.resolve_data_file(e["file"])) == e["sha256"]

    again = gitc.run([project], log=lambda m: None)
    assert again[0]["status"].startswith("skipped")


def test_normalize_git_tables(lh_env, project):
    gitc.run([project], log=lambda m: None)
    res = gitn.normalize_project(project)
    assert res["commits"] == 6
    c = read_table("commits", "demo")
    fix = c.filter(pl.col("subject") == "Fix overflow in a").row(0, named=True)
    assert str(fix["author_time"]) == "2021-03-01 14:30:00+00:00" and fix["author_tz"] == -300
    assert c.filter(pl.col("subject") == "Drop old test")["author_is_bot"].item()
    t = read_table("trailers", "demo")
    assert set(t["key"]) == {"signed-off-by", "assisted-by", "co-authored-by"}
    m = read_table("ai_markers", "demo")
    assert {"trailer_assisted_by", "trailer_coauthor_ai"} <= set(m["marker"])
    f = read_table("commit_files", "demo")
    flags = {r["path"]: r for r in f.iter_rows(named=True)}
    assert flags["tests/test_a.py"]["is_test"] and flags["CONTRIBUTING.md"]["is_docs"]
    assert flags["src/a.c"]["top_dir"] == "src" and flags["src/a.c"]["ext"] == "c"
    refs = read_table("refs", "demo")
    assert set(refs.filter(pl.col("kind") == "tag")["name"]) == {"v0.9", "v1.0"}
    pol = read_table("policy_files", "demo")
    assert pol["committer_time"].null_count() == 0


def test_policy_file_batches_keep_truncation_and_normalize(lh_env, project, monkeypatch):
    monkeypatch.setattr(gitc, "BATCH_POLICY_VERSIONS", 1)
    settings = gitc.settings()
    monkeypatch.setattr(gitc, "settings", lambda: {**settings, "policy_files": {**settings["policy_files"],
                                                                             "max_bytes": 8}})
    rows = gitc.run([project], jobs=1, log=lambda m: None)
    assert rows[0]["status"] == "ok"
    run, = gitc.successful_runs(project.repos[0].key)
    raw = pl.read_parquet(run / "policy_files.parquet")
    assert raw.height == 3
    assert raw["truncated"].all()
    assert raw["content"].str.len_bytes().to_list() == [8, 8, 8]
    assert gitn.normalize_project(project)["policy_files"] == raw.height
    canonical = read_table("policy_files", project.id)
    assert canonical.select(raw.columns).equals(raw)
    assert canonical["committer_time"].null_count() == 0


def test_normalize_writes_each_table_before_reading_the_next_big_one(lh_env, project, monkeypatch):
    # A big repo's tables do not fit in memory together (WebKit), so each must be written and
    # dropped before the next one is read.
    gitc.run([project], log=lambda m: None)
    events = []
    read, write, list_files = gitn._read, gitn.write_partition, gitn.objects.list_files
    monkeypatch.setattr(gitn, "_read", lambda run, pattern: (events.append(("read", pattern)), read(run, pattern))[1])
    monkeypatch.setattr(gitn.objects, "list_files",
                        lambda run, pattern: (events.append(("list", pattern)), list_files(run, pattern))[1])
    monkeypatch.setattr(gitn, "write_partition",
                        lambda name, pid, df, **opts: (events.append(("write", name)), write(name, pid, df, **opts))[1])
    res = gitn.normalize_project(project)
    assert events.index(("write", "commits")) < events.index(("read", "files-*.parquet"))
    assert events.index(("write", "commit_files")) < events.index(("read", "trees.parquet"))
    assert events.index(("write", "trees")) < events.index(("list", "policy_files.parquet"))
    assert res["commits"] == 6 and res["commit_files"] > 0 and res["trees"] > 0 and res["policy_files"] == 3


def test_snapshot_dates():
    from datetime import datetime, timezone
    now = datetime(2024, 5, 1, tzinfo=timezone.utc)
    assert gitc.snapshot_dates("2022-06-30T00:00:00+00:00", "yearly", now) == ["2023-01-01T00:00:00Z", "2024-01-01T00:00:00Z"]
    assert gitc.snapshot_dates("2023-11-30T00:00:00+00:00", "quarterly", now) == ["2024-01-01T00:00:00Z", "2024-04-01T00:00:00Z"]
    assert gitc.snapshot_dates(None, "yearly") == []


def test_policy_regex_matches_expected_paths():
    rx = gitc.policy_regex(["Documentation/process/coding-assistants.rst"])
    hits = ["AGENTS.md", "pkg/sub/AGENTS.md", ".github/copilot-instructions.md", "CONTRIBUTING.rst",
            ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md", ".cursor/rules/style.mdc", "doc/ai-policy.md",
            "Documentation/process/coding-assistants.rst", "CLAUDE.md"]
    misses = ["src/contributing.c", "third_party/x/CONTRIBUTING.md", "README.md", "src/agents.py"]
    assert all(rx.search(p) for p in hits), [p for p in hits if not rx.search(p)]
    assert not any(rx.search(p) for p in misses), [p for p in misses if rx.search(p)]


def test_repos_over_the_size_limit_are_deferred_not_collected(lh_env, project, monkeypatch):
    s = {**gitc.settings(), "defer_over_mb": 100}
    monkeypatch.setattr(gitc, "settings", lambda: s)
    big = config.Repo(key="example.org/demo/huge", clone_urls=["/nonexistent"], size_mb=5000)
    unknown = config.Repo(key="example.org/demo/tiny", clone_urls=project.repos[0].clone_urls, size_mb=None)
    p = config.Project(id="demo", name="Demo", regime="A", repos=[big, unknown], collect={"git": True})
    rows = {r["repo"]: r["status"] for r in gitc.run([p], log=lambda m: None)}
    assert rows == {"example.org/demo/huge": "deferred (clone over 100 MB)",
                    "example.org/demo/tiny": "ok"}  # an unknown size is not deferred


def _commit(repo: Path, message: str, n_files: int = 1):
    import subprocess
    for i in range(n_files):
        (repo / f"f{i}.txt").write_text(message[:20] + str(i))
    env = {"GIT_AUTHOR_NAME": "A", "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "A", "GIT_COMMITTER_EMAIL": "a@x"}
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env={**gitc._git_env(), **env})
    (repo / ".msg").write_bytes(message.encode())
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-F", str(repo / ".msg")], check=True,
                   env={**gitc._git_env(), **env})


def test_a_record_separator_inside_a_commit_message_does_not_split_the_commit(tiny_repo, tmp_path):
    msg = "Update URL\n\nRoot URL responds with: mysql://\ufffd\x1e:@localhost failed for user '\x1e'"
    _commit(tiny_repo, msg)
    facts = gitc.extract(tiny_repo / ".git", tmp_path / "out", gitc.policy_regex())
    commits = pl.read_parquet(tmp_path / "out" / "commits-*.parquet")
    assert facts["commits"] == commits.height  # extract also checks this against rev-list
    assert msg + "\n" in commits["message"].to_list()


def test_parts_are_cut_by_file_rows_as_well_as_commits(tiny_repo, tmp_path, monkeypatch):
    whole = gitc.extract(tiny_repo / ".git", tmp_path / "whole", gitc.policy_regex())
    monkeypatch.setattr(gitc, "BATCH_FILE_ROWS", 2)
    split = gitc.extract(tiny_repo / ".git", tmp_path / "split", gitc.policy_regex())
    assert whole["parts"] == 1 and split["parts"] > 1
    for t in ("commits", "files"):
        a = pl.read_parquet(tmp_path / "whole" / f"{t}-*.parquet").sort(pl.all())
        b = pl.read_parquet(tmp_path / "split" / f"{t}-*.parquet").sort(pl.all())
        assert a.equals(b), t


def test_unfinished_output_of_killed_runs_is_cleared(lh_env, project):
    key = project.repos[0].key
    stale = [paths.raw_dir(gitc.SOURCE, key, f"2026010{i}T000000Z.partial") for i in (1, 2)]
    for d in stale:
        d.mkdir(parents=True)
        (d / "commits-00000.parquet").write_bytes(b"left by a run killed mid-extraction")
    rows = gitc.run([project], log=lambda m: None)
    assert rows[0]["status"] == "ok"
    assert not any(d.exists() for d in stale)
    assert len(gitc.successful_runs(key)) == 1


def test_works_when_bare_repos_must_be_explicit(lh_env, project, monkeypatch):
    # The Claude desktop terminal sets this; `git -C <bare repo>` then fails.
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'safe.bareRepository=explicit'")
    rows = gitc.run([project], log=lambda m: None)
    assert rows[0]["status"] == "ok", rows


def test_clone_is_kept_after_extraction_failure_and_reused(lh_env, project, monkeypatch):
    real = gitc.extract

    def boom(*a, **k):
        raise gitc.GitError("simulated extractor bug")

    monkeypatch.setattr(gitc, "extract", boom)
    rows = gitc.run([project], log=lambda m: None)
    assert rows[0]["status"] == "failed"
    clone = paths.work_dir() / "git" / "example.org/demo/tiny.git"
    assert (clone / gitc.CLONE_MARKER).exists()

    monkeypatch.setattr(gitc, "extract", real)
    logs = []
    monkeypatch.setattr(gitc, "_clone", lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-downloaded")))
    rows = gitc.run([project], log=logs.append)
    assert rows[0]["status"] == "ok" and any("reusing" in m for m in logs)
    assert not clone.exists()  # deleted once extraction succeeded


def test_clone_retries_network_errors_but_not_interrupts(tmp_path, monkeypatch):
    import subprocess as sp
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if len(calls) == 1:
            return sp.CompletedProcess(cmd, 128, b"", b"fatal: unable to access: Could not resolve host: github.com")
        Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
        return sp.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(gitc.subprocess, "run", fake_run)
    monkeypatch.setattr(gitc._STOP, "wait", lambda t: False)  # no real sleeping
    dest = tmp_path / "r.git"
    assert gitc._clone(["https://example.org/r.git"], dest, log=lambda m: None) == "https://example.org/r.git"
    assert len(calls) == 2 and (dest / gitc.CLONE_MARKER).exists()

    calls.clear()
    monkeypatch.setattr(gitc.subprocess, "run", lambda cmd, **kw: sp.CompletedProcess(cmd, -2, b"", b"early EOF"))
    with pytest.raises(gitc.GitError, match="interrupted"):
        gitc._clone(["https://example.org/r.git"], tmp_path / "s.git", log=lambda m: None)


def test_refresh_re_extracts_only_repos_cloned_before_the_freeze(lh_env, project, monkeypatch):
    from datetime import datetime, timezone
    assert gitc.run([project], log=lambda m: None)[0]["status"] == "ok"
    cloned = gitc.cloned_at("example.org/demo/tiny")
    never = config.Repo(key="example.org/demo/never", clone_urls=["/nonexistent"], size_mb=1)
    p = config.Project(id="demo", name="Demo", regime="A", repos=[project.repos[0], never], collect={"git": True})

    # Cloned after the freeze: nothing to do; a repo never extracted is left alone.
    rows = {r["repo"]: r["status"] for r in gitc.run([p], refresh_before=datetime(2020, 1, 1, tzinfo=timezone.utc),
                                                     log=lambda m: None)}
    assert rows == {"example.org/demo/tiny": "skipped (cloned after the freeze)",
                    "example.org/demo/never": "skipped (never extracted)"}

    # Cloned before the freeze: re-extracted, and the new extract is the one the normalizer uses.
    import time
    time.sleep(1.1)  # run ids and clone times have one-second resolution
    later = datetime(2100, 1, 1, tzinfo=timezone.utc)
    rows = {r["repo"]: r["status"] for r in gitc.run([p], refresh_before=later, log=lambda m: None)}
    assert rows["example.org/demo/tiny"] == "ok"
    assert len(gitc.successful_runs("example.org/demo/tiny")) == 2
    assert gitc.cloned_at("example.org/demo/tiny") > cloned


def test_a_submodule_in_a_policy_directory_is_skipped(tiny_repo, tmp_path):
    """vercel/next.js committed worktrees under .claude/ as submodules, which have no content to read."""
    def g(*args):
        return subprocess.run(["git", *args], cwd=tiny_repo, check=True, capture_output=True, text=True).stdout.strip()

    (tiny_repo / ".claude").mkdir()
    (tiny_repo / ".claude" / "a.md").write_text("before\n")
    (tiny_repo / ".claude" / "z.md").write_text("after\n")
    g("add", ".claude")
    g("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},.claude/worktrees/demo")  # not in this repository
    g("-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-q", "-m", "Add a worktree by mistake")
    gitc.extract(tiny_repo / ".git", tmp_path / "out", gitc.policy_regex())
    pol = pl.read_parquet(tmp_path / "out" / "policy_files.parquet").filter(pl.col("path").str.starts_with(".claude/"))
    assert dict(pol.select("path", "content").iter_rows()) == {".claude/a.md": "before\n", ".claude/z.md": "after\n"}
