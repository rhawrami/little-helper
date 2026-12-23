"""Draft JSON fixture and workload contracts; no timing entry point.

Only the selected target library is imported lazily. The stdlib parser is a
separate correctness oracle; it is also available as a same-Python control.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import json
import math
import random
from pathlib import Path

PROJECTS = ("orjson", "ujson", "python-rapidjson", "msgspec")
FILES = {
    "requests": "requests.ndjson",
    "catalog": "catalog.json",
    "telemetry": "telemetry.json",
    "events": "events.ndjson",
}
SIZES = ("requests", "catalog_rows", "telemetry_rows", "events")


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"non-finite JSON constant: {value}")


def strict_loads(raw):
    if type(raw) is not bytes:
        raise TypeError("expected a UTF-8 byte payload")
    def finite_float(value):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError("non-finite parsed float")
        return result
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs,
                      parse_constant=invalid_constant, parse_float=finite_float)


def assert_equal(actual, expected, path="$"):
    """Do not let Python's bool==int and int==float hide type drift."""
    if type(actual) is not type(expected):
        raise ValueError(f"type mismatch at {path}: {type(actual).__name__} vs {type(expected).__name__}")
    if type(expected) is dict:
        if actual.keys() != expected.keys():
            raise ValueError(f"key mismatch at {path}")
        for key, value in expected.items():
            assert_equal(actual[key], value, f"{path}.{key}")
    elif type(expected) is list:
        if len(actual) != len(expected):
            raise ValueError(f"length mismatch at {path}")
        for index, value in enumerate(expected):
            assert_equal(actual[index], value, f"{path}[{index}]")
    elif type(expected) is float:
        if not math.isfinite(actual) or actual != expected:
            raise ValueError(f"numeric mismatch at {path}")
    elif actual != expected:
        raise ValueError(f"value mismatch at {path}")


def compact(raw):
    """No whitespace outside strings (different valid numeric spelling allowed)."""
    inside = escaped = False
    for byte in raw:
        if inside:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                inside = False
        elif byte == 34:
            inside = True
        elif byte in (9, 10, 13, 32):
            return False
    return not inside


def assert_wire(actual, expected):
    if type(actual) is not bytes or not compact(actual):
        raise ValueError("expected compact bytes")
    assert_equal(strict_loads(actual), expected)


def count_sizes(scale):
    counts = {key: scale[key] for key in SIZES}
    if any(type(n) is not int or n < 1 for n in counts.values()):
        raise ValueError("invalid fixture counts")
    return counts


def records(profile, count, seed):
    """Seeded, heterogeneous synthetic records modeled on common API objects."""
    rng = random.Random(seed)
    labels = ("café", "東京", "München", "مرحبا", "São Paulo", "naïve", "📦", "plain")
    for i in range(count):
        label = labels[rng.randrange(len(labels))]
        ident = rng.randrange(1, 1 << 40)
        if profile == "requests":
            yield {"id": ident, "request": {"method": ["GET", "POST", "PATCH"][i % 3],
                       "path": f"/v1/items/{i}", "query": {"q": label, "page": i % 20}},
                   "user": {"name": label, "roles": ["reader", "editor"] if i % 7 == 0 else ["reader"]},
                   "body": {"tags": [label, "a/b", 'a"b', "line\nbreak"], "count": i % 19,
                            "enabled": bool(i % 2), "amount": rng.randrange(-1000, 1001) / 8},
                   "trace": None if i % 4 else f"trace-{ident}"}
        elif profile == "catalog":
            yield {"id": ident, "name": f"{label} item {i}", "sku": f"SKU-{i:08d}",
                   "price": rng.randrange(1, 100000) / 8, "quantity": rng.randrange(1000),
                   "available": bool(i % 4), "description": f"{label} / assorted products",
                   "variants": [{"size": size, "stock": rng.randrange(150)} for size in ("S", "M", "L")],
                   "link": f"https://example.invalid/items/{i}", "discount": None if i % 5 else 0.125}
        elif profile == "telemetry":
            yield [1700000000000 + i * 1000, ident, rng.randrange(-10000, 10001) / 8,
                   rng.randrange(10**6), bool(i % 3), None if i % 11 else -0.25]
        elif profile == "events":
            yield {"time": 1700000000000 + i * 1000, "id": ident,
                   "kind": ("purchase", "view", "click", "error")[i % 4],
                   "value": rng.randrange(10000) / 8,
                   "context": {"region": label, "session": f"s-{i % 128}", "ok": i % 4 != 3}}
        else:
            raise ValueError(profile)


def write_fixture(path, scale, seed):
    """Stream generated files; hashes cover the exact delivered bytes."""
    path = Path(path)
    counts = count_sizes(scale)
    path.mkdir(parents=True, exist_ok=False)
    entries = {}
    definitions = (("requests", counts["requests"], True), ("catalog", counts["catalog_rows"], False),
                   ("telemetry", counts["telemetry_rows"], False), ("events", counts["events"], True))
    for offset, (profile, count, ndjson) in enumerate(definitions):
        digest = hashlib.sha256()
        size = 0
        with (path / FILES[profile]).open("xb") as file:
            def emit(chunk):
                nonlocal size
                file.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            if not ndjson:
                emit(b'{"items":[' if profile == "catalog" else b'{"samples":[')
            for i, value in enumerate(records(profile, count, seed + offset)):
                if not ndjson and i:
                    emit(b",")
                emit(wire(value))
                if ndjson:
                    emit(b"\n")
            if not ndjson:
                emit(b"]}")
        entries[profile] = {"file": FILES[profile], "sha256": digest.hexdigest(), "bytes": size,
                            "documents": count if ndjson else 1, "records": count}
    manifest = {"schema": 1, "seed": seed, "scale": counts, "files": entries}
    (path / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def load_fixture(path, profile):
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text())
    if manifest["schema"] != 1 or set(manifest["files"]) != set(FILES):
        raise ValueError("unsupported fixture structure")
    meta = manifest["files"][profile]
    if meta["file"] != FILES[profile]:
        raise ValueError("fixture filename mismatch")
    raw = (path / FILES[profile]).read_bytes()
    if len(raw) != meta["bytes"] or hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("fixture hash mismatch")
    documents = raw.splitlines() if profile in ("requests", "events") else [raw]
    values = [strict_loads(doc) for doc in documents]
    if len(documents) != meta["documents"]:
        raise ValueError("fixture document count mismatch")
    count = len(values) if profile in ("requests", "events") else len(values[0]["items" if profile == "catalog" else "samples"])
    if count != meta["records"]:
        raise ValueError("fixture record count mismatch")
    return raw, documents, values, meta


def codec(project):
    """Native untyped APIs; str→UTF-8 normalization is inside the encode call."""
    if project == "stdlib-json":
        return wire, json.loads
    if project == "orjson":
        module = importlib.import_module("orjson")
        return module.dumps, module.loads
    if project == "ujson":
        module = importlib.import_module("ujson")
        return (lambda obj: module.dumps(obj, ensure_ascii=False, escape_forward_slashes=False,
                                        encode_html_chars=False).encode("utf-8"), module.loads)
    if project == "python-rapidjson":
        module = importlib.import_module("rapidjson")
        return (lambda obj: module.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                lambda raw: module.loads(raw, allow_nan=False))
    if project == "msgspec":
        module = importlib.import_module("msgspec")
        # Stable top-level native APIs; reused Encoder/Decoder is a separate arm.
        return module.json.encode, module.json.decode
    raise ValueError(project)


def filter_event(event):
    if event["kind"] == "purchase" and event["context"]["ok"]:
        return {"id": event["id"], "value": event["value"], "region": event["context"]["region"]}
    return None


def prepare_case(project, case, path):
    """Return a workload closure, an untimed validator and input metadata."""
    profile, task = case["fixture"], case["task"]
    raw, docs, expected, meta = load_fixture(path, profile)
    encode, decode = codec(project)
    if task == "encode_documents":
        objects = copy.deepcopy(expected)
        call = lambda: [encode(obj) for obj in objects]
        def verify(out):
            assert_equal(objects, expected)
            if type(out) is not list or len(out) != len(expected):
                raise ValueError("output document count mismatch")
            for actual, obj in zip(out, expected):
                assert_wire(actual, obj)
            return {"output_documents": len(out), "output_bytes": sum(map(len, out))}
    elif task == "decode_documents":
        call = lambda: [decode(blob) for blob in docs]
        def verify(out):
            assert_equal(out, expected)
            return {"output_documents": len(out)}
    elif task == "encode_ndjson":
        objects = copy.deepcopy(expected)
        call = lambda: b"".join(encode(obj) + b"\n" for obj in objects)
        def verify(out):
            assert_equal(objects, expected)
            return verify_ndjson(out, expected)
    elif task == "decode_ndjson":
        call = lambda: [decode(blob) for blob in raw.splitlines()]
        def verify(out):
            assert_equal(out, expected)
            return {"output_documents": len(out)}
    elif task == "filter_ndjson":
        # Compute reference before timing using stdlib-decoded values.
        selected = [{"id": obj["id"], "value": obj["value"], "region": obj["context"]["region"]}
                    for obj in expected if obj["kind"] == "purchase" and obj["context"]["ok"]]
        def call():
            out = []
            for blob in raw.splitlines():
                row = filter_event(decode(blob))
                if row is not None:
                    out.append(encode(row) + b"\n")
            return b"".join(out)
        def verify(out):
            return verify_ndjson(out, selected)
    else:
        raise ValueError(task)
    if task.endswith("ndjson") and profile != "events":
        raise ValueError("NDJSON task requires events fixture")
    return call, verify, meta


def verify_ndjson(out, expected):
    if type(out) is not bytes or (out and not out.endswith(b"\n")):
        raise ValueError("invalid NDJSON output")
    lines = out.split(b"\n")[:-1] if out else []
    if len(lines) != len(expected):
        raise ValueError("NDJSON count mismatch")
    for line, obj in zip(lines, expected):
        assert_wire(line, obj)
    return {"output_documents": len(lines), "output_bytes": len(out)}


def main():
    parser = argparse.ArgumentParser(description="Generate frozen serialization fixtures only (no timing).")
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--scale", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--generate", action="store_true", required=True)
    args = parser.parse_args()
    protocol = json.loads(args.protocol.read_text())
    write_fixture(args.output, protocol["scales"][args.scale], protocol["fixture_seed"])
    print(args.output / "manifest.json")


if __name__ == "__main__":
    main()
