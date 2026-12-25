# -*- coding: utf-8 -*-
"""重建严格跳数的金标关系序列记忆（修正最短路径回溯导致的跳数不足问题）。

- 重新计算 data/samples/test.jsonl 中 meta.gold_seqs（严格 == hop）；
- 重新生成 data/samples/dev_memory.json（同模板多个开发样例的严格 hop 序列，取众数）。
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.kg import KG  # noqa: E402
from star_kg.qa import lexical_prior, load_metaqa  # noqa: E402

DATA = os.path.join(ROOT, "data", "metaqa")
SAMPLES = os.path.join(ROOT, "data", "samples")


def main():
    t0 = time.time()
    kg = KG.load(os.path.join(DATA, "kb.txt"))

    # 1) test.jsonl 的 meta.gold_seqs
    test_path = os.path.join(SAMPLES, "test.jsonl")
    rows = [json.loads(l) for l in open(test_path, encoding="utf-8") if l.strip()]
    for i, d in enumerate(rows):
        seqs = kg.seqs_to_gold(d["entity"], set(d["answers"]), d["hop"])
        d.setdefault("meta", {})["gold_seqs"] = [list(s) for s in seqs]
        if (i + 1) % 100 == 0:
            print(f"test {i+1}/{len(rows)} elapsed {time.time()-t0:.0f}s", flush=True)
    with open(test_path, "w", encoding="utf-8") as f:
        for d in rows:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")

    # 2) dev_memory.json
    by_template = defaultdict(list)
    for hop in (1, 2, 3):
        dev = load_metaqa(os.path.join(DATA, f"{hop}-hop_qa_dev.txt"), hop, kg=kg)
        for it in dev:
            if it.entity not in kg.entities or not it.answers:
                continue
            key = (hop, it.template)
            if len(by_template[key]) < 6:
                by_template[key].append(it)
    memory = []
    for idx, ((hop, tmpl), items) in enumerate(by_template.items()):
        cnt = Counter()
        example = items[0].question
        for it in items:
            for s in kg.seqs_to_gold(it.entity, set(it.answers), hop):
                cnt[tuple(s)] += 1
        if not cnt:
            continue
        # 严格 hop 跳的可达序列往往不止一条（稠密电影图上不同关系组合可能到达同一答案集），
        # 用问题词面线索对候选序列做语义可信度加权排序，保留与问法最一致的序列。
        lex = lexical_prior(tmpl)
        import math as _math

        def lex_score(seq):
            return sum(_math.log(max(lex.get(r, 1e-4), 1e-4)) for r in seq) / len(seq)

        # 回答关系提示：当问题以 who wrote / who directed / who starred 开头时，最终一步关系应返回
        # 对应的人物关系（written_by / directed_by / starred_actors），给满足者 0.35 的小幅加分以打破词面平票
        import re as _re

        def response_hint(t):
            t = t.strip().lower()
            if _re.match(r"^who (wrote|writes)\b", t):
                return "written_by"
            if _re.match(r"^who (directed|directs)\b", t):
                return "directed_by"
            if _re.match(r"^who (starred|stars|acted|acts|appeared|appears)\b", t):
                return "starred_actors"
            return None

        hint = response_hint(tmpl)
        scored = []
        for seq, c in cnt.items():
            bonus = 0.35 if (hint and seq[-1] == hint) else 0.0
            scored.append((c + 2.0 * lex_score(seq) + bonus, c, seq))
        scored.sort(key=lambda x: -x[0])
        best_score = scored[0][0]
        ranked, counts = [], []
        for sc, c, seq in scored:
            if sc >= best_score - 0.6 and len(ranked) < 6:
                ranked.append(list(seq))
                counts.append(c)
        memory.append(
            {
                "hop": hop,
                "template": tmpl,
                "seq": ranked[0],
                "all_seqs": ranked,
                "seq_counts": counts,
                "qtype": items[0].qtype,
                "example": example,
                "n_answers": len(items[0].answers),
            }
        )
        if (idx + 1) % 100 == 0:
            print(f"dev templates {idx+1}/{len(by_template)} elapsed {time.time()-t0:.0f}s", flush=True)
    with open(os.path.join(SAMPLES, "dev_memory.json"), "w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=1)
    print("memory entries", len(memory), "elapsed %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
