# -*- coding: utf-8 -*-
"""STAR-KG Web 服务（FastAPI）：推理接口 + 基准结果接口 + 静态前端。

启动：python -m star_kg.server  （或 python star_kg/server.py）
访问：http://127.0.0.1:8000
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import List, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from star_kg.kg import RELATIONS, zh  # noqa: E402
from star_kg.pipeline import METHOD_LABELS, METHODS, StarKG  # noqa: E402
from star_kg.qa import QAItem, abstract_template, extract_entity, infer_qtype  # noqa: E402

STATIC = os.path.join(ROOT, "static")
RESULTS = os.path.join(ROOT, "results")

app = FastAPI(title="STAR-KG", description="面向知识图谱多跳推理的搜索—进化—校准协同系统", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_sk: Optional[StarKG] = None


def get_system() -> StarKG:
    global _sk
    if _sk is None:
        _sk = StarKG(calibrator_dir=os.path.join(RESULTS, "calibrators"))
    return _sk


class QueryRequest(BaseModel):
    question: str
    method: str = "star"
    hop: Optional[int] = None  # None 表示自动推断


def entity_type(kg, e: str) -> str:
    """返回实体用于前端着色的主类型。"""
    ts = kg.type_sets
    if e in ts.get("year", set()):
        return "year"
    if e in ts.get("language", set()):
        return "language"
    if e in ts.get("genre", set()):
        return "genre"
    if e in ts.get("person", set()) and e not in ts.get("movie", set()):
        return "person"
    if e in ts.get("movie", set()):
        return "movie"
    if e in ts.get("person", set()):
        return "person"
    return "other"


def parse_free_question(q: str, kg) -> tuple:
    """把自由输入的问题解析为 (entity, template, qtype)。"""
    q = re.sub(r"\s+", " ", q.strip())
    m = re.search(r"\[([^\[\]]+)\]", q)
    entity = None
    if m:
        cand = m.group(1).strip()
        entity = cand if cand in kg.entities else extract_entity(q, kg)
    else:
        entity = extract_entity(q, kg)
    if entity and not m:
        # 将自由文本中的实体替换为括号标记，便于模板抽象
        q = re.sub(re.escape(entity), f"[{entity}]", q, count=1, flags=re.I)
    elif entity and m and entity != m.group(1).strip():
        q = re.sub(r"\[[^\[\]]+\]", f"[{entity}]", q, count=1)
    template = abstract_template(q)
    return entity, template, infer_qtype(q)


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/api/meta")
def meta():
    sk = get_system()
    kg = sk.kg
    return {
        "name": "STAR-KG",
        "triples": len(kg.triples),
        "entities": len(kg.entities),
        "relations": list(RELATIONS),
        "relation_zh": {r: zh(r) for r in RELATIONS},
        "methods": [{"id": m, "label": METHOD_LABELS[m]} for m in METHODS],
        "llm_templates_cached": len(sk.llm) if sk.llm else 0,
        "retrieval_memory": len(sk.retriever.memory) if sk.retriever else 0,
        "github": "https://github.com/riverandstar/STAR-KG",
    }


@app.post("/api/query")
def query(req: QueryRequest):
    sk = get_system()
    kg = sk.kg
    method = req.method if req.method in METHODS else "star"
    entity, template, qtype = parse_free_question(req.question, kg)
    if not entity:
        return JSONResponse(
            status_code=200,
            content={"ok": False, "error": "未能从问题中链接到知识图谱中的实体，请在问题中用 [实体名] 标出主题实体。", "question": req.question},
        )
    qid = f"web-{int(time.time()*1000)}"
    hops = [req.hop] if req.hop in (1, 2, 3) else [1, 2, 3]
    best = None
    tried = []
    for h in hops:
        item = QAItem(qid=qid, hop=h, question=req.question, answers=[], entity=entity, template=template, qtype=qtype)
        r = sk.run(item, method)
        r["question"] = req.question
        r["template"] = template
        r["hop_tried"] = h
        r["answerable"] = True
        tried.append({"hop": h, "confidence": r["confidence"], "top": r["answers"][0]["answer"] if r["answers"] else None, "abstain": r["abstain"]})
        # 选择准则：优先选择 Top-1 答案命中期望类型的结果，其次比较校准置信度，同分取较小跳数
        top_ans = r["answers"][0]["answer"] if r["answers"] else None
        type_ok = 1.0 if (top_ans is not None and kg.type_match(top_ans, qtype) > 0.5) else 0.0
        key = (type_ok, r["confidence"], -h)
        if best is None or key > best[0]:
            best = (key, r)
        if req.hop in (1, 2, 3):
            break
        # 若模型已给出高置信答案且当前跳数结果非空，继续尝试更高跳数比较置信度
    r = best[1]
    r["ok"] = True
    r["hop_trials"] = tried
    r["method_label"] = METHOD_LABELS[method]
    entities = set()
    for p in r.get("evidence_paths", []):
        entities.update(p.get("entities", []))
    r["node_types"] = {e: entity_type(kg, e) for e in entities}
    return r


@app.get("/api/examples")
def examples():
    return {
        "examples": [
            {"tag": "1 跳", "question": "what does [Nell Cattrysse] star in", "hop": 1},
            {"tag": "2 跳", "question": "who are movie co-directors of [Delbert Mann]", "hop": 2},
            {"tag": "2 跳", "question": "which person directed the movies starred by [John Krasinski]", "hop": 2},
            {"tag": "3 跳", "question": "when did the movies starred by [The Lovely Bones] actors release", "hop": 3},
            {"tag": "3 跳", "question": "what genres do the films that share actors with [Night Flight] fall under", "hop": 3},
        ]
    }


@app.get("/api/benchmark")
def benchmark():
    out = {"test": None, "unanswerable": None, "calibration": None, "robustness": None}
    for key, fn in (("test", "metrics_test.json"), ("unanswerable", "metrics_unanswerable.json")):
        p = os.path.join(RESULTS, fn)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                out[key] = json.load(f)
    p = os.path.join(RESULTS, "calibration_summary.json")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            out["calibration"] = json.load(f)
    for key, fn in (("robustness", "robustness.json"), ("significance", "significance.json"),
                    ("second_sample", "metrics_test2.json"), ("blind", "blind_memory.json")):
        p = os.path.join(RESULTS, fn)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                out[key] = json.load(f)
    return out


app.mount("/static", StaticFiles(directory=STATIC), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
