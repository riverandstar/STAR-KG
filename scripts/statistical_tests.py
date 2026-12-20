# -*- coding: utf-8 -*-
"""统计显著性检验：配对 bootstrap 95% 置信区间 + 精确 McNemar 检验。

基于 results/raw/test_{method}.jsonl 的逐题 Hits@1 / F1，比较完整 STAR-KG 与各对比/消融方法。
用法：python scripts/statistical_tests.py
输出：results/significance.json
"""
from __future__ import annotations

import json
import math
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "results", "raw")
OUT = os.path.join(ROOT, "results", "significance.json")

COMPARATORS = ["beam_lex", "beam_llm", "astar_lex", "astar_llm", "mcts_llm", "ga_llm", "star_no_retr", "star_no_llm", "star_no_ga"]


def load(method):
    with open(os.path.join(RAW, f"test_{method}.jsonl"), "r", encoding="utf-8") as f:
        rows = [json.loads(l) for l in f if l.strip()]
    rows.sort(key=lambda r: r["qid"])
    hit = np.array([r["metrics"]["hit1"] for r in rows], dtype=np.float64)
    f1 = np.array([r["metrics"]["f1"] for r in rows], dtype=np.float64)
    return [r["qid"] for r in rows], hit, f1


def mcnemar_exact(b: int, c: int) -> float:
    """精确 McNemar 检验（双侧二项检验）。b/c 为不一致对数量。"""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return float(min(1.0, 2.0 * tail))


def boot_ci(x, y, n_boot=10000, seed=42):
    """配对 bootstrap 均值差 (x-y) 的 95% 置信区间。"""
    rng = np.random.default_rng(seed)
    n = len(x)
    idx = rng.integers(0, n, size=(n_boot, n))
    diffs = x[idx].mean(axis=1) - y[idx].mean(axis=1)
    return float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))


def main():
    qids, hs, fs = load("star")
    out = {"n": len(qids), "star": {"hit1": float(hs.mean()), "f1": float(fs.mean())}, "comparisons": {}}
    print(f"STAR-KG: Hits@1={hs.mean():.4f} F1={fs.mean():.4f} n={len(qids)}")
    for m in COMPARATORS:
        qm, hm, fm = load(m)
        assert qm == qids
        d_hit = float(hs.mean() - hm.mean())
        d_f1 = float(fs.mean() - fm.mean())
        lo, hi = boot_ci(hs, hm)
        lo_f, hi_f = boot_ci(fs, fm)
        b = int(((hs == 1) & (hm == 0)).sum())
        c = int(((hs == 0) & (hm == 1)).sum())
        p = mcnemar_exact(b, c)
        out["comparisons"][m] = {
            "other_hit1": float(hm.mean()),
            "other_f1": float(fm.mean()),
            "delta_hit1": round(d_hit, 5),
            "ci95_hit1": [round(lo, 5), round(hi, 5)],
            "delta_f1": round(d_f1, 5),
            "ci95_f1": [round(lo_f, 5), round(hi_f, 5)],
            "discordant_star_only": b,
            "discordant_other_only": c,
            "mcnemar_p": p,
        }
        print(f"vs {m:13s}: ΔHits@1={d_hit:+.4f} [{lo:+.4f},{hi:+.4f}]  ΔF1={d_f1:+.4f} [{lo_f:+.4f},{hi_f:+.4f}]  b={b} c={c} p={p:.3g}")
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved", OUT)


if __name__ == "__main__":
    main()
