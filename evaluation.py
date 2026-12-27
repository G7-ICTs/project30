"""Offline evaluation (7.4): first 80% of time trains, last 20% tests. Simulated data only."""
import math
import random

from .hotpath import TREND_W
from .recommender import Recommender
from .schema import parse_ts


def _trending_at(train, minutes=15):
    ts = [(parse_ts(e["ts"]), e) for e in train if e["type"] in TREND_W and e.get("product_id")]
    end = max(t for t, _ in ts)
    tr = {}
    for t, e in ts:
        if t >= end - minutes * 60:
            tr[e["product_id"]] = tr.get(e["product_id"], 0) + TREND_W[e["type"]]
    return tr


def _metrics(recs, rel, k=10):
    hits = [1 if p in rel else 0 for p in recs[:k]]
    h = sum(hits)
    dcg = sum(x / math.log2(i + 2) for i, x in enumerate(hits))
    idcg = sum(1 / math.log2(i + 2) for i in range(min(len(rel), k)))
    return h / k, h / len(rel), dcg / idcg, 1.0 if h else 0.0


def evaluate(events, k=10, seed=7, weights=((1, 0, 0), (0.5, 0.3, 0.2)), sweep=None):
    ev = sorted(events, key=lambda e: parse_ts(e["ts"]))
    cut = int(len(ev) * 0.8)
    train, test = ev[:cut], ev[cut:]
    rec = Recommender().fit(train)
    trend = _trending_at(train)
    rel = {}
    for e in test:
        if e["type"] in ("add_to_cart", "purchase"):
            rel.setdefault(e["user_id"], set()).add(e["product_id"])
    users = [u for u in rel if u in rec.user_items]
    for u in users:
        rel[u] -= rec.bought.get(u, set())
    users = [u for u in users if rel[u]]
    all_items, rng = sorted(rec.category_of), random.Random(seed)
    pop = [p for p, _ in rec.popularity.most_common()]

    def run(fn):
        m = [_metrics(fn(u), rel[u], k) for u in users]
        return [round(sum(x[i] for x in m) / len(m), 3) for i in range(4)]

    models = {
        "Random": lambda u: rng.sample([p for p in all_items if p not in rec.bought.get(u, ())], k),
        "Popularity baseline": lambda u: [p for p in pop if p not in rec.bought.get(u, ())][:k],
    }
    for w in weights:
        name = "CF only" if w == (1, 0, 0) else "Blend %s / %s / %s" % w
        models[name] = lambda u, w=w: [r["product_id"] for r in rec.recommend(u, k, trending=trend, weights=w)]
    names = ["precision", "recall", "ndcg", "hit_rate"]
    out = {"users_evaluated": len(users), "models": {n: dict(zip(names, run(f))) for n, f in models.items()}}
    if sweep:
        out["weight_sweep"] = [{"weights": list(w), "ndcg": run(lambda u, w=w: [r["product_id"] for r in rec.recommend(u, k, trending=trend, weights=w)])[2],
                                "hit_rate": run(lambda u, w=w: [r["product_id"] for r in rec.recommend(u, k, trending=trend, weights=w)])[3]}
                               for w in sweep]
    return out
