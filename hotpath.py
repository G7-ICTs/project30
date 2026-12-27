"""Hot path (5.2): in-memory stand-in for the Redis store. Aggregates use EVENT time."""
from collections import Counter, defaultdict

import statistics
import time

from .schema import DIMENSIONS, parse_ts, validate, iso

W = {"view": 1, "click": 1, "add_to_cart": 3, "purchase": 5}
TREND_W = {"view": 1, "add_to_cart": 3, "purchase": 5}
INITIAL_STOCK = 60                      # simulated inventory per product


class HotStore:
    def __init__(self, count_rates=True):
        self.count_rates = count_rates             # False while preloading history
        self._rate = {"ev": Counter(), "ord": Counter()}   # wall-clock seconds -> count (throughput)
        self.last_in = time.time()
        self.seen = set()
        self.events = self.unique = self.dups = self.invalid = self.late = 0
        self.revenue = 0.0
        self.min_rev = defaultdict(float)
        self.cat_rev = defaultdict(float)
        self.hour_cat = defaultdict(float)
        self.last_seen = {}
        self.view_s, self.cart_s, self.buy_s = set(), set(), set()
        self.trend = defaultdict(Counter)          # minute -> product -> points
        self.recent = defaultdict(list)            # user -> last 20 viewed
        self.user_items = defaultdict(dict)        # user -> product -> weight
        self.bought = defaultdict(set)
        self.sales = Counter()
        self.category_of = {}
        self.clock = 0.0                           # newest event time seen
        self.slices = {d: defaultdict(float) for d in DIMENSIONS}   # revenue by channel/device/region
        self.orders = defaultdict(int)             # minute -> successful purchases
        self.failed = defaultdict(int)             # minute -> payment_failed events

    def process(self, e):
        """Returns 'ok', 'dup' or 'invalid'."""
        self.events += 1
        self.last_in = time.time()
        self._tick("ev")
        if validate(e):
            self.invalid += 1
            return "invalid"
        if e["event_id"] in self.seen:
            self.dups += 1
            return "dup"
        self.seen.add(e["event_id"])
        self.unique += 1
        t, typ, u, p = parse_ts(e["ts"]), e["type"], e["user_id"], e.get("product_id")
        if self.clock and self.clock - t > 120:
            self.late += 1
        self.clock = max(self.clock, t)
        sid = e["session_id"]
        self.last_seen[sid] = max(self.last_seen.get(sid, 0), t)
        {"view": self.view_s, "add_to_cart": self.cart_s, "purchase": self.buy_s}.get(typ, set()).add(sid)
        m = int(t // 60)
        if p:
            self.category_of[p] = e["category"]
            if typ in TREND_W:
                self.trend[m][p] += TREND_W[typ]
            if typ in W:
                self.user_items[u][p] = max(self.user_items[u].get(p, 0), W[typ])
        if typ == "payment_failed":
            self.failed[m] += 1
        if typ == "view":
            r = self.recent[u]
            r.append(p)
            del r[:-20]
        if typ == "purchase":
            v = e["price"] * e["qty"]
            self.revenue += v
            self.min_rev[m] += v
            self.cat_rev[e["category"]] += v
            self.hour_cat[(iso(t)[:13], e["category"])] += v
            self.bought[u].add(p)
            self.sales[p] += e["qty"]
            self.orders[m] += 1
            self._tick("ord")
            for d in DIMENSIONS:
                if e.get(d):
                    self.slices[d][e[d]] += v
        return "ok"

    def _tick(self, kind):
        if self.count_rates:
            self._rate[kind][int(time.time())] += 1

    def rate(self, kind, window):
        """Events in the last `window` whole seconds (wall clock), pruning old buckets."""
        n, c = int(time.time()), self._rate[kind]
        for k in [k for k in c if k < n - 130]:
            del c[k]
        return sum(c.get(s, 0) for s in range(n - window, n))

    def reset(self):
        """Clean cold start without restarting the server."""
        cr = self.count_rates
        self.__init__(count_rates=cr)

    def active_sessions(self):
        return sum(1 for t in self.last_seen.values() if t >= self.clock - 300)

    def trending(self, minutes=15, k=None):
        now, tot = int(self.clock // 60), Counter()
        for m in range(now - minutes + 1, now + 1):
            tot.update(self.trend.get(m, {}))
        return dict(tot.most_common(k))

    def funnel(self):
        return {"viewed": len(self.view_s), "cart": len(self.cart_s), "bought": len(self.buy_s)}

    def snapshot(self):
        f, now = self.funnel(), int(self.clock // 60)
        return {
            "kpis": {"revenue": round(self.revenue, 2), "events": self.events, "unique": self.unique,
                     "duplicates": self.dups, "late": self.late, "invalid": self.invalid,
                     "active_sessions": self.active_sessions(),
                     "conversion": round(f["bought"] / f["viewed"], 4) if f["viewed"] else 0,
                     "cart_abandonment": round(1 - f["bought"] / f["cart"], 4) if f["cart"] else 0},
            "funnel": f,
            "trending": [{"product_id": p, "category": self.category_of.get(p), "score": s}
                         for p, s in self.trending(15, 10).items()],
            "revenue_series": [{"minute": iso(m * 60)[:16], "revenue": round(self.min_rev.get(m, 0), 2)}
                               for m in range(now - 14, now + 1)] if self.clock else [],
            "revenue_by_category": {c: round(v, 2) for c, v in self.cat_rev.items()},
            "slices": {d: {k: round(v, 2) for k, v in s.items()} for d, s in self.slices.items()},
            "alerts": self.alerts(),
            "rates": {"events_per_s": round(self.rate("ev", 10) / 10, 1), "orders_per_min": self.rate("ord", 60)},
            "seconds_since_event": round(time.time() - self.last_in, 1),
        }

    def alerts(self):
        """Rule + z-score alerts. Uses the event-time clock, so it also works on replays."""
        out, now = [], int(self.clock // 60)
        if not self.clock:
            return out
        f = sum(self.failed.get(m, 0) for m in range(now - 4, now + 1))
        o = sum(self.orders.get(m, 0) for m in range(now - 4, now + 1))
        if f + o >= 15 and f / (f + o) > 0.15:
            out.append({"type": "payment_failures", "severity": "high",
                        "message": f"{f} of {f + o} payment attempts failed in the last 5 min"})
        hist = [self.min_rev.get(m, 0) for m in range(now - 11, now - 1)]    # previous 10 full minutes
        last = self.min_rev.get(now - 1, 0)
        sd = statistics.pstdev(hist)
        if sd > 0 and abs(last - statistics.mean(hist)) / sd > 3:
            out.append({"type": "revenue_anomaly", "severity": "medium",
                        "message": f"Revenue last minute ${last:,.0f} vs recent mean ${statistics.mean(hist):,.0f} (z>3)"})
        low = sorted(p for p, q in self.sales.items() if INITIAL_STOCK - q <= 5)
        if low:
            out.append({"type": "low_stock", "severity": "medium",
                        "message": f"{len(low)} product(s) at or below 5 units: {', '.join(low[:5])}"})
        return out

    def history(self):
        return [{"hour": h, "category": c, "revenue": round(v, 2)} for (h, c), v in sorted(self.hour_cat.items())]
