# -*- coding: utf-8 -*-
"""独立重复采样验证：以不同随机种子重新从 MetaQA 测试集各跳采样 150 题（共 450），
用同一套开发集拟合的校准器与同一实现重跑 11 种方法，验证主结论不依赖单次采样。

用法：python scripts/run_second_sample.py
输出：data/samples/test2.jsonl, results/metrics_test2.json, results/raw/test2_{method}.jsonl
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.evaluate import aggregate_by_hop, compute_metrics, load_jsonl  # noqa: E402
from star_kg.kg import KG  # noqa: E402
from star_kg.pipeline import METHOD_LABELS, METHODS, StarKG  # noqa: E402
from star_kg.qa import load_metaqa, sample_items  # noqa: E402

DATA = os.path.join(ROOT, "data", "metaqa")
SAMPLES = os.path.join(ROOT, "data", "samples")
RESULTS = os.path.join(ROOT, "results")


def main():
    t0 = time.time()
    kg = KG.load(os.path.join(DATA, "kb.txt"))
    items = []
    for hop in (1, 2, 3):
        pool = load_metaqa(os.path.join(DATA, f"{hop}-hop_qa_test.txt"), hop, kg=None)
        pool = [it for it in pool if it.entity in kg.entities]
        sub = sample_items(pool, 150, seed=777 + hop)  # 与主测试集 (2026+hop) 不同的独立抽样
        for it in sub:
            seqs = kg.seqs_to_gold(it.entity, set(it.answers), hop)
            it.meta["gold_seqs"] = [list(s) for s in seqs[:6]]
        items.extend(sub)
        print(f"hop{hop}: sampled {len(sub)}", flush=True)
    out_items = os.path.join(SAMPLES, "test2.jsonl")
    with open(out_items, "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it.to_dict(), ensure_ascii=False) + "\n")

    gold = {it.qid: it.answers for it in items}
    gold_seq = {it.qid: it.meta.get("gold_seqs", []) for it in items}
    sk = StarKG(calibrator_dir=os.path.join(RESULTS, "calibrators"))
    os.makedirs(os.path.join(RESULTS, "raw"), exist_ok=True)
    metrics = {}
    for m in METHODS:
        rows = []
        raw_path = os.path.join(RESULTS, "raw", f"test2_{m}.jsonl")
        with open(raw_path, "w", encoding="utf-8") as f:
            for it in items:
                r = sk.run(it, m)
                mt = compute_metrics(r, it, gold_seq.get(it.qid))
                rows.append(mt)
                slim = {
                    "qid": r["qid"], "question": r["question"], "hop": r["hop"], "method": m,
                    "top_answers": [{"answer": a["answer"], "score": a["score"], "support": a["support"]} for a in (r.get("answers") or [])[:5]],
                    "prediction": r["prediction"][:5], "confidence": r["confidence"], "abstain": r["abstain"],
                    "features": r.get("features", {}), "metrics": mt,
                }
                f.write(json.dumps(slim, ensure_ascii=False) + "\n")
        bh = aggregate_by_hop(rows)
        metrics[m] = {"label": METHOD_LABELS.get(m, m), "by_hop": bh, "all": aggregate_by_hop(rows)["all"]}
        print(f"{m:13s} hit1={bh['all']['hit1']:.3f} f1={bh['all']['f1']:.3f} seq={bh['all']['seq_hit']:.3f} cov={bh['all']['coverage']:.3f} elapsed={time.time()-t0:.0f}s", flush=True)
    outm = os.path.join(RESULTS, "metrics_test2.json")
    with open(outm, "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=1)
    print("saved", outm, "in %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
