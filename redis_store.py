"""Hot path on Redis (AWS path, written but not run: needs a Redis server)."""
import json

from .hotpath import TREND_W, W
from .schema import parse_ts, validate


class RedisHotStore:
    def __init__(self, r):
        self.r = r      # redis.Redis(host=..., decode_responses=True)

    def process(self, e):
        if validate(e):
            return "invalid"
        if not self.r.set("seen:" + e["event_id"], 1, nx=True, ex=86400):    # dedupe: SET NX
            return "dup"
        t, typ, p, sid, u = parse_ts(e["ts"]), e["type"], e.get("product_id"), e["session_id"], e["user_id"]
        m = int(t // 60)
        pipe = self.r.pipeline()
        pipe.hincrby("stats", "events", 1)
        pipe.zadd("sessions:active", {sid: t})
        if typ == "view":
            pipe.sadd("funnel:view", sid)
            pipe.lpush("recent:" + u, p)
            pipe.ltrim("recent:" + u, 0, 19)
        if typ == "add_to_cart":
            pipe.sadd("funnel:cart", sid)
        if p and typ in TREND_W:
            pipe.zincrby(f"trending:{m}", TREND_W[typ], p)
            pipe.expire(f"trending:{m}", 3600)
        if typ == "purchase":
            v = e["price"] * e["qty"]
            pipe.sadd("funnel:buy", sid)
            pipe.hincrbyfloat("stats", "revenue", v)
            pipe.hincrbyfloat(f"rev:minute:{m}", "total", v)
            pipe.hincrbyfloat("rev:category", e["category"], v)
            pipe.sadd("bought:" + u, p)
        if p and typ in W:
            pipe.hset("items:" + u, p, W[typ])
        pipe.execute()
        return "ok"

    def funnel(self):
        r = self.r
        return {"viewed": r.scard("funnel:view"), "cart": r.scard("funnel:cart"), "bought": r.scard("funnel:buy")}

    def snapshot(self):
        s = self.r.hgetall("stats")
        return {"kpis": {"revenue": float(s.get("revenue", 0)), "events": int(s.get("events", 0))},
                "funnel": self.funnel()}
