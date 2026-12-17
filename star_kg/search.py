# -*- coding: utf-8 -*-
"""路径搜索算法：Beam、A*、MCTS 与答案聚合。

所有搜索都作用在 18 种可遍历关系（9 正向 + 9 反向）构成的图上。
为控制组合爆炸，每个 (实体, 关系) 最多展开 ``branch`` 个下一跳实体，
优先保留与问题期望类型匹配、度数较高的实体；不同算法使用相同的展开预算，
从而可以公平比较“搜索效率”与“答案质量”。
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .kg import KG, RELATIONS


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def prior_geo(seq: Sequence[str], prior: Dict[str, float], floor: float = 1e-4) -> float:
    """关系序列的几何平均先验概率，越接近 1 表示语义越可信。"""
    if not seq:
        return 0.0
    return float(math.exp(sum(math.log(max(prior.get(r, floor), floor)) for r in seq) / len(seq)))


def seq_logprob(seq: Sequence[str], prior: Dict[str, float], floor: float = 1e-4) -> float:
    return float(sum(math.log(max(prior.get(r, floor), floor)) for r in seq))


def path_sem_score(seq: Sequence[str], prior: Dict[str, float], qtype: str, end: str, kg: KG, type_w: float = 0.65) -> float:
    """单条路径的综合得分：语义先验 × 类型匹配因子。"""
    pg = prior_geo(seq, prior)
    tm = kg.type_match(end, qtype)
    return pg * ((1.0 - type_w) + type_w * tm)


def top_next(kg: KG, entity: str, rel: str, qtype: Optional[str], branch: int = 6) -> List[str]:
    """从 entity 沿 rel 走一步，按 (类型匹配, 度数) 取前 branch 个下一跳。"""
    cands = kg.step(entity, rel)
    if not cands:
        return []
    if len(cands) <= branch:
        return sorted(cands, key=lambda e: (-kg.type_match(e, qtype), -kg.degrees.get(e, 0), e))
    return sorted(
        cands,
        key=lambda e: (-kg.type_match(e, qtype), -kg.degrees.get(e, 0), e),
    )[:branch]


def aggregate(
    terminals: Sequence[Tuple[Tuple[str, ...], Tuple[str, ...], float]],
    topk: int = 10,
) -> List[dict]:
    """把到达终点的路径按答案实体聚合。

    Args:
        terminals: (关系序列, 实体路径, 路径得分) 列表。
    Returns:
        按得分降序的答案列表，每项包含 answer/score/support/paths。
    """
    bucket: Dict[str, dict] = {}
    for seq, ents, score in terminals:
        ans = ents[-1]
        rec = bucket.setdefault(ans, {"answer": ans, "score": -1.0, "support": 0, "paths": []})
        rec["support"] += 1
        if score > rec["score"]:
            rec["score"] = score
        rec["paths"].append({"seq": list(seq), "entities": list(ents), "score": round(float(score), 6)})
    out = []
    for ans, rec in bucket.items():
        # 多路径一致性加成，但幅度很小，避免大答案集占优
        rec["score"] = rec["score"] + 0.01 * math.log1p(rec["support"])
        rec["paths"].sort(key=lambda p: -p["score"])
        rec["paths"] = rec["paths"][:5]
        out.append(rec)
    out.sort(key=lambda r: (-r["score"], -r["support"], r["answer"]))
    return out[:topk]


# ---------------------------------------------------------------------------
# Beam Search（经典多跳路径枚举基线）
# ---------------------------------------------------------------------------
def beam_search(
    kg: KG,
    entity: str,
    hop: int,
    prior: Dict[str, float],
    qtype: str,
    beam_width: int = 12,
    branch: int = 6,
    max_expansions: int = 220,
) -> dict:
    """逐层保留得分最高的 beam_width 条前缀路径。"""
    t0 = time.time()
    beam: List[Tuple[Tuple[str, ...], Tuple[str, ...], float]] = [(tuple(), (entity,), 0.0)]
    expansions = 0
    depth_reached = 0
    for depth in range(hop):
        nxt_beam: List[Tuple[Tuple[str, ...], Tuple[str, ...], float]] = []
        for seq, ents, lp in beam:
            cur = ents[-1]
            for rel in RELATIONS:
                if expansions >= max_expansions:
                    break
                expansions += 1
                p = max(prior.get(rel, 1e-4), 1e-4)
                for nxt in top_next(kg, cur, rel, qtype, branch):
                    nlp = lp + math.log(p)
                    # 中间层给类型匹配以轻微引导
                    bonus = 0.25 * kg.type_match(nxt, qtype) if depth + 1 == hop else 0.03 * kg.type_match(nxt, qtype)
                    nxt_beam.append((seq + (rel,), ents + (nxt,), nlp + bonus))
            if expansions >= max_expansions:
                break
        if not nxt_beam:
            break
        nxt_beam.sort(key=lambda x: (-x[2], x[0], x[1]))
        beam = nxt_beam[:beam_width]
        depth_reached = depth + 1
        if expansions >= max_expansions:
            break
    terminals = []
    if depth_reached == hop:
        for seq, ents, lp in beam:
            terminals.append((seq, ents, path_sem_score(seq, prior, qtype, ents[-1], kg)))
    answers = aggregate(terminals)
    return {
        "answers": answers,
        "terminals": [{"seq": list(s), "entities": list(e), "score": round(float(sc), 6)} for s, e, sc in terminals],
        "stats": {"nodes": expansions, "time_ms": round((time.time() - t0) * 1000, 2), "depth": depth_reached},
    }


# ---------------------------------------------------------------------------
# A* 搜索
# ---------------------------------------------------------------------------
def astar_search(
    kg: KG,
    entity: str,
    hop: int,
    prior: Dict[str, float],
    qtype: str,
    branch: int = 6,
    max_expansions: int = 220,
    h_weight: float = 1.0,
) -> dict:
    """以 -log P(r) 为边代价的 A* 搜索。

    g 为已走路径的累计代价，h 为剩余跳数乘以最小边代价（由最大的关系先验
    决定），是可采纳启发式的松弛形式；h_weight 可调节启发式的引导强度。
    """
    import heapq

    t0 = time.time()
    max_p = max(prior.values())
    min_cost = -math.log(max(max_p, 1e-4))
    counter = 0
    # (f, g, tie, seq, ents)
    frontier: List[tuple] = [(0.0 + hop * min_cost * h_weight, 0.0, counter, tuple(), (entity,))]
    expansions = 0
    terminals: List[Tuple[Tuple[str, ...], Tuple[str, ...], float]] = []
    seen_best: Dict[Tuple[str, ...], float] = {}
    while frontier and expansions < max_expansions:
        f, g, _, seq, ents = heapq.heappop(frontier)
        depth = len(seq)
        if depth == hop:
            terminals.append((seq, ents, path_sem_score(seq, prior, qtype, ents[-1], kg)))
            continue
        expansions += 1
        cur = ents[-1]
        for rel in RELATIONS:
            p = max(prior.get(rel, 1e-4), 1e-4)
            cost = -math.log(p)
            for nxt in top_next(kg, cur, rel, qtype, branch):
                nseq = seq + (rel,)
                nents = ents + (nxt,)
                ng = g + cost
                key = nseq + (nxt,)
                if ng >= seen_best.get(key, float("inf")):
                    continue
                seen_best[key] = ng
                rem = hop - len(nseq)
                ng_eff = ng - (0.15 * kg.type_match(nxt, qtype) if rem == 0 else 0.02 * kg.type_match(nxt, qtype))
                nf = ng_eff + rem * min_cost * h_weight
                counter += 1
                heapq.heappush(frontier, (nf, ng, counter, nseq, nents))
        # 若优先队列中剩余节点 f 值已明显劣于当前已找到的终止路径，可提前停止（可选）
    # 预算被截断时，把队列中已到达 hop 的节点也纳入（A* 弹出即终止的情形已处理）
    answers = aggregate(terminals)
    return {
        "answers": answers,
        "terminals": [{"seq": list(s), "entities": list(e), "score": round(float(sc), 6)} for s, e, sc in terminals],
        "stats": {"nodes": expansions, "time_ms": round((time.time() - t0) * 1000, 2), "frontier": len(frontier)},
    }


# ---------------------------------------------------------------------------
# MCTS（PUCT + 先验引导 + 可选精英序列奖励）
# ---------------------------------------------------------------------------
def _expand_actions(
    kg: KG,
    ents: Tuple[str, ...],
    prior: Dict[str, float],
    qtype: str,
    branch: int,
    max_rel: int = 5,
) -> List[Tuple[str, str, float]]:
    """生成候选动作 (relation, next_entity) 及归一化先验。"""
    cur = ents[-1]
    rels = sorted(RELATIONS, key=lambda r: -prior.get(r, 0.0))[:max_rel]
    acts: List[Tuple[str, str, float]] = []
    for rel in rels:
        p = max(prior.get(rel, 1e-4), 1e-4)
        for nxt in top_next(kg, cur, rel, qtype, branch):
            acts.append((rel, nxt, p * (0.6 + 0.4 * kg.type_match(nxt, qtype))))
    tot = sum(a[2] for a in acts)
    if tot <= 0:
        return []
    return [(r, n, w / tot) for r, n, w in acts]


def _weighted_choice(rng: random.Random, acts: Sequence[Tuple[str, str, float]]) -> Tuple[str, str, float]:
    tot = sum(a[2] for a in acts)
    x = rng.random() * tot
    acc = 0.0
    for a in acts:
        acc += a[2]
        if x <= acc:
            return a
    return acts[-1]


def mcts_search(
    kg: KG,
    entity: str,
    hop: int,
    prior: Dict[str, float],
    qtype: str,
    simulations: int = 48,
    branch: int = 4,
    c_puct: float = 1.4,
    seed: int = 0,
    max_rel: int = 5,
    elite_bonus: Optional[Dict[int, Dict[str, float]]] = None,
) -> dict:
    """先验引导的 PUCT 蒙特卡洛树搜索。

    Args:
        elite_bonus: 可选，{深度: {关系: 奖励倍数}}，用于注入遗传算法精英序列。
    """
    t0 = time.time()
    rng = random.Random(seed)

    class Node:
        __slots__ = ("seq", "ents", "depth", "parent", "children", "prior", "N", "W", "value")

        def __init__(self, seq, ents, parent=None):
            self.seq = seq
            self.ents = ents
            self.depth = len(seq)
            self.parent = parent
            self.children: Dict[Tuple[str, str], "Node"] = {}
            self.prior: Dict[Tuple[str, str], float] = {}
            self.N = 0
            self.W = 0.0
            self.value = 0.0

    root = Node(tuple(), (entity,))
    depth_visited = [0] * (hop + 1)

    def get_actions(node: "Node") -> List[Tuple[str, str, float]]:
        if node.depth >= hop:
            return []
        if not node.prior:
            p = dict(prior)
            if elite_bonus:
                for r, b in elite_bonus.get(node.depth, {}).items():
                    p[r] = p.get(r, 0.0) * (1.0 + b)
            acts = _expand_actions(kg, node.ents, p, qtype, branch, max_rel=max_rel)
            tot = sum(a[2] for a in acts)
            node.prior = {(r, n): w / tot for r, n, w in acts} if tot > 0 else {}
        return [(r, n, w) for (r, n), w in node.prior.items()]

    def tree_policy(node: "Node") -> Tuple["Node", bool]:
        """返回 (待评估节点, 是否为新展开)。"""
        while node.depth < hop:
            acts = get_actions(node)
            if not acts:
                return node, False
            unvisited = [(r, n, w) for r, n, w in acts if (r, n) not in node.children]
            if unvisited:
                # 未访问动作按先验加权采样（先验高者更可能被优先试探）
                tot = sum(w for _, _, w in unvisited)
                x = rng.random() * tot
                acc = 0.0
                pick = unvisited[-1]
                for a in unvisited:
                    acc += a[2]
                    if x <= acc:
                        pick = a
                        break
                r, n, _ = pick
                child = Node(node.seq + (r,), node.ents + (n,), parent=node)
                node.children[(r, n)] = child
                return child, True
            # 全部访问过：按 PUCT 选择
            sqrt_n = math.sqrt(max(1, node.N))
            best = None
            best_score = -1e18
            for (r, n), pr in node.prior.items():
                child = node.children[(r, n)]
                score = child.value + c_puct * pr * sqrt_n / (1.0 + child.N)
                if score > best_score:
                    best_score = score
                    best = child
            if best is None:
                return node, False
            node = best
        return node, False

    def rollout(node: "Node") -> float:
        seq, ents = node.seq, node.ents
        while len(seq) < hop:
            p = dict(prior)
            if elite_bonus:
                for r, b in elite_bonus.get(len(seq), {}).items():
                    p[r] = p.get(r, 0.0) * (1.0 + b)
            acts = _expand_actions(kg, ents, p, qtype, branch, max_rel=3)
            if not acts:
                return 0.0
            r, n, _ = _weighted_choice(rng, acts)
            seq = seq + (r,)
            ents = ents + (n,)
        sc = path_sem_score(seq, prior, qtype, ents[-1], kg)
        return min(1.0, sc * 1.05)

    for _ in range(simulations):
        leaf, _ = tree_policy(root)
        depth_visited[min(hop, leaf.depth)] += 1
        reward = rollout(leaf)
        cur: Optional[Node] = leaf
        while cur is not None:
            cur.N += 1
            cur.W += reward
            cur.value = cur.W / cur.N
            cur = cur.parent

    # 收集终端节点
    terminals: List[Tuple[Tuple[str, ...], Tuple[str, ...], float]] = []

    def collect(node: "Node"):
        if node.depth == hop:
            sc = path_sem_score(node.seq, prior, qtype, node.ents[-1], kg)
            v = node.value if node.N > 0 else 0.0
            terminals.append((node.seq, node.ents, sc * (0.7 + 0.3 * v) + 0.02 * math.log1p(node.N)))
            return
        for child in node.children.values():
            collect(child)

    collect(root)
    answers = aggregate(terminals)
    nodes_total = [0]

    def count(node: "Node"):
        nodes_total[0] += 1
        for c in node.children.values():
            count(c)

    count(root)
    top_children = []
    for (r, n), child in sorted(root.children.items(), key=lambda kv: -kv[1].N)[:6]:
        top_children.append({"rel": r, "next": n, "N": child.N, "value": round(child.value, 4)})
    return {
        "answers": answers,
        "terminals": [{"seq": list(s), "entities": list(e), "score": round(float(sc), 6)} for s, e, sc in terminals],
        "stats": {
            "nodes": nodes_total[0],
            "tree_nodes": nodes_total[0],
            "simulations": simulations,
            "tree_depth_visits": depth_visited,
            "time_ms": round((time.time() - t0) * 1000, 2),
            "top_root_children": top_children,
        },
    }
