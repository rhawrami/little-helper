"""Tiny fixture/contract tests only; never time or install target libraries."""
from pathlib import Path
import importlib
import json

import pytest

from little_helper.performance import serialization_cases as cases
from little_helper.performance.serialization_plan import PROJECTS, build, candidate_environments

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = json.loads((ROOT / "config/benchmarks/serialization-pilot/protocol-draft.json").read_text())


def file(v, when, py="cp311", yanked=False, requires_python=">=3.10"):
    return {"filename": f"demo-{v}-{py}-{py}-manylinux_2_17_x86_64.whl",
            "upload_time_iso_8601": when, "requires_python": requires_python,
            "yanked": yanked, "url": "https://example.invalid/wheel",
            "digests": {"sha256": "0" * 64}, "size": 1}


def test_calendar_selects_latest_before_compatibility():
    metadata = {p: {
        "1.0": [file("1.0", "2022-11-01T00:00:00Z")],
        "2.0": [file("2.0", "2024-12-01T00:00:00Z", "cp313")],
        "3.0rc1": [file("3.0rc1", "2024-12-02T00:00:00Z")],
        "4.0": [file("4.0", "2024-12-03T00:00:00Z", yanked=True)],
    } for p in PROJECTS}
    rows = build(metadata)
    assert len(rows) == 50 * 4 * 2
    assert rows[0]["cutoff_exclusive_utc"] == "2022-11-16T00:00:00+00:00"
    assert rows[-1]["cutoff_exclusive_utc"] == "2026-12-16T12:00:00+00:00"
    late = [r for r in rows if r["cutoff_exclusive_utc"].startswith("2024-12")]
    assert {r["version"] for r in late} == {"2.0"}
    assert all(r["status"] == ("wheel_candidate" if r["python"] == "3.13.0" else "target_wheel_unavailable") for r in late)
    groups = candidate_environments(rows)
    assert len(groups) == 8
    assert sum(len(g["cutoffs"]) for g in groups) == 200


@pytest.fixture
def fixture(tmp_path):
    path = tmp_path / "fixtures"
    cases.write_fixture(path, PROTOCOL["scales"]["tiny"], PROTOCOL["fixture_seed"])
    return path


def test_fixture_is_reproducible(fixture, tmp_path):
    second = tmp_path / "second"
    manifest = cases.write_fixture(second, PROTOCOL["scales"]["tiny"], PROTOCOL["fixture_seed"])
    assert manifest == json.loads((fixture / "manifest.json").read_text())
    for filename in cases.FILES.values():
        assert (fixture / filename).read_bytes() == (second / filename).read_bytes()
    assert b"\xc3" in (fixture / "requests.ndjson").read_bytes()


@pytest.mark.parametrize("case", PROTOCOL["cases"], ids=lambda c: c["id"])
def test_untimed_stdlib_control(fixture, case):
    call, verify, meta = cases.prepare_case("stdlib-json", case, fixture)
    output = call()
    report = verify(output)
    expected_count = meta["documents"] if case["task"] != "filter_ndjson" else meta["documents"] // 4
    assert report["output_documents"] == expected_count
    if "output_bytes" in report:
        assert report["output_bytes"] > 0


def test_hash_mismatch(fixture):
    path = fixture / "catalog.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="hash mismatch"):
        cases.load_fixture(fixture, "catalog")


@pytest.mark.parametrize("payload", [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1e999}', b'"\xff"'])
def test_independent_parser_rejects_bad_wire(payload):
    with pytest.raises(ValueError):
        cases.strict_loads(payload)


def test_semantic_validation():
    cases.assert_wire(b'{"b":"a b","a":1.25}', {"a": 1.25, "b": "a b"})
    with pytest.raises(ValueError):
        cases.assert_wire(b'{"a": true}', {"a": True})
    with pytest.raises(ValueError):
        cases.assert_wire(b'{"a":1}', {"a": True})
    with pytest.raises(ValueError):
        cases.assert_wire(b'{"a":1}', {"a": 1.0})
    with pytest.raises(ValueError):
        cases.verify_ndjson(b'{"a":1}\r\n', [{"a": 1}])


@pytest.mark.parametrize("name,module_name", [("ujson", "ujson"), ("python-rapidjson", "rapidjson")])
def test_adapter_normalizes_str_to_bytes(monkeypatch, name, module_name):
    class Fake:
        @staticmethod
        def dumps(value, **kwargs):
            assert kwargs["ensure_ascii"] is False
            if name == "ujson":
                assert kwargs["escape_forward_slashes"] is False
            else:
                assert kwargs["allow_nan"] is False
            return cases.wire(value).decode("utf-8")

        @staticmethod
        def loads(raw, **kwargs):
            assert type(raw) is bytes
            return cases.strict_loads(raw)
    def module(actual):
        assert actual == module_name
        return Fake()
    monkeypatch.setattr(importlib, "import_module", module)
    encode, decode = cases.codec(name)
    assert encode({"x": "café"}) == b'{"x":"caf\xc3\xa9"}'
    assert decode(b'{"x":1}') == {"x": 1}


def test_validation_manifest_is_not_timing_authorization(fixture):
    import platform
    from little_helper.performance.serialization_validate import validate
    protocol = ROOT / "config/benchmarks/serialization-pilot/protocol-draft.json"
    report = validate(protocol, fixture, "stdlib-json", platform.python_version())
    assert report["status"] == "contract_checks_only_not_timing_authorization"
    assert len(report["cases"]) == len(PROTOCOL["cases"])
    assert all(r["status"] == "valid" for r in report["cases"])
    with pytest.raises(ValueError, match="version mismatch"):
        validate(protocol, fixture, "stdlib-json", "0.0.0")


def test_encode_mutation_cannot_hide_in_reference(monkeypatch, fixture):
    def mutate(obj):
        obj["id"] = -1
        return cases.wire(obj)
    monkeypatch.setattr(cases, "codec", lambda project: (mutate, cases.strict_loads))
    call, verify, _ = cases.prepare_case("stdlib-json", PROTOCOL["cases"][0], fixture)
    with pytest.raises(ValueError, match="value mismatch"):
        verify(call())
