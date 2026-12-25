# -*- coding: utf-8 -*-
"""STAR-KG 推理管线与各对比方法。

方法列表：
  beam_lex     : 词法先验 + Beam 搜索（传统基线）
  beam_llm     : 大模型先验 + Beam 搜索
  astar_lex    : 词法先验 + A*
  astar_llm    : 大模型先验 + A*
  mcts_llm     : 大模型先验 + PUCT MCTS
  ga_llm       : 大模型先验 + 遗传算法（关系序列进化）
  star         : 完整 STAR-KG（LLM 先验 + 对比检索与序列锚定 + GA + MCTS/A* 混合搜索 + 校准）
  star_nocal   : 去掉校准（其余组件完整）
  star_no_ga   : 去掉遗传算法（CRA + MCTS/A* + 校准）
  star_no_retr : 去掉对比检索（LLM + GA + MCTS/A* + 校准）
  star_no_llm  : 去掉大模型（词法 + CRA + GA + MCTS/A* + 校准）
"""
from __future__ import annotations

import math
import os
import time
import zlib
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .genetic import ga_search
from .kg import KG, RELATIONS
from .llm import LLMPrior, abstract_key
from .qa import QAItem, lexical_prior
from .retrieval import FEATURE_NAMES, LogisticCalibrator, TemplateRetriever
from .search import aggregate, astar_search, beam_search, mcts_search, path_sem_score, prior_geo, top_next

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_KG = os.path.join(ROOT, "data", "metaqa", "kb.txt")
DEFAULT_PRIOR_CACHE = os.path.join(ROOT, "data", "samples", "llm_priors.json")
DEFAULT_MEMORY = os.path.join(ROOT, "data", "samples", "dev_memory.json")

METHODS = [
    "beam_lex",
    "beam_llm",
    "astar_lex",
    "astar_llm",
    "mcts_llm",
    "ga_llm",
    "star",
    "star_nocal",
    "star_no_ga",
    "star_no_retr",
    "star_no_llm",
]

METHOD_LABELS = {
    "beam_lex": "Beam-Lex（词法基线）",
    "beam_llm": "Beam-LLM",
    "astar_lex": "A*-Lex",
    "astar_llm": "A*-LLM",
    "mcts_llm": "MCTS-LLM",
    "ga_llm": "GA-LLM",
    "star": "STAR-KG（完整）",
    "star_nocal": "STAR-KG w/o Calibration",
    "star_no_ga": "STAR-KG w/o GA",
    "star_no_retr": "STAR-KG w/o Retrieval",
    "star_no_llm": "STAR-KG w/o LLM",
}


def paths_for_seq(kg: KG, start: str, seq: Sequence[str], qtype: str, limit: int = 120, avoid_revisit: bool = True) -> List[Tuple[Tuple[str, ...], Tuple[str, ...], float]]:
    """为给定关系序列实例化具体实体路径（每层截断以控制规模）。

    avoid_revisit=True 时跳过中途回到起点实体的分支，使证据路径为不重访主题实体的简单路径，
    与检索锚点的“自环答案过滤”口径一致。
    """
    layer: List[Tuple[str, ...]] = [(start,)]
    last = len(seq) - 1
    for i, rel in enumerate(seq):
        nxt: List[Tuple[str, ...]] = []
        seen = set()
        for ents in layer:
            cur = ents[-1]
            cands = sorted(kg.step(cur, rel), key=lambda e: (-kg.type_match(e, qtype), -kg.degrees.get(e, 0), e))
            for n in cands[:12]:
                if avoid_revisit and i < last and n == start:
                    continue
                p = ents + (n,)
                if p not in seen:
                    seen.add(p)
                    nxt.append(p)
        # 按当前层末端实体类型与度数保留最有希望的路径
        nxt.sort(key=lambda p: (-kg.type_match(p[-1], qtype), -kg.degrees.get(p[-1], 0), p))
        layer = nxt[:limit]
        if not layer:
            break
    return [(tuple(seq), p, 0.0) for p in layer]


def infer_noise_prior(prior: Dict[str, float], seed: int = 0, strength: float = 1.0) -> Dict[str, float]:
    """构造退化先验：以 strength 概率把先验替换为随机分布，用于鲁棒性实验。"""
    import random

    rng = random.Random(seed)
    if rng.random() > strength:
        return dict(prior)
    perm = list(RELATIONS)
    rng.shuffle(perm)
    vals = sorted(prior.get(r, 1e-4) for r in RELATIONS)
    rng.shuffle(vals)
    noisy = {r: max(vals[i], 1e-4) for i, r in enumerate(perm)}
    tot = sum(noisy.values())
    return {r: v / tot for r, v in noisy.items()}


class StarKG:
    """系统入口：加载资源并提供推理 / 校准接口。"""

    def __init__(
        self,
        kg_path: str = DEFAULT_KG,
        prior_cache: str = DEFAULT_PRIOR_CACHE,
        memory_path: str = DEFAULT_MEMORY,
        calibrator_dir: Optional[str] = None,
        use_llm: bool = True,
        use_retrieval: bool = True,
        min_retrieval_sim: float = 0.80,
    ):
        self.kg = KG.load(kg_path)
        self.llm: Optional[LLMPrior] = LLMPrior(prior_cache) if use_llm and os.path.exists(prior_cache) else None
        self.retriever: Optional[TemplateRetriever] = TemplateRetriever(memory_path) if use_retrieval and os.path.exists(memory_path) else None
        self.calibrators: Dict[str, LogisticCalibrator] = {}
        self.min_retrieval_sim = float(min_retrieval_sim)
        self.calibrator_dir = calibrator_dir
        # 校准置信度在正确样本上约 0.99、无答案压力题约 0.88，默认阈值取 0.95（见论文 4.6 节权衡）
        self.abstain_threshold = 0.95
        if calibrator_dir and os.path.isdir(calibrator_dir):
            for name in METHODS:
                p = os.path.join(calibrator_dir, f"{name}.json")
                if os.path.exists(p):
                    self.calibrators[name] = LogisticCalibrator.load(p)

    # ------------------------------------------------------------- priors
    def base_prior(self, template: str, use_llm: bool = True, noise: Optional[Dict[str, float]] = None) -> Tuple[Dict[str, float], str]:
        if noise is not None:
            return dict(noise), "noisy"
        if use_llm and self.llm is not None and self.llm.has(template):
            # 大模型语义先验与词法先验加权融合：LLM 提供关系级语义消歧，词法先验提供方向与领域先验的平滑，
            # 降低单一大模型在复杂组合模板上偶发错误（如关系链不完整）带来的偏差。
            llm_p = self.llm.score_dict(template)
            lex_p = lexical_prior(template)
            w = 0.65
            blended = {r: w * llm_p.get(r, 0.0) + (1.0 - w) * lex_p.get(r, 0.0) for r in RELATIONS}
            tot = sum(blended.values()) or 1.0
            return {r: v / tot for r, v in blended.items()}, "llm+lexical"
        return lexical_prior(template), "lexical"

    def seq_hint(self, template: str, use_llm: bool = True) -> List[str]:
        if use_llm and self.llm is not None and self.llm.has(template):
            return self.llm.seq(template)
        return []

    # --------------------------------------------------------------- run
    def run(
        self,
        item: QAItem,
        method: str = "star",
        noise: Optional[Dict[str, float]] = None,
        with_details: bool = True,
    ) -> dict:
        t0 = time.time()
        kg = self.kg
        hop, entity, qtype, template = item.hop, item.entity, item.qtype, item.template
        if entity is None or entity not in kg.entities:
            return self._empty_result(item, method, t0, reason="entity_not_linked")

        use_llm = method not in ("beam_lex", "astar_lex", "star_no_llm")
        use_cra = method in ("star", "star_nocal", "star_no_ga", "star_no_llm")
        use_ga = method in ("ga_llm", "star", "star_nocal", "star_no_retr", "star_no_llm")
        use_mcts = method in ("mcts_llm", "star", "star_nocal", "star_no_ga", "star_no_retr", "star_no_llm")
        use_beam = method in ("beam_lex", "beam_llm")
        use_astar = method in ("astar_lex", "astar_llm")

        # 评测题目沿用 qid 种子（保证实验可复现）；Web 自由查询的 qid 含时间戳，改用 (实体, 模板, 跳数) 派生种子，
        # 使同一问题重复查询得到完全一致的随机序列。
        if str(item.qid).startswith("web-"):
            seed_base = zlib.crc32(f"{entity}|{template}|{hop}".encode("utf-8")) % 10000
        else:
            seed_base = zlib.crc32(str(item.qid).encode("utf-8")) % 10000
        prior, prior_source = self.base_prior(template, use_llm=use_llm, noise=noise)
        retrieval_ev = None
        if use_cra and self.retriever is not None and noise is None:
            prior, retrieval_ev = self.retriever.adjust_prior(template, prior, min_sim=self.min_retrieval_sim)

        result: dict = {
            "qid": item.qid,
            "hop": hop,
            "question": item.question,
            "entity": entity,
            "qtype": qtype,
            "method": method,
            "prior_source": prior_source,
            "prior": {r: round(float(prior[r]), 5) for r in RELATIONS},
            "answers": [],
            "terminals": [],
            "ga": None,
            "search": None,
            "retrieval": self._slim_retrieval(retrieval_ev) if retrieval_ev else None,
            "evidence_paths": [],
            "stats": {},
        }

        # ---------------- 候选搜索 ----------------
        if use_beam:
            res = beam_search(kg, entity, hop, prior, qtype, beam_width=12, branch=6, max_expansions=220)
            result["answers"] = res["answers"]
            result["terminals"] = res["terminals"]
            result["search"] = {"type": "beam", "stats": res["stats"]}
        elif use_astar:
            res = astar_search(kg, entity, hop, prior, qtype, branch=6, max_expansions=220)
            result["answers"] = res["answers"]
            result["terminals"] = res["terminals"]
            result["search"] = {"type": "astar", "stats": res["stats"]}
        else:
            # 需要 GA 的方法先做序列进化
            ga_res = None
            if use_ga:
                extra = []
                hint = self.seq_hint(template, use_llm=use_llm) if noise is None else []
                if len(hint) == hop:
                    extra.append(hint)
                if retrieval_ev:
                    for s in retrieval_ev.get("seq_support", []):
                        if len(s["seq"]) == hop:
                            extra.append(s["seq"])
                ga_res = ga_search(kg, entity, hop, prior, qtype, pop_size=20, generations=12, seed=seed_base, extra_seqs=extra)
                result["ga"] = {
                    "best_seq": ga_res["best_seq"],
                    "elite_seqs": ga_res["elite_seqs"],
                    "trace": ga_res["trace"],
                    "stats": ga_res["stats"],
                }
                if method == "ga_llm":
                    # 纯 GA：按精英序列实例化答案
                    terminals = []
                    seen_ans = set()
                    for elite in ga_res["elite_seqs"]:
                        seq = elite["seq"]
                        for ans in kg.execute_seq(entity, seq):
                            seen_ans.add(ans)
                            terminals.append((tuple(seq), (entity, ans), path_sem_score(seq, prior, qtype, ans, kg)))
                    # 用完整执行结果补齐（paths_for_seq 仅用于构造证据路径）
                    agg = aggregate(terminals, topk=60)
                    # 完整答案集：把 execute_seq 的全部结果也纳入（相同 seq 得分）
                    have = {a["answer"] for a in agg}
                    for elite in ga_res["elite_seqs"][:1]:
                        seq = elite["seq"]
                        for ans in kg.execute_seq(entity, seq):
                            if ans not in have:
                                agg.append({"answer": ans, "score": path_sem_score(seq, prior, qtype, ans, kg), "support": 1, "paths": [{"seq": seq, "entities": [entity, ans], "score": 0.0}]})
                    agg.sort(key=lambda x: (-x["score"], -x["support"], x["answer"]))
                    result["answers"] = agg[:20]
                    result["terminals"] = [{"seq": list(s), "entities": list(e), "score": round(float(sc), 6)} for s, e, sc in terminals]
                    result["search"] = {"type": "ga", "stats": ga_res["stats"]}
            if use_mcts:
                # 说明：GA 精英序列不再强行改写 MCTS 的 PUCT 先验（避免错误精英把搜索带偏），
                # 而是作为独立候选源与 MCTS 结果合并，实现“全局进化探索 + 局部树搜索验证”的协同。
                elite_bonus = None
                mres = mcts_search(
                    kg,
                    entity,
                    hop,
                    prior,
                    qtype,
                    simulations=48,
                    branch=6,
                    c_puct=1.4,
                    seed=seed_base + 7,
                    max_rel=6,
                    elite_bonus=elite_bonus,
                )
                result["answers"] = mres["answers"]
                result["terminals"] = mres["terminals"]
                result["search"] = {"type": "mcts", "stats": mres["stats"], "elite_bonus": {str(k): v for k, v in (elite_bonus or {}).items()}}
                if not result["answers"] and method != "ga_llm":
                    # 先验过度集中导致 MCTS 未触达答案时，回退到同先验下的 Beam 搜索
                    bres = beam_search(kg, entity, hop, prior, qtype, beam_width=12, branch=6, max_expansions=220)
                    result["answers"] = bres["answers"]
                    result["terminals"] = bres["terminals"]
                    result["search"]["fallback"] = "beam"
                    result["search"]["stats"] = dict(result["search"]["stats"], fallback_nodes=bres["stats"]["nodes"])
                if method in ("star", "star_nocal", "star_no_ga", "star_no_retr", "star_no_llm"):
                    # 混合搜索：在相同先验下再运行一次 A*，把确定性最优优先搜索的答案合并进候选池，
                    # 与 MCTS 的随机树搜索形成互补（对应研究主线中的 “A*/MCTS 混合路径搜索”）。
                    ares2 = astar_search(kg, entity, hop, prior, qtype, branch=6, max_expansions=220)
                    result["answers"] = self._merge_answer_lists(result["answers"], ares2["answers"])
                    result["terminals"] = result["terminals"] + ares2["terminals"]
                    result["search"]["astar_nodes"] = ares2["stats"]["nodes"]
                if ga_res and method in ("star", "star_nocal", "star_no_retr", "star_no_llm"):
                    self.merge_ga_candidates(result, entity, qtype, prior, ga_res, max_per_seq=40)
                # 若 MCTS 未找到答案但 GA 有，则回退到 GA 精英答案
                if not result["answers"] and ga_res:
                    seq = ga_res["elite_seqs"][0]["seq"]
                    res_ans = kg.execute_seq(entity, seq)
                    result["answers"] = [
                        {"answer": a, "score": path_sem_score(seq, prior, qtype, a, kg), "support": 1, "paths": [{"seq": seq, "entities": [entity, a], "score": 0.0}]}
                        for a in list(res_ans)[:20]
                    ]
                    result["terminals"] = [{"seq": seq, "entities": [entity, a], "score": round(path_sem_score(seq, prior, qtype, a, kg), 6)} for a in res_ans]

        # ---------------- 检索序列级候选与加权 ----------------
        if retrieval_ev is not None and method in ("star", "star_nocal", "star_no_ga", "star_no_llm"):
            self.apply_retrieval_candidates(result, entity, qtype, prior, retrieval_ev)

        # ---------------- 首选序列完整实例化 ----------------
        if result["answers"] and method not in ("beam_lex", "beam_llm", "astar_lex", "astar_llm"):
            self.complete_by_sequence(result, entity, qtype, prior)

        # ---------------- 过滤自环答案 ----------------
        # 例如“X 与谁共同执导”会经 directed_by^-1 > directed_by 回到 X 本身，
        # 主题实体不属于答案集合，应予剔除。
        if result["answers"]:
            result["answers"] = [a for a in result["answers"] if a["answer"] != entity]
            result["terminals"] = [t for t in result["terminals"] if (t.get("entities") or [None])[-1] != entity]

        # ---------------- 证据路径 ----------------
        if with_details:
            ev_paths = []
            for a in result["answers"][:5]:
                raw_paths = a.get("paths", [])[:3]
                # 证据链优先展示不重访主题实体的简单路径；若某答案只有自环路径可达则保底保留一条
                simple_paths = [p for p in raw_paths if not (len(p.get("entities", [])) > 2 and entity in p.get("entities", [])[1:-1])]
                show = simple_paths if simple_paths else raw_paths[:1]
                for p in show[:1]:  # 每个候选答案只展示首选证据路径，避免重复答案占满列表
                    ev_paths.append({"answer": a["answer"], "seq": p["seq"], "entities": p.get("entities", []), "score": p.get("score", a["score"])})
            result["evidence_paths"] = ev_paths[:8]

        # ---------------- 校准 ----------------
        feats = self.features(result, item)
        result["features"] = {name: round(float(v), 5) for name, v in zip(FEATURE_NAMES, feats)}
        # star_nocal 为“去校准”消融：强制不使用校准器与拒答阈值
        calib = None if method == "star_nocal" else self.calibrators.get(method)
        top = result["answers"][0] if result["answers"] else None
        if top is None:
            conf = 0.0
        elif calib is not None and calib.fitted:
            conf = float(calib.predict(feats.reshape(1, -1))[0])
        else:
            # 未校准时的启发式置信度：路径得分 × 类型因子
            conf = float(min(1.0, top["score"] * (0.6 + 0.4 * kg.type_match(top["answer"], qtype))))
        threshold = self.abstain_threshold if method == "star" else 0.0
        abstain = (top is None) or (conf < threshold and bool(result["answers"]))
        result["confidence"] = round(float(conf), 4)
        result["abstain"] = bool(abstain)
        result["calibrated"] = bool(calib is not None and calib.fitted)
        result["prediction"] = [] if abstain else [a["answer"] for a in result["answers"][:5]]
        result["stats"] = {
            "time_ms": round((time.time() - t0) * 1000, 2),
            "nodes": int((result.get("search") or {}).get("stats", {}).get("nodes", 0)),
            "llm_cached": bool(self.llm is not None and self.llm.has(template)),
        }
        return result

    def _slim_retrieval(self, ev: Optional[dict]) -> Optional[dict]:
        if not ev:
            return None
        return {
            "neighbors": [
                {"template": n["template"], "sim": n["sim"], "seq": n["seq"], "hop": n.get("hop")}
                for n in ev.get("neighbors", [])[:6]
            ],
            "contrast": {k: round(v, 4) for k, v in ev.get("contrast", {}).items() if abs(v) > 1e-6},
            "seq_support": ev.get("seq_support", [])[:6],
            "adjust": ev.get("adjust", {}),
        }

    def _empty_result(self, item: QAItem, method: str, t0: float, reason: str) -> dict:
        return {
            "qid": item.qid,
            "hop": item.hop,
            "question": item.question,
            "entity": item.entity,
            "qtype": item.qtype,
            "method": method,
            "prior_source": "none",
            "prior": {r: round(1.0 / len(RELATIONS), 5) for r in RELATIONS},
            "answers": [],
            "terminals": [],
            "ga": None,
            "search": None,
            "retrieval": None,
            "evidence_paths": [],
            "features": {k: 0.0 for k in FEATURE_NAMES},
            "confidence": 0.0,
            "abstain": True,
            "calibrated": False,
            "prediction": [],
            "stats": {"time_ms": round((time.time() - t0) * 1000, 2), "nodes": 0, "llm_cached": False},
            "reason": reason,
        }

    @staticmethod
    def _merge_answer_lists(primary: List[dict], secondary: List[dict]) -> List[dict]:
        """合并两个候选答案列表：同答案保留较高分路径并累加支持度。"""
        merged: Dict[str, dict] = {a["answer"]: dict(a) for a in primary}
        for a in secondary:
            if a["answer"] in merged:
                cur = merged[a["answer"]]
                cur["support"] = cur.get("support", 0) + a.get("support", 0)
                if a["score"] > cur["score"]:
                    cur["score"] = a["score"]
                    cur["paths"] = (a.get("paths") or []) + (cur.get("paths") or [])
                else:
                    cur["paths"] = (cur.get("paths") or []) + (a.get("paths") or [])
                cur["paths"] = cur["paths"][:5]
            else:
                merged[a["answer"]] = dict(a)
        out = list(merged.values())
        out.sort(key=lambda x: (-x["score"], -x.get("support", 0), x["answer"]))
        return out[:30]

    def merge_ga_candidates(self, result: dict, entity: str, qtype: str, prior: Dict[str, float], ga_res: dict, max_per_seq: int = 40) -> None:
        """将遗传算法精英序列在图上完整实例化，合并进 MCTS 候选池（得分略低于搜索直接命中的答案）。"""
        kg = self.kg
        answers = result.get("answers") or []
        existing = {a["answer"]: a for a in answers}
        top_score = answers[0]["score"] if answers else 1.0
        for elite in ga_res.get("elite_seqs", [])[:2]:
            seq = elite["seq"]
            full = kg.execute_seq(entity, seq)
            if not full:
                continue
            path_map: Dict[str, List[str]] = {}
            for _s, ents, _sc in paths_for_seq(kg, entity, seq, qtype, limit=200):
                path_map.setdefault(ents[-1], list(ents))
            cands = [e for e in full if e != entity]
            cands.sort(key=lambda e: (-kg.type_match(e, qtype), -kg.degrees.get(e, 0), e))
            for e in cands[:max_per_seq]:
                sc = path_sem_score(seq, prior, qtype, e, kg) * 0.97
                if e in existing:
                    existing[e]["support"] += 1
                    continue
                rec = {
                    "answer": e,
                    "score": min(sc, top_score * 0.985),
                    "support": 1,
                    "paths": [{"seq": list(seq), "entities": path_map.get(e, [entity, e]), "score": round(float(sc), 6)}],
                }
                answers.append(rec)
                existing[e] = rec
        answers.sort(key=lambda a: (-a["score"], -a["support"], a["answer"]))
        result["answers"] = answers[:30]

    def _reachable_without_revisit(self, entity: str, seq: List[str]) -> set:
        """沿关系序列从 entity 出发可到达、且中途不重访 entity 的终点集合。

        用于识别“自环派生答案”：如 E 是电影、序列为 starred_actors→starred_actors^-1→has_genre 时，
        演员→电影一步可以回到 E 本身，从而把 E 自己的类型也带进答案集；这类答案在“与 E 共享演员的
        其他电影”语义下并不属于金标。若某答案还能经由不重访 E 的简单路径到达，则仍然保留。
        """
        kg = self.kg
        frontier = {entity}
        last = len(seq) - 1
        for i, rel in enumerate(seq):
            nxt = set()
            for e in frontier:
                for n in kg.step(e, rel):
                    if i < last and n == entity:
                        continue
                    nxt.add(n)
            frontier = nxt
            if not frontier:
                break
        return frontier

    def apply_retrieval_candidates(self, result: dict, entity: str, qtype: str, prior: Dict[str, float], retrieval_ev: Optional[dict], bonus: float = 0.5) -> None:
        """用检索记忆中的序列级证据直接生成并加权答案（对比式检索增强的“路径级”落点）。

        relation 级的先验修正只改变搜索的倾向，在 3 跳高扇出图上仍可能被大量分支稀释；
        这里把近邻模板支持度最高的若干条完整关系序列直接在 KG 上实例化，对由其得到的答案
        给予 0.5×检索支持度的加分，从而把“历史模板确实走通过这条路径”的经验落到候选答案上。
        """
        kg = self.kg
        if not retrieval_ev:
            return
        sup = retrieval_ev.get("seq_support") or []
        if not sup:
            return
        # 只采信检索支持度最高的“锚点”序列（通常来自最相似模板），避免多条弱支持序列互相竞争把 Top-1 带偏
        top_seq = tuple(sup[0]["seq"])
        seq_w = {top_seq: float(sup[0].get("score", 1.0))}
        if not seq_w:
            return
        answers = result.get("answers") or []
        existing = {a["answer"]: a for a in answers}
        simple_sets: Dict[Tuple[str, ...], set] = {}
        for seq, w in sorted(seq_w.items(), key=lambda kv: -kv[1])[:3]:
            full = kg.execute_seq(entity, seq)
            if not full:
                continue
            typed = [e for e in full if e != entity and kg.type_match(e, qtype) >= 0.5]
            cands = typed if typed else [e for e in full if e != entity]
            # 剔除“只能经由回到主题实体自身的自环路径”得到的答案：
            # 例如“与 [E] 共享演员的电影的类型”中，[E] 自身的类型只是自环产物，并非题目所问；
            # 只保留存在不重访主题实体的简单路径的答案（若不存在这类答案则放弃该序列）。
            simple = self._reachable_without_revisit(entity, list(seq))
            cands = [e for e in cands if e in simple]
            if not cands:
                continue
            simple_sets[tuple(seq)] = simple
            pm: Dict[str, List[str]] = {}
            for _s, ents, _sc in paths_for_seq(kg, entity, list(seq), qtype, limit=300):
                pm.setdefault(ents[-1], list(ents))
            for e in cands:
                sc = path_sem_score(list(seq), prior, qtype, e, kg)
                path = {"seq": list(seq), "entities": pm.get(e, [entity, e]), "score": round(float(sc), 6)}
                if e in existing:
                    rec = existing[e]
                    paths = rec.get("paths") or []
                    cur = paths[0] if paths else None
                    cur_ents = (cur or {}).get("entities", [])
                    revisit = len(cur_ents) > 2 and entity in cur_ents[1:-1]
                    # 若现有首选路径不是该检索序列，或该路径中途重访了主题实体（自环），
                    # 则把不重访的简单检索路径前置，保证证据链与打分口径一致
                    if cur is None or cur.get("seq") != list(seq) or revisit:
                        rest = [p for p in paths if not (p.get("seq") == path["seq"] and p.get("entities") == path["entities"])]
                        rec["paths"] = [path] + rest[:4]
                    rec["support"] = rec.get("support", 1) + 1
                else:
                    rec = {"answer": e, "score": sc, "support": 1, "paths": [path]}
                    answers.append(rec)
                    existing[e] = rec
        for a in answers:
            paths = a.get("paths") or []
            if paths:
                s0 = tuple(paths[0].get("seq", []))
                if s0 in seq_w and a["answer"] in simple_sets.get(s0, set()):
                    a["score"] = float(a["score"]) + bonus * seq_w[s0]
        answers.sort(key=lambda x: (-x["score"], -x.get("support", 0), x["answer"]))
        result["answers"] = answers[:30]

    def complete_by_sequence(self, result: dict, entity: str, qtype: str, prior: Dict[str, float], max_add: int = 60) -> None:
        """用首选关系序列对 KG 做一次完整实例化，补齐被搜索预算截断的答案。

        MCTS 的模拟次数有限，对于答案规模较大的 3 跳问题只能触达部分终端实体；
        而一旦首选关系序列被确认，就可以直接在图上执行该序列并收集全部答案，
        这既保持证据链同源，又显著提升召回与 F1。
        """
        kg = self.kg
        answers = result.get("answers") or []
        if not answers:
            return
        paths0 = answers[0].get("paths") or []
        if not paths0:
            return
        top_seq = paths0[0]["seq"]
        full = kg.execute_seq(entity, top_seq)
        have = {a["answer"] for a in answers}
        # 同样剔除仅由自环路径（中途回到主题实体）得到的答案，避免把 E 自身的属性当作补充答案
        simple = self._reachable_without_revisit(entity, list(top_seq))
        cands = [e for e in full if e not in have and e != entity and e in simple]
        if not cands:
            return
        cands.sort(key=lambda e: (-kg.type_match(e, qtype), -kg.degrees.get(e, 0), e))
        cands = cands[:max_add]
        path_map: Dict[str, List[str]] = {}
        for _seq, ents, _sc in paths_for_seq(kg, entity, top_seq, qtype, limit=300):
            path_map.setdefault(ents[-1], list(ents))
        top_score = answers[0]["score"]
        for e in cands:
            sc = min(path_sem_score(top_seq, prior, qtype, e, kg), top_score * 0.98)
            answers.append(
                {
                    "answer": e,
                    "score": sc,
                    "support": 1,
                    "paths": [{"seq": list(top_seq), "entities": path_map.get(e, [entity, e]), "score": round(float(sc), 6)}],
                }
            )
        answers.sort(key=lambda a: (-a["score"], -a["support"], a["answer"]))
        result["answers"] = answers[:30]

    # ------------------------------------------------------------ features
    def features(self, result: dict, item: QAItem) -> np.ndarray:
        kg = self.kg
        ans = result.get("answers") or []
        prior = result.get("prior") or {r: 1 / len(RELATIONS) for r in RELATIONS}
        hop = item.hop or 1
        ent = np.array([-(p * math.log(max(p, 1e-9))) for p in prior.values()]).sum()
        neg_ent = 1.0 - ent / math.log(len(RELATIONS))
        if not ans:
            return np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, neg_ent, hop / 3.0], dtype=np.float64)
        top = ans[0]
        second = ans[1] if len(ans) > 1 else None
        paths = top.get("paths") or []
        seq = paths[0]["seq"] if paths else []
        p_geo = prior_geo(seq, prior) if seq else 0.0
        rsup = 0.0
        if self.retriever is not None and seq:
            rsup = self.retriever.seq_support(item.template, seq)
        margin = float(top["score"] - second["score"]) if second else float(top["score"])
        return np.array(
            [
                float(min(1.0, top.get("score", 0.0))),
                math.log1p(float(top.get("support", 0))),
                float(kg.type_match(top["answer"], item.qtype)),
                float(max(0.0, min(1.0, margin))),
                float(p_geo),
                float(rsup),
                float(neg_ent),
                hop / 3.0,
            ],
            dtype=np.float64,
        )
