# -*- coding: utf-8 -*-
"""遗传算法：在“关系序列”空间中进化出高适应度的推理路径模板。

与传统在实体图上做启发式搜索不同，GA 的个体是一条长度不超过 hop 的关系
序列（如 ``starred_actors^-1>directed_by``），它编码了“走哪几条边”，而
在 KG 上实例化后得到的答案集合质量决定了适应度。这样 GA 擅长在离散的
关系组合空间中进行全局探索，与 A*/MCTS 的图级局部搜索形成互补。
"""
from __future__ import annotations

import math
import random
import time
from typing import Dict, List, Optional, Sequence, Tuple

from .kg import KG, RELATIONS


def sequence_prior_score(seq: Sequence[str], prior: Dict[str, float], floor: float = 0.02, high: float = 0.9) -> float:
    """把序列先验转换为 [0,1] 的语义分。

    几何平均先验为 high 时取 1，为 floor 时取 0，中间线性插值（对数尺度）。
    """
    if not seq:
        return 0.0
    mean_lp = sum(math.log(max(prior.get(r, floor), floor)) for r in seq) / len(seq)
    lo, hi = math.log(floor), math.log(high)
    return max(0.0, min(1.0, (mean_lp - lo) / (hi - lo)))


def kg_term(kg: KG, entity: str, seq: Sequence[str], qtype: str) -> Tuple[float, int, float]:
    """KG 执行项：返回 (kg_term, 答案数, 类型匹配率)。"""
    ans = kg.execute_seq(entity, seq)
    if not ans:
        return 0.0, 0, 0.0
    tset = kg.entities_of_type(qtype) if qtype else set()
    tr = (len(ans & tset) / len(ans)) if (tset and qtype) else 0.5
    size_term = min(1.0, math.log1p(len(ans)) / math.log(16.0))
    term = 0.40 + 0.40 * tr + 0.20 * size_term
    return term, len(ans), tr


def fitness(
    kg: KG,
    entity: str,
    seq: Sequence[str],
    prior: Dict[str, float],
    qtype: str,
    w_sem: float = 0.55,
) -> Tuple[float, dict]:
    sem = sequence_prior_score(seq, prior)
    kt, n_ans, tr = kg_term(kg, entity, seq, qtype)
    # 无答案时仅保留语义分，并施加轻微惩罚，防止停留在空路径上
    fit = w_sem * sem + (1.0 - w_sem) * kt - (0.05 if n_ans == 0 else 0.0)
    return fit, {"sem": sem, "kg": kt, "n_ans": n_ans, "type_ratio": tr}


def _sample_rel(rng: random.Random, prior: Dict[str, float]) -> str:
    tot = sum(prior.get(r, 1e-4) for r in RELATIONS)
    x = rng.random() * tot
    acc = 0.0
    for r in RELATIONS:
        acc += prior.get(r, 1e-4)
        if x <= acc:
            return r
    return RELATIONS[-1]


def _init_individual(rng: random.Random, hop: int, prior: Dict[str, float], extra: Sequence[Sequence[str]]) -> Tuple[str, ...]:
    if extra and rng.random() < 0.7:
        cand = rng.choice(list(extra))
        if len(cand) == hop:
            return tuple(cand)
    return tuple(_sample_rel(rng, prior) for _ in range(hop))


def ga_search(
    kg: KG,
    entity: str,
    hop: int,
    prior: Dict[str, float],
    qtype: str,
    pop_size: int = 20,
    generations: int = 12,
    elite: int = 2,
    crossover_rate: float = 0.8,
    mutation_rate: float = 0.25,
    tournament_k: int = 3,
    seed: int = 0,
    extra_seqs: Optional[Sequence[Sequence[str]]] = None,
    patience: int = 5,
) -> dict:
    """关系序列遗传算法。

    Returns:
        dict: best_seq, elite_seqs [(seq, fitness)], trace (每代最优/平均适应度),
              stats (evaluations/time_ms).
    """
    t0 = time.time()
    rng = random.Random(seed)
    extra = [tuple(s) for s in (extra_seqs or []) if len(s) == hop]
    pop: List[Tuple[str, ...]] = []
    seen = set()
    for s in extra:
        if s not in seen:
            seen.add(s)
            pop.append(s)
    attempts = 0
    while len(pop) < pop_size:
        attempts += 1
        ind = _init_individual(rng, hop, prior, [])
        # 个体空间较小时（如 hop=1 仅有 18 种序列）允许重复，避免死循环
        if ind not in seen or attempts > 4 * pop_size:
            seen.add(ind)
            pop.append(ind)

    cache: Dict[Tuple[str, ...], Tuple[float, dict]] = {}

    def ev(ind: Tuple[str, ...]) -> Tuple[float, dict]:
        if ind not in cache:
            cache[ind] = fitness(kg, entity, ind, prior, qtype)
        return cache[ind]

    scored = [(ev(ind)[0], ind) for ind in pop]
    scored.sort(key=lambda x: (-x[0], x[1]))
    trace = []
    best_ever = scored[0][0]
    stall = 0
    for gen in range(generations):
        trace.append({"gen": gen, "best": round(scored[0][0], 5), "mean": round(sum(s[0] for s in scored) / len(scored), 5)})
        new_pop: List[Tuple[str, ...]] = [ind for _, ind in scored[:elite]]
        while len(new_pop) < pop_size:
            # 锦标赛选择
            def pick() -> Tuple[str, ...]:
                cont = [rng.choice(scored) for _ in range(tournament_k)]
                cont.sort(key=lambda x: -x[0])
                return cont[0][1]

            p1, p2 = pick(), pick()
            if rng.random() < crossover_rate and hop > 1:
                cut = rng.randint(1, hop - 1)
                child = p1[:cut] + p2[cut:]
            else:
                child = p1
            child_l = list(child)
            if rng.random() < mutation_rate:
                pos = rng.randrange(hop)
                child_l[pos] = _sample_rel(rng, prior)
            new_pop.append(tuple(child_l))
        pop = new_pop
        scored = [(ev(ind)[0], ind) for ind in pop]
        scored.sort(key=lambda x: (-x[0], x[1]))
        if scored[0][0] > best_ever + 1e-4:
            best_ever = scored[0][0]
            stall = 0
        else:
            stall += 1
            if stall >= patience and gen >= 4:
                trace.append({"gen": gen + 1, "best": round(scored[0][0], 5), "mean": round(sum(s[0] for s in scored) / len(scored), 5)})
                break

    # 汇总精英序列（去重，按适应度降序）
    elite_seqs: List[Tuple[Tuple[str, ...], float]] = []
    used = set()
    for fit, ind in scored:
        if ind in used:
            continue
        used.add(ind)
        elite_seqs.append((ind, round(float(fit), 5)))
        if len(elite_seqs) >= 4:
            break
    return {
        "best_seq": list(scored[0][1]),
        "elite_seqs": [{"seq": list(s), "fitness": f, **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in cache[s][1].items()}} for s, f in elite_seqs],
        "trace": trace,
        "stats": {"evaluations": len(cache), "time_ms": round((time.time() - t0) * 1000, 2), "generations": len(trace)},
    }
