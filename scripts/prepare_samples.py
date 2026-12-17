# -*- coding: utf-8 -*-
"""准备实验样本：测试集采样、无答案集构造、开发集模板记忆与 LLM 待标注模板。

运行：python scripts/prepare_samples.py
输出（data/samples/）：
  test.jsonl           每跳 150 条测试题（共 450）
  unanswerable.jsonl   每跳 40 条无答案题（共 120）
  dev_memory.json      开发集唯一模板 -> 金标关系序列（供对比式检索与校准）
  llm_templates.json   待大模型打分的唯一模板列表
"""
from __future__ import annotations

import json
import os
import random
import sys
import time
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.kg import KG  # noqa: E402
from star_kg.qa import (  # noqa: E402
    QAItem,
    abstract_template,
    extract_entity,
    infer_qtype,
    load_metaqa,
    sample_items,
)

DATA = os.path.join(ROOT, "data", "metaqa")
OUT = os.path.join(ROOT, "data", "samples")
os.makedirs(OUT, exist_ok=True)


def dump_jsonl(path, items):
    with open(path, "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it.to_dict(), ensure_ascii=False) + "\n")


def main():
    t0 = time.time()
    kg = KG.load(os.path.join(DATA, "kb.txt"))
    print("KG:", len(kg.triples), "triples,", len(kg.entities), "entities")

    # ---------------- 测试集采样 ----------------
    test_items = []
    for hop in (1, 2, 3):
        items = load_metaqa(os.path.join(DATA, f"{hop}-hop_qa_test.txt"), hop, kg=None)
        # 只保留实体确实在 KB 中的题目
        items = [it for it in items if it.entity in kg.entities]
        sampled = sample_items(items, 150, seed=2026 + hop)
        test_items.extend(sampled)
        print(f"hop{hop}: loaded {len(items)}, sampled {len(sampled)}, unique templates {len({it.template for it in sampled})}")

    # 为测试题补充：金标关系序列（仅用于分析，不参与推理）与实体类型
    for it in test_items:
        seqs = kg.seqs_to_gold(it.entity, set(it.answers), it.hop)
        it.meta["gold_seqs"] = [list(s) for s in seqs[:6]]
        it.meta["entity_types"] = [t for t, s in kg.type_sets.items() if it.entity in s]
    dump_jsonl(os.path.join(OUT, "test.jsonl"), test_items)

    # ---------------- 开发集模板记忆 ----------------
    dev_by_template = {}
    for hop in (1, 2, 3):
        dev = load_metaqa(os.path.join(DATA, f"{hop}-hop_qa_dev.txt"), hop, kg=kg)
        for it in dev:
            if it.entity not in kg.entities or not it.answers:
                continue
            key = (hop, it.template)
            if key not in dev_by_template:
                dev_by_template[key] = it
    print("unique dev templates:", len(dev_by_template))

    memory = []
    for (hop, tmpl), it in dev_by_template.items():
        seqs = kg.seqs_to_gold(it.entity, set(it.answers), hop)
        if not seqs:
            continue
        best = seqs[0]
        memory.append(
            {
                "hop": hop,
                "template": tmpl,
                "seq": list(best),
                "all_seqs": [list(s) for s in seqs[:4]],
                "qtype": it.qtype,
                "example": it.question,
                "n_answers": len(it.answers),
            }
        )
    with open(os.path.join(OUT, "dev_memory.json"), "w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=1)
    print("dev memory entries:", len(memory))

    # ---------------- 无答案集构造 ----------------
    rng = random.Random(7)
    unans = []
    mem_by_hop = defaultdict(list)
    for m in memory:
        mem_by_hop[m["hop"]].append(m)
    all_entities = sorted(kg.entities)
    # 常见实体作为干扰主体（更接近真实提问）
    pop_entities = [e for e in sorted(kg.entities, key=lambda x: -kg.degrees.get(x, 0))[:4000]]
    for hop in (1, 2, 3):
        pool = mem_by_hop[hop]
        tries = 0
        got = 0
        while got < 40 and tries < 20000:
            tries += 1
            m = rng.choice(pool)
            e = rng.choice(pop_entities)
            seq = m["seq"]
            # 该模板的预期关系序列在随机主体上必须无结果，才判定为无答案
            res = kg.execute_seq(e, seq)
            if res:
                continue
            q = m["template"].replace("[e]", f"[{e}]")
            q = q[0].upper() + q[1:]
            item = QAItem(
                qid=f"unans-{hop}hop-{got}",
                hop=hop,
                question=q,
                answers=[],
                entity=e,
                template=m["template"],
                qtype=m["qtype"],
                answerable=False,
                meta={"source_template": m["template"], "intended_seq": seq},
            )
            unans.append(item)
            got += 1
        print(f"unanswerable hop{hop}: {got} (tries {tries})")
    dump_jsonl(os.path.join(OUT, "unanswerable.jsonl"), unans)

    # ---------------- 汇总待 LLM 打分的模板 ----------------
    templates = {}
    for it in test_items + unans:
        templates.setdefault(it.template, {"template": it.template, "hop": it.hop, "qtype": it.qtype, "count": 0})
        templates[it.template]["count"] += 1
    with open(os.path.join(OUT, "llm_templates.json"), "w", encoding="utf-8") as f:
        json.dump(sorted(templates.values(), key=lambda x: (x["hop"], -x["count"], x["template"])), f, ensure_ascii=False, indent=1)
    print("unique templates for LLM:", len(templates), "elapsed %.1fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
