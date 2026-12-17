# -*- coding: utf-8 -*-
"""先验噪声鲁棒性实验：按比例把 LLM 语义先验替换为随机分布。

用法：python scripts/run_robustness.py [--per-hop 90]
输出：results/robustness.json
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.evaluate import compute_metrics, item_from_dict, load_jsonl  # noqa: E402
from star_kg.pipeline import METHOD_LABELS, StarKG, infer_noise_prior  # noqa: E402

LEVELS = [0.0, 0.2, 0.4, 0.6, 0.8]
METHODS = ["beam_llm", "astar_llm", "mcts_llm", "ga_llm", "star_no_retr", "star"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-hop", type=int, default=90)
    args = ap.parse_args()
    raw = load_jsonl(os.path.join(ROOT, "data", "samples", "test.jsonl"))
    # 每跳取前 per-hop 条（样本本身已随机打乱）
    items = [item_from_dict(d) for d in raw if d["hop"] == 1][: args.per_hop] + [item_from_dict(d) for d in raw if d["hop"] == 2][: args.per_hop] + [item_from_dict(d) for d in raw if d["hop"] == 3][: args.per_hop]
    sk = StarKG()
    out = {"levels": LEVELS, "n": len(items), "series": []}
    t0 = time.time()
    for m in METHODS:
        vals, f1s = {}, {}
        for rho in LEVELS:
            rows = []
            for idx, it in enumerate(items):
                noise = None
                if rho > 0:
                    base = sk.llm.score_dict(it.template) if (sk.llm and sk.llm.has(it.template)) else None
                    if base is not None:
                        noise = infer_noise_prior(base, seed=idx * 131 + int(rho * 100), strength=rho)
                r = sk.run(it, m, noise=noise, with_details=False)
                rows.append(compute_metrics(r, it))
            vals[str(rho)] = round(sum(x["hit1"] for x in rows) / len(rows), 5)
            f1s[str(rho)] = round(sum(x["f1"] for x in rows) / len(rows), 5)
            print(f"{m:12s} rho={rho:.1f} hit1={vals[str(rho)]:.3f} f1={f1s[str(rho)]:.3f} elapsed={time.time()-t0:.0f}s", flush=True)
        out["series"].append({"method": m, "name": METHOD_LABELS.get(m, m), "values": vals, "f1": f1s})
        with open(os.path.join(ROOT, "results", "robustness.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print("done", flush=True)


if __name__ == "__main__":
    main()
