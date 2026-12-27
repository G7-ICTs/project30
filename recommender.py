"""Recommendation engine (5.4): item-item CF + session + trending, with cold-start fallback."""
import math
from collections import Counter, defaultdict

W = {"view": 1, "click": 1, "add_to_cart": 3, "purchase": 5}


def _scale(d):
    m = max(d.values(), default=0)
    return {k: v / m for k, v in d.items()} if m > 0 else {}


class Recommender:
    def __init__(self, top_n=20):
        self.top_n = top_n
        self.user_items, self.bought, self.sales = {}, {}, Counter()
        self.category_of, self.recent, self.sim = {}, {}, {}
        self.popularity = Counter()

    def fit(self, events):
        ui, bought, sales, cat, recent = defaultdict(dict), defaultdict(set), Counter(), {}, defaultdict(list)
        for e in events:
            p, typ, u = e.get("product_id"), e["type"], e["user_id"]
            if not p or typ not in W:
                continue
            cat[p] = e["category"]
            ui[u][p] = max(ui[u].get(p, 0), W[typ])
            if typ == "view":
                recent[u].append(p)
            if typ == "purchase":
                bought[u].add(p)
                sales[p] += e.get("qty", 1)
        return self.fit_items(ui, bought, sales, cat, recent)

    def fit_items(self, user_items, bought, sales, category_of, recent=None):
        self.user_items, self.bought, self.sales = user_items, bought, sales
        self.category_of, self.recent = category_of, recent or {}
        dot, nrm, pop = defaultdict(lambda: defaultdict(float)), defaultdict(float), Counter()
        for items in user_items.values():
            lst = list(items.items())
            for a, wa in lst:
                nrm[a] += wa * wa
                pop[a] += wa
                for b, wb in lst:
                    if a != b:
                        dot[a][b] += wa * wb
        self.popularity = pop
        self.sim = {}
        for a, d in dot.items():
            nb = sorted(((b, v / math.sqrt(nrm[a] * nrm[b])) for b, v in d.items()), key=lambda x: -x[1])
            self.sim[a] = nb[:self.top_n]
        return self

    def bestsellers(self, category=None):
        items = [p for p, _ in self.sales.most_common()]
        if category:
            items = [p for p in items if self.category_of.get(p) == category]
        return items

    def recommend(self, user_id, k=10, recent=None, trending=None, weights=(0.5, 0.3, 0.2)):
        ui = self.user_items.get(user_id, {})
        recent = (recent if recent is not None else self.recent.get(user_id, []))[-5:]
        bought = self.bought.get(user_id, set())
        cf, se = Counter(), Counter()
        for a, w in ui.items():
            for b, s in self.sim.get(a, []):
                cf[b] += s * w
        for i, a in enumerate(reversed(recent)):           # newest view counts most (decay 0.8)
            for b, s in self.sim.get(a, []):
                se[b] += s * 0.8 ** i
        cf, se, tr = _scale(cf), _scale(se), _scale(trending or {})
        score, reason = {}, {}
        for p in set(cf) | set(se) | set(tr):
            if p in bought:
                continue
            parts = (weights[0] * cf.get(p, 0), weights[1] * se.get(p, 0), weights[2] * tr.get(p, 0))
            score[p] = sum(parts)
            reason[p] = ("cf", "session", "trending")[parts.index(max(parts))]
        out = [{"product_id": p, "score": round(s, 4), "reason": reason[p]}
               for p, s in sorted(score.items(), key=lambda x: -x[1]) if s > 0][:k]
        if len(out) < k:                                    # cold start: category, then overall bestsellers
            have = {o["product_id"] for o in out}
            cats = [self.category_of[p] for p in recent if p in self.category_of][-1:]
            for p in (self.bestsellers(cats[0]) if cats else []) + self.bestsellers():
                if p not in have and p not in bought and len(out) < k:
                    out.append({"product_id": p, "score": 0.0, "reason": "bestseller"})
                    have.add(p)
        return out
