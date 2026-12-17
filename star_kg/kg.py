# -*- coding: utf-8 -*-
"""知识图谱底层数据结构。

MetaQA 的原始三元组形如 ``subject|relation|object``，只存储正向边。
多跳问答中大量问题需要沿着反向边行走（例如“某导演执导了哪些电影”需要
从导演出发走 ``directed_by^-1``），因此本模块在加载时同时构建正向邻接表
与反向邻接表，并统一抽象为 18 种可遍历关系（9 个正向 + 9 个反向）。
"""
from __future__ import annotations

import os
import re
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

BASE_RELATIONS: Tuple[str, ...] = (
    "directed_by",
    "written_by",
    "starred_actors",
    "release_year",
    "has_genre",
    "has_tags",
    "in_language",
    "has_imdb_rating",
    "has_imdb_votes",
)
INV_SUFFIX = "^-1"
RELATIONS: Tuple[str, ...] = BASE_RELATIONS + tuple(r + INV_SUFFIX for r in BASE_RELATIONS)

# 关系的中文释义，用于论文展示与前端提示
REL_ZH: Dict[str, str] = {
    "directed_by": "导演",
    "written_by": "编剧",
    "starred_actors": "主演",
    "release_year": "上映年份",
    "has_genre": "类型",
    "has_tags": "标签",
    "in_language": "语言",
    "has_imdb_rating": "IMDb评分",
    "has_imdb_votes": "IMDb投票数",
}


def zh(rel: str) -> str:
    """返回关系的可读名称（含反向标记）。"""
    inv = rel.endswith(INV_SUFFIX)
    base = rel[: -len(INV_SUFFIX)] if inv else rel
    name = REL_ZH.get(base, base)
    return ("反向" + name) if inv else name


class KG:
    """带反向边的知识图谱。

    Attributes:
        fwd: subject -> relation -> set(object)
        inv: object -> relation -> set(subject)   # 存储的是反向遍历时的下一跳
        entities: 全部实体集合
        degrees: 实体出度（正向边数）
    """

    def __init__(self) -> None:
        self.fwd: Dict[str, Dict[str, Set[str]]] = defaultdict(lambda: defaultdict(set))
        self.inv: Dict[str, Dict[str, Set[str]]] = defaultdict(lambda: defaultdict(set))
        self.entities: Set[str] = set()
        self.degrees: Dict[str, int] = {}
        self.triples: List[Tuple[str, str, str]] = []
        # 列类型索引，用于软类型约束
        self.type_sets: Dict[str, Set[str]] = defaultdict(set)

    # ------------------------------------------------------------------ load
    @classmethod
    def load(cls, path: str) -> "KG":
        kg = cls()
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n\r")
                if not line:
                    continue
                parts = line.split("|")
                if len(parts) != 3:
                    continue
                kg.add(parts[0], parts[1], parts[2])
        kg.finalize()
        return kg

    def add(self, s: str, r: str, o: str) -> None:
        if r not in BASE_RELATIONS:
            return
        self.fwd[s][r].add(o)
        self.inv[o][r].add(s)
        self.entities.add(s)
        self.entities.add(o)
        self.triples.append((s, r, o))

    def finalize(self) -> None:
        # 计算实体度数与软类型集合
        for e in self.entities:
            self.degrees[e] = sum(len(v) for v in self.fwd.get(e, {}).values())
        ts = self.type_sets
        for s, r, o in self.triples:
            if r == "directed_by":
                ts["person"].add(o)
                ts["movie"].add(s)
            elif r == "starred_actors":
                ts["person"].add(o)
                ts["movie"].add(s)
            elif r == "written_by":
                ts["person"].add(o)
                ts["movie"].add(s)
            elif r == "release_year":
                ts["year"].add(o)
                ts["movie"].add(s)
            elif r == "has_genre":
                ts["genre"].add(o)
                ts["movie"].add(s)
            elif r == "in_language":
                ts["language"].add(o)
                ts["movie"].add(s)
            elif r == "has_tags":
                ts["tag"].add(o)
                ts["movie"].add(s)
            elif r == "has_imdb_rating":
                ts["rating"].add(o)
                ts["movie"].add(s)
            elif r == "has_imdb_votes":
                ts["votes"].add(o)
                ts["movie"].add(s)

    # ------------------------------------------------------------- traversal
    def step(self, entity: str, rel: str) -> Set[str]:
        """从实体出发沿关系 rel 走一步，返回下一跳实体集合。"""
        if rel.endswith(INV_SUFFIX):
            base = rel[: -len(INV_SUFFIX)]
            return self.inv.get(entity, {}).get(base, set())
        return self.fwd.get(entity, {}).get(rel, set())

    def outgoing(self, entity: str) -> List[Tuple[str, str]]:
        """返回实体所有可走的一步 (relation, next_entity)。"""
        out: List[Tuple[str, str]] = []
        for r, objs in self.fwd.get(entity, {}).items():
            for o in objs:
                out.append((r, o))
        for r, subs in self.inv.get(entity, {}).items():
            for s in subs:
                out.append((r + INV_SUFFIX, s))
        return out

    def entities_of_type(self, qtype: str) -> Set[str]:
        return self.type_sets.get(qtype, set())

    def type_match(self, entity: str, qtype: Optional[str]) -> float:
        """软类型匹配度：命中期望类型返回 1.0，否则 0.0。"""
        if not qtype:
            return 0.5
        return 1.0 if entity in self.type_sets.get(qtype, set()) else 0.0

    # ----------------------------------------------------------- path helpers
    def execute_seq(self, start: str, seq: Sequence[str]) -> Set[str]:
        """依次执行关系序列，返回最终实体集合；中间为空则提前结束。"""
        cur: Set[str] = {start}
        for rel in seq:
            nxt: Set[str] = set()
            for e in cur:
                nxt |= self.step(e, rel)
            cur = nxt
            if not cur:
                break
        return cur


    def seqs_to_gold(self, start: str, gold: Set[str], hop: int, max_seqs: int = 24) -> List[Tuple[str, ...]]:
        """枚举恰好 ``hop`` 跳、从 start 到达 gold 的关系序列（按关系序列去重）。

        与 ``shortest_seq_to_gold`` 不同，本方法要求路径长度严格等于 hop，
        避免把“恰好也能到达部分金标答案”的更短路径误当作该模板的金标序列。
        """
        can: List[Set[str]] = [set(gold)]
        for d in range(1, hop + 1):
            prev: Set[str] = set()
            for e in can[d - 1]:
                for subs in self.inv.get(e, {}).values():
                    prev |= subs
                for objs in self.fwd.get(e, {}).values():
                    prev |= objs
            can.append(prev)
        if start not in can[hop]:
            return []
        results: List[Tuple[str, ...]] = []
        seen: Set[Tuple[str, ...]] = set()
        budget = [80000]  # 限制 DFS 调用次数，避免高扇出节点导致组合爆炸

        def dfs(entity: str, rem: int, seq: List[str]) -> None:
            if len(results) >= max_seqs or budget[0] <= 0:
                return
            budget[0] -= 1
            if rem == 0:
                if entity in gold:
                    t = tuple(seq)
                    if t not in seen:
                        seen.add(t)
                        results.append(t)
                return
            for rel, nxt in self.outgoing(entity):
                if rem - 1 == 0:
                    if nxt in gold:
                        dfs(nxt, 0, seq + [rel])
                elif nxt in can[rem - 1]:
                    dfs(nxt, rem - 1, seq + [rel])

        dfs(start, hop, [])
        return results

    def shortest_seq_to_gold(self, start: str, gold: Set[str], max_hop: int = 3) -> List[Tuple[str, ...]]:
        """回溯式推断能够从 start 到达 gold 的最短关系序列（用于离线分析）。

        采用双向剪枝：先反向计算每个深度上能够到达 gold 的实体集合，
        再正向扩展时只保留可能到达 gold 的节点，避免组合爆炸。
        """
        if start in gold:
            return [tuple()]
        # can[d]: 恰好剩 d 步时能到达 gold 的实体集合（允许任意关系）
        can: List[Set[str]] = [set(gold)]
        for d in range(1, max_hop + 1):
            prev = set()
            for e in can[d - 1]:
                for subs in self.inv.get(e, {}).values():
                    prev |= subs
                for objs in self.fwd.get(e, {}).values():
                    prev |= objs
            can.append(prev)
        if start not in can[max_hop] and not any(start in can[d] for d in range(1, max_hop + 1)):
            return []

        results: List[Tuple[str, ...]] = []
        seen: Set[Tuple[str, ...]] = set()

        def dfs(entity: str, depth: int, seq: List[str]) -> None:
            remaining = depth
            if remaining == 0:
                if entity in gold:
                    t = tuple(seq)
                    if t not in seen:
                        seen.add(t)
                        results.append(t)
                return
            for rel, nxt in self.outgoing(entity):
                # 下一跳必须在剩余 remaining-1 步内能到达 gold
                if remaining - 1 == 0:
                    if nxt in gold:
                        dfs(nxt, 0, seq + [rel])
                elif nxt in can[remaining - 1]:
                    dfs(nxt, remaining - 1, seq + [rel])

        for hop in range(1, max_hop + 1):
            dfs(start, hop, [])
            if results:
                break  # 只取最短的那一层
        return results


if __name__ == "__main__":  # pragma: no cover
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    kg = KG.load(os.path.join(here, "data", "metaqa", "kb.txt"))
    print("triples:", len(kg.triples), "entities:", len(kg.entities), "relations:", len(BASE_RELATIONS))
    for k, v in kg.type_sets.items():
        print(" type", k, len(v))
    s = "Kismet"
    print("Kismet outgoing:", kg.outgoing(s)[:5])
