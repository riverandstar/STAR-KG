# -*- coding: utf-8 -*-
"""大模型语义先验模块。

系统把大模型作为“关系级语义先验器”：给定问题模板与候选关系词表，让模型
输出各关系的相关度分数（0~1）以及一条最可能的关系序列。所有调用结果
按模板缓存到 ``data/samples/llm_priors.json``，从而保证实验可复现、推理
阶段零在线开销。

在线接口采用 OpenAI 兼容协议（默认指向 Pollinations 文本网关，模型名
``openai``，亦可通过环境变量切换为任意兼容服务，如 DeepSeek / Qwen）。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Dict, Iterable, List, Optional, Sequence

from .kg import BASE_RELATIONS, INV_SUFFIX, RELATIONS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CACHE = os.path.join(ROOT, "data", "samples", "llm_priors.json")

DEFAULT_BASE_URL = "https://text.pollinations.ai/openai"
DEFAULT_MODEL = "openai"

# 关系别名归一化（模型偶尔会输出不同写法）
_ALIASES = {
    "directed_by^-1": "directed_by^-1",
    "directed_by_inv": "directed_by^-1",
    "inverse_directed_by": "directed_by^-1",
    "director": "directed_by",
    "written_by_inv": "written_by^-1",
    "inverse_written_by": "written_by^-1",
    "starred_actors_inv": "starred_actors^-1",
    "inverse_starred_actors": "starred_actors^-1",
    "actors": "starred_actors",
    "actor": "starred_actors",
    "genre": "has_genre",
    "genres": "has_genre",
    "language": "in_language",
    "languages": "in_language",
    "year": "release_year",
    "tags": "has_tags",
    "rating": "has_imdb_rating",
    "votes": "has_imdb_votes",
    "directed_by_inverse": "directed_by^-1",
    "written_by_inverse": "written_by^-1",
    "starred_actors_inverse": "starred_actors^-1",
}


def canonical_rel(r: str) -> Optional[str]:
    r = r.strip().lower().replace(" ", "_").replace("<-", "^-1").replace("–", "-")
    r = r.replace("_inv", "^-1").replace("inv_", "")
    if r in RELATIONS:
        return r
    if r in _ALIASES:
        return _ALIASES[r]
    if r.endswith("^-1") and r[:-3] in BASE_RELATIONS:
        return r
    if r in BASE_RELATIONS:
        return r
    return None


def normalize_scores(scores: Dict[str, float], floor: float = 0.02) -> Dict[str, float]:
    """补齐缺失关系并归一化为概率分布。"""
    clean: Dict[str, float] = {}
    for k, v in (scores or {}).items():
        ck = canonical_rel(str(k))
        if ck is None:
            continue
        try:
            v = float(v)
        except Exception:
            continue
        clean[ck] = max(clean.get(ck, 0.0), min(1.0, max(0.0, v)))
    # 未给出的关系给低分，避免绝对 0 导致 -log 发散
    vec = {r: clean.get(r, 0.0) + floor for r in RELATIONS}
    # 用 softmax 风格放大区分度：先线性归一
    tot = sum(vec.values())
    return {r: v / tot for r, v in vec.items()}


def parse_seq(seq) -> List[str]:
    """把模型输出的序列字符串解析为规范关系列表。"""
    if isinstance(seq, list):
        parts = [str(x) for x in seq]
    else:
        parts = re.split(r"\s*(?:>|->|→|,|;)\s*", str(seq or ""))
        if len(parts) == 1 and parts[0]:
            parts = parts[0].split()
    out = []
    for p in parts:
        cp = canonical_rel(p)
        if cp:
            out.append(cp)
    return out


_ETYPE_MAP = {"a movie": "movie", "a person": "person", "a year": "year", "a language": "language", "a genre": "genre"}
_REL_RANGE = {
    "directed_by": "person",
    "written_by": "person",
    "starred_actors": "person",
    "release_year": "year",
    "has_genre": "genre",
    "has_tags": "tag",
    "in_language": "language",
    "has_imdb_rating": "rating",
    "has_imdb_votes": "votes",
}


def orient_seq(seq: Sequence[str], start_type: Optional[str] = None, hop: Optional[int] = None) -> List[str]:
    """将“无向关系链”按起点实体类型定向，并截断到指定跳数。

    大模型在判断“关系方向”时容易把 actor→movie 与 movie→actor 混淆。
    观察到模型对“需要哪些基础关系”的判断明显更可靠，因此这里只保留
    其关系种类顺序，再依据实体类型沿链逐步定向：
      - 当前类型为 movie：正向；
      - 当前类型等于该关系的值域类型：反向（^-1）；
      - 其余情况：沿用正向。
    """
    bases: List[str] = []
    for r in seq:
        b = r[:-3] if r.endswith(INV_SUFFIX) else r
        if b in BASE_RELATIONS:
            bases.append(b)
    if hop:
        bases = bases[:hop]
    cur = start_type
    out: List[str] = []
    for b in bases:
        if cur == "movie":
            out.append(b)
            cur = _REL_RANGE[b]
        elif cur is not None and cur == _REL_RANGE[b]:
            out.append(b + INV_SUFFIX)
            cur = "movie"
        else:
            out.append(b)
            cur = _REL_RANGE[b]
    return out


def load_template_meta() -> Dict[str, dict]:
    """加载模板的跳数与实体类型标注（由 prepare 阶段生成）。"""
    p = os.path.join(ROOT, "data", "samples", "llm_templates.json")
    meta: Dict[str, dict] = {}
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            for t in json.load(f):
                meta[abstract_key(t["template"])] = {"hop": t.get("hop"), "etype": _ETYPE_MAP.get(t.get("etype", ""))}
    return meta


class LLMPrior:
    """加载并查询缓存的大模型关系先验。"""

    def __init__(self, cache_path: str = DEFAULT_CACHE, floor: float = 0.02):
        self.cache_path = cache_path
        self.floor = floor
        self.cache: Dict[str, dict] = {}
        self.meta = load_template_meta()
        if os.path.exists(cache_path):
            with open(cache_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            for k, v in raw.items():
                kk = abstract_key(k)
                raw_seq = parse_seq(v.get("seq", ""))
                m = self.meta.get(kk, {})
                seq = orient_seq(raw_seq, m.get("etype"), m.get("hop"))
                hop = m.get("hop")
                # 若模型给出的关系链短于目标跳数，视为不完整先验，加载时忽略并回退到词法先验
                if hop and len(raw_seq) < hop:
                    continue
                if seq:
                    scores = normalize_scores(seq_to_scores(seq), floor)
                else:
                    scores = normalize_scores(v.get("scores", v.get("scores_raw", {})), floor)
                self.cache[kk] = {"scores": scores, "seq": seq, "raw_seq": raw_seq, "raw": v}

    def has(self, template: str) -> bool:
        return abstract_key(template) in self.cache

    def score_dict(self, template: str) -> Dict[str, float]:
        rec = self.cache.get(abstract_key(template))
        if rec is None:
            return {r: 1.0 / len(RELATIONS) for r in RELATIONS}
        return dict(rec["scores"])

    def seq(self, template: str) -> List[str]:
        rec = self.cache.get(abstract_key(template))
        return list(rec["seq"]) if rec else []

    def __len__(self) -> int:
        return len(self.cache)


def abstract_key(template: str) -> str:
    t = template.strip().lower()
    t = re.sub(r"\[[^\[\]]+\]", "[e]", t)
    t = re.sub(r"\s+", " ", t)
    return t


# ---------------------------------------------------------------------------
# 批量调用：给定模板列表，请求模型打分
# ---------------------------------------------------------------------------
PROMPT_HEAD = """You are an expert in multi-hop question answering over a movie knowledge graph. [E] is the starting entity of the reasoning chain. Choose the relation chain starting FROM [E] that answers the question.

Forward relations:
directed_by (movie -> director); written_by (movie -> writer); starred_actors (movie -> actor);
release_year (movie -> year); has_genre (movie -> genre); has_tags (movie -> tag);
in_language (movie -> language); has_imdb_rating (movie -> rating); has_imdb_votes (movie -> votes).

Reverse relations use suffix ^-1 and traverse backwards:
directed_by^-1 (director -> movie); written_by^-1 (writer -> movie); starred_actors^-1 (actor -> movie).

Rules:
- The chain MUST start from [E].
- If [E] is a movie and the question asks about its director/writer/actors/genre/language/year, use the forward relation.
- If [E] is a person and the question asks for movies the person directed/wrote/starred in, start with the reverse relation: directed_by^-1 / written_by^-1 / starred_actors^-1.
- "who directed the movies starred by [E]" (E = actor): starred_actors^-1>directed_by.
- "the films that share directors with the film [E] were in which languages": directed_by>directed_by^-1>in_language.
- Use at most 3 steps, joined by ">".

Examples (id: template (type of [E]) -> output):
t: who directed the movie [E] (a movie) -> {"t": "directed_by"}
t: which movies did [E] direct (a person) -> {"t": "directed_by^-1"}
t: who acted in the movie [E] (a movie) -> {"t": "starred_actors"}
t: which movies did [E] star in (a person) -> {"t": "starred_actors^-1"}
t: what year was the movie [E] released (a movie) -> {"t": "release_year"}
t: who wrote the movies directed by [E] (a person) -> {"t": "directed_by^-1>written_by"}

Output STRICT JSON only (no markdown, no explanation). The JSON object MUST contain exactly one key per template: __IDS__. Never skip any id, even if two templates look similar.
Format: {"t0": "relation>relation", "t1": "relation", ... "tN": "relation"}

Templates:
__ITEMS__"""


def build_prompt(batch: Sequence[dict]) -> str:
    lines = []
    for i, t in enumerate(batch):
        et = t.get("etype", "")
        parts = []
        if et:
            parts.append(et)
        if t.get("hop"):
            parts.append(f"needs {t['hop']} step" + ("s" if int(t['hop']) > 1 else ""))
        suffix = f"   ({'; '.join(parts)})" if parts else ""
        lines.append(f"t{i}: {t['template'].replace('[e]', '[E]')}{suffix}")
    ids = ", ".join(f"t{i}" for i in range(len(batch)))
    return PROMPT_HEAD.replace("__IDS__", ids).replace("__ITEMS__", "\n".join(lines))


def extract_json(text: str) -> Optional[dict]:
    """从模型回复中鲁棒地抽取 JSON 对象。"""
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        frag = text[start : end + 1]
        # 去掉可能存在的尾随逗号
        frag = re.sub(r",\s*([}\]])", r"\1", frag)
        try:
            return json.loads(frag)
        except Exception:
            return None
    return None


def post_chat(
    prompt: str,
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
    api_key: str = "",
    timeout: int = 120,
    max_tokens: int = 1800,
) -> str:
    body = json.dumps(
        {
            "model": model,
            "messages": [
                {"role": "system", "content": "You output strict JSON only. Never add markdown fences or commentary."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "max_tokens": max_tokens,
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(base_url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def seq_to_scores(seq: Sequence[str]) -> Dict[str, float]:
    """由关系链导出分数：位置越靠前分数越高，其余关系留空由归一化补低分。"""
    weights = [0.95, 0.85, 0.75, 0.65]
    return {r: weights[min(i, len(weights) - 1)] for i, r in enumerate(seq)}


def merge_batch_result(obj: dict, batch: Sequence[dict], cache: Dict[str, dict]) -> int:
    """把模型返回的批量结果写入缓存，返回成功写入的条目数。"""
    added = 0
    if not isinstance(obj, dict):
        return 0
    for i, t in enumerate(batch):
        key = None
        for cand in (f"t{i}", str(i), t["template"]):
            if cand in obj:
                key = cand
                break
        if key is None:
            continue
        rec = obj[key]
        if isinstance(rec, str):
            # 紧凑格式：{"t0": "rel1>rel2"}
            ps = parse_seq(rec)
            if not ps:
                continue
            k = abstract_key(t["template"])
            cache[k] = {"seq": ps, "scores_raw": seq_to_scores(ps)}
            added += 1
            continue
        if not isinstance(rec, dict):
            continue
        scores = rec.get("scores", rec.get("relations", {}))
        seq = rec.get("seq", rec.get("sequence", rec.get("path", "")))
        if not isinstance(scores, dict):
            continue
        k = abstract_key(t["template"])
        entry = cache.get(k, {})
        # 合并多次调用的结果（后到者覆盖非空字段）
        merged_scores = dict(entry.get("scores_raw", {}))
        for sk, sv in scores.items():
            if canonical_rel(str(sk)):
                merged_scores[str(sk)] = sv
        entry["scores_raw"] = merged_scores
        ps = parse_seq(seq)
        if ps:
            entry["seq"] = ps
        if merged_scores:
            cache[k] = entry
            added += 1
    return added
