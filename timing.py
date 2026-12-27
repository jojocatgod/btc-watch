"""Time budget and per-source timing for one collector run.

The workflow kills a run after 4 minutes and then nothing is saved. A socket timeout alone does not
prevent that: it only limits each read, so a source that trickles data can hold a run for minutes.
`call()` stops one source after `limit` seconds of wall time; TOTAL caps all sources together, which
leaves time to write and push the data that did arrive."""
import signal
import threading
import time
import urllib.parse
import urllib.request

TOTAL = 160       # seconds for all sources in one run
LIMIT = 30        # default seconds for one source


class SourceTimeout(BaseException):
    """BaseException, so the `except Exception: continue` loops inside a source cannot swallow it."""


class Budget:
    def __init__(self, total=TOTAL):
        self.t0 = time.monotonic()
        self.total = total
        self.secs = {}      # source -> seconds
        self.hosts = {}     # host -> seconds waiting for a response
        self.stopped = []   # sources cut off or skipped

    def elapsed(self):
        return time.monotonic() - self.t0

    def call(self, name, fn, limit=LIMIT):
        """fn() with a hard time limit. Raises TimeoutError when it was stopped or no time is left.
        Calls can be nested: the outer limit keeps running and also caps the inner one."""
        limit = min(limit, self.total - self.elapsed())
        if limit <= 0:
            self.stopped.append(name)
            raise TimeoutError("skipped: run time budget used up")
        start = time.monotonic()
        # signals only work on the main thread of a POSIX system; elsewhere just measure
        hard = hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()

        def stop(*_):
            raise SourceTimeout()
        old = signal.signal(signal.SIGALRM, stop) if hard else None
        outer = signal.getitimer(signal.ITIMER_REAL)[0] if hard else 0
        if outer:
            limit = min(limit, outer)
        try:
            try:
                if hard:
                    signal.setitimer(signal.ITIMER_REAL, limit)
                return fn()
            finally:
                if hard:
                    signal.setitimer(signal.ITIMER_REAL, 0)
                    signal.signal(signal.SIGALRM, old)
                    if outer:
                        signal.setitimer(signal.ITIMER_REAL, max(outer - (time.monotonic() - start), 0.01))
        except SourceTimeout:
            self.stopped.append(name)
            if outer and time.monotonic() - start >= outer - 0.02:
                raise  # the outer limit is used up as well: stop that source too
            raise TimeoutError(f"stopped after {limit:.0f}s") from None
        finally:
            self.secs[name] = round(self.secs.get(name, 0) + time.monotonic() - start, 1)

    def local(self, name, fn):
        """Time a pure computation; never cut off or skipped."""
        start = time.monotonic()
        try:
            return fn()
        finally:
            self.secs[name] = round(time.monotonic() - start, 1)

    def watch_hosts(self):
        """Wrap urlopen to add up the waiting time per host (response headers only, not the body)."""
        real = urllib.request.urlopen

        def urlopen(req, *a, **k):
            host = urllib.parse.urlsplit(req if isinstance(req, str) else req.full_url).hostname
            t = time.monotonic()
            try:
                return real(req, *a, **k)
            finally:
                self.hosts[host] = self.hosts.get(host, 0) + time.monotonic() - t
        urllib.request.urlopen = urlopen

    def report(self):
        top = lambda d, least: {k: round(v, 1) for k, v in sorted(d.items(), key=lambda x: -x[1]) if v >= least}
        return {"total": round(self.elapsed(), 1), "stopped": list(self.stopped),
                "src": top(self.secs, 1), "hosts": top(self.hosts, 1)}
