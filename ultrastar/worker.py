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
        q.put(("error", f"{e}\n{traceback.format_exc()}"))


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
    def __init__(self, target=DEFAULT_TARGET):
        self.target = target
        self.proc = None
        self.q = None
        self.stopped = False

    def start(self, opts):
        ctx = mp.get_context("spawn")          # same behaviour on Windows and Linux
        self.q = ctx.Queue()
        self.stopped = False
        # not a daemon: the run starts its own helper processes (parallel
        # pitch tracking); stop() and closing the window kill the whole tree
        self.proc = ctx.Process(target=_child, args=(self.target, opts, self.q),
                                daemon=False)
        self.proc.start()

    def running(self):
        return self.proc is not None and self.proc.is_alive()

    def poll(self):
        """All messages waiting right now: [(kind, text)].  Adds ("error", ...)
        if the process died without reporting (crash or kill)."""
        out = []
        if self.q is None:
            return out
        while True:
            try:
                out.append(self.q.get_nowait())
            except (queue.Empty, OSError, ValueError):
                break
        if self.proc is not None and any(k in ("done", "error") for k, _ in out):
            self.proc.join(timeout=2)              # it is exiting; let it finish
            self.proc = None                       # finished: nothing more to report
            return out
        if (self.proc is not None and not self.proc.is_alive()
                and not any(k in ("done", "error") for k, _ in out)):
            try:                                   # last messages may still be in flight
                out.append(self.q.get(timeout=0.5))
            except (queue.Empty, OSError, ValueError):
                pass
            if not any(k in ("done", "error") for k, _ in out):
                msg = "stopped" if self.stopped else (
                    f"worker ended unexpectedly (exit code {self.proc.exitcode})")
                out.append(("stopped" if self.stopped else "error", msg))
            self.proc = None
        return out

    def stop(self):
        if self.running():
            self.stopped = True
            kill_tree(self.proc.pid)
            self.proc.join(timeout=5)


if __name__ == "__main__":       # pragma: no cover - manual check
    sys.exit("import this module; it has no command line")
