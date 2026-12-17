# -*- coding: utf-8 -*-
"""批量调用大模型生成关系级语义先验（带缓存与断点续跑）。

用法：python scripts/build_llm_priors.py [--batch 12] [--interval 50]
输出：data/samples/llm_priors.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.llm import (  # noqa: E402
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    abstract_key,
    build_prompt,
    extract_json,
    merge_batch_result,
    post_chat,
)

TEMPLATES = os.path.join(ROOT, "data", "samples", "llm_templates.json")
CACHE = os.path.join(ROOT, "data", "samples", "llm_priors.json")


def load_cache():
    if os.path.exists(CACHE):
        with open(CACHE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_cache(cache):
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CACHE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--max-calls", type=int, default=200)
    ap.add_argument("--base-url", type=str, default=os.environ.get("STARKG_LLM_URL", "http://127.0.0.1:8080/v1/chat/completions"))
    ap.add_argument("--model", type=str, default=os.environ.get("STARKG_LLM_MODEL", "qwen2.5-3b-instruct"))
    ap.add_argument("--api-key", type=str, default=os.environ.get("STARKG_LLM_KEY", "sk-local"))
    args = ap.parse_args()

    with open(TEMPLATES, "r", encoding="utf-8") as f:
        templates = json.load(f)
    cache = load_cache()
    def _ok(t):
        rec = cache.get(abstract_key(t["template"]), {})
        seq = rec.get("seq") or []
        if isinstance(seq, str):
            seq = [x for x in seq.replace(">", ",").split(",") if x.strip()]
        # 只有当模型给出的关系链长度不短于目标跳数时，才视为有效先验
        return len(seq) >= int(t.get("hop", 1)) and bool(seq)
    todo = [t for t in templates if not _ok(t)]
    print(f"templates={len(templates)} cached={len(cache)} todo={len(todo)}", flush=True)

    calls = 0
    consecutive_fail = 0
    i = 0
    while i < len(todo) and calls < args.max_calls:
        batch = todo[i : i + args.batch]
        prompt = build_prompt(batch)
        calls += 1
        try:
            text = post_chat(prompt, base_url=args.base_url, model=args.model, api_key=args.api_key, timeout=300, max_tokens=1600)
            obj = extract_json(text)
            if obj is not None:
                added = merge_batch_result(obj, batch, cache)
                save_cache(cache)
                print(f"[{calls}] batch {i}-{i+len(batch)} parsed ok, added={added}, cache={len(cache)}", flush=True)
                if added > 0:
                    i += len(batch)
                    consecutive_fail = 0
                    time.sleep(args.interval)
                    continue
            print(f"[{calls}] parse failed, head={text[:160]!r}", flush=True)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")[:300]  # type: ignore[attr-defined]
            except Exception:
                pass
            print(f"[{calls}] error: {msg} {body[:200]}", flush=True)
            m = re.search(r"Retry after (\d+)s", body or msg)
            if "FREE_LIMIT" in body or "402" in msg:
                wait = int(m.group(1)) + 5 if m else 60
                print(f"  rate limited, wait {wait}s", flush=True)
                time.sleep(wait)
                calls -= 1  # rate-limit retries don't count
                consecutive_fail += 1
                if consecutive_fail > 8:
                    time.sleep(60)
                continue
        consecutive_fail += 1
        if consecutive_fail >= 3 and len(batch) > 3:
            # 解析连续失败：缩小批次重试
            args.batch = max(3, args.batch // 2)
            print(f"  shrink batch to {args.batch}", flush=True)
        time.sleep(args.interval)
        if consecutive_fail > 12:
            print("too many failures, exit", flush=True)
            break

    missing = [t["template"] for t in templates if abstract_key(t["template"]) not in cache]
    print(f"done: cache={len(cache)}, missing={len(missing)}, calls={calls}", flush=True)


if __name__ == "__main__":
    main()
