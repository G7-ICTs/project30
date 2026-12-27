"""python -m ecom.cli all | simulate"""
import argparse
import json
import os
import shutil

from . import queries
from .coldpath import ColdWriter, load_unique
from .evaluation import evaluate
from .hotpath import HotStore
from .pipeline import Pipeline, latency_test
from .simulator import generate


def run_all(sessions, out):
    events = generate(sessions, seed=7)
    cold_dir = os.path.join(out, "cold")
    shutil.rmtree(cold_dir, ignore_errors=True)
    hot, cold = HotStore(), ColdWriter(cold_dir, salt=os.environ.get("PSEUDO_SALT", "demo-salt"))
    perf = Pipeline(hot, cold).run(events)
    cold.flush()
    uniq = load_unique(cold_dir)
    db = queries.load(uniq)
    sql_funnel, hot_funnel = queries.funnel(db), hot.funnel()
    res = {
        "pipeline": {"sessions": sessions, "events_in": hot.events, "unique": hot.unique,
                     "duplicates": hot.dups, "late": hot.late, "invalid": hot.invalid,
                     "events_per_s_1core": perf["events_per_s"], "cold_rows_unique": len(uniq)},
        "latency_2000eps": {"window_1s_batch100": latency_test(events, window=1.0),
                            "no_window": latency_test(events, window=None)},
        "funnel_hot": hot_funnel, "funnel_sql": sql_funnel, "funnel_match": hot_funnel == sql_funnel,
        "alerts_end_of_run": hot.alerts(), "revenue_by_channel": {k: round(v, 2) for k, v in hot.slices["channel"].items()},
        "conversion": round(hot_funnel["bought"] / hot_funnel["viewed"], 4),
        "cart_abandonment": round(1 - hot_funnel["bought"] / hot_funnel["cart"], 4),
        "revenue_by_category": queries.revenue_by_category(db),
        "recommendation": evaluate(uniq, sweep=[(1, 0, 0), (0.8, 0.2, 0), (0.7, 0.3, 0), (0.5, 0.3, 0.2),
                                                (0.6, 0.3, 0.1), (0.4, 0.3, 0.3), (0, 0, 1)]),
    }
    m = res["recommendation"]["models"]
    res["recommendation"]["blend_hit_rate_vs_popularity_pct"] = round(
        100 * (m["Blend 0.5 / 0.3 / 0.2"]["hit_rate"] / m["Popularity baseline"]["hit_rate"] - 1), 1)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "results.json"), "w") as f:
        json.dump(res, f, indent=2)
    print(json.dumps(res, indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["all", "simulate"])
    ap.add_argument("--sessions", type=int, default=20000)
    ap.add_argument("--out", default="out")
    a = ap.parse_args()
    if a.cmd == "simulate":
        for e in generate(a.sessions):
            print(json.dumps(e))
    else:
        run_all(a.sessions, a.out)


if __name__ == "__main__":
    main()
