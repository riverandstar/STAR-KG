# -*- coding: utf-8 -*-
"""在测试集 / 无答案集上运行对比实验并汇总指标。

用法：
  python scripts/run_experiments.py --split test
  python scripts/run_experiments.py --split unanswerable
输出：
  results/raw/{split}_{method}.jsonl   逐题结果
  results/metrics_{split}.json         各方法分跳数汇总
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.evaluate import aggregate_by_hop, aggregate_metrics, compute_metrics, item_from_dict, load_jsonl  # noqa: E402
from star_kg.pipeline import METHOD_LABELS, METHODS, StarKG  # noqa: E402

SAMPLES = os.path.join(ROOT, "data", "samples")
RESULTS = os.path.join(ROOT, "results")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["test", "unanswerable"], default="test")
    ap.add_argument("--methods", default="all")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    methods = METHODS if args.methods == "all" else args.methods.split(",")

    path = os.path.join(SAMPLES, "test.jsonl" if args.split == "test" else "unanswerable.jsonl")
    raw = load_jsonl(path)
    if args.limit:
        raw = raw[: args.limit]
    items = [item_from_dict(d) for d in raw]
    gold_map = {d["qid"]: (d.get("meta") or {}).get("gold_seqs", []) for d in raw}

    sk = StarKG(calibrator_dir=os.path.join(RESULTS, "calibrators"))
    print(f"split={args.split} items={len(items)} methods={len(methods)} calibrators={list(sk.calibrators)}", flush=True)

    os.makedirs(os.path.join(RESULTS, "raw"), exist_ok=True)
    metrics_path = os.path.join(RESULTS, f"metrics_{args.split}.json")
    metrics = {}
    if os.path.exists(metrics_path):
        with open(metrics_path, "r", encoding="utf-8") as f:
            metrics = json.load(f)

    for m in methods:
        t0 = time.time()
        rows = []
        detail_path = os.path.join(RESULTS, "raw", f"{args.split}_{m}.jsonl")
        with open(detail_path, "w", encoding="utf-8") as f:
            for it in items:
                r = sk.run(it, m)
                mt = compute_metrics(r, it, gold_map.get(it.qid))
                rows.append(mt)
                # 精简存储：保留答案前 5、证据路径前 3、关键特征
                slim = {
                    "qid": r["qid"],
                    "question": r["question"],
                    "hop": r["hop"],
                    "method": m,
                    "top_answers": [{"answer": a["answer"], "score": a["score"], "support": a["support"]} for a in (r.get("answers") or [])[:5]],
                    "prediction": r["prediction"][:5],
                    "confidence": r["confidence"],
                    "abstain": r["abstain"],
                    "features": r.get("features", {}),
                    "metrics": mt,
                }
                f.write(json.dumps(slim, ensure_ascii=False) + "\n")
        by_hop = aggregate_by_hop(rows)
        metrics[m] = {
            "label": METHOD_LABELS.get(m, m),
            "by_hop": by_hop,
            "all": aggregate_metrics(rows),
            "elapsed_s": round(time.time() - t0, 2),
        }
        print(
            f"{m:14s} n={len(rows)} hit1={metrics[m]['by_hop'].get('all',{}).get('hit1',0):.3f} "
            f"f1={metrics[m]['by_hop'].get('all',{}).get('f1',0):.3f} "
            f"seq={metrics[m]['by_hop'].get('all',{}).get('seq_hit',0):.3f} "
            f"abstain_unans={metrics[m]['by_hop'].get('all',{}).get('abstain_unans',0):.3f} "
            f"time={metrics[m]['elapsed_s']}s",
            flush=True,
        )
        os.makedirs(RESULTS, exist_ok=True)
        with open(metrics_path, "w", encoding="utf-8") as f:
            json.dump(metrics, f, ensure_ascii=False, indent=1)
    print("saved", metrics_path, flush=True)


if __name__ == "__main__":
    main()
