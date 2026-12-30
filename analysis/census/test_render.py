import json
import re

import polars as pl

import render


def test_reports_share_one_file_and_store_common_tables_once(tmp_path, monkeypatch):
    for name in ("d3-7.9.0.min.js", "plot-0.6.19.min.js"):
        (tmp_path / name).write_text("// library")
    shared = render.compact(pl.DataFrame({"project": ["curl"]}))
    monkeypatch.setattr(render, "report_tables",
                        lambda report, data: {"projects": shared, "own": render.compact(pl.DataFrame({"r": [report]}))})
    monkeypatch.setattr("sys.argv", ["render.py", str(tmp_path)])
    render.main()
    html = (tmp_path / "census.html").read_text()
    catalog = json.loads(re.search(r'id="catalog"[^>]*>(.*?)</script>', html)[1])
    combined = [name for name in render.REPORTS if name != "methodology"]  # only the complete page has it
    assert list(catalog["reports"]) == combined
    assert len({tables["projects"] for tables in catalog["reports"].values()}) == 1
    assert html.count('type="text/plain" id="code-') == 5
    assert len(re.findall(r'<script id="table-', html)) == 6
    assert not re.search(r"<!--(REPORT|SECTION|DATA|LIBRARIES)", html)
    for report, (_, sections) in ((name, render.REPORTS[name]) for name in combined):
        body = re.search(rf'<template id="report-{report}".*?</template>', html, re.S)[0]
        for key, _ in sections:
            assert f'id="{key}"' in body, (report, key)


def test_supplement_edition_changes_only_what_it_should():
    facts = {"projects": 563, "ready": 368, "planned": 507, "waiting": 139, "pr_projects": 368, "issue_projects": 351,
             "taken": "December 22, 2026"}
    for report in render.SUPPLEMENT_REPORTS:
        source = (render.TEMPLATES / f"{report}.html").read_text()
        text = render.supplement_edition(report, source, facts)
        assert "368 of 507" in text and "In progress" in text
        assert "1,179 projects" not in text and "Full census" not in text and ".parquet" not in text
        for key, _ in render.REPORTS[report][1]:
            assert f'id="{key}"' in text, (report, key)
        done = render.supplement_edition(report, source, {**facts, "waiting": 0})
        assert "In progress" not in done
        if report != "pr-shape":  # the group filter exists, is applied, and starts on the main groups
            assert '<select id="panel">' in text and '["panel",' in text
            assert text.index('$("panel").value="Main groups"') < text.index("ReportUI.bindView(")
        else:
            assert text.count("<section") == source.count("<section")
    assert "release-chart" not in render.supplement_edition("census", (render.TEMPLATES / "census.html").read_text(), facts).split("<script>")[0]


def test_model_releases_follow_the_stated_rule():
    releases = pl.read_csv(render.RELEASES, try_parse_dates=True)
    assert releases["date"].is_sorted() and releases["model"].is_unique().all()
    assert set(releases["company"]) == {"OpenAI", "Anthropic", "Google", "xAI", "DeepSeek", "Moonshot", "Z.ai"}
    for (weights,), tier in releases.group_by("weights"):
        assert tier.filter("frontier")["eci"].is_sorted(), weights  # every frontier model set a new high
        for (company,), own in tier.group_by("company", maintain_order=True):
            assert own["eci"].is_sorted(), (weights, company)  # a company view lists only its best so far


def test_every_release_company_has_a_logo():
    logos = json.loads(render.LOGOS.read_text())
    assert set(pl.read_csv(render.RELEASES)["company"]) == set(logos["paths"])
    assert all(re.fullmatch(r"[A-Za-z0-9 .,\-]+", path) for path in logos["paths"].values())
