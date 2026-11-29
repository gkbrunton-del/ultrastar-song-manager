"""The generation worker process: messages, errors, and Stop killing the
whole process tree (as Demucs runs as a subprocess of the worker)."""
import os
import subprocess
import sys
import time

from ultrastar import worker


# targets run in the child process; spawn re-imports this module there
def ok_job(opts, log):
    log(f"hello {opts}")
    return "out/song.txt"


def failing_job(opts, log):
    log("about to fail")
    raise RuntimeError("boom")


def square(x):
    return x * x


def pool_job(opts, log):
    """Parallel pitch tracking starts helper processes from inside the worker."""
    from ultrastar.pitch import _parallel
    return str(sum(_parallel(square, [1, 2, 3], 2, log)))


def slow_job(opts, log):
    """Starts a long-running grandchild (stands in for Demucs) and waits."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(opts, "w") as f:
        f.write(str(p.pid))
    log("started")
    p.wait()
    return "never"


def collect(job, timeout=60, until=("done", "error", "stopped")):
    msgs, t0 = [], time.time()
    while time.time() - t0 < timeout:
        msgs += job.poll()
        if any(k in until for k, _ in msgs):
            return msgs
        time.sleep(0.05)
    raise AssertionError(f"timed out: {msgs}")


def alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True,
                             text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:                                    # a zombie is dead for our purposes
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except OSError:
        return True


def test_job_reports_log_and_result():
    job = worker.Job(f"{__name__}:ok_job")
    job.start("opts!")
    msgs = collect(job)
    assert ("log", "hello opts!") in msgs and ("done", "out/song.txt") in msgs
    assert not job.running()
    time.sleep(0.3)
    assert job.poll() == []           # no "ended unexpectedly" after a clean finish


def test_job_reports_errors_with_traceback():
    job = worker.Job(f"{__name__}:failing_job")
    job.start(None)
    msgs = collect(job)
    err = [t for k, t in msgs if k == "error"]
    assert ("log", "about to fail") in msgs and err and "boom" in err[0]
    assert "Traceback" in err[0]


def test_stop_kills_worker_and_its_subprocesses(tmp_path):
    pidfile = tmp_path / "pid"
    job = worker.Job(f"{__name__}:slow_job")
    job.start(str(pidfile))
    collect(job, until=("log",))
    grandchild = int(pidfile.read_text())
    assert job.running() and alive(grandchild)
    job.stop()
    msgs = collect(job)
    assert ("stopped", "stopped") in msgs
    assert not job.running()
    for _ in range(50):
        if not alive(grandchild):
            break
        time.sleep(0.1)
    assert not alive(grandchild)


def test_worker_can_start_helper_processes():
    job = worker.Job(f"{__name__}:pool_job")
    job.start(None)
    msgs = collect(job)
    assert ("done", "14") in msgs, msgs
    assert not any("unavailable" in t for _, t in msgs)
