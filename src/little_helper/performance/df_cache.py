"""Scoped Linux file cache operations. Never calls global drop_caches or sync."""
from __future__ import annotations

import ctypes
import math
import os
import stat
from pathlib import Path

PAGE=os.sysconf("SC_PAGE_SIZE")
LIBC=ctypes.CDLL(None,use_errno=True)
LIBC.mmap.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_long]
LIBC.mmap.restype=ctypes.c_void_p
LIBC.mincore.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.POINTER(ctypes.c_ubyte)]
LIBC.mincore.restype=ctypes.c_int
LIBC.munmap.argtypes=[ctypes.c_void_p,ctypes.c_size_t];LIBC.munmap.restype=ctypes.c_int


def open_fixture(root,relative):
    """Accept only regular fixture files below a dedicated immutable dataset root."""
    root=Path(root).resolve();rel=Path(relative)
    if rel.is_absolute() or ".." in rel.parts:raise ValueError("unsafe fixture path")
    path=root/rel
    # Do not allow through symlinked parents or final symlink.
    if path.resolve()!=path:raise ValueError("symlinked fixture")
    fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    info=os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size<=0 or info.st_uid!=os.getuid():
        os.close(fd);raise ValueError("cache state is only verified for own nonempty fixture files")
    return fd,info.st_size


def residency(fd,size):
    if size<=0:raise ValueError("empty file")
    addr=LIBC.mmap(None,size,1,1,fd,0) # PROT_READ, MAP_SHARED
    if addr==ctypes.c_void_p(-1).value:raise OSError(ctypes.get_errno(),"mmap")
    try:
        pages=math.ceil(size/PAGE);buf=(ctypes.c_ubyte*pages)()
        if LIBC.mincore(addr,size,buf)!=0:raise OSError(ctypes.get_errno(),"mincore")
        resident=sum(bool(v&1) for v in buf)
        return {"pages":pages,"resident_pages":resident,"fraction":resident/pages}
    finally:
        LIBC.munmap(addr,size)


def input_files(manifest,case):
    if case.startswith("csv-read"):return ["fact.csv"]
    if case.startswith("parquet-read"):return ["fact.parquet"]
    if case.startswith("sales-report"):
        return ["customers.csv"]+sorted(p for p in manifest["files"] if p.startswith("shards/") and p.endswith(".parquet"))
    if case=="join-dimension":return ["fact.parquet","customers.csv"]
    return ["fact.parquet"]


def prepare_cache(root,files,state,warm_min=.99,cold_max=.01):
    """Precondition only the named fixture files and verify each file immediately.

    Cached file pages shared with other processes can defeat eviction; then fail
    rather than pretend cold. A cold page cache is not a cold SSD/controller.
    """
    if state=="resident-input":return {"state":state,"verified":True,"files":{}}
    if state not in ("warm-file","cold-file"):raise ValueError("unknown cache condition")
    report={}
    for relative in files:
        fd,size=open_fixture(root,relative)
        try:
            before=residency(fd,size)
            if state=="warm-file":
                while os.read(fd,1<<20):pass
            else:
                os.posix_fadvise(fd,0,0,os.POSIX_FADV_DONTNEED)
            report[relative]={"before":before}
        finally:os.close(fd)
    # Recheck all files after completing the preconditioning pass.
    for relative in files:
        fd,size=open_fixture(root,relative)
        try:after=residency(fd,size)
        finally:os.close(fd)
        report[relative]["after"]=after
    verified=all(r["after"]["fraction"]>=warm_min if state=="warm-file" else r["after"]["fraction"]<=cold_max for r in report.values())
    return {"state":state,"verified":verified,"warm_min":warm_min,"cold_max":cold_max,"files":report}


def verify_cache_probe(root,relative):
    """Prove the verifier can distinguish cold and warm on a dedicated scratch file."""
    cold=prepare_cache(root,[relative],"cold-file")
    warm=prepare_cache(root,[relative],"warm-file")
    return {"cold":cold,"warm":warm,"verified":cold["verified"] and warm["verified"]}
