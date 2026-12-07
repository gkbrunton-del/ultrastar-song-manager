"""Run a long job (normally pipeline.generate) in a separate process.

The GUI used a thread, but librosa/numpy/Whisper hold Python's GIL for long
stretches, so Windows marked the window "Not Responding".  A child process has
its own interpreter, so the GUI stays live, and Stop can kill the whole job,
including the Demucs subprocess it started.

    job = Job()                     # target defaults to pipeline.generate
    job.start(opts)
    for kind, text in job.poll():   # ("log", msg) / ("done", txt) / ("error", msg)
        ...
    job.stop()
"""
import importlib
import multiprocessing as mp
import os
import queue
import signal
import subprocess
import sys

DEFAULT_TARGET = "ultrastar.pipeline:generate"


def _resolve(target):
    mod, _, fn = target.partition(":")
    return getattr(importlib.import_module(mod), fn)


def _child(target, opts, q):
    """Runs in the worker process."""
    if os.name != "nt":
        os.setpgrp()            # own process group: stop() kills it and its children
    try:
        import ultrastar  # noqa: F401  registers CUDA DLL folders first on Windows
        fn = _resolve(target)
        result = fn(opts, lambda msg: q.put(("log", str(msg))))
        q.put(("done", result or ""))
    except BaseException as e:  # noqa: B902 - report everything to the GUI
        import traceback
        # an error that explains itself (a video YouTube won't let us download)
        # needs no traceback in the log
        q.put(("error", str(e) if getattr(e, "expected", False)
               else f"{e}\n{traceback.format_exc()}"))


def kill_tree(pid):
    """Kill a process and everything it started (Demucs, ffmpeg...)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True, creationflags=0x08000000)  # no console window
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class Job:
    """poll() and stop() never wait (they run on the Tk thread): a process
    that has reported is left to exit on its own, one that died silently is
    given GRACE_S for its last messages over later polls, and stop() kills the
    tree on a thread of its own."""
    GRACE_S = 0.5

    def __init__(self, target=DEFAULT_TARGET):
        self.target = target
        self.proc = None
        self.q = None
        self.stopped = False
        self._exiting = []          # finished processes not yet joined
        self._dead_since = None     # when proc was first seen dead without a report

    def start(self, opts):
        ctx = mp.get_context("spawn")          # same behaviour on Windows and Linux
        self.q = ctx.Queue()
        self.stopped = False
        self._dead_since = None
        # not a daemon: the run starts its own helper processes (parallel
        # pitch tracking); stop() and closing the window kill the whole tree
        self.proc = ctx.Process(target=_child, args=(self.target, opts, self.q),
                                daemon=False)
        self.proc.start()

    def running(self):
        return self.proc is not None and self.proc.is_alive()

    def _reap(self):
        """join(0) the processes that have reported and are exiting."""
        for p in list(self._exiting):
            p.join(0)
            if not p.is_alive():
                self._exiting.remove(p)

    def poll(self):
        """All messages waiting right now: [(kind, text)].  Adds ("error", ...)
        if the process died without reporting (crash or kill).  Never blocks."""
        import time
        out = []
        self._reap()
        if self.q is None:
            return out
        while True:
            try:
                out.append(self.q.get_nowait())
            except (queue.Empty, OSError, ValueError):
                break
        reported = any(k in ("done", "error") for k, _ in out)
        if self.proc is not None and reported:
            self._exiting.append(self.proc)        # it is exiting; reaped later
            self.proc = None                       # finished: nothing more to report
            self._reap()
            return out
        if self.proc is not None and not self.proc.is_alive():
            now = time.monotonic()
            if self._dead_since is None:           # last messages may still be in flight
                self._dead_since = now
            if self.stopped or now - self._dead_since >= self.GRACE_S:
                msg = "stopped" if self.stopped else (
                    f"worker ended unexpectedly (exit code {self.proc.exitcode})")
                out.append(("stopped" if self.stopped else "error", msg))
                self.proc.join(0)
                self.proc = None
        return out

    def stop(self):
        """Kill the job's process tree; poll() reports ("stopped", ...) once
        it is gone.  taskkill runs on a (non-daemon) thread, so it finishes
        even when the window is closing."""
        if self.running():
            import threading
            self.stopped = True
            threading.Thread(target=kill_tree, args=(self.proc.pid,), daemon=False).start()


if __name__ == "__main__":       # pragma: no cover - manual check
    sys.exit("import this module; it has no command line")
