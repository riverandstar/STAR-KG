# -*- coding: utf-8 -*-
"""生成复现清单 results/run_manifest.json：环境版本、关键文件 SHA-256、实验配置摘要。

用法：python scripts/make_manifest.py
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FILES = [
    "data/metaqa/kb.txt",
    "data/samples/test.jsonl",
    "data/samples/test2.jsonl",
    "data/samples/unanswerable.jsonl",
    "data/samples/dev_memory.json",
    "data/samples/llm_priors.json",
    "data/samples/llm_templates.json",
    "results/metrics_test.json",
    "results/metrics_test2.json",
    "results/metrics_unanswerable.json",
    "results/calibration_summary.json",
    "results/robustness.json",
    "results/significance.json",
    "results/blind_memory.json",
    "results/blind_calibration.json",
    "docs/figures/fig_compare.png",
    "docs/202425220106_黄检法_STAR-KG知识图谱多跳推理方法.pdf",
    "docs/demo.mp4",
    "star_kg/pipeline.py",
    "star_kg/retrieval.py",
    "scripts/fit_calibrators.py",
]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pkg_version(name):
    try:
        from importlib.metadata import version

        return version(name)
    except Exception:
        return None


def main():
    pkgs = ["fastapi", "uvicorn", "numpy", "matplotlib", "pillow", "python-docx", "pdfplumber", "playwright", "edge-tts", "imageio-ffmpeg"]
    manifest = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "packages": {p: pkg_version(p) for p in pkgs},
        "dataset": {
            "name": "MetaQA (movie KG)",
            "triples": 134741,
            "entities": 43234,
            "base_relations": 9,
            "traversable_relations": 18,
            "test_per_hop": 150,
            "unanswerable_per_hop": 40,
            "dev_templates": 518,
            "target_templates": 337,
            "valid_llm_priors": 272,
        },
        "experiment": {
            "seeds": {"main_test": "2026+hop", "second_sample": "777+hop", "calibration_dev": "100+hop", "bootstrap": 42},
            "calibration": {"dev_per_hop": 100, "l2": 1.0, "iters": 300, "abstain_threshold_tau": 0.95},
            "retrieval": {"dim": 2048, "top_k": 12, "lambda": 0.6, "beta": 1.2, "anchor_bonus": 0.5, "path_avoid_revisit": True, "min_top_sim": 0.80},
            "mcts": {"simulations": 48, "branch": 6, "c_puct": 1.4, "max_relations": 6},
            "ga": {"pop": 20, "generations": 12, "elite": 2, "crossover": 0.8, "mutation": 0.25},
            "astar": {"expansions": 220, "branch": 6},
            "llm": {"model": "Qwen2.5-7B-Instruct GGUF Q4_K_M", "runtime": "llama.cpp CPU", "batches": "43 + 15", "temperature": 0.1},
        },
        "sha256": {},
    }
    for rel in FILES:
        p = os.path.join(ROOT, rel)
        if os.path.exists(p):
            manifest["sha256"][rel] = sha256(p)
    out = os.path.join(ROOT, "results", "run_manifest.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print("saved", out, "files hashed:", len(manifest["sha256"]))


if __name__ == "__main__":
    main()
