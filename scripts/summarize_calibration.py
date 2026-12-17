# -*- coding: utf-8 -*-
"""汇总校准与拒答指标（ECE / Brier / AURC / 选择性准确率 / 无答案拒答率）。

用法：python scripts/summarize_calibration.py
输入：results/raw/test_{method}.jsonl, results/raw/unanswerable_{method}.jsonl
输出：results/calibration_summary.json
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.pipeline import METHOD_LABELS  # noqa: E402
from star_kg.retrieval import aurc, brier_score, ece_score, selective_accuracy  # noqa: E402

RAW = os.path.join(ROOT, "results", "raw")


def load_rows(path):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    methods = sorted({fn[len("test_") : -len(".jsonl")] for fn in os.listdir(RAW) if fn.startswith("test_") and fn.endswith(".jsonl")})
    out = {"methods": {}, "reliability": {}}
    for m in methods:
        test_rows = load_rows(os.path.join(RAW, f"test_{m}.jsonl"))
        un_rows = load_rows(os.path.join(RAW, f"unanswerable_{m}.jsonl"))
        if not test_rows:
            continue
        conf = [r["confidence"] for r in test_rows]
        # 校准目标为“Top-1 答案是否正确”（与是否拒答解耦；拒答的影响由覆盖率指标单独刻画）
        corr = [1 if r["metrics"]["hit1"] else 0 for r in test_rows]
        conf_arr = np.array(conf)
        corr_arr = np.array(corr)
        sel_acc, thr, _ = selective_accuracy(conf, corr, 0.8)
        abstain_unans = float(np.mean([r["metrics"]["abstain"] for r in un_rows])) if un_rows else None
        coverage = float(np.mean([1 - r["metrics"]["abstain"] for r in test_rows]))
        # 可靠性图分箱
        bins = np.linspace(0, 1, 11)
        rel = []
        for i in range(10):
            lo, hi = bins[i], bins[i + 1]
            mask = (conf_arr >= lo) & (conf_arr <= hi if i == 9 else conf_arr < hi)
            if mask.sum() > 0:
                rel.append({"conf": round(float(conf_arr[mask].mean()), 4), "acc": round(float(corr_arr[mask].mean()), 4), "n": int(mask.sum())})
        out["methods"][m] = {
            "label": METHOD_LABELS.get(m, m),
            "n_test": len(test_rows),
            "n_unanswerable": len(un_rows),
            "ece": round(ece_score(conf, corr, n_bins=10), 5),
            "brier": round(brier_score(conf, corr), 5),
            "aurc": round(aurc(conf, corr), 5),
            "sel_acc_80": round(sel_acc, 5),
            "threshold_80": round(thr, 4),
            "coverage": round(coverage, 4),
            "abstain_unans": None if abstain_unans is None else round(abstain_unans, 4),
        }
        out["reliability"][m] = rel
        print(f"{m:14s} ECE={out['methods'][m]['ece']:.4f} Brier={out['methods'][m]['brier']:.4f} AURC={out['methods'][m]['aurc']:.4f} selAcc@80={sel_acc:.3f} cov={coverage:.3f} abstain_unans={abstain_unans}")
    with open(os.path.join(ROOT, "results", "calibration_summary.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved calibration_summary.json")


if __name__ == "__main__":
    main()
