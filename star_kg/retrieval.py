# -*- coding: utf-8 -*-
"""对比式检索增强（Contrastive Retrieval Augmentation, CRA）与特征校准。

CRA 把开发集中“问题模板 -> 金标关系序列”的经验组织成记忆库：
1. 用词/字符 n-gram 的 TF-IDF 向量检索最相近的历史模板；
2. 对每个候选关系 r 计算对比支持度：
       contrast(r) = (sum_{pos} w_i - λ * sum_{neg} w_i) / sum_i w_i
   其中 pos 为序列包含 r 的近邻，neg 为不包含 r 的近邻；
3. 以指数形式修正大模型先验：P'(r) ∝ P(r) * exp(β * contrast(r))。

校准模块以若干可解释特征（路径先验、多路径支持度、类型匹配、分数间隔、
检索一致度、先验熵）为输入，用小样本逻辑回归输出答案正确的校准概率，
用于选择性预测与拒答，从而抑制“高置信度错误”造成的幻觉。
"""
from __future__ import annotations

import json
import math
import os
import zlib
import re
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .kg import RELATIONS
from .qa import abstract_template


# ---------------------------------------------------------------------------
# 哈希 TF-IDF 向量器（无需第三方分词器，可离线运行）
# ---------------------------------------------------------------------------
class HashingTFIDF:
    def __init__(self, dim: int = 2048):
        self.dim = dim
        self.idf: np.ndarray = np.ones(dim, dtype=np.float32)
        self.fitted = False

    @staticmethod
    def _tokens(text: str) -> List[str]:
        low = text.lower()
        words = re.findall(r"[a-z0-9]+", low)
        chars = re.sub(r"\s+", " ", low)
        grams = [chars[i : i + 3] for i in range(max(0, len(chars) - 2))]
        return ["w:" + w for w in words] + ["c:" + g for g in grams]

    def _raw(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        toks = self._tokens(text)
        for t in toks:
            # 使用确定性哈希（crc32）而非 Python 内置 hash()，避免跨进程哈希随机化导致检索相似度漂移
            h = zlib.crc32(t.encode("utf-8")) % self.dim
            vec[h] += 1.0
        if vec.sum() > 0:
            vec = np.log1p(vec)
        return vec

    def fit(self, texts: Sequence[str]) -> "HashingTFIDF":
        mat = np.stack([self._raw(t) for t in texts])
        df = (mat > 0).sum(axis=0).astype(np.float32)
        self.idf = np.log((1.0 + len(texts)) / (1.0 + df)) + 1.0
        self.fitted = True
        return self

    def transform(self, texts: Sequence[str]) -> np.ndarray:
        mat = np.stack([self._raw(t) for t in texts]) * self.idf
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return mat / norms


class TemplateRetriever:
    """开发集模板记忆与对比式检索。"""

    def __init__(self, memory_path: str, dim: int = 2048, lam: float = 0.6, beta: float = 1.2):
        self.lam = lam
        self.beta = beta
        with open(memory_path, "r", encoding="utf-8") as f:
            self.memory: List[dict] = json.load(f)
        # 同一模板可能有多条记忆（不同跳数），全部保留
        self.texts = [m["template"] for m in self.memory]
        self.vec = HashingTFIDF(dim).fit(self.texts)
        self.matrix = self.vec.transform(self.texts)
        # 同一模板可能对应多条语义等价的关系序列（例如 share actors / share directors 在稠密电影图上
        # 都能到达同一答案集），对比证据使用其并集，避免只记住其中一条。
        self.seq_sets = [set(r for s in m.get("all_seqs", [m["seq"]]) for r in s) for m in self.memory]
        self.all_seq_sets = [set(tuple(s) for s in m.get("all_seqs", [m["seq"]])) for m in self.memory]

    def retrieve(self, template: str, k: int = 12) -> List[dict]:
        qv = self.vec.transform([template])[0]
        sims = self.matrix @ qv
        order = np.argsort(-sims)[:k]
        out = []
        for idx in order:
            s = float(sims[idx])
            if s <= 0:
                continue
            m = self.memory[int(idx)]
            out.append(
                {
                    "_idx": int(idx),
                    "template": m["template"],
                    "sim": round(s, 4),
                    "seq": m["seq"],
                    "all_seqs": m.get("all_seqs", [m["seq"]]),
                    "hop": m.get("hop"),
                    "qtype": m.get("qtype"),
                    "n_answers": m.get("n_answers", 0),
                }
            )
        return out

    def evidence(self, template: str, k: int = 12) -> dict:
        """返回近邻、关系级对比支持度与序列级检索支持度。"""
        neigh = self.retrieve(template, k=k)
        if not neigh:
            return {"neighbors": [], "contrast": {r: 0.0 for r in RELATIONS}, "seq_support": [], "weight_sum": 0.0}
        w = np.array([n["sim"] for n in neigh], dtype=np.float32)
        w = w / (w.sum() + 1e-9)
        contrast: Dict[str, float] = {}
        for r in RELATIONS:
            pos = sum(w[i] for i, n in enumerate(neigh) if r in self.seq_sets[self._index_of(n)])
            neg = sum(w[i] for i, n in enumerate(neigh) if r not in self.seq_sets[self._index_of(n)])
            # 仅当近邻中至少出现过 r 时才给出证据，避免无依据的负分
            if pos <= 0:
                contrast[r] = 0.0
            else:
                contrast[r] = float((pos - self.lam * neg) / (pos + neg + 1e-9))
        # 序列级支持度：近邻加权投票；同时把最相似模板自身记录的首选序列作为“模板锚点”加权，
        # 避免多个近邻的序列投票把最匹配模板的语义模式稀释掉。
        seq_score: Dict[Tuple[str, ...], float] = {}
        for i, n in enumerate(neigh):
            for s in n.get("all_seqs", [n["seq"]]):
                t = tuple(s)
                seq_score[t] = seq_score.get(t, 0.0) + float(w[i])
        anchor = tuple(neigh[0]["seq"])
        seq_score[anchor] = max(seq_score.get(anchor, 0.0), 0.85 * float(neigh[0]["sim"]))
        seq_support = sorted(
            [{"seq": list(s), "score": round(v, 4)} for s, v in seq_score.items()],
            key=lambda x: -x["score"],
        )[:8]
        return {"neighbors": neigh, "contrast": contrast, "seq_support": seq_support, "weight_sum": float(w.sum())}

    def _index_of(self, n: dict) -> int:
        return int(n.get("_idx", 0))

    def seq_support(self, template: str, seq: Sequence[str], k: int = 12) -> float:
        """给定关系序列，返回近邻模板中支持该序列的加权比例（0~1）。"""
        neigh = self.retrieve(template, k=k)
        if not neigh:
            return 0.0
        wsum = sum(n["sim"] for n in neigh) + 1e-9
        s = tuple(seq)
        hit = 0.0
        for n in neigh:
            alls = set(tuple(x) for x in n.get("all_seqs", [n["seq"]]))
            if s in alls:
                hit += n["sim"]
        return float(hit / wsum)

    def adjust_prior(self, template: str, prior: Dict[str, float], beta: Optional[float] = None, min_sim: float = 0.80) -> Tuple[Dict[str, float], Optional[dict]]:
        """用对比检索证据修正先验，返回 (修正后先验, 证据字典)。

        相似度门控：当最近邻模板的余弦相似度低于 ``min_sim`` 时（例如冷启动/盲化记忆下
        只剩语义较远的模板），检索证据不再可信，直接放弃本次检索修正并返回原先验与 None，
        由大模型先验、遗传算法与 MCTS/A* 搜索接管，避免错误模板把先验与锚点序列带偏。
        """
        ev = self.evidence(template)
        if not ev["neighbors"] or float(ev["neighbors"][0]["sim"]) < min_sim:
            return dict(prior), None
        beta = self.beta if beta is None else beta
        adj_raw = {}
        for r in RELATIONS:
            p = max(prior.get(r, 1e-4), 1e-6)
            adj_raw[r] = p * math.exp(beta * ev["contrast"].get(r, 0.0))
        tot = sum(adj_raw.values())
        adj = {r: v / tot for r, v in adj_raw.items()}
        ev["adjust"] = {r: round(adj[r] / max(prior.get(r, 1e-6), 1e-6), 4) for r in RELATIONS if adj[r] > prior.get(r, 0.0) * 1.05 or adj[r] < prior.get(r, 0.0) * 0.95}
        return adj, ev


# ---------------------------------------------------------------------------
# 逻辑回归校准器
# ---------------------------------------------------------------------------
FEATURE_NAMES = [
    "top1_score",       # 第一名答案的路径得分
    "log_support",      # 支持第一名答案的终端路径数（对数）
    "type_match",       # 第一名答案是否命中期望类型
    "margin",           # 第一名与第二名分数间隔
    "seq_prior",        # 第一名路径的关系序列几何平均先验
    "retrieval_support",# 检索记忆对该关系序列的支持度
    "neg_entropy",      # 先验分布的负归一化熵（越确定越大）
    "hop_norm",         # 跳数 / 3
]


class LogisticCalibrator:
    """带 L2 正则的小样本逻辑回归（牛顿法 / 梯度法），输出校准概率。"""

    def __init__(self, l2: float = 1.0):
        self.w = np.zeros(len(FEATURE_NAMES), dtype=np.float64)
        self.b = 0.0
        self.l2 = l2
        self.fitted = False
        self.mean = np.zeros(len(FEATURE_NAMES))
        self.std = np.ones(len(FEATURE_NAMES))

    def _norm(self, X: np.ndarray) -> np.ndarray:
        return (X - self.mean) / self.std

    def fit(self, X: np.ndarray, y: np.ndarray, iters: int = 300, lr: float = 0.2) -> "LogisticCalibrator":
        X = np.asarray(X, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        self.mean = X.mean(axis=0)
        self.std = X.std(axis=0)
        self.std[self.std < 1e-6] = 1.0
        Xn = self._norm(X)
        n, d = Xn.shape
        w = np.zeros(d)
        b = 0.0
        # 全批量梯度下降 + 动量，简单稳定
        vw = np.zeros(d)
        vb = 0.0
        for it in range(iters):
            z = Xn @ w + b
            p = 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))
            grad_w = (Xn.T @ (p - y)) / n + self.l2 * w / n
            grad_b = float(np.mean(p - y))
            vw = 0.9 * vw - lr * grad_w
            vb = 0.9 * vb - lr * grad_b
            w += vw
            b += vb
        self.w, self.b = w, b
        self.fitted = True
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        X = np.atleast_2d(np.asarray(X, dtype=np.float64))
        z = self._norm(X) @ self.w + self.b
        return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))

    def to_dict(self) -> dict:
        return {
            "w": self.w.tolist(),
            "b": float(self.b),
            "l2": self.l2,
            "mean": self.mean.tolist(),
            "std": self.std.tolist(),
            "fitted": self.fitted,
            "features": FEATURE_NAMES,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "LogisticCalibrator":
        c = cls(l2=d.get("l2", 1.0))
        c.w = np.array(d["w"], dtype=np.float64)
        c.b = float(d["b"])
        c.mean = np.array(d["mean"], dtype=np.float64)
        c.std = np.array(d["std"], dtype=np.float64)
        c.fitted = bool(d.get("fitted", True))
        return c

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=1)

    @classmethod
    def load(cls, path: str) -> "LogisticCalibrator":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


# ---------------------------------------------------------------------------
# 指标：ECE / Brier / AURC
# ---------------------------------------------------------------------------
def ece_score(conf: Sequence[float], correct: Sequence[int], n_bins: int = 10) -> float:
    conf = np.asarray(conf, dtype=np.float64)
    corr = np.asarray(correct, dtype=np.float64)
    if len(conf) == 0:
        return 0.0
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        if i == 0:
            mask = (conf >= lo) & (conf <= hi)
        else:
            mask = (conf > lo) & (conf <= hi)
        if mask.sum() == 0:
            continue
        ece += mask.mean() * abs(corr[mask].mean() - conf[mask].mean())
    return float(ece)


def brier_score(conf: Sequence[float], correct: Sequence[int]) -> float:
    conf = np.asarray(conf, dtype=np.float64)
    corr = np.asarray(correct, dtype=np.float64)
    return float(np.mean((conf - corr) ** 2)) if len(conf) else 0.0


def aurc(conf: Sequence[float], correct: Sequence[int]) -> float:
    """Area Under Risk-Coverage curve（越低越好）。"""
    conf = np.asarray(conf, dtype=np.float64)
    corr = np.asarray(correct, dtype=np.float64)
    if len(conf) == 0:
        return 0.0
    order = np.argsort(-conf)
    c = corr[order]
    risks = np.cumsum(1.0 - c) / np.arange(1, len(c) + 1)
    return float(np.mean(risks))


def selective_accuracy(conf: Sequence[float], correct: Sequence[int], coverage: float) -> Tuple[float, float, float]:
    """在给定覆盖率下的准确率与阈值。"""
    conf = np.asarray(conf, dtype=np.float64)
    corr = np.asarray(correct, dtype=np.float64)
    n = len(conf)
    if n == 0:
        return 0.0, 1.0, 0.0
    k = max(1, int(round(coverage * n)))
    order = np.argsort(-conf)
    sel = order[:k]
    thr = float(conf[order[k - 1]])
    return float(corr[sel].mean()), thr, float(corr[sel].sum() / max(1, corr.sum()))
