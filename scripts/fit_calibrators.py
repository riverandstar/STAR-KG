# -*- coding: utf-8 -*-
"""在小样本开发集上拟合各方法的置信度校准器（逻辑回归）。

用法：python scripts/fit_calibrators.py [--dev-per-hop 100]
输出：results/calibrators/{method}.json
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.evaluate import item_from_dict, load_jsonl  # noqa: E402
from star_kg.llm import abstract_key  # noqa: E402
from star_kg.pipeline import METHODS, StarKG  # noqa: E402
from star_kg.qa import load_metaqa, sample_items  # noqa: E402
from star_kg.retrieval import LogisticCalibrator  # noqa: E402

DATA = os.path.join(ROOT, "data", "metaqa")
OUT = os.path.join(ROOT, "results", "calibrators")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev-per-hop", type=int, default=100)
    ap.add_argument("--seed", type=int, default=100)
    args = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)

    t0 = time.time()
    sk = StarKG()  # 不带校准器
    # 校准集只保留与部署目标模板集合一致的开发题（template vocabulary 对齐，不使用任何测试标签），
    # 使校准器面对的特征/正确率分布与线上查询一致；否则大量长尾开发模板会拉低先验正确率，导致线上过度拒答。
    target_templates = set()
    tp = os.path.join(ROOT, "data", "samples", "llm_templates.json")
    if os.path.exists(tp):
        with open(tp, "r", encoding="utf-8") as f:
            target_templates = {t["template"] for t in json.load(f)}
    dev_items = []
    for hop in (1, 2, 3):
        items = load_metaqa(os.path.join(DATA, f"{hop}-hop_qa_dev.txt"), hop, kg=None)
        items = [it for it in items if it.entity in sk.kg.entities and it.answers]
        if target_templates:
            filtered = [it for it in items if it.template in target_templates]
            if len(filtered) >= args.dev_per_hop:
                items = filtered
        dev_items.extend(sample_items(items, args.dev_per_hop, seed=args.seed + hop))
    print("dev items:", len(dev_items), "llm cache:", len(sk.llm) if sk.llm else 0, flush=True)

    # 关键：每个方法用“自身 Top-1 是否正确”作为校准标签，而不能共用某一个基线方法的标签，
    # 否则校准器学到的是“预测另一方法是否答对”，导致 ECE 与拒答行为全部失真。
    X = {m: [] for m in METHODS}
    Y = {m: [] for m in METHODS}
    for idx, it in enumerate(dev_items):
        gold = set(it.answers)
        for m in METHODS:
            r = sk.run(it, m, with_details=False)
            X[m].append(r["features"])
            top1 = r["answers"][0]["answer"] if r["answers"] else None
            Y[m].append(1.0 if (top1 is not None and top1 in gold) else 0.0)
        if (idx + 1) % 50 == 0:
            print(f"  {idx+1}/{len(dev_items)} elapsed {time.time()-t0:.1f}s", flush=True)

    for m in METHODS:
        y = np.array(Y[m])
        feat_names = list(X[m][0].keys())
        mat = np.array([[d[k] for k in feat_names] for d in X[m]], dtype=np.float64)
        cal = LogisticCalibrator(l2=1.0).fit(mat, y)
        cal.save(os.path.join(OUT, f"{m}.json"))
        acc = float(((cal.predict(mat) >= 0.5).astype(float) == y).mean())
        print(f"  {m:14s} pos_rate={y.mean():.3f}, fit acc={acc:.3f}, b={cal.b:.3f}", flush=True)
    print("done in %.1fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
