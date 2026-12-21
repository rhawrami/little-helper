"""Rootless OCI staging, untimed correctness gate, and explicitly authorized pilot runner.

No container is pulled or built by context staging; no target code is executed
by artifact acquisition. Timed execution is intentionally a separate command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pwd
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .. import paths
from .dataframe_plan import DEFAULT_PROTOCOL,STAGES,load_protocol,plan,runtime_conditions
from .df_artifacts import acquire,artifact_index,selected_environments,sha256
from .df_contract import CASES
from .df_metrics import kv
from .runner import host_snapshot,readiness,select_cpus,topology

HERE=Path(__file__).parent
RELEASES=DEFAULT_PROTOCOL.parent/"dataframe-releases"
DEFAULT_LOCK=RELEASES/"wheel-lock-candidates.json"
DEFAULT_BASE=RELEASES/"base-image.json"
DEFAULT_ROOT=paths.data_dir()/"benchmark-local"/"dataframe-v1"
SCRIPTS=("df_contract.py","df_adapters.py","df_adapter_profiles.py","df_cache.py","df_metrics.py","df_worker.py")
PIDS=256


def read(path):return json.loads(Path(path).read_text())

def write(path,obj):
    with Path(path).open("x") as f:
        json.dump(obj,f,indent=2,allow_nan=False);f.write("\n")

def now():return datetime.now(timezone.utc).isoformat()

def safe_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*",value):
        raise ValueError(f"invalid ID: {value!r}")
    return value


def stage_context(lock_path,base_path,root,output):
    lock=read(lock_path);base=read(base_path);root=Path(root);output=Path(output)
    report=read(root/"verified-wheels.json")
    if report["lock_sha256"]!=sha256(lock_path):raise ValueError("verified wheels belong to another lock")
    if base["python_version"]!=lock["python"] or base["platform"]!="linux/amd64" or not re.fullmatch(
        r"docker\.io/library/python@sha256:[a-f0-9]{64}",base["image"]):
        raise ValueError("unexpected base image record")
    envs=selected_environments(lock);index=artifact_index(envs)
    from .df_adapter_profiles import SOURCE_WHEEL_SHA256
    for e in envs:
        target=next(a for a in e["artifacts"] if a["package"]==e["package"])
        if SOURCE_WHEEL_SHA256.get(e["package"],{}).get(e["version"])!=target["sha256"]:
            raise ValueError(f"missing exact wheel adapter profile: {e['id']}")
    for filename,a in index.items():
        if sha256(root/"wheels"/filename)!=a["sha256"] or report["wheels"][filename]["sha256"]!=a["sha256"]:
            raise ValueError(f"unverified artifact {filename}")
    output.mkdir(parents=True,exist_ok=False)
    for sub in ("wheels","requirements","app"):(output/sub).mkdir()
    for filename in index:
        source=root/"wheels"/filename;dest=output/"wheels"/filename
        try:os.link(source,dest)
        except OSError:shutil.copy2(source,dest)
    for script in SCRIPTS:shutil.copy2(HERE/script,output/"app"/script)
    for e in envs:
        safe_id(e["id"])
        (output/"requirements"/(e["id"]+".txt")).write_text("".join(
            f"{a['package']}=={a['version']} --hash=sha256:{a['sha256']}\n" for a in e["artifacts"]))
    containerfile=f"""FROM {base['image']} AS build
ARG BENCH_ENV
COPY wheels /wheels
COPY requirements/${{BENCH_ENV}}.txt /tmp/requirements.txt
RUN python -c "import sys; assert sys.version_info[:3] == (3,11,16)" \
 && python -m venv /opt/bench-env \
 && /opt/bench-env/bin/python -m pip install --no-index --no-deps --require-hashes --no-cache-dir --no-compile --find-links=/wheels -r /tmp/requirements.txt \
 && /opt/bench-env/bin/python -m pip check
FROM {base['image']}
COPY --from=build /opt/bench-env /opt/bench-env
COPY app /app
ENV PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 TZ=UTC HOME=/scratch TMPDIR=/scratch
WORKDIR /scratch
ENTRYPOINT ["/opt/bench-env/bin/python", "-B", "/app/df_worker.py"]
"""
    (output/"Containerfile").write_text(containerfile)
    manifest={"schema_version":1,"status":"staged_not_built","created_utc":now(),
              "lock_sha256":sha256(lock_path),"base_sha256":sha256(base_path),"base_image":base["image"],
              "wheel_verification_sha256":sha256(root/"verified-wheels.json"),
              "environments":envs,"files":{p.relative_to(output).as_posix():sha256(p) for p in sorted(output.rglob("*")) if p.is_file()}}
    write(output/"context.json",manifest)
    return output/"context.json"


def verify_context(context):
    root=Path(context);m=read(root/"context.json")
    actual={p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual!=set(m["files"])|{"context.json"}:raise ValueError("context files differ from staged manifest")
    for f,digest in m["files"].items():
        if sha256(root/f)!=digest:raise ValueError(f"staged context file changed: {f}")
    return m


def isolated_podman_env(context):
    """Use a dedicated Podman home/config/store; never propagate host credentials.

    Rootless mounts.conf overrides distribution defaults (Fedora may inject
    /run/secrets). Override via both HOME and XDG_CONFIG_HOME. Preserve only
    the login runtime/bus needed for delegated rootless cgroups.
    """
    home=Path(context).resolve().parent/"podman-home"
    home.mkdir(mode=0o700,exist_ok=True)
    if home.is_symlink():raise ValueError("symlinked Podman home")
    config=home/".config";containers=config/"containers"
    containers.mkdir(parents=True,exist_ok=True)
    storage=home/"storage";runroot=home/"runroot"
    storage.mkdir(exist_ok=True);runroot.mkdir(exist_ok=True)
    storage_conf='[storage]\ndriver="overlay"\ngraphroot='+json.dumps(str(storage))+'\nrootless_storage_path='+json.dumps(str(storage))+'\nrunroot='+json.dumps(str(runroot))+'\n'
    default_files={"storage.conf":storage_conf,"mounts.conf":"# No automatic subscription or host secret mounts.\n",
                   "containers.conf":"# Dedicated benchmark configuration; built-in defaults.\n",
                   "auth.json":'{"auths":{}}\n'}
    for name,content in default_files.items():
        path=containers/name
        if path.is_symlink():raise ValueError("symlinked Podman configuration")
        if path.exists() and path.read_text()!=content:
            raise ValueError(f"unexpected dedicated Podman configuration {path}")
        if not path.exists():path.write_text(content)
    data=home/".local/share";cache=home/".cache"
    data.mkdir(parents=True,exist_ok=True);cache.mkdir(exist_ok=True)
    runtime=os.environ.get("XDG_RUNTIME_DIR",f"/run/user/{os.getuid()}")
    user=pwd.getpwuid(os.getuid()).pw_name
    return {"PATH":"/usr/bin:/bin","HOME":str(home),"USER":user,"LOGNAME":user,
            "LANG":"C.UTF-8","LC_ALL":"C.UTF-8","TZ":"UTC",
            "XDG_CONFIG_HOME":str(config),"XDG_DATA_HOME":str(data),"XDG_CACHE_HOME":str(cache),
            "XDG_RUNTIME_DIR":runtime,"DBUS_SESSION_BUS_ADDRESS":"unix:path="+runtime+"/bus",
            "CONTAINERS_CONF":str(containers/"containers.conf"),"CONTAINERS_STORAGE_CONF":str(containers/"storage.conf"),
            "REGISTRY_AUTH_FILE":str(containers/"auth.json")}


def podman(*args,**kwargs):
    return subprocess.run(["podman",*args],check=True,text=True,**kwargs)


def inspect_image(image,env):
    value=json.loads(podman("image","inspect",image,capture_output=True,env=env).stdout)
    if len(value)!=1:raise ValueError("expected exactly one image")
    return value[0]


def assert_rootless(env):
    # Never use sudo/root Podman; verify cgroup v2 and expected platform.
    obj=json.loads(podman("info","--format","json",capture_output=True,env=env).stdout)
    host=obj.get("host",obj.get("Host",{}));security=host.get("security",host.get("Security",{}))
    if not security.get("rootless",security.get("Rootless",False)):
        raise RuntimeError("refusing non-rootless Podman")
    if str(host.get("cgroupVersion",host.get("CgroupVersion",""))).lower() not in ("v2","2"):
        raise RuntimeError("cgroup v2 required")
    store=obj.get("store",obj.get("Store",{}))
    for key in ("graphRoot","runRoot"):
        actual=store.get(key,store.get(key[0].upper()+key[1:]))
        if not actual or not Path(actual).resolve().is_relative_to(Path(env["HOME"]).resolve()):
            raise RuntimeError("Podman store is not inside dedicated benchmark home")
    return {"rootless":True,"cgroup_version":"v2","podman_version":obj.get("version",obj.get("Version")),
            "graph_root":store.get("graphRoot"),"run_root":store.get("runRoot")}


def build_images(context,output,pull_base=False):
    if Path(output).exists():raise FileExistsError(output)
    context=Path(context).resolve();m=verify_context(context)
    env=isolated_podman_env(context)
    backend=assert_rootless(env) # fail closed before any image pull/build
    if pull_base:podman("pull","--platform=linux/amd64",m["base_image"],env=env)
    base=inspect_image(m["base_image"],env)
    context_hash=sha256(context/"context.json")
    images={}
    for i,e in enumerate(m["environments"],1):
        eid=safe_id(e["id"])
        tag=f"localhost/lh-df-{eid}:{context_hash[:12]}"
        print(f"Build environment {i}/{len(m['environments'])}: {eid}",flush=True)
        try:info=inspect_image(tag,env)
        except subprocess.CalledProcessError:info=None
        if info is not None:
            labels=info.get("Labels") or info.get("Config",{}).get("Labels") or {}
            if labels.get("lh.context_sha256")!=context_hash or labels.get("lh.environment")!=eid:
                raise ValueError(f"existing image tag has mismatched provenance: {tag}")
        else:
            # A 108-release context contains gigabytes of unused wheels. Build
            # each image from the verified subset only, avoiding repeated
            # context scanning/transfers and sharing unrelated artifacts.
            with tempfile.TemporaryDirectory(dir=context.parent,prefix=".df-build-") as tmp:
                mini=Path(tmp)
                for sub in ("wheels","requirements","app"):(mini/sub).mkdir()
                for a in e["artifacts"]:
                    filename=a["filename"]
                    os.link(context/"wheels"/filename,mini/"wheels"/filename)
                for script in SCRIPTS:shutil.copy2(context/"app"/script,mini/"app"/script)
                shutil.copy2(context/"Containerfile",mini/"Containerfile")
                shutil.copy2(context/"requirements"/(eid+".txt"),mini/"requirements"/(eid+".txt"))
                podman("build","--platform=linux/amd64","--network=none","--http-proxy=false","--pull=never",
               "--label","lh.context_sha256="+context_hash,"--label","lh.environment="+eid,
               "--build-arg","BENCH_ENV="+eid,"--tag",tag,"--file",str(mini/"Containerfile"),str(mini),env=env)
            info=inspect_image(tag,env)
        image_id=info["Id"]
        if not re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}",image_id):raise ValueError("unexpected image ID")
        images[eid]={"image_id":image_id,"tag":tag,"pins":e["pins"],"package":e["package"],"version":e["version"]}
    write(output,{"schema_version":1,"status":"built_not_correctness_validated","context_sha256":context_hash,
                  "base_image":m["base_image"],"base_image_id":base["Id"],"backend":backend,"images":images,
                  "built_utc":now()})
    return output


def verify_fixture(root):
    root=Path(root).resolve();manifest=read(root/"manifest.json")
    expected={"fact.csv","fact.parquet","customers.csv"}|{f"shards/fact-{i:02d}.parquet" for i in range(manifest["shards"])}
    if set(manifest["files"])!=expected or set(manifest["reference"])!=set(CASES):
        raise ValueError("incomplete fixture manifest")
    if manifest["generator_sha256"]!=sha256(HERE/"df_dataset.py") or manifest["contract_sha256"]!=sha256(HERE/"df_contract.py"):
        raise ValueError("fixture generator/contract digest differs from current code; regenerate explicitly")
    for f,attrs in manifest["files"].items():
        path=root/f
        if path.resolve()!=path or not path.is_file() or path.stat().st_size!=attrs["bytes"] or sha256(path)!=attrs["sha256"]:
            raise ValueError(f"fixture failed verification: {f}")
    return manifest,sha256(root/"manifest.json")


def verify_images(images_path,context,env):
    manifest=verify_context(context);images=read(images_path)
    if images["context_sha256"]!=sha256(Path(context)/"context.json"):
        raise ValueError("images do not match staged context")
    for script in SCRIPTS:
        if manifest["files"]["app/"+script]!=sha256(HERE/script):
            raise ValueError("staged code differs from current code")
    expected={e["id"]:e for e in manifest["environments"]}
    if set(expected)!=set(images["images"]):raise ValueError("missing or unexpected image")
    for eid,img in images["images"].items():
        if img["pins"]!=expected[eid]["pins"] or img["package"]!=expected[eid]["package"] or img["version"]!=expected[eid]["version"]:
            raise ValueError("image lock differs")
        info=inspect_image(img["image_id"],env);labels=info.get("Labels") or info.get("Config",{}).get("Labels") or {}
        if info["Id"]!=img["image_id"] or labels.get("lh.context_sha256")!=images["context_sha256"] or labels.get("lh.environment")!=eid:
            raise ValueError(f"image provenance mismatch: {eid}")
    return images


def request_for(protocol,img,cpus,fixture_hash,cases,mode,cache=None,stage=None,condition=None):
    e=protocol["execution"]
    req={"mode":mode,"project":img["package"],"version":img["version"],"pins":img["pins"],
         "cases":cases,"threads":len(cpus),"cpus":cpus,"cpu_binding":e["cpu_binding"],"fixture_manifest_sha256":fixture_hash,
         "memory_cap_bytes":e["memory_cap_bytes_proposed"],"swap_cap_bytes":e["swap_cap_bytes_proposed"],
         "pids_limit":PIDS,"cache":cache,"warm_file_min":e["warm_file_min_resident_fraction"],
         "cold_file_max":e["cold_file_max_resident_fraction"]}
    conditions=runtime_conditions(stage) if stage is not None else None
    if conditions is not None:
        if mode=="measure" and condition not in conditions:raise ValueError("runtime arm not authorized by stage")
        if mode=="validate" and condition is not None:raise ValueError("validation must cover all runtime arms")
        case_caches={c["id"]:c["cache"] for c in protocol["cases"]}
        req.update(runtime_conditions=[condition] if mode=="measure" else conditions,
                   case_caches={c:case_caches[c] for c in cases},
                   runtime_mapping_diagnostics=bool(stage.get("runtime_mapping_diagnostics")),
                   phase_hwm=bool(stage.get("phase_hwm")))
    elif condition is not None:raise ValueError("unexpected runtime arm")
    if req["swap_cap_bytes"]!=0:raise ValueError("only zero swap protocol implemented")
    return req


def container_command(image,fixture,scratch,req,name):
    """Only specific fixture and scratch dirs mounted; no user credentials or sockets."""
    safe_id(name)
    if not re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}",image):raise ValueError("require immutable image ID")
    fixture=Path(fixture).resolve();scratch=Path(scratch).resolve()
    if ":" in str(fixture) or ":" in str(scratch):raise ValueError("unsupported bind-mount path")
    if fixture==scratch or fixture in scratch.parents or scratch in fixture.parents:
        raise ValueError("fixture and scratch must be separate")
    cpus=",".join(map(str,req["cpus"]));threads=str(req["threads"])
    mem=str(req["memory_cap_bytes"])
    cmd=["podman","create","--name",name,"--pull=never","--network=none","--http-proxy=false",
         "--read-only","--cap-drop=ALL","--security-opt=no-new-privileges",
         "--cgroupns=private","--pids-limit",str(req["pids_limit"]),
         "--memory",mem,"--memory-swap",mem,
         "--user","0:0","-i","--volume",str(fixture)+":/fixture:ro,z",
         "--volume",str(scratch)+":/scratch:rw,Z"]
    if req["cpu_binding"]=="cgroup-cpuset":cmd.extend(["--cpuset-cpus",cpus])
    elif req["cpu_binding"]!="process-affinity":raise ValueError("unknown CPU binding policy")
    for key in ("POLARS_MAX_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS","BLIS_NUM_THREADS","NUMEXPR_NUM_THREADS","ARROW_NUM_THREADS"):
        cmd.extend(["--env",key+"="+threads])
    if req["mode"]=="measure":cmd.extend(["--env","LH_BENCH_AUTHORIZE_TIMING=1"])
    cmd.append(image)
    return cmd


def inspect_mounts(info,fixture,scratch):
    """Fail closed before starting historical code if an unexpected mount appears."""
    config=info.get("HostConfig",{})
    if config.get("NetworkMode")!="none" or config.get("Privileged") is not False or config.get("ReadonlyRootfs") is not True:
        raise ValueError("unexpected container isolation settings")
    allowed={"/fixture":(Path(fixture).resolve(),False),"/scratch":(Path(scratch).resolve(),True)}
    found=set()
    for mount in info.get("Mounts",[]):
        target=mount.get("Destination")
        if target not in allowed or mount.get("Type")!="bind":
            raise ValueError(f"unexpected container mount target: {target}")
        source,rw=allowed[target]
        if Path(mount["Source"]).resolve()!=source or mount.get("RW")!=rw or target in found:
            raise ValueError(f"unexpected container mount source or mode: {target}")
        found.add(target)
    if found!=set(allowed):raise ValueError("required binds missing")
    env=info.get("Config",{}).get("Env",[])
    permitted={"PATH","LANG","LC_ALL","TZ","GPG_KEY","PYTHON_VERSION","PYTHON_SHA256","PYTHON_PIP_VERSION",
               "PYTHON_GET_PIP_URL","PYTHON_GET_PIP_SHA256","PYTHON_SETUPTOOLS_VERSION","PYTHONNOUSERSITE",
               "PYTHONDONTWRITEBYTECODE","HOME","TMPDIR","HOSTNAME","container","TERM","POLARS_MAX_THREADS",
               "OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS","BLIS_NUM_THREADS",
               "NUMEXPR_NUM_THREADS","ARROW_NUM_THREADS","LH_BENCH_AUTHORIZE_TIMING"}
    if any(v.split("=",1)[0] not in permitted for v in env):
        raise ValueError("unexpected environment variable; refusing to start")


def launch(image,fixture,scratch,req,timeout,env):
    scratch=Path(scratch);scratch.mkdir(parents=True,exist_ok=False)
    name="lh-df-"+uuid.uuid4().hex
    cmd=container_command(image,fixture,scratch,req,name)
    clock=time.monotonic_ns if req["mode"]=="measure" else None
    started=clock() if clock else None
    status=None;error=None;exit_code=None;oom=None;cleanup=False
    with (scratch/"stdout.log").open("wb") as out,(scratch/"stderr.log").open("wb") as err:
        try:
            created=subprocess.run(cmd,stdout=out,stderr=err,timeout=120,env=env)
            if created.returncode:
                status="infrastructure_failure";error=f"podman create exited {created.returncode}"
            else:
                info=json.loads(podman("container","inspect",name,capture_output=True,env=env).stdout)[0]
                inspect_mounts(info,fixture,scratch)
                proc=subprocess.run(["podman","start","--attach","--interactive",name],
                                    input=json.dumps(req).encode(),stdout=out,stderr=err,timeout=timeout,env=env)
                exit_code=proc.returncode
                if exit_code:
                    status="infrastructure_failure" if exit_code in (125,126,127) else "worker_failure"
                    error=f"podman start/worker exited {exit_code}"
        except subprocess.TimeoutExpired:
            status="timeout";error="container exceeded timeout"
            subprocess.run(["podman","kill",name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30,env=env)
        except (OSError,ValueError,subprocess.CalledProcessError) as exc:
            status="infrastructure_failure";error=str(exc)
        finally:
            i=subprocess.run(["podman","container","inspect",name],capture_output=True,text=True,timeout=30,env=env)
            if i.returncode==0:
                state=json.loads(i.stdout)[0].get("State",{})
                oom=state.get("OOMKilled")
                if oom:status="oom"
                rm=subprocess.run(["podman","rm","-f",name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30,env=env)
                cleanup=rm.returncode==0
            else:
                exists=subprocess.run(["podman","container","exists",name],timeout=30,env=env)
                cleanup=exists.returncode==1
    if not cleanup:raise RuntimeError(f"container cleanup could not be verified: {name}; stop campaign")
    result=scratch/"result.json"
    if status is None:
        try:data=read(result)
        except (OSError,ValueError) as exc:
            data={"status":"infrastructure_failure","error":f"missing/invalid result: {exc}"}
    else:
        data={"status":status,"error":error,"stderr_tail":(scratch/"stderr.log").read_text(errors="replace")[-3000:]}
    data.update(exit_status=exit_code,oom_killed=oom,container_cleanup_verified=cleanup,
                worker_log_directory=str(scratch))
    if clock:data["worker_total_ns"]=clock()-started
    return data


def stage_cells(protocol,grid,stage):
    result={}
    for job in plan(protocol,grid,stage):
        eid=f"{job['package']}-{job['version']}"
        result.setdefault(eid,set()).add(job["case_id"])
    return {k:sorted(v) for k,v in sorted(result.items())}


def verify_stage_fixture(protocol,stage,manifest,tiny=False):
    spec=next(s for s in protocol["stages"] if s["id"]==stage)
    data=protocol["data"]
    if tiny:
        if manifest["rows"]!=1000 or manifest["dimensions"]!=50:
            raise ValueError("tiny correctness mode expects prepared 1000-row fixture")
    elif manifest["rows"]!=spec["rows"] or manifest["dimensions"]!=data["customer_dimension_rows"] or manifest["row_group_rows"]!=data["parquet"]["row_group_rows"]:
        raise ValueError("fixture does not match stage scale/schema")
    if manifest["seed"]!=protocol["seed"] or manifest["shards"]!=data["shards"]:
        raise ValueError("fixture seed/shards mismatch")
    return spec


def valid_case_results(item,cases,conditions=None,case_caches=None):
    if item.get("mode")!="validate":return False
    results=item.get("results",[])
    if conditions is None:
        return [v.get("case_id") for v in results]==cases and all(v.get("status")=="valid" for v in results)
    if [(v.get("runtime_condition"),v.get("case_id")) for v in results]!=[(c,k) for c in conditions for k in cases]:
        return False
    for v in results:
        cache=v.get("cache_state_before") or {}
        if v.get("status")!="valid" or not cache.get("verified") or cache.get("state")!=case_caches[v["case_id"]]:
            return False
        if v["runtime_condition"]=="hot-runtime":
            if (v.get("runtime_warmup") or {}).get("correctness")!=v.get("expected") or v.get("expected") is None:
                return False
        elif "runtime_warmup" in v:return False
    return True


def validate_campaign(args):
    protocol,grid=load_protocol(args.protocol)
    if protocol.get("wheel_lock_sha256") and read(Path(args.context)/"context.json")["lock_sha256"]!=protocol["wheel_lock_sha256"]:
        raise ValueError("image context lock differs from protocol")
    env=isolated_podman_env(args.context)
    assert_rootless(env)
    images=verify_images(args.images,args.context,env)
    manifest,fixture_hash=verify_fixture(args.fixture)
    spec=verify_stage_fixture(protocol,args.stage,manifest,args.tiny)
    cpus=select_cpus(spec["threads"],args.cpus)
    output=Path(args.output);output.mkdir(parents=True,exist_ok=False)
    cells=stage_cells(protocol,grid,args.stage)
    conditions=runtime_conditions(spec)
    case_caches={c["id"]:c["cache"] for c in protocol["cases"]}
    result={}
    for eid,cases in cells.items():
        req=request_for(protocol,images["images"][eid],cpus,fixture_hash,cases,"validate",stage=spec)
        print(f"Untimed correctness check {eid}: {len(cases)*(len(conditions) if conditions else 1)} cases",flush=True)
        result[eid]=launch(images["images"][eid]["image_id"],args.fixture,output/eid,req,args.timeout,env)
        if result[eid].get("status")=="infrastructure_failure":break
    ok=set(result)==set(cells) and all(valid_case_results(result[eid],cases,conditions,case_caches) for eid,cases in cells.items())
    report={"schema_version":1,"mode":"validate","status":"valid" if ok else "failed",
            "stage":args.stage,"tiny":args.tiny,"protocol_sha256":sha256(args.protocol),
            "images_sha256":sha256(args.images),"fixture_manifest_sha256":fixture_hash,
            "cpus":cpus,"expected_cells":cells,"results":result,"completed_utc":now()}
    if conditions is not None:report["runtime_conditions"]=conditions
    write(output/"validation.json",report)
    print(f"Correctness-only status: {report['status']}; {output/'validation.json'}")
    if not ok:raise SystemExit(1)


def verify_validation(path,protocol_path,images_path,fixture_hash,cpus,stage,cells,need_cold,tiny=False,conditions=None,case_caches=None):
    r=read(path)
    if (r.get("mode")!="validate" or r.get("status")!="valid" or r.get("stage")!=stage or r.get("tiny")!=tiny
        or r.get("protocol_sha256")!=sha256(protocol_path) or r.get("images_sha256")!=sha256(images_path)
        or r.get("fixture_manifest_sha256")!=fixture_hash or r.get("cpus")!=cpus or r.get("expected_cells")!=cells):
        raise ValueError("validation report not qualified for this exact campaign")
    if r.get("runtime_conditions")!=conditions:raise ValueError("validation runtime arms differ")
    for eid,cases in cells.items():
        item=r["results"][eid]
        if not valid_case_results(item,cases,conditions,case_caches):
            raise ValueError("missing correctness gate")
        if need_cold and not (item.get("cache_probe") or {}).get("verified"):
            raise ValueError("cold/warm cache verification not qualified")
    return r


def system_snapshot(cpus):
    snap=host_snapshot(cpus)
    pressure={}
    for k in ("cpu","memory","io"):
        try:pressure[k]=Path("/proc/pressure/"+k).read_text()
        except OSError:pressure[k]=None
    temperatures={}
    for path in Path("/sys/class/hwmon").glob("hwmon*/temp*_input"):
        try:temperatures[str(path)]=int(path.read_text())/1000
        except (OSError,ValueError):pass
    vm=kv("/proc/vmstat") or {}
    snap.update(pressure=pressure,temperature_c=temperatures,host_swap_pages={k:vm.get(k) for k in ("pswpin","pswpout")})
    return snap


def check_readiness(cpus,attempts=1):
    """Wait for a strictly qualifying ten-second window, never relax thresholds.

    The campaign may retry transient desktop activity. Failed observations are
    retained alongside the successful window rather than silently discarded.
    """
    if not 1<=attempts<=6:raise ValueError("readiness attempts must be between 1 and 6")
    all_cpus={c for group in topology() if set(group)&set(cpus) for c in group}
    history=[]
    for attempt in range(1,attempts+1):
        before=kv("/proc/vmstat") or {}
        snap=readiness(cpus,10)
        after=kv("/proc/vmstat") or {}
        swap={k:after[k]-before[k] if k in before and k in after else None for k in ("pswpin","pswpout")}
        snap["swap_activity"]=swap
        load=snap.get("cpu_busy_fraction",{})
        busy={str(c):load.get(str(c)) for c in sorted(all_cpus)}
        available=int(snap["meminfo"]["MemAvailable"].split()[0])*1024
        reasons=[]
        if any(v!=0 for v in swap.values()):reasons.append("swap activity occurred or could not be verified")
        if any(v is None or v>.05 for v in busy.values()):reasons.append("selected cores/SMT siblings are not idle enough")
        if available<16*(1<<30):reasons.append("less than 16 GiB host memory available")
        record={"attempt":attempt,"timestamp":snap["timestamp"],"timestamp_end":snap.get("timestamp_end"),
                "sample_seconds":snap.get("sample_seconds"),"swap_activity":swap,"cpu_busy_fraction":busy,
                "available_ram_bytes":available,"status":"failed" if reasons else "passed","reasons":reasons}
        history.append(record)
        print(f"Readiness {attempt}/{attempts}: {record['status']}; swap pages {swap}; "
              f"CPU busy fractions {busy}; available RAM {available/(1<<30):.2f} GiB",flush=True)
        if not reasons:
            snap["readiness_attempts"]=history
            return snap
    raise RuntimeError(f"readiness failed after {attempts} ten-second sample(s): {'; '.join(reasons)}")


def run_campaign(args):
    # Explicit, separate approval boundary. Never called by preparation/validation.
    if not args.execute or args.approve_protocol_sha256!=sha256(args.protocol):
        raise ValueError("timing blocked; explicit --execute and current --approve-protocol-sha256 required")
    protocol,grid=load_protocol(args.protocol)
    if protocol.get("wheel_lock_sha256") and read(Path(args.context)/"context.json")["lock_sha256"]!=protocol["wheel_lock_sha256"]:
        raise ValueError("image context lock differs from protocol")
    env=isolated_podman_env(args.context)
    assert_rootless(env)
    images=verify_images(args.images,args.context,env)
    manifest,fixture_hash=verify_fixture(args.fixture)
    spec=verify_stage_fixture(protocol,args.stage,manifest)
    cpus=select_cpus(spec["threads"],args.cpus)
    jobs=list(plan(protocol,grid,args.stage));cells=stage_cells(protocol,grid,args.stage)
    conditions=runtime_conditions(spec)
    case_caches={c["id"]:c["cache"] for c in protocol["cases"]}
    verify_validation(args.validation,args.protocol,args.images,fixture_hash,cpus,args.stage,cells,
                      any(j["cache"]=="cold-file" for j in jobs),conditions=conditions,case_caches=case_caches)
    tiny_manifest,tiny_hash=verify_fixture(args.tiny_fixture)
    verify_stage_fixture(protocol,args.stage,tiny_manifest,True)
    verify_validation(args.tiny_validation,args.protocol,args.images,tiny_hash,cpus,args.stage,cells,False,True,conditions=conditions,case_caches=case_caches)
    ready=check_readiness(cpus,attempts=6)
    out=Path(args.output);out.mkdir(parents=True,exist_ok=False)
    write(out/"manifest.json",{"schema_version":1,"status":"authorized_campaign","started_utc":now(),
          "protocol_sha256":sha256(args.protocol),"protocol":protocol,"images_sha256":sha256(args.images),
          "images":images,"fixture_manifest_sha256":fixture_hash,"fixture":manifest,"validation_sha256":sha256(args.validation),
          "tiny_validation_sha256":sha256(args.tiny_validation),"readiness":ready,"schedule":jobs})
    statuses={}
    with (out/"runs.jsonl").open("x") as f:
        for i,job in enumerate(jobs,1):
            eid=f"{job['package']}-{job['version']}";img=images["images"][eid]
            req=request_for(protocol,img,cpus,fixture_hash,[job["case_id"]],"measure",job["cache"],stage=spec,condition=job.get("runtime_condition"))
            row={**job,"started_utc":now(),"image_id":img["image_id"],"host_before":system_snapshot(cpus)}
            result=launch(img["image_id"],args.fixture,out/f"worker-{i:05d}",req,protocol["execution"]["per_worker_timeout_seconds"],env)
            row.update(worker=result,host_after=system_snapshot(cpus))
            status=result.get("status") or (result.get("results") or [{}])[0].get("status","infrastructure_failure")
            if conditions is not None and status=="valid":
                measured=(result.get("results") or [{}])[0]
                if measured.get("runtime_condition")!=job["runtime_condition"] or not (measured.get("cache_state_before") or {}).get("verified") or (measured.get("cache_state_before") or {}).get("state")!=job["cache"]:
                    status="infrastructure_failure"
                if job["runtime_condition"]=="hot-runtime" and (measured.get("runtime_warmup") or {}).get("output_rows")!=measured.get("output_rows"):
                    status="infrastructure_failure"
            row.update(status=status,execution_status="completed")
            statuses[status]=statuses.get(status,0)+1
            f.write(json.dumps(row,allow_nan=False)+"\n");f.flush();os.fsync(f.fileno())
            print(f"{i}/{len(jobs)} {eid} {job['case_id']} {job.get('runtime_condition','')} {status}",flush=True)
            if status in ("infrastructure_failure","cache_state_unverified"):break
    write(out/"summary.json",{"completed_utc":now(),"planned":len(jobs),"observed":sum(statuses.values()),
                             "statuses":statuses,"runs_sha256":sha256(out/"runs.jsonl")})
    if sum(statuses.values())!=len(jobs) or statuses!={"valid":len(jobs)}:raise SystemExit(1)


def add_dataframe_backend_parser(commands):
    a=commands.add_parser("dataframe-acquire",help="download and verify exact wheels; no target execution")
    a.add_argument("--lock",default=str(DEFAULT_LOCK));a.add_argument("--root",default=str(DEFAULT_ROOT))
    a.add_argument("--jobs",type=int,default=4);a.set_defaults(fn=lambda x:print(acquire(x.lock,x.root,x.jobs)))
    s=commands.add_parser("dataframe-stage-images",help="assemble offline OCI context; no builds or execution")
    s.add_argument("--lock",default=str(DEFAULT_LOCK));s.add_argument("--base",default=str(DEFAULT_BASE))
    s.add_argument("--root",default=str(DEFAULT_ROOT));s.add_argument("--output",required=True)
    s.set_defaults(fn=lambda x:print(stage_context(x.lock,x.base,x.root,x.output)))
    b=commands.add_parser("dataframe-build-images",help="explicit offline image builds (no workload execution)")
    b.add_argument("--context",required=True);b.add_argument("--output",required=True)
    b.add_argument("--pull-base",action="store_true",help="explicitly acquire only pinned base image")
    b.set_defaults(fn=lambda x:print(build_images(x.context,x.output,x.pull_base)))
    def common(p):
        p.add_argument("--protocol",default=str(DEFAULT_PROTOCOL));p.add_argument("--context",required=True)
        p.add_argument("--images",required=True);p.add_argument("--fixture",required=True)
        p.add_argument("--stage",choices=STAGES,required=True)
        p.add_argument("--cpus");p.add_argument("--output",required=True)
    v=commands.add_parser("dataframe-validate",help="untimed correctness-only containers (no benchmark)")
    common(v);v.add_argument("--tiny",action="store_true")
    v.add_argument("--timeout",type=int,default=900);v.set_defaults(fn=validate_campaign)
    r=commands.add_parser("dataframe-run",help="execute approved timing campaign; blocked without exact correctness reports")
    common(r);r.add_argument("--execute",action="store_true")
    r.add_argument("--approve-protocol-sha256",required=True)
    r.add_argument("--validation",required=True);r.add_argument("--tiny-fixture",required=True)
    r.add_argument("--tiny-validation",required=True);r.set_defaults(fn=run_campaign)
