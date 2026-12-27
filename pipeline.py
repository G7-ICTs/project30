"""Local stand-in for Kinesis shards: crc32(session_id) -> shard, batches of 100, arrival order."""
import time
import zlib

from .hotpath import HotStore
from .schema import parse_ts


def shard_of(session_id, shards=4):
    return zlib.crc32(session_id.encode()) % shards


class Pipeline:
    def __init__(self, hot, cold=None, shards=4, batch=100):
        self.hot, self.cold, self.shards, self.batch = hot, cold, shards, batch
        self.buf = [[] for _ in range(shards)]

    def _flush(self, s):
        for e in self.buf[s]:
            status = self.hot.process(e)
            if self.cold and status != "invalid":     # invalid events never reach the warehouse
                self.cold.write(e)
        self.buf[s] = []

    def put(self, e):
        s = shard_of(e.get("session_id") or "", self.shards)
        self.buf[s].append(e)
        if len(self.buf[s]) >= self.batch:
            self._flush(s)

    def drain(self):
        for s in range(self.shards):
            self._flush(s)

    def run(self, events):
        t0 = time.perf_counter()
        for e in events:
            self.put(e)
        self.drain()
        dt = time.perf_counter() - t0
        return {"seconds": round(dt, 3), "events_per_s": round(len(events) / dt)}


def _pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def latency_test(events, rate=2000, seconds=8, window=1.0, batch=100, shards=4):
    """Event-to-hot-store latency at a fixed arrival rate. window=None processes immediately."""
    events = events[: rate * seconds]
    hot, buf, first, lat = HotStore(), [[] for _ in range(shards)], [None] * shards, []

    def flush(s, t_flush):
        t0 = time.perf_counter()
        for _, e in buf[s]:
            hot.process(e)
        proc = time.perf_counter() - t0
        lat.extend(t_flush - a + proc for a, _ in buf[s])
        buf[s], first[s] = [], None

    for i, e in enumerate(events):
        t = i / rate
        if window is None:
            t0 = time.perf_counter()
            hot.process(e)
            lat.append(time.perf_counter() - t0)
            continue
        for s in range(shards):                      # window timers that expired before this arrival
            if buf[s] and first[s] + window <= t:
                flush(s, first[s] + window)
        s = shard_of(e["session_id"], shards)
        if not buf[s]:
            first[s] = t
        buf[s].append((t, e))
        if len(buf[s]) >= batch:
            flush(s, t)
    for s in range(shards):
        if buf[s]:
            flush(s, first[s] + window)
    ms = [x * 1000 for x in lat]
    return {"events": len(events), "p50_ms": round(_pct(ms, .5), 1), "p95_ms": round(_pct(ms, .95), 1),
            "p99_ms": round(_pct(ms, .99), 1), "max_ms": round(max(ms), 1)}
