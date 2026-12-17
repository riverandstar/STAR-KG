# -*- coding: utf-8 -*-
"""问题解析、实体链接、类型推断与词法先验。

MetaQA 的问题带有显式实体标记 ``[Entity]``。本模块负责：
1. 抽取主题实体并做 KB 内链接（支持带括号与不带括号两种输入）；
2. 抽象问题模板（实体替换为 ``[E]``）并推断期望答案类型；
3. 构造不依赖大模型的词法先验（供传统基线使用）；
4. 读取 QA 数据集并完成采样、金标关系序列推断等工具函数。
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .kg import BASE_RELATIONS, INV_SUFFIX, KG, RELATIONS

ENTITY_RE = re.compile(r"\[([^\[\]]+)\]")

# ---------------------------------------------------------------------------
# 答案类型推断：按从具体到宽泛的顺序匹配关键词
# ---------------------------------------------------------------------------
_TYPE_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("votes", re.compile(r"\b(votes?|voted|number of votes)\b")),
    ("rating", re.compile(r"\b(rating|ratings|rated|imdb score)\b")),
    ("language", re.compile(r"\b(language|languages)\b")),
    ("genre", re.compile(r"\b(genre|genres|types?|kinds?)\b")),
    ("year", re.compile(r"\b(year|years|released|when|come out|came out)\b")),
    ("person", re.compile(r"\b(who|whom|person|people|director|directors|actor|actors|writer|writers|co-directors?)\b")),
    ("tag", re.compile(r"\b(tags?|keywords?|themes?)\b")),
    ("movie", re.compile(r"\b(movies?|films?|what does|appear in|starred in|acted in)\b")),
]


def infer_qtype(text: str) -> str:
    """推断问题期望的答案类型，缺省为 movie。"""
    low = text.lower()
    for name, pat in _TYPE_PATTERNS:
        if pat.search(low):
            return name
    return "movie"


# ---------------------------------------------------------------------------
# 词法线索：长短语优先匹配，再匹配单词级线索
# ---------------------------------------------------------------------------
# (正则, 目标关系, 权重)；短语按具体语义书写，方向由正则中的语序决定
_LEX_PHRASES: List[Tuple[re.Pattern, str, float]] = [
    # 反向：X 是导演 / 编剧 / 演员，需要先通过反向边回到电影
    (re.compile(r"(directed|directs|direct) by \[e\]"), "directed_by" + INV_SUFFIX, 1.6),
    (re.compile(r"written by \[e\]"), "written_by" + INV_SUFFIX, 1.6),
    (re.compile(r"(starred|acted|performed|appeared) (by|in) \[e\]"), "starred_actors" + INV_SUFFIX, 1.5),
    (re.compile(r"(the )?(director|directors) of (the )?(film|movie)? ?\[e\]"), "directed_by" + INV_SUFFIX, 1.6),
    (re.compile(r"(the )?(actor|actors|cast) of (the )?(film|movie)? ?\[e\]"), "starred_actors" + INV_SUFFIX, 1.6),
    (re.compile(r"(the )?(writer|writers) of (the )?(film|movie)? ?\[e\]"), "written_by" + INV_SUFFIX, 1.6),
    (re.compile(r"movies? (starred|acted|appeared) by \[e\]"), "starred_actors" + INV_SUFFIX, 1.6),
    (re.compile(r"films? (starred|acted) by \[e\]"), "starred_actors" + INV_SUFFIX, 1.6),
    # 正向：X 是电影，向外找属性
    (re.compile(r"\[e\] (appear|appears|appeared) in"), "starred_actors", 1.3),
    (re.compile(r"\[e\] (star|stars|starred|act|acts|acted|acting) in"), "starred_actors" + INV_SUFFIX, 1.5),
    (re.compile(r"starred in \[e\]"), "starred_actors", 1.4),
    (re.compile(r"released in \[e\]"), "release_year", 1.2),
    # 常见名词线索
    (re.compile(r"\b(directed|direct|directs|director|directors|co-directors?|helmed)\b"), "directed_by", 1.0),
    (re.compile(r"\b(wrote|written|writer|writers|write|writes|screenplay|screenwriter|screenwriters|script)\b"), "written_by", 1.0),
    (re.compile(r"\b(star|stars|starred|starring|actor|actors|act|acts|acted|acting|appear|appears|appeared|cast|co-stars?)\b"), "starred_actors", 1.0),
    (re.compile(r"\b(year|years|released|release|releases|come out|came out)\b"), "release_year", 1.0),
    (re.compile(r"\b(genre|genres|types?|kinds?)\b"), "has_genre", 1.0),
    (re.compile(r"\b(tags?|keywords?|themes?)\b"), "has_tags", 0.9),
    (re.compile(r"\b(language|languages|spoken)\b"), "in_language", 1.0),
    (re.compile(r"\b(rating|ratings|rated|score|scores)\b"), "has_imdb_rating", 0.9),
    (re.compile(r"\b(votes?|voted|voters)\b"), "has_imdb_votes", 0.9),
]


def lexical_prior(question_or_template: str, floor: float = 0.02) -> Dict[str, float]:
    """基于问题词面线索给出关系先验（归一化概率）。

    同时给正向与反向关系分配权重：短语规则给出较强方向，通用词线索
    对正向给 1.0、反向给 0.55，允许后续的图结构搜索消解方向歧义。
    """
    low = question_or_template.lower()
    low = re.sub(r"\[[^\[\]]+\]", "[e]", low)
    raw: Dict[str, float] = {r: 0.0 for r in RELATIONS}
    for pat, rel, w in _LEX_PHRASES:
        if pat.search(low):
            raw[rel] += w
    # 对每个有线索的基关系，补齐另一方向
    for b in BASE_RELATIONS:
        f, inv = raw[b], raw[b + INV_SUFFIX]
        if f > 0 and inv == 0:
            raw[b + INV_SUFFIX] = 0.55 * f
        if inv > 0 and f == 0:
            raw[b] = 0.55 * inv
    tot = sum(raw.values())
    if tot <= 0:
        # 无任何线索：均匀分布
        return {r: 1.0 / len(RELATIONS) for r in RELATIONS}
    prior = {r: (raw[r] + floor) / (tot + floor * len(RELATIONS)) for r in RELATIONS}
    return prior


def has_lexical_cue(text: str) -> bool:
    raw = lexical_prior(text)
    return max(raw.values()) > 0.07


# ---------------------------------------------------------------------------
# 模板抽象与实体链接
# ---------------------------------------------------------------------------
def normalize_question(q: str) -> str:
    q = q.strip()
    q = re.sub(r"\s+", " ", q)
    return q


def abstract_template(q: str) -> str:
    """把问题中的实体替换为 [E]，得到小写模板。"""
    q = normalize_question(q).lower()
    q = re.sub(r"\[[^\[\]]+\]", "[e]", q)
    return q


def extract_entity(q: str, kg: Optional[KG] = None) -> Optional[str]:
    """抽取主题实体：优先括号标记，其次在实体词表中做最长子串匹配。"""
    m = ENTITY_RE.search(q)
    if m:
        cand = m.group(1).strip()
        if kg is None or cand in kg.entities:
            return cand
    if kg is None:
        return None
    low = q.lower()
    best = None
    best_len = 0
    # 为避免遍历全部实体，先按首词做粗略过滤
    for e in kg.entities:
        le = e.lower()
        if len(le) <= best_len or len(le) < 3:
            continue
        if le in low:
            # 避免匹配到另一个词内部的子串
            pos = low.find(le)
            left_ok = pos == 0 or not low[pos - 1].isalnum()
            right = pos + len(le)
            right_ok = right == len(low) or not low[right].isalnum()
            if left_ok and right_ok:
                best, best_len = e, len(le)
    return best


# ---------------------------------------------------------------------------
# 数据集
# ---------------------------------------------------------------------------
@dataclass
class QAItem:
    qid: str
    hop: int
    question: str
    answers: List[str]
    entity: Optional[str]
    template: str
    qtype: str
    answerable: bool = True
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "qid": self.qid,
            "hop": self.hop,
            "question": self.question,
            "answers": self.answers,
            "entity": self.entity,
            "template": self.template,
            "qtype": self.qtype,
            "answerable": self.answerable,
            "meta": self.meta,
        }


def load_metaqa(path: str, hop: int, kg: Optional[KG] = None, limit: Optional[int] = None) -> List[QAItem]:
    items: List[QAItem] = []
    with open(path, "r", encoding="utf-8") as f:
        for i, line in enumerate(f):
            line = line.rstrip("\n\r")
            if not line or "\t" not in line:
                continue
            q, ans = line.split("\t", 1)
            m = ENTITY_RE.search(q)
            entity = m.group(1) if m else (extract_entity(q, kg) if kg else None)
            items.append(
                QAItem(
                    qid=f"{hop}hop-{i}",
                    hop=hop,
                    question=normalize_question(q),
                    answers=[a for a in ans.split("|") if a],
                    entity=entity,
                    template=abstract_template(q),
                    qtype=infer_qtype(q),
                )
            )
            if limit is not None and len(items) >= limit:
                break
    return items


def sample_items(items: Sequence[QAItem], n: int, seed: int = 42) -> List[QAItem]:
    rng = random.Random(seed)
    idx = list(range(len(items)))
    rng.shuffle(idx)
    return [items[i] for i in sorted(idx[:n])]


def strip_entity_marker(template: str) -> str:
    """得到供大模型阅读的模板文本（保留 [E] 占位符）。"""
    return template.replace("[e]", "[E]")
