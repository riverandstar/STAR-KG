# -*- coding: utf-8 -*-
"""盲化（模板分布偏移）场景下的校准/拒答分析：全量记忆校准器直接迁移 vs 仅 30 条标注重校准。

用法：python scripts/blind_calibration.py
输出：results/blind_calibration.json
"""
from __future__ import annotations

import json
import os
import random
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.evaluate import compute_metrics, item_from_dict, load_jsonl  # noqa: E402
from star_kg.llm import abstract_key  # noqa: E402
from star_kg.pipeline import StarKG  # noqa: E402
from star_kg.qa import load_metaqa  # noqa: E402
from star_kg.retrieval import FEATURE_NAMES, LogisticCalibrator, aurc, brier_score, ece_score, selective_accuracy  # noqa: E402

S = os.path.join(ROOT, "data", "samples")
RESULTS = os.path.join(ROOT, "results")


def metrics_from(conf, corr, uconf, tau):
    keep = conf >= tau
    sel, _, _ = selective_accuracy(conf, corr, 0.8)
    return {
        "ece": round(ece_score(conf, corr), 4),
        "brier": round(brier_score(conf, corr), 4),
        "aurc": round(aurc(conf, corr), 4),
        "sel_acc_80": round(sel, 4),
        "tau": round(float(tau), 4),
        "coverage": round(float(keep.mean()), 4),
        "sel_acc_at_tau": round(float(corr[keep].mean()) if keep.sum() else 0.0, 4),
        "abstain_unans": round(float((uconf < tau).mean()), 4),
    }


def main():
    raw = load_jsonl(os.path.join(S, "test.jsonl"))
    items = [item_from_dict(d) for d in raw]
    gold_seq = {d["qid"]: (d.get("meta") or {}).get("gold_seqs", []) for d in raw}
    un_items = [item_from_dict(d) for d in load_jsonl(os.path.join(S, "unanswerable.jsonl"))]

    sk = StarKG(memory_path=os.path.join(S, "dev_memory_blind.json"), calibrator_dir=os.path.join(RESULTS, "calibrators"))
    test_feat, corr_owner, corr = [], [], []
    for it in items:
        r = sk.run(it, "star", with_details=False)
        m = compute_metrics(r, it, gold_seq.get(it.qid))
        test_feat.append([r["features"][k] for k in FEATURE_NAMES])
        corr_owner.append((r["confidence"], m["hit1"]))
    uconf = []
    for it in un_items:
        r = sk.run(it, "star", with_details=False)
        uconf.append(r["confidence"])
    X_test = np.array(test_feat)
    conf_full = np.array([c for c, _ in corr_owner])
    corr_arr = np.array([h for _, h in corr_owner], dtype=float)
    uconf = np.array(uconf)

    # 30 条标注：每跳 10 条（与部署模板词表一致的开发题，在盲化记忆下提取特征）
    target = {t["template"] for t in json.load(open(os.path.join(S, "llm_templates.json"), encoding="utf-8"))}
    X_dev, y_dev = [], []
    for hop in (1, 2, 3):
        pool = [it for it in load_metaqa(os.path.join(ROOT, "data", "metaqa", f"{hop}-hop_qa_dev.txt"), hop, kg=None)
                if it.template in target and it.entity in sk.kg.entities and it.answers]
        rng = random.Random(100 + hop)
        rng.shuffle(pool)
        for it in pool[:10]:
            r = sk.run(it, "star", with_details=False)
            top = r["answers"][0]["answer"] if r["answers"] else None
            X_dev.append([r["features"][k] for k in FEATURE_NAMES])
            y_dev.append(1.0 if (top is not None and top in set(it.answers)) else 0.0)
    cal = LogisticCalibrator(l2=2.0).fit(np.array(X_dev), np.array(y_dev))
    c_dev = cal.predict(np.array(X_dev))
    conf_recal = cal.predict(X_test)
    # 覆盖率匹配阈值：在 30 条校准样本上取 10% 分位数，使校准集覆盖率约 90%
    tau_cov90 = float(np.quantile(c_dev, 0.10))

    out = {
        "memory_entries_blind": sk.retriever.memory.__len__(),
        "n_dev_recal": len(y_dev),
        "full_memory_calibrator": metrics_from(conf_full, corr_arr, uconf, 0.95),
        "recal_30_shot_fixed_tau": metrics_from(conf_recal, corr_arr, uconf, 0.95),
        "recal_30_shot_coverage_matched": metrics_from(conf_recal, corr_arr, uconf, tau_cov90),
        "mean_conf": {"full": round(float(conf_full.mean()), 4), "recal": round(float(conf_recal.mean()), 4), "unans": round(float(uconf.mean()), 4)},
    }
    with open(os.path.join(RESULTS, "blind_calibration.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for k in ["full_memory_calibrator", "recal_30_shot_fixed_tau", "recal_30_shot_coverage_matched"]:
        print(k, out[k])
    print("saved results/blind_calibration.json")


if __name__ == "__main__":
    main()
