"""Offline-lock preparation for the dataframe protocol; never import target packages."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

from .releases import wheel_rank

def sha256(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def selected_environments(lock):
    return [e for e in lock["environments"] if e["pilot"] or e["bridge"]]


def artifact_index(envs):
    index = {}
    for e in envs:
        for a in e["artifacts"]:
            filename = a["filename"]
            if (Path(filename).name != filename or not re.fullmatch(r"[A-Za-z0-9_.+-]+\.whl", filename)
                or not re.fullmatch(r"[a-f0-9]{64}", a["sha256"])
                or type(a["size_bytes"]) is not int or a["size_bytes"] <= 0):
                raise ValueError("invalid wheel lock artifact")
            if filename in index and index[filename]["sha256"] != a["sha256"]:
                raise ValueError(f"conflicting wheel lock: {filename}")
            index[filename] = a
    return index


def download_wheel(a, directory):
    path = Path(directory)/a["filename"]
    def verified(p):
        return p.is_file() and p.stat().st_size == a["size_bytes"] and sha256(p) == a["sha256"]
    if path.exists():
        if not verified(path):
            raise ValueError(f"existing artifact does not match lock: {path}")
        return path
    url = urllib.parse.urlparse(a["url"])
    if url.scheme != "https" or url.hostname != "files.pythonhosted.org" or url.username or url.password:
        raise ValueError("only official PyPI file URLs are accepted")
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".download-", delete=False) as tmp:
        partial = Path(tmp.name)
        try:
            with urllib.request.urlopen(a["url"], timeout=90) as response:
                final = urllib.parse.urlparse(response.geturl())
                if final.scheme != "https" or final.hostname != "files.pythonhosted.org":
                    raise ValueError("unexpected download redirect")
                remaining = a["size_bytes"]
                while chunk := response.read(1024*1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("wheel exceeded locked length")
                    tmp.write(chunk)
            tmp.flush()
            if not verified(partial):
                raise ValueError(f"download size or digest mismatch: {a['filename']}")
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
    return path


def verify_wheel(path, a, rank=wheel_rank):
    """Check archive hash, names, RECORD hashes/sizes and actual METADATA."""
    from packaging.utils import canonicalize_name
    from packaging.version import Version
    if path.stat().st_size != a["size_bytes"] or sha256(path) != a["sha256"]:
        raise ValueError(f"artifact does not match lock: {path}")
    if rank(path.name) is None:
        raise ValueError(f"unsupported wheel candidate {path.name}")
    with zipfile.ZipFile(path) as z:
        names = [i.filename for i in z.infolist() if not i.is_dir()]
        if len(names) != len(set(names)):
            raise ValueError("duplicate archive paths")
        for name in names:
            if PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or "\\" in name:
                raise ValueError(f"unsafe archive path: {name}")
        records = [n for n in names if n.endswith(".dist-info/RECORD")]
        if len(records) != 1:
            raise ValueError("expected one wheel RECORD")
        record = records[0]
        prefix = record.removesuffix("RECORD")
        meta = BytesParser().parsebytes(z.read(prefix+"METADATA"))
        if canonicalize_name(meta["Name"]) != canonicalize_name(a["package"]) or Version(meta["Version"]) != Version(a["version"]):
            raise ValueError("wheel's actual METADATA name/version does not match lock")
        seen = set()
        for name, value, length in csv.reader(io.TextIOWrapper(z.open(record), encoding="utf8", newline="")):
            if name in seen or name not in names:
                raise ValueError(f"bad RECORD path: {name}")
            seen.add(name)
            if name == record:
                continue
            if not value or not length:
                raise ValueError(f"missing RECORD hash/size: {name}")
            algorithm, expected = value.split("=", 1)
            if algorithm not in ("sha256", "sha384", "sha512"):
                raise ValueError("weak/unknown RECORD digest")
            with z.open(name) as f:
                digest = hashlib.file_digest(f, algorithm).digest()
            if base64.urlsafe_b64encode(digest).decode().rstrip("=") != expected or z.getinfo(name).file_size != int(length):
                raise ValueError(f"RECORD mismatch: {name}")
        if set(names)-seen-{prefix+"RECORD.jws", prefix+"RECORD.p7s"}:
            raise ValueError("archive has unrecorded files")
        return {"filename": path.name, "sha256": a["sha256"], "record_entries":len(seen),
                "name":meta["Name"], "version":meta["Version"], "requires_python":meta.get("Requires-Python"),
                "requires_dist":meta.get_all("Requires-Dist", []),
                "metadata_sha256":hashlib.sha256(z.read(prefix+"METADATA")).hexdigest()}


LINUX_X86_64 = {"platform_machine":"x86_64", "platform_system":"Linux", "sys_platform":"linux"}


def verify_requirements(env, reports, python_version, platform=LINUX_X86_64):
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet
    from packaging.utils import canonicalize_name
    from packaging.version import Version
    pins = {canonicalize_name(k):Version(v) for k,v in env["pins"].items()}
    marker = {"implementation_name":"cpython", "implementation_version":python_version, "os_name":"posix",
              "platform_release":"", "platform_version":"",
              "platform_python_implementation":"CPython","python_full_version":python_version,
              "python_version":".".join(python_version.split(".")[:2]),"extra":"", **platform}
    for a in env["artifacts"]:
        r = reports[a["filename"]]
        if r["requires_python"] and Version(python_version) not in SpecifierSet(r["requires_python"]):
            raise ValueError(f"{a['filename']} incompatible Python")
        for text in r["requires_dist"]:
            req = Requirement(text)
            if req.marker and not req.marker.evaluate(marker):
                continue
            k = canonicalize_name(req.name)
            if req.url or k not in pins or pins[k] not in req.specifier:
                raise ValueError(f"{env['id']}: unsatisfied actual wheel requirement {text}")


def acquire(lock_path, root, jobs=4, rank=wheel_rank, platform=LINUX_X86_64):
    """Defaults are the desktop's x86-64 Linux; another machine passes its own wheel rank and markers."""
    root=Path(root); root.mkdir(parents=True,exist_ok=True)
    wheels=root/"wheels"; wheels.mkdir(exist_ok=True)
    lock=json.loads(Path(lock_path).read_text())
    envs=selected_environments(lock); index=artifact_index(envs)
    def get(a):
        for attempt in range(1,4):
            try:
                p=download_wheel(a,wheels)
                break
            except (urllib.error.URLError,TimeoutError,ConnectionError) as exc:
                if attempt==3:raise
                print(f"retry {a['filename']} ({attempt}/3): {exc}",flush=True)
                time.sleep(attempt)
        verified=verify_wheel(p,a,rank)
        print(f"verified {p.name}",flush=True)
        return p.name,verified
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        reports=dict(pool.map(get,index.values()))
    for e in envs:
        verify_requirements(e,reports,lock["python"],platform)
    out={"schema_version":1,"lock_sha256":sha256(lock_path),"python":lock["python"],
         "status":"verified_archives_and_metadata_not_installed","wheels":reports,
         "environment_ids":[e["id"] for e in envs]}
    report=root/"verified-wheels.json"
    if report.exists():
        if json.loads(report.read_text())!=out:
            raise ValueError("existing verification manifest differs")
    else:
        with report.open("x") as f: json.dump(out,f,indent=2); f.write("\n")
    return report
