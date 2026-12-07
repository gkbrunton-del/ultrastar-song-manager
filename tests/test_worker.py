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


def test_poll_and_stop_never_wait_on_the_process(monkeypatch):
    """poll() and stop() run on the Tk thread: no join(timeout), no blocking
    queue read, no waiting for taskkill (F7)."""
    import threading
    job = worker.Job(f"{__name__}:ok_job")
    job.start("x")
    msgs = collect(job)
    assert ("done", "out/song.txt") in msgs and not job.running()
    # a process that died without a word is reported over later polls
    job2 = worker.Job(f"{__name__}:ok_job")

    class Dead:
        exitcode, pid = 3, 0

        def is_alive(self):
            return False

        def join(self, timeout=None):
            assert timeout == 0
    import queue as _q
    job2.q, job2.proc = _q.Queue(), Dead()
    t0 = time.time()
    assert job2.poll() == [] and time.time() - t0 < 0.2
    time.sleep(job2.GRACE_S)
    out = job2.poll()
    assert out and out[0][0] == "error" and "exit code 3" in out[0][1]
    # stop() hands taskkill to a thread of its own
    killed, release = [], threading.Event()
    monkeypatch.setattr(worker, "kill_tree", lambda pid: (release.wait(5), killed.append(pid)))

    class Alive(Dead):
        pid = 4242

        def is_alive(self):
            return True
    job3 = worker.Job()
    job3.proc = Alive()
    t0 = time.time()
    job3.stop()
    assert time.time() - t0 < 0.5 and job3.stopped and killed == []
    release.set()
    for _ in range(50):
        if killed:
            break
        time.sleep(0.02)
    assert killed == [4242]


def test_an_error_that_explains_itself_has_no_traceback(monkeypatch):
    from ultrastar.sources import video

    def boom(opts, log):
        raise video.AgeRestricted()

    def other(opts, log):
        raise ValueError("bug")
    got = []
    q = type("Q", (), {"put": lambda self, x: got.append(x)})()
    for fn in (boom, other):
        monkeypatch.setattr(worker, "_resolve", lambda target, fn=fn: fn)
        worker._child("x:y", None, q)
    assert got[0] == ("error", video.AGE_RESTRICTED)
    assert got[1][0] == "error" and "Traceback" in got[1][1]
