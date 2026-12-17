# -*- coding: utf-8 -*-
"""评测指标与批量实验执行器。"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .kg import KG
from .qa import QAItem

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(ROOT, "results")


def item_from_dict(d: dict) -> QAItem:
    fields = ["qid", "hop", "question", "answers", "entity", "template", "qtype", "answerable"]
    kw = {k: d.get(k) for k in fields if k in d}
    kw.setdefault("answerable", True)
    kw["meta"] = d.get("meta", {})
    return QAItem(**kw)


def load_jsonl(path: str) -> List[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def predicted_set(result: dict, min_rel: float = 0.75, max_n: int = 30, apply_abstain: bool = True) -> List[str]:
    ans = result.get("answers") or []
    if not ans or (apply_abstain and result.get("abstain")):
        return []
    top = ans[0]["score"]
    out = []
    for a in ans:
        if a["score"] >= min_rel * top - 1e-12:
            out.append(a["answer"])
        if len(out) >= max_n:
            break
    return out


def compute_metrics(result: dict, item: QAItem, gold_seqs: Optional[Sequence[Sequence[str]]] = None) -> dict:
    """单题指标。

    - hit1: 排名第一的答案是否命中金标
    - f1: 自适应阈值答案集合与金标集合的 F1
    - exact: 答案集合是否完全一致
    - seq_hit: 排名第一的路径关系序列是否命中金标关系序列（离线分析）
    - abstain: 系统是否拒答
    """
    gold = set(item.answers or [])
    ans = result.get("answers") or []
    abstain = bool(result.get("abstain"))
    # 说明：Hits@1/F1 衡量“模型给出答案本身”的质量，与是否拒答解耦；
    # 拒答造成的影响通过 coverage / 选择性准确率 / 无答案拒答率单独评估。
    top1 = ans[0]["answer"] if ans else None
    hit1 = int(top1 is not None and top1 in gold) if gold else 0
    pred = set(predicted_set(result, apply_abstain=False)) if gold else set()
    if gold:
        tp = len(pred & gold)
        prec = tp / len(pred) if pred else 0.0
        rec = tp / len(gold) if gold else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) > 0 else 0.0
        exact = int(pred == gold)
    else:
        f1, exact = 0.0, 0
    seq_hit = 0
    if gold_seqs and ans:
        top_paths = ans[0].get("paths") or []
        seq = top_paths[0]["seq"] if top_paths else []
        gs = {tuple(s) for s in gold_seqs}
        seq_hit = int(tuple(seq) in gs)
    return {
        "qid": item.qid,
        "hop": item.hop,
        "answerable": bool(gold),
        "hit1": hit1,
        "f1": round(float(f1), 5),
        "exact": exact,
        "seq_hit": seq_hit,
        "abstain": int(abstain),
        "confidence": float(result.get("confidence", 0.0)),
        "top1": top1,
        "pred_set": sorted(pred),
        "gold_size": len(gold),
        "n_answers": len(ans),
        "time_ms": float((result.get("stats") or {}).get("time_ms", 0.0)),
        "nodes": int((result.get("stats") or {}).get("nodes", 0)),
        "calibrated": bool(result.get("calibrated")),
    }


def aggregate_metrics(rows: Sequence[dict]) -> dict:
    if not rows:
        return {}
    ans_rows = [r for r in rows if r["answerable"]]
    un_rows = [r for r in rows if not r["answerable"]]

    def mean(xs):
        return float(np.mean(xs)) if len(xs) else 0.0

    out = {
        "n": len(rows),
        "n_answerable": len(ans_rows),
        "n_unanswerable": len(un_rows),
        "hit1": mean([r["hit1"] for r in ans_rows]),
        "f1": mean([r["f1"] for r in ans_rows]),
        "exact": mean([r["exact"] for r in ans_rows]),
        "seq_hit": mean([r["seq_hit"] for r in ans_rows]),
        "coverage": mean([1 - r["abstain"] for r in ans_rows]),
        "abstain_unans": mean([r["abstain"] for r in un_rows]) if un_rows else 0.0,
        "false_answer_unans": mean([1 - r["abstain"] for r in un_rows]) if un_rows else 0.0,
        "avg_time_ms": mean([r["time_ms"] for r in rows]),
        "avg_nodes": mean([r["nodes"] for r in rows]),
    }
    return out


def aggregate_by_hop(rows: Sequence[dict]) -> Dict[str, dict]:
    out = {}
    for hop in (1, 2, 3):
        sub = [r for r in rows if r["hop"] == hop]
        if sub:
            out[str(hop)] = aggregate_metrics(sub)
    out["all"] = aggregate_metrics(rows)
    return out
