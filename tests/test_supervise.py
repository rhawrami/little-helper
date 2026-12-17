"""deploy/supervise.py: the systemd-less runner (restart on failure, stop like Ctrl-C, one per kind)."""

import importlib.util
import signal
import sys
import threading
import time
from pathlib import Path

spec = importlib.util.spec_from_file_location("supervise", Path(__file__).resolve().parents[1] / "deploy" / "supervise.py")
supervise = importlib.util.module_from_spec(spec)
spec.loader.exec_module(supervise)



def make(tmp_path, script: str, **kw):
    out = open(tmp_path / "out.log", "a+")
    cmd = [sys.executable, "-c", script]
    sup = supervise.Supervisor(cmd, out, tmp_path / "state.json", nice=0, cwd=tmp_path, **kw)
    return sup, out


def test_restarts_after_failure_until_clean_exit(tmp_path):
    # Fails twice, then finishes: like a run where some repos failed and were resumed.
    script = ("import pathlib,sys; p=pathlib.Path('n'); n=int(p.read_text()) if p.exists() else 0; "
              "p.write_text(str(n+1)); sys.exit(1 if n < 2 else 0)")
    sup, out = make(tmp_path, script, restart_sec=0.05)
    assert sup.run() == 0
    assert sup.state["runs"] == 3 and sup.state["restarts"] == 2 and sup.state["status"] == "finished"
    out.seek(0)
    assert out.read().count("restart") == 2


def test_clean_exit_does_not_restart(tmp_path):
    sup, _ = make(tmp_path, "pass", restart_sec=0.05)
    assert sup.run() == 0
    assert sup.state["runs"] == 1 and sup.state["restarts"] == 0


def test_stop_sends_sigint_and_waits_for_the_run_to_save(tmp_path):
    # The run catches SIGINT, "commits its chunk" and exits 130, as lh does.
    script = ("import time,sys,pathlib\n"
              "try:\n    time.sleep(30)\n"
              "except KeyboardInterrupt:\n    pathlib.Path('saved').write_text('ok'); sys.exit(130)\n")
    sup, _ = make(tmp_path, script, restart_sec=60)
    threading.Timer(0.5, sup.request_stop).start()
    t = time.monotonic()
    assert sup.run() == 130
    assert time.monotonic() - t < 10
    assert (tmp_path / "saved").read_text() == "ok"
    assert sup.state["status"] == "stopped" and sup.state["restarts"] == 0


def test_stop_while_waiting_to_restart(tmp_path):
    sup, _ = make(tmp_path, "import sys; sys.exit(1)", restart_sec=60)
    threading.Timer(0.5, sup.request_stop).start()
    t = time.monotonic()
    sup.run()
    assert time.monotonic() - t < 10
    assert sup.state["status"] == "stopped" and sup.state["runs"] == 1


def test_stop_kills_a_run_that_ignores_sigint(tmp_path):
    script = "import signal,time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(30)"
    sup, _ = make(tmp_path, script, stop_timeout=1)
    threading.Timer(0.5, sup.request_stop).start()
    assert sup.run() == -signal.SIGKILL


def test_one_supervisor_per_kind(tmp_path):
    lock = tmp_path / "github.lock"
    held = supervise.try_lock(lock)
    assert held is not None
    assert supervise.try_lock(lock) is None and supervise.locked(lock)
    held.close()
    assert not supervise.locked(lock)


def test_a_run_killed_at_the_memory_cap_is_restarted_then_given_up(tmp_path):
    calls = iter(range(1000))  # the kill counter rises during every run: each one hit the cap
    sup, _ = make(tmp_path, "import sys; sys.exit(137)", restart_sec=0, max_oom_restarts=3,
                  oom_count=lambda: next(calls))
    assert sup.run() == 137
    assert sup.state["status"] == "stopped: memory cap" and sup.state["runs"] == 3


def test_failures_not_from_the_cap_keep_restarting(tmp_path):
    script = ("import pathlib,sys; p=pathlib.Path('n'); n=int(p.read_text()) if p.exists() else 0; "
              "p.write_text(str(n+1)); sys.exit(0 if n >= 4 else 1)")
    sup, _ = make(tmp_path, script, restart_sec=0, max_oom_restarts=2, oom_count=lambda: 0)
    assert sup.run() == 0 and sup.state["runs"] == 5


def test_scope_command_caps_memory_and_survives_the_kill():
    cmd = supervise.scope_cmd("git", "1536M")
    assert cmd[:3] == ["systemd-run", "--user", "--scope"] and cmd[-1] == "--"
    assert "MemoryMax=1536M" in cmd and "OOMPolicy=continue" in cmd and "--unit=lh-collect-git" in cmd
    assert not any(c.startswith(("--uid", "--system")) for c in cmd)  # never another user's or root's manager


def test_status_reports_a_stop_at_the_cap_as_stopped_not_dead(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(supervise, "state_dir", lambda: tmp_path)
    supervise._write_json(tmp_path / "git.json", {"pid": 1, "status": "stopped: memory cap", "event": "e"})
    supervise.do_status(["git"])
    out = capsys.readouterr().out
    assert "git: stopped: memory cap" in out and "DEAD" not in out
