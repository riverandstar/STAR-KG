# -*- coding: utf-8 -*-
"""模板冷启动 / 记忆盲化实验：从检索记忆中剔除全部评测模板（337 个），仅保留其余开发模板，
量化“检索记忆对评测模板覆盖度”的贡献，并检验在无同模板记忆时检索近邻、LLM 先验与搜索的退化程度。

用法：python scripts/run_blind_memory.py
输出：data/samples/dev_memory_blind.json, results/blind_memory.json
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.evaluate import aggregate_by_hop, compute_metrics, item_from_dict, load_jsonl  # noqa: E402
from star_kg.pipeline import StarKG  # noqa: E402

SAMPLES = os.path.join(ROOT, "data", "samples")
RESULTS = os.path.join(ROOT, "results")


def main():
    t0 = time.time()
    target = {t["template"] for t in json.load(open(os.path.join(SAMPLES, "llm_templates.json"), encoding="utf-8"))}
    mem = json.load(open(os.path.join(SAMPLES, "dev_memory.json"), encoding="utf-8"))
    blind = [m for m in mem if m["template"] not in target]
    blind_path = os.path.join(SAMPLES, "dev_memory_blind.json")
    with open(blind_path, "w", encoding="utf-8") as f:
        json.dump(blind, f, ensure_ascii=False, indent=1)
    print(f"full memory {len(mem)} templates -> blind memory {len(blind)} (excluded {len(mem)-len(blind)} target-overlapping)", flush=True)

    raw = load_jsonl(os.path.join(SAMPLES, "test.jsonl"))
    items = [item_from_dict(d) for d in raw]
    gold_seq = {d["qid"]: (d.get("meta") or {}).get("gold_seqs", []) for d in raw}

    sk = StarKG(memory_path=blind_path, calibrator_dir=None)
    # 统计盲化后最近邻相似度
    sims = []
    for it in items:
        nb = sk.retriever.retrieve(it.template, k=3)
        sims.append(nb[0]["sim"] if nb else 0.0)
    mean_sim = sum(sims) / len(sims)

    rows = []
    for it in items:
        r = sk.run(it, "star", with_details=False)
        rows.append(compute_metrics(r, it, gold_seq.get(it.qid)))
    bh = aggregate_by_hop(rows)
    main_m = json.load(open(os.path.join(RESULTS, "metrics_test.json"), encoding="utf-8"))
    out = {
        "memory_full": len(mem),
        "memory_blind": len(blind),
        "mean_top_sim_blind": round(mean_sim, 4),
        "blind_star": bh,
        "full_memory_star": main_m["star"]["by_hop"],
        "no_retrieval_star": main_m["star_no_retr"]["by_hop"],
        "astar_llm_no_retrieval": main_m["astar_llm"]["by_hop"],
    }
    with open(os.path.join(RESULTS, "blind_memory.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"blind-memory STAR: Hits@1={bh['all']['hit1']:.3f} F1={bh['all']['f1']:.3f} Seq={bh['all']['seq_hit']:.3f} "
          f"(full memory {main_m['star']['by_hop']['all']['hit1']:.3f}/{main_m['star']['by_hop']['all']['f1']:.3f}; "
          f"no retrieval {main_m['star_no_retr']['by_hop']['all']['hit1']:.3f}/{main_m['star_no_retr']['by_hop']['all']['f1']:.3f}); "
          f"mean top sim={mean_sim:.3f}; elapsed={time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
