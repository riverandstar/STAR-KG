# -*- coding: utf-8 -*-
"""生成课程论文图表（架构图、主实验、鲁棒性、校准曲线、案例子图）。

用法：python scripts/make_figures.py
输出：docs/figures/*.png
"""
from __future__ import annotations

import json
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, "results")
FIG = os.path.join(ROOT, "docs", "figures")
os.makedirs(FIG, exist_ok=True)

# 中文字体
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.dpi"] = 200
plt.rcParams["savefig.dpi"] = 200

C_CYAN = "#0891b2"
C_VIOLET = "#7c3aed"
C_AMBER = "#d97706"
C_GREEN = "#059669"
C_PINK = "#db2777"
C_SLATE = "#64748b"
PALETTE = ["#94a3b8", "#0891b2", "#7c3aed", "#d97706", "#059669", "#db2777", "#dc2626"]

SHORT = {
    "beam_lex": "Beam-Lex",
    "beam_llm": "Beam-LLM",
    "astar_lex": "A*-Lex",
    "astar_llm": "A*-LLM",
    "mcts_llm": "MCTS-LLM",
    "ga_llm": "GA-LLM",
    "star": "STAR-KG",
    "star_nocal": "w/o Calib.",
    "star_no_ga": "w/o GA",
    "star_no_retr": "w/o Retrieval",
    "star_no_llm": "w/o LLM",
}


def load_json(name):
    p = os.path.join(RES, name)
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# 图1 总体框架
# ---------------------------------------------------------------------------
def draw_box(ax, x, y, w, h, title, sub="", fc="#0f172a", ec="#334155", tc="white", fs=10.5, sfs=8.0):
    box = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.012,rounding_size=0.02", fc=fc, ec=ec, lw=1.4, mutation_aspect=1)
    ax.add_patch(box)
    if sub:
        ax.text(x + w / 2, y + h * 0.62, title, ha="center", va="center", fontsize=fs, color=tc, fontweight="bold")
        ax.text(x + w / 2, y + h * 0.28, sub, ha="center", va="center", fontsize=sfs, color="#cbd5e1")
    else:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center", fontsize=fs, color=tc, fontweight="bold")


def arrow(ax, p1, p2, color="#475569", style="-|>", lw=1.5, rad=0.0, ls="-"):
    a = FancyArrowPatch(p1, p2, arrowstyle=style, mutation_scale=13, color=color, lw=lw, connectionstyle=f"arc3,rad={rad}", linestyle=ls)
    ax.add_patch(a)


def make_framework():
    fig, ax = plt.subplots(figsize=(11.2, 5.6))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.set_facecolor("#f8fafc")
    fig.patch.set_facecolor("white")

    # 标题带
    ax.text(0.5, 0.965, "STAR-KG：搜索—进化—检索—校准协同的多跳知识图谱推理框架", ha="center", va="center", fontsize=14.5, fontweight="bold", color="#0f172a")

    # 第一行：输入与语义先验
    draw_box(ax, 0.03, 0.72, 0.17, 0.14, "自然语言问题 q", "主题实体 [E] / 期望类型", fc="#0e7490", ec="#0891b2")
    draw_box(ax, 0.25, 0.72, 0.19, 0.14, "实体链接与模板抽象", "q → 模板 T(q)\n实体识别 · 类型推断", fc="#1e293b", ec="#475569")
    draw_box(ax, 0.49, 0.72, 0.21, 0.14, "大模型语义先验", "Qwen2.5-7B-Instruct\n关系级概率 P_LLM(r|T)", fc="#5b21b6", ec="#7c3aed")
    draw_box(ax, 0.75, 0.72, 0.22, 0.14, "模板级先验缓存", "337 个唯一模板\n离线批量 · 推理零调用", fc="#1e293b", ec="#475569")

    # 第二行：检索 + 进化 + 搜索
    draw_box(ax, 0.06, 0.40, 0.22, 0.16, "对比式检索增强 (CRA)", "开发集模板记忆 (518 条)\n正/负证据 → 先验修正 P'(r)", fc="#9d174d", ec="#db2777")
    draw_box(ax, 0.34, 0.40, 0.20, 0.16, "遗传算法进化 (GA)", "关系序列个体\n适应度 = 语义先验 + KG 执行", fc="#92400e", ec="#d97706")
    draw_box(ax, 0.60, 0.40, 0.24, 0.16, "混合路径搜索 MCTS + A*", "PUCT 先验塑形 · 路径级搜索\n精英候选合并 · 多路径一致性聚合", fc="#065f46", ec="#059669")
    draw_box(ax, 0.88, 0.40, 0.09, 0.16, "候选\n答案", "Top-k\n证据路径", fc="#0f172a", ec="#334155", fs=10)

    # 第三行：校准与输出 + KG
    draw_box(ax, 0.55, 0.10, 0.25, 0.15, "特征校准与拒答", "逻辑回归 P(正确 | 特征)\n低置信 → 拒答，抑制幻觉", fc="#1e3a8a", ec="#3b82f6")
    draw_box(ax, 0.845, 0.10, 0.13, 0.15, "输出", "答案 + 置信度\n+ 可溯源路径", fc="#0e7490", ec="#0891b2")
    draw_box(ax, 0.06, 0.10, 0.40, 0.15, "电影知识图谱 KG", "134,741 条三元组 · 43,234 个实体 · 9 种基础关系（扩展为 18 种可遍历关系）", fc="#0f172a", ec="#334155", fs=10.5, sfs=8.2)

    # 箭头
    arrow(ax, (0.20, 0.79), (0.25, 0.79), "#0891b2")
    arrow(ax, (0.44, 0.79), (0.49, 0.79), "#7c3aed")
    arrow(ax, (0.70, 0.79), (0.75, 0.79), "#7c3aed")
    arrow(ax, (0.79, 0.72), (0.77, 0.56), "#7c3aed", rad=-0.15)
    arrow(ax, (0.35, 0.72), (0.30, 0.56), "#db2777", rad=0.1)
    arrow(ax, (0.28, 0.48), (0.34, 0.48), "#db2777")
    arrow(ax, (0.54, 0.48), (0.60, 0.48), "#d97706")
    arrow(ax, (0.84, 0.48), (0.88, 0.48), "#059669")
    arrow(ax, (0.925, 0.40), (0.84, 0.25), "#3b82f6", rad=-0.2)
    arrow(ax, (0.80, 0.16), (0.845, 0.17), "#3b82f6")
    # KG 供给搜索与进化
    arrow(ax, (0.26, 0.18), (0.36, 0.40), "#64748b", rad=-0.12, ls="--")
    arrow(ax, (0.30, 0.18), (0.68, 0.40), "#64748b", rad=-0.08, ls="--")

    # 底部注记
    ax.text(0.5, 0.025, "实线：主数据流    虚线：KG 结构约束与路径实例化    图中数值为本文实验配置", ha="center", va="center", fontsize=8.3, color="#64748b")
    fig.tight_layout(pad=0.4)
    fig.savefig(os.path.join(FIG, "fig_framework.png"), bbox_inches="tight", facecolor="white")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 图2 主实验
# ---------------------------------------------------------------------------
def make_main():
    m = load_json("metrics_test.json")
    if not m:
        print("skip main: no metrics_test.json")
        return
    methods = ["beam_lex", "beam_llm", "astar_lex", "astar_llm", "mcts_llm", "ga_llm", "star"]
    methods = [x for x in methods if x in m]
    labels = [SHORT[x] for x in methods]
    hops = ["1", "2", "3"]
    fig, axes = plt.subplots(1, 2, figsize=(10.2, 3.7))
    x = np.arange(len(hops))
    wid = 0.8 / len(methods)
    colors = ["#94a3b8", "#0891b2", "#cbd5e1", "#7c3aed", "#d97706", "#059669", "#dc2626"]
    for ax, metric, title in [(axes[0], "hit1", "Hits@1"), (axes[1], "f1", "Set-level F1")]:
        for i, meth in enumerate(methods):
            vals = [m[meth]["by_hop"].get(h, {}).get(metric, 0) for h in hops]
            bars = ax.bar(x + (i - (len(methods) - 1) / 2) * wid, vals, wid, label=labels[i], color=colors[i % len(colors)], edgecolor="white", linewidth=0.4)
            if meth == "star":
                for b, v in zip(bars, vals):
                    ax.text(b.get_x() + b.get_width() / 2, v + 0.015, f"{v:.2f}", ha="center", va="bottom", fontsize=7.2, color="#b91c1c", fontweight="bold")
        ax.set_xticks(x)
        ax.set_xticklabels(["1-hop", "2-hop", "3-hop"])
        ax.set_ylim(0, 1.08)
        ax.set_ylabel(title)
        ax.set_title(title, fontsize=11, fontweight="bold")
        ax.grid(axis="y", alpha=0.25, linestyle="--")
        ax.set_axisbelow(True)
    axes[1].legend(loc="lower left", fontsize=7.4, ncol=2, frameon=True, framealpha=0.92)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, "fig_main.png"), bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 图3 鲁棒性
# ---------------------------------------------------------------------------
def make_robust():
    rob = load_json("robustness.json")
    if not rob:
        print("skip robust")
        return
    fig, ax = plt.subplots(figsize=(6.8, 3.8))
    levels = rob["levels"]
    x = [float(l) * 100 for l in levels]
    colors = {"beam_llm": "#94a3b8", "astar_llm": "#0891b2", "mcts_llm": "#d97706", "ga_llm": "#059669", "star_no_retr": "#7c3aed", "star": "#dc2626"}
    markers = {"beam_llm": "s", "astar_llm": "^", "mcts_llm": "o", "ga_llm": "D", "star_no_retr": "v", "star": "*"}
    for se in rob["series"]:
        ys = [se["values"][str(l)] for l in levels]
        ax.plot(x, ys, marker=markers.get(se["method"], "o"), markersize=6 if se["method"] != "star" else 9, lw=2.2 if se["method"] == "star" else 1.6, color=colors.get(se["method"], "#333"), label=SHORT.get(se["method"], se["name"]))
    ax.set_xlabel("LLM 先验被随机替换的比例 ρ (%)")
    ax.set_ylabel("Hits@1")
    ax.set_xticks(x)
    ax.set_ylim(0, 1.05)
    ax.grid(alpha=0.25, linestyle="--")
    ax.legend(fontsize=8, ncol=2, loc="lower left")
    ax.set_title("先验噪声条件下的推理鲁棒性", fontsize=11.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, "fig_robust.png"), bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 图4 校准曲线
# ---------------------------------------------------------------------------
def make_calibration():
    cal = load_json("calibration_summary.json")
    if not cal:
        print("skip calibration")
        return
    fig, axes = plt.subplots(1, 2, figsize=(9.6, 3.8))
    # 可靠性图
    ax = axes[0]
    for meth, color, marker in [("star", "#dc2626", "o"), ("star_nocal", "#7c3aed", "^"), ("mcts_llm", "#d97706", "s")]:
        rel = cal.get("reliability", {}).get(meth, [])
        if not rel:
            continue
        xs = [b["conf"] for b in rel]
        ys = [b["acc"] for b in rel]
        ax.plot(xs, ys, marker=marker, lw=1.8, markersize=5, color=color, label=SHORT.get(meth, meth))
    ax.plot([0, 1], [0, 1], "--", color="#94a3b8", lw=1.1, label="理想校准")
    ax.set_xlabel("预测置信度")
    ax.set_ylabel("实际准确率")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1.02)
    ax.grid(alpha=0.25, linestyle="--")
    ax.legend(fontsize=7.6, loc="upper left")
    ax.set_title("可靠性图（Reliability Diagram）", fontsize=11, fontweight="bold")

    # 风险—覆盖率曲线（从 raw 读取）
    ax = axes[1]
    raw_dir = os.path.join(RES, "raw")
    for meth, color, ls in [("star", "#dc2626", "-"), ("star_nocal", "#7c3aed", "--"), ("mcts_llm", "#d97706", ":"), ("beam_llm", "#94a3b8", "-.")]:
        p = os.path.join(raw_dir, f"test_{meth}.jsonl")
        if not os.path.exists(p):
            continue
        rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
        arr = sorted([(r["confidence"], 1 if (r["metrics"]["hit1"] and not r["metrics"]["abstain"]) else 0) for r in rows], key=lambda t: -t[0])
        corr = np.array([c for _, c in arr])
        n = len(corr)
        cov = np.arange(1, n + 1) / n
        risk = np.cumsum(1 - corr) / np.arange(1, n + 1)
        ax.plot(cov, risk, color=color, ls=ls, lw=1.8, label=SHORT.get(meth, meth))
    ax.set_xlabel("覆盖率（按置信度从高到低保留）")
    ax.set_ylabel("错误率（风险）")
    ax.set_xlim(0.05, 1.0)
    ax.set_ylim(0, 0.8)
    ax.grid(alpha=0.25, linestyle="--")
    ax.legend(fontsize=7.6, loc="upper left")
    ax.set_title("风险—覆盖率曲线", fontsize=11, fontweight="bold")
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, "fig_calibration.png"), bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 图5 案例：小规模对比柱状（可选）
# ---------------------------------------------------------------------------
def make_ablation():
    m = load_json("metrics_test.json")
    if not m:
        return
    meths = ["star", "star_nocal", "star_no_ga", "star_no_retr", "star_no_llm"]
    meths = [x for x in meths if x in m]
    if len(meths) < 2:
        return
    labels = ["完整 STAR-KG", "去校准", "去 GA", "去检索", "去大模型"]
    hits = [m[x]["by_hop"]["all"]["hit1"] for x in meths]
    f1s = [m[x]["by_hop"]["all"]["f1"] for x in meths]
    fig, ax = plt.subplots(figsize=(6.6, 3.4))
    x = np.arange(len(meths))
    ax.bar(x - 0.18, hits, 0.36, label="Hits@1", color="#0891b2")
    ax.bar(x + 0.18, f1s, 0.36, label="F1", color="#7c3aed")
    for i, (h, f) in enumerate(zip(hits, f1s)):
        ax.text(i - 0.18, h + 0.012, f"{h:.3f}", ha="center", fontsize=7.6)
        ax.text(i + 0.18, f + 0.012, f"{f:.3f}", ha="center", fontsize=7.6)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=8.6)
    ax.set_ylim(0, 1.1)
    ax.set_ylabel("得分")
    ax.grid(axis="y", alpha=0.25, linestyle="--")
    ax.set_axisbelow(True)
    ax.legend(fontsize=8)
    ax.set_title("消融实验（450 道可答题平均）", fontsize=11, fontweight="bold")
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, "fig_ablation.png"), bbox_inches="tight")
    plt.close(fig)


def main():
    make_framework()
    make_main()
    make_robust()
    make_calibration()
    make_ablation()
    print("figures saved to", FIG)


if __name__ == "__main__":
    main()
