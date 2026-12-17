#!/usr/bin/env python3
"""Run a collection unattended without systemd: for machines where you have no sudo.

Does what deploy/lh-collect@.service does, as a detached process that outlives the
shell (and an SSH logout, unless logind's KillUserProcesses=yes):

    python3 deploy/supervise.py start github      # lh collect github --set slice, detached
    python3 deploy/supervise.py start git --set slice
    python3 deploy/supervise.py start git --set census --refresh   # re-extract repos cloned before the freeze
    python3 deploy/supervise.py status            # both kinds: running?, restarts, last event
    python3 deploy/supervise.py stop github       # like Ctrl-C: open chunk committed, cursor saved

- Exit 0 means the run finished cleanly: the supervisor exits too.
- Any other exit (some repos failed, a crash) restarts the run 5 minutes later; it
  resumes from the saved cursors.
- One supervisor per kind, enforced with a lock file, so there is never a second
  GitHub request stream on the token.
- stop sends SIGINT to the run's process group and waits up to 3 minutes, then kills.
- The run's output (the journal, in systemd terms) and the supervisor's own events go
  to <data_dir>/logs/supervise-<kind>.log. lh still writes its own <kind>-<time>.log.

- start puts the supervisor and its run in their own systemd user scope
  (systemd-run --user --scope: your own per-user systemd, no root), lh-collect-<kind>,
  with a memory cap (MEMORY_MAX; --memory-max to change it). A run that hits the cap is
  killed alone, not the tmux pane or session it was started from, and not other users'
  processes; the supervisor survives it (OOMPolicy=continue) and restarts the run. After
  MAX_OOM_RESTARTS kills in a row it stops instead of looping. --no-scope starts it as
  before, without systemd. The scope ends with your last login session (no linger).

Not covered: starting again after a reboot. Run `start` again (or add an @reboot
crontab line); the lock makes a second start harmless.

Standard library only, so it runs with any python3.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
KINDS = ("git", "github")
RESTART_SEC = 300
STOP_TIMEOUT = 180
NICE = 5
# Caps per kind, for the 3.9 GB droplet shared with other users (2026-11-27: an uncapped git
# extraction of Linux ran the machine out of memory and took the whole tmux scope down).
MEMORY_MAX = {"git": "1536M", "github": "768M"}
MAX_OOM_RESTARTS = 3


def state_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    d = base / "little-helper" / "supervise"
    d.mkdir(parents=True, exist_ok=True)
    return d


def data_dir() -> Path:
    """data_dir from LH_DATA_DIR or config/local.yaml, read without PyYAML."""
    if os.environ.get("LH_DATA_DIR"):
        return Path(os.environ["LH_DATA_DIR"]).expanduser()
    local = REPO / "config" / "local.yaml"
    if local.exists():
        for line in local.read_text().splitlines():
            if line.startswith("data_dir:"):
                return Path(line.split(":", 1)[1].split("#", 1)[0].strip().strip("'\"")).expanduser()
    return REPO / "data"


def log_path(kind: str) -> Path:
    d = data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"supervise-{kind}.log"


def uv() -> str:
    found = Path.home() / ".local" / "bin" / "uv"
    return str(found) if found.exists() else "uv"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") + "Z"


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def try_lock(path: Path):
    """An exclusive lock held for the life of the returned file object, or None if taken."""
    f = open(path, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def cgroup_dir(pid: int | str = "self") -> Path | None:
    """The cgroup v2 directory of a process, or None (no cgroup v2, or the process is gone)."""
    try:
        for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines():
            if line.startswith("0::"):
                return Path("/sys/fs/cgroup") / line[3:].lstrip("/")
    except OSError:
        pass
    return None


def oom_kills(pid: int | str = "self") -> int:
    """Processes the kernel has killed for hitting this cgroup's memory cap."""
    d = cgroup_dir(pid)
    try:
        for line in (d / "memory.events").read_text().splitlines():
            if line.startswith("oom_kill "):
                return int(line.split()[1])
    except (OSError, TypeError, ValueError):
        pass
    return 0


def memory_line(pid) -> str:
    d = cgroup_dir(pid)
    vals = {}
    for f in ("memory.current", "memory.peak", "memory.max"):
        try:
            v = (d / f).read_text().strip()
            vals[f] = v if v == "max" else f"{int(v) / 2**20:,.0f} MB"
        except (OSError, TypeError, ValueError):
            return ""
    return (f"memory {vals['memory.current']} now, {vals['memory.peak']} peak, cap {vals['memory.max']}; "
            f"OOM kills {oom_kills(pid)} ({d.name})")


def scope_cmd(kind: str, memory_max: str) -> list[str]:
    """The systemd-run prefix that gives a supervisor its own capped user scope."""
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit=lh-collect-{kind}",
            f"--description=little-helper {kind} collection (deploy/supervise.py)",
            "-p", f"MemoryMax={memory_max}", "-p", "MemorySwapMax=0", "-p", "OOMPolicy=continue", "--"]


def locked(path: Path) -> bool:
    f = try_lock(path)
    if f is None:
        return True
    f.close()
    return False


class Supervisor:
    """Run `cmd` until it exits 0, restarting it `restart_sec` after any other exit."""

    def __init__(self, cmd: list[str], out, state_file: Path, *, restart_sec: float = RESTART_SEC,
                 stop_timeout: float = STOP_TIMEOUT, nice: int = NICE, cwd: Path = REPO,
                 oom_count=oom_kills, max_oom_restarts: int = MAX_OOM_RESTARTS):
        self.cmd, self.out, self.state_file = cmd, out, state_file
        self.restart_sec, self.stop_timeout, self.nice, self.cwd = restart_sec, stop_timeout, nice, cwd
        self.oom_count, self.max_oom_restarts = oom_count, max_oom_restarts
        self.child: subprocess.Popen | None = None
        self.stopping = False
        self.state = {"pid": os.getpid(), "cmd": cmd, "started": now(), "restarts": 0,
                      "runs": 0, "status": "starting", "last_exit": None, "event": ""}

    def event(self, msg: str, **fields) -> None:
        self.out.write(f"{now()} [supervise] {msg}\n")
        self.out.flush()
        self.state.update(fields, event=f"{now()} {msg}")
        _write_json(self.state_file, self.state)

    def request_stop(self, *_):
        if self.stopping:
            return
        self.stopping = True
        if self.child and self.child.poll() is None:
            self.out.write(f"{now()} [supervise] stop requested: SIGINT to the run\n")
            self.out.flush()
            try:
                os.killpg(self.child.pid, signal.SIGINT)
            except ProcessLookupError:
                pass

    def _spawn(self) -> subprocess.Popen:
        nice = self.nice
        return subprocess.Popen(
            self.cmd, cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=self.out, stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONUNBUFFERED": "1"}, start_new_session=True,
            preexec_fn=(lambda: os.nice(nice)) if nice else None)

    def _wait(self) -> int:
        deadline = None
        while True:
            try:
                return self.child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            if self.stopping:
                deadline = deadline or time.monotonic() + self.stop_timeout
                if time.monotonic() > deadline:
                    self.event(f"run did not stop within {self.stop_timeout:.0f}s: SIGKILL")
                    try:
                        os.killpg(self.child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while not self.stopping and time.monotonic() < end:
            time.sleep(min(1.0, end - time.monotonic()))

    def run(self) -> int:
        oom_streak = 0
        while True:
            ooms_before = self.oom_count()
            self.state["runs"] += 1
            self.child = self._spawn()
            self.event(f"run {self.state['runs']} started (pid {self.child.pid}): {' '.join(self.cmd)}",
                       status="running", child_pid=self.child.pid)
            if self.stopping:  # a stop that arrived while spawning
                os.killpg(self.child.pid, signal.SIGINT)
            rc = self._wait()
            self.state["last_exit"] = rc
            if self.stopping:
                self.event(f"run exited with status {rc} after a stop request; supervisor stopped",
                           status="stopped", child_pid=None)
                return rc
            if rc == 0:
                self.event("run finished cleanly (exit 0); supervisor done", status="finished", child_pid=None)
                return 0
            if self.oom_count() > ooms_before:
                oom_streak += 1
                if oom_streak >= self.max_oom_restarts:
                    self.event(f"run exited with status {rc}, killed at the memory cap {oom_streak} runs in a row; "
                               "not restarting (see the run's log for the repo it was on)",
                               status="stopped: memory cap", child_pid=None)
                    return rc
                self.event(f"run hit the memory cap ({oom_streak} in a row)")
            else:
                oom_streak = 0
            self.state["restarts"] += 1
            self.event(f"run exited with status {rc}; restart {self.state['restarts']} in {self.restart_sec:.0f}s",
                       status="waiting to restart", child_pid=None)
            self._sleep(self.restart_sec)
            if self.stopping:
                self.event("stopped while waiting to restart", status="stopped")
                return rc


# ------------------------------------------------------------------ commands

def cmd_for(kind: str, project_set: str, refresh: bool = False) -> list[str]:
    return [uv(), "run", "--frozen", "lh", "collect", kind, "--set", project_set] + (["--refresh"] if refresh else [])


def do_run(kind: str, project_set: str, refresh: bool = False) -> int:
    sd = state_dir()
    lock = try_lock(sd / f"{kind}.lock")
    if lock is None:
        print(f"a {kind} supervisor is already running", file=sys.stderr)
        return 2
    with open(log_path(kind), "a") as out:
        sup = Supervisor(cmd_for(kind, project_set, refresh), out, sd / f"{kind}.json")
        signal.signal(signal.SIGTERM, sup.request_stop)
        signal.signal(signal.SIGINT, sup.request_stop)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        return sup.run()


def do_start(kind: str, project_set: str, memory_max: str | None = None, scope: bool = True,
             refresh: bool = False) -> int:
    sd = state_dir()
    if locked(sd / f"{kind}.lock"):
        print(f"{kind}: already running (pid {_read_json(sd / f'{kind}.json').get('pid')})")
        return 0
    cmd = [sys.executable, str(Path(__file__).resolve()), "run", kind, "--set", project_set] + (["--refresh"] if refresh else [])
    if scope:
        if not shutil.which("systemd-run"):
            print(f"{kind}: systemd-run not found; use --no-scope to start without a memory cap", file=sys.stderr)
            return 1
        cmd = scope_cmd(kind, memory_max or MEMORY_MAX[kind]) + cmd
    with open(log_path(kind), "a") as out:
        p = subprocess.Popen(cmd,
                             cwd=REPO, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                             start_new_session=True, close_fds=True)
    for _ in range(50):
        time.sleep(0.1)
        if locked(sd / f"{kind}.lock"):
            cap = f" in scope lh-collect-{kind}.scope, memory cap {memory_max or MEMORY_MAX[kind]}" if scope else ""
            print(f"{kind}: started supervisor pid {p.pid}{cap}; log {log_path(kind)}")
            return 0
        if p.poll() is not None:
            break
    print(f"{kind}: supervisor did not start (exit {p.poll()}); see {log_path(kind)}", file=sys.stderr)
    return 1


def do_stop(kind: str) -> int:
    sd = state_dir()
    st = _read_json(sd / f"{kind}.json")
    if not locked(sd / f"{kind}.lock") or not st.get("pid"):
        print(f"{kind}: not running")
        return 0
    os.kill(st["pid"], signal.SIGTERM)
    print(f"{kind}: stopping (the run commits its open chunk first; up to {STOP_TIMEOUT}s)...", flush=True)
    for _ in range(STOP_TIMEOUT + 30):
        if not locked(sd / f"{kind}.lock"):
            print(f"{kind}: stopped")
            return 0
        time.sleep(1)
    print(f"{kind}: still running after {STOP_TIMEOUT + 30}s", file=sys.stderr)
    return 1


def do_status(kinds) -> int:
    sd = state_dir()
    for kind in kinds:
        st = _read_json(sd / f"{kind}.json")
        running = locked(sd / f"{kind}.lock")
        if not st:
            print(f"{kind}: never started")
            continue
        ended = str(st.get("status")).startswith(("finished", "stopped"))  # incl. "stopped: memory cap"
        status = st.get("status") if running or ended else f"DEAD (last status: {st.get('status')})"
        print(f"{kind}: {status}; supervisor pid {st.get('pid')} since {st.get('started')}; "
              f"runs {st.get('runs')}, restarts {st.get('restarts')}, last exit {st.get('last_exit')}")
        print(f"  last event: {st.get('event')}")
        if running and memory_line(st.get("pid")):
            print(f"  {memory_line(st.get('pid'))}")
        print(f"  log: {log_path(kind)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="action", required=True)
    for action in ("start", "run"):
        p = sub.add_parser(action)
        p.add_argument("kind", choices=KINDS)
        p.add_argument("--set", default=os.environ.get("LH_SET", "slice"), dest="project_set")
        p.add_argument("--refresh", action="store_true",
                       help="git: re-extract only repos cloned before the study freeze (lh collect git --refresh)")
        if action == "start":
            p.add_argument("--memory-max", help="memory cap for the scope, e.g. 2G (default: MEMORY_MAX)")
            p.add_argument("--no-scope", action="store_true", help="start without systemd-run (no memory cap)")
    sub.add_parser("stop").add_argument("kind", choices=KINDS)
    sub.add_parser("status").add_argument("kind", choices=KINDS, nargs="*")
    a = ap.parse_args(argv)
    if a.action == "start":
        return do_start(a.kind, a.project_set, a.memory_max, scope=not a.no_scope, refresh=a.refresh)
    if a.action == "run":
        return do_run(a.kind, a.project_set, refresh=a.refresh)
    if a.action == "stop":
        return do_stop(a.kind)
    return do_status(a.kind or KINDS)


if __name__ == "__main__":
    sys.exit(main())
