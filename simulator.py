"""Traffic simulator (5.1): 2,000 users, 200 products, 8 categories."""
import random
import uuid

from .schema import iso

CATS = ["shoes", "electronics", "books", "home", "beauty", "sports", "toys", "fashion"]
CHANNELS = ["web", "mobile_app", "email", "social", "search_ads"]
DEVICES = ["mobile", "desktop", "tablet"]
REGIONS = ["NA", "EU", "APAC", "LATAM", "AFRICA"]
START = 1794819600.0  # 2026-11-17T09:00:00Z


def catalogue(seed=7):
    rng = random.Random(seed)
    return [{"product_id": f"p{100 + i}", "category": CATS[i % 8],
             "price": round(5 + rng.random() * 95, 2), "w": 1 / (1 + i // 8) ** 0.9}
            for i in range(200)]


def make_users(n=2000, seed=7):
    rng = random.Random(seed + 1)
    return [{"user_id": f"u{i}", "fav": [rng.choice(CATS), rng.choice(CATS)]} for i in range(n)]


def generate(n_sessions=20000, seed=7, span_s=6 * 3600, start=START, n_users=2000,
             gap=(2, 30), buy_delay=(10, 60), fail_rate=0.03):
    """Events in ARRIVAL order. ~1% duplicated, ~2% late (event time 30-300 s earlier)."""
    rng = random.Random(seed)
    prods, users = catalogue(7), make_users(n_users, 7)
    by_cat = {c: [p for p in prods if p["category"] == c] for c in CATS}
    spike_start = start + 0.4 * span_s
    rows = []

    def add(t, s, typ, p=None, price=None):
        e = {"event_id": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
             "ts": iso(t - (rng.uniform(30, 300) if rng.random() < 0.02 else 0)),
             "user_id": s["user_id"], "session_id": s["sid"], "type": typ,
             "channel": s["channel"], "device": s["device"], "region": s["region"]}
        if p:
            e["product_id"], e["category"] = p["product_id"], p["category"]
        if typ in ("add_to_cart", "purchase", "payment_failed"):
            e["price"], e["qty"] = p["price"], 1
        rows.append((t, e))
        if rng.random() < 0.01:
            rows.append((t + 0.001, dict(e)))

    for i in range(n_sessions):
        t0 = (spike_start + rng.random() * 0.08 * span_s if rng.random() < 0.25
              else start + rng.random() * span_s)
        u = rng.choice(users)
        s = {"sid": f"s{seed}-{i}", "user_id": u["user_id"],
             "channel": rng.choices(CHANNELS, [3, 3, 1, 1.5, 1.5])[0],
             "device": rng.choices(DEVICES, [6, 3, 1])[0], "region": rng.choice(REGIONS)}
        t = t0
        for _ in range(rng.randint(3, 10)):
            t += rng.uniform(*gap)
            if rng.random() < 0.05:
                add(t, s, "search")
                continue
            lst = by_cat[rng.choice(u["fav"])] if rng.random() < 0.75 else prods
            p = rng.choices(lst, [x["w"] for x in lst])[0]
            add(t, s, "view", p)
            if rng.random() < 0.35:
                add(t + 1, s, "click", p)
            if rng.random() < 0.10:
                add(t + 3, s, "add_to_cart", p)
                if rng.random() < 0.30:
                    add(t + rng.uniform(*buy_delay), s,
                        "payment_failed" if rng.random() < fail_rate else "purchase", p)
    rows.sort(key=lambda r: r[0])
    return [e for _, e in rows]
