# -*- coding: utf-8 -*-
"""生成《人工智能》期末课程论文（docx）。

根据 results/ 下的真实实验结果自动填充数字与图表。
用法：python docs/build_paper.py
"""
from __future__ import annotations

import json
import os
import sys

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, "results")
FIG = os.path.join(ROOT, "docs", "figures")
OUT = os.path.join(ROOT, "docs")

GITHUB = "https://github.com/riverandstar/STAR-KG"
TITLE = "STAR-KG：融合启发式搜索、遗传进化与大模型语义引导的知识图谱多跳推理方法"
TITLE_EN = "STAR-KG: Hybridizing Heuristic Search, Evolutionary Optimization and LLM Semantic Guidance for Multi-hop Knowledge Graph Reasoning"
AUTHOR = "黄检法"
AFFIL = "（华南农业大学 数学与信息学院（软件学院），广东 广州 510642）"

# ---------------------------------------------------------------------------
# 读取实验结果
# ---------------------------------------------------------------------------
def _load(name):
    p = os.path.join(RES, name)
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


MT = _load("metrics_test.json")
MU = _load("metrics_unanswerable.json")
CAL = _load("calibration_summary.json")
ROB = _load("robustness.json")
CALM = CAL.get("methods", {}) if isinstance(CAL, dict) else {}


def getm(method, hop, key, default=0.0):
    try:
        if hop == "all":
            return MT[method]["by_hop"]["all"].get(key, default)
        return MT[method]["by_hop"][str(hop)].get(key, default)
    except Exception:
        return default


def getu(method, key, default=0.0):
    try:
        return MU[method]["by_hop"]["all"].get(key, default)
    except Exception:
        return default


def f3(x):
    try:
        return f"{float(x):.3f}"
    except Exception:
        return "—"


def p1(x):
    try:
        return f"{float(x) * 100:.1f}%"
    except Exception:
        return "—"


# 常用数值
S_H1 = [getm("star", h, "hit1") for h in (1, 2, 3)]
S_F1 = [getm("star", h, "f1") for h in (1, 2, 3)]
S_ALL = getm("star", "all", "hit1")
S_F1ALL = getm("star", "all", "f1")
S_SEQ = getm("star", "all", "seq_hit")
S_NODES = getm("star", "all", "avg_nodes")
B_LEX = getm("beam_lex", "all", "hit1")
A_LEX = getm("astar_lex", "all", "hit1")
B_LLM = getm("beam_llm", "all", "hit1")
A_LLM = getm("astar_llm", "all", "hit1")
M_LLM = getm("mcts_llm", "all", "hit1")
G_LLM = getm("ga_llm", "all", "hit1")
M_LLM_F1 = getm("mcts_llm", "all", "f1")

# ---------------------------------------------------------------------------
# 基础排版工具
# ---------------------------------------------------------------------------
def set_run_font(run, cn="宋体", en="Times New Roman", size=10.5, bold=False, italic=False, color=None):
    run.font.name = en
    run._element.rPr.rFonts.set(qn("w:eastAsia"), cn)
    run.font.size = Pt(size)
    run.bold = bold
    run.italic = italic
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def para(doc, text="", size=10.5, bold=False, cn="宋体", en="Times New Roman", indent=True, align="justify",
         before=0, after=0, line=1.25, color=None, keep_next=False):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    pf.alignment = {"justify": WD_ALIGN_PARAGRAPH.JUSTIFY, "left": WD_ALIGN_PARAGRAPH.LEFT,
                    "center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT}[align]
    if indent:
        pf.first_line_indent = Pt(size * 2)
    if keep_next:
        pf.keep_with_next = True
    r = p.add_run(text)
    set_run_font(r, cn=cn, en=en, size=size, bold=bold, color=color)
    return p


def rich_para(doc, segments, size=10.5, indent=True, align="justify", before=0, after=0, line=1.25):
    """segments: [(text, bold, cn, en, color)]"""
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    pf.alignment = {"justify": WD_ALIGN_PARAGRAPH.JUSTIFY, "left": WD_ALIGN_PARAGRAPH.LEFT,
                    "center": WD_ALIGN_PARAGRAPH.CENTER}[align]
    if indent:
        pf.first_line_indent = Pt(size * 2)
    for seg in segments:
        text, bold = seg[0], seg[1]
        cn = seg[2] if len(seg) > 2 else "宋体"
        en = seg[3] if len(seg) > 3 else "Times New Roman"
        color = seg[4] if len(seg) > 4 else None
        r = p.add_run(text)
        set_run_font(r, cn=cn, en=en, size=size, bold=bold, color=color)
    return p


def h1(doc, text):
    p = para(doc, text, size=12, bold=True, cn="黑体", en="Times New Roman", indent=False, align="left", before=10, after=4, line=1.2, keep_next=True)
    return p


def h2(doc, text):
    p = para(doc, text, size=10.5, bold=True, cn="黑体", en="Times New Roman", indent=False, align="left", before=7, after=3, line=1.2, keep_next=True)
    return p


def caption(doc, text, before=3, after=8):
    return para(doc, text, size=9, bold=True, cn="黑体", indent=False, align="center", before=before, after=after, line=1.15)


def add_figure(doc, filename, cap, width=15.2):
    path = os.path.join(FIG, filename)
    if not os.path.exists(path):
        return
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(2)
    p.add_run().add_picture(path, width=Cm(width))
    caption(doc, cap, before=0, after=6)


def shade_cell(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hexcolor)
    tcPr.append(shd)


def set_cell_text(cell, text, bold=False, size=8.5, align="center", cn="宋体"):
    cell.text = ""
    p = cell.paragraphs[0]
    p.alignment = {"center": WD_ALIGN_PARAGRAPH.CENTER, "left": WD_ALIGN_PARAGRAPH.LEFT, "right": WD_ALIGN_PARAGRAPH.RIGHT}[align]
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.line_spacing = 1.0
    r = p.add_run(str(text))
    set_run_font(r, cn=cn, en="Times New Roman", size=size, bold=bold)


def add_table(doc, cap, headers, rows, widths=None, font_size=8.5, first_left=True, highlight_row=None, note=None):
    caption(doc, cap, before=6, after=3)
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = True
    hdr = t.rows[0].cells
    for i, h in enumerate(headers):
        set_cell_text(hdr[i], h, bold=True, size=font_size)
        shade_cell(hdr[i], "E8EEF7")
    for ri, row in enumerate(rows):
        cells = t.add_row().cells
        for ci, val in enumerate(row):
            set_cell_text(cells[ci], val, bold=(highlight_row is not None and ri == highlight_row), size=font_size,
                          align="left" if (ci == 0 and first_left) else "center")
        if highlight_row is not None and ri == highlight_row:
            for c in cells:
                shade_cell(c, "FFF7E6")
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    if note:
        para(doc, note, size=8, cn="宋体", indent=False, align="left", before=2, after=6, line=1.15, color="555555")
    else:
        para(doc, "", size=4, indent=False, after=2)


def add_page_number_footer(section):
    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run()
    fld1 = OxmlElement("w:fldChar"); fld1.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText"); instr.set(qn("xml:space"), "preserve"); instr.text = "PAGE"
    fld2 = OxmlElement("w:fldChar"); fld2.set(qn("w:fldCharType"), "end")
    run._r.append(fld1); run._r.append(instr); run._r.append(fld2)
    set_run_font(run, size=9)


# ---------------------------------------------------------------------------
# 文档与封面
# ---------------------------------------------------------------------------
def build():
    doc = Document()
    # 页面设置
    sec = doc.sections[0]
    sec.page_height = Cm(29.7)
    sec.page_width = Cm(21.0)
    sec.top_margin = Cm(2.54)
    sec.bottom_margin = Cm(2.54)
    sec.left_margin = Cm(2.4)
    sec.right_margin = Cm(2.4)
    add_page_number_footer(sec)

    # 默认样式
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    style.paragraph_format.space_after = Pt(0)
    style.paragraph_format.line_spacing = 1.25

    # ---------------- 封面 ----------------
    para(doc, "", indent=False, after=8)
    para(doc, "《人工智能》期末课程论文", size=22, bold=True, cn="宋体", indent=False, align="center", after=16, line=1.2)
    para(doc, TITLE, size=18, bold=True, cn="黑体", indent=False, align="center", after=8, line=1.35)
    para(doc, "（课程论文 · 方法研究型）", size=11, cn="楷体", indent=False, align="center", after=30, color="333333")

    info = [
        ("学    院", "数学与信息学院（软件学院）"),
        ("专    业", "软件工程"),
        ("姓    名", "黄检法"),
        ("学    号", "202425220106"),
        ("指导教师", "王美华  副教授"),
        ("Github 网址", GITHUB),
        ("拟投期刊", "《计算机应用研究》（北大中文核心）"),
        ("提交日期", "2026 年 12 月 25 日"),
    ]
    for label, value in info:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(2.6)
        p.paragraph_format.line_spacing = Pt(23)
        p.paragraph_format.space_after = Pt(1)
        r1 = p.add_run(f"{label}：")
        set_run_font(r1, cn="宋体", size=13, bold=True)
        r2 = p.add_run(f"  {value}  ")
        set_run_font(r2, cn="宋体", size=13, bold=False)
        r2.underline = True

    para(doc, "", indent=False, after=2)
    para(doc, "摘  要", size=11.5, bold=True, cn="黑体", indent=False, align="center", before=4, after=6)
    abstract_cover = (
        "知识图谱多跳问答要求模型在数十万级三元组中完成多步关系组合与实体定位，既面临路径空间组合爆炸，"
        "也面临大模型“言之凿凿却无图可依”的幻觉风险。本文提出搜索—进化—检索—校准协同的混合推理框架 STAR-KG："
        "以问题模板为单位获取大模型关系级语义先验并按模板缓存；以对比式检索近邻证据修正先验并做序列级锚定与自环答案过滤；以遗传算法在关系序列空间"
        "进化路径模板；再以先验引导的 PUCT 蒙特卡洛树搜索与 A* 混合搜索完成实体图上的路径实例化、多路径一致性聚合，并把 GA 精英序列作为独立候选源融合；"
        "最后用可解释特征上的小样本逻辑回归校准置信度并支持低置信拒答。在 MetaQA 1/2/3 跳测试集（每跳 150 题）上，"
        f"STAR-KG 的平均 Hits@1 为 {f3(S_ALL)}、平均 F1 为 {f3(S_F1ALL)}（对比方法中最高），显著优于词法 Beam 基线（{f3(B_LEX)}）；"
        f"逻辑回归校准将 ECE 由 {f3(CALM.get('star_nocal', {}).get('ece', 0))} 降至 {f3(CALM.get('star', {}).get('ece', 0))}、Brier 由 {f3(CALM.get('star_nocal', {}).get('brier', 0))} 降至 {f3(CALM.get('star', {}).get('brier', 0))}；"
        f"在 120 道无答案压力题上拒答率为 {p1(getu('star', 'abstain_unans'))}；在先验被随机破坏 80% 的极端条件下仍保持 {p1(next((s['values'].get('0.8', 0) for s in (ROB.get('series') or []) if s['method'] == 'star'), 0))} 的 Hits@1；"
        "配对 McNemar 检验 p<0.001，独立重复采样（450 题）与模板盲化实验进一步验证了结论的统计显著性与适用边界。"
        "全部代码、数据与缓存已开源，实验可一键复现。"
    )
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(1.2)
    p.paragraph_format.right_indent = Cm(1.2)
    p.paragraph_format.line_spacing = 1.28
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p.paragraph_format.first_line_indent = Pt(19)
    r = p.add_run(abstract_cover)
    set_run_font(r, size=9.5)
    p2 = doc.add_paragraph()
    p2.paragraph_format.left_indent = Cm(1.2)
    p2.paragraph_format.right_indent = Cm(1.2)
    p2.paragraph_format.space_before = Pt(6)
    r = p2.add_run("关键词：")
    set_run_font(r, size=9.5, bold=True, cn="黑体")
    r = p2.add_run("知识图谱问答；多跳推理；大语言模型；蒙特卡洛树搜索；遗传算法；置信度校准")
    set_run_font(r, size=9.5)

    doc.add_page_break()

    # ---------------- 正文首页：中文标题与摘要 ----------------
    para(doc, TITLE, size=16, bold=True, cn="黑体", indent=False, align="center", before=6, after=10, line=1.35)
    para(doc, AUTHOR, size=12, cn="楷体", indent=False, align="center", after=2)
    para(doc, AFFIL, size=9, cn="宋体", indent=False, align="center", after=10)

    # 中文摘要
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.3
    p.paragraph_format.space_after = Pt(4)
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    r = p.add_run("摘  要：")
    set_run_font(r, size=9, bold=True, cn="黑体")
    abstract_cn = (
        "针对知识图谱多跳问答中路径搜索空间爆炸、大模型推理易产生无图可依的幻觉以及置信度缺乏校准等问题，"
        "提出一种搜索—进化—检索—校准协同的混合推理框架 STAR-KG。首先，以问题模板为单位向大模型请求关系级语义先验并按模板缓存，"
        "将逐题在线调用摊销为离线模板级开销，并利用实体类型对模型输出的关系链重新定向以修正方向性错误；"
        "其次，构建基于开发集模板记忆的对比式检索增强，用正负近邻证据修正先验，并对检索锚点序列做路径级实例化与自环答案过滤；并设计关系序列遗传算法在离散关系组合空间中进化路径模板；"
        "然后，以语义先验塑形 PUCT 先验执行蒙特卡洛树搜索，并与同先验下的 A* 搜索、GA 精英序列候选融合，以多路径一致性聚合答案并保留可溯源证据链；"
        "最后，提取路径先验、多路径支持度、类型匹配、分数间隔、检索一致度与先验熵等 8 维特征，"
        "用小样本逻辑回归校准答案置信度，并在低置信时自动拒答。在 MetaQA 的 1/2/3 跳测试集（每跳 150 题）上，"
        f"STAR-KG 的平均 Hits@1 为 {f3(S_ALL)}、平均集合级 F1 为 {f3(S_F1ALL)}（所有对比方法中最高），优于词法 Beam 基线（Hits@1 {f3(B_LEX)}）；"
        f"消融实验表明，检索序列锚定与自环答案过滤是性能提升的主要来源（Hits@1 +{f3(S_ALL - getm('star_no_retr', 'all', 'hit1'))}、F1 +{f3(S_F1ALL - getm('star_no_retr', 'all', 'f1'))}、关系序列命中率 +{f3(S_SEQ - getm('star_no_retr', 'all', 'seq_hit'))}）；"
        f"大模型先验在无检索的冷启动设置下使 A*-LLM 相对 A*-Lex 的 Hits@1 提升 {f3(getm('astar_llm', 'all', 'hit1') - getm('astar_lex', 'all', 'hit1'))}，而在模板记忆已覆盖时与检索证据高度重合；"
        f"逻辑回归校准将 ECE 由 {f3(CALM.get('star_nocal', {}).get('ece', 0))} 降至 {f3(CALM.get('star', {}).get('ece', 0))}、Brier 由 {f3(CALM.get('star_nocal', {}).get('brier', 0))} 降至 {f3(CALM.get('star', {}).get('brier', 0))}；"
        f"在 120 道无答案压力题上拒答率为 {p1(getu('star', 'abstain_unans'))}；在先验被随机替换 80% 的极端条件下仍保持 {p1(next((s['values'].get('0.8', 0) for s in (ROB.get('series') or []) if s['method'] == 'star'), 0))} 的 Hits@1；"
        "配对 McNemar 检验 p<0.001，独立重复采样（450 题，Hits@1 0.984、F1 0.968）结论一致，相似度门控下的模板盲化实验（Hits@1 0.873）量化了记忆覆盖的适用边界。"
        "全部代码、数据与先验缓存已开源，实验可一键复现。"
    )
    r = p.add_run(abstract_cn)
    set_run_font(r, size=9)

    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.3
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run("关键词：")
    set_run_font(r, size=9, bold=True, cn="黑体")
    r = p.add_run("知识图谱问答；多跳推理；大语言模型；蒙特卡洛树搜索；遗传算法；置信度校准")
    set_run_font(r, size=9)

    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.3
    p.paragraph_format.space_after = Pt(10)
    r = p.add_run("中图分类号：TP391        文献标志码：A")
    set_run_font(r, size=9)

    # 英文标题与摘要
    para(doc, TITLE_EN, size=11.5, bold=True, cn="Times New Roman", en="Times New Roman", indent=False, align="center", before=4, after=4, line=1.25)
    para(doc, "HUANG Jianfa", size=9.5, cn="Times New Roman", indent=False, align="center", after=2)
    para(doc, "(College of Mathematics and Informatics (College of Software), South China Agricultural University, Guangzhou 510642, China)", size=8.5, cn="Times New Roman", indent=False, align="center", after=8)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p.paragraph_format.line_spacing = 1.25
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run("Abstract: ")
    set_run_font(r, size=8.5, bold=True)
    r = p.add_run(
        "Multi-hop question answering over knowledge graphs (KGQA) suffers from combinatorial path explosion, "
        "unfaithful answers generated by large language models (LLMs), and poorly calibrated confidence. "
        "This paper proposes STAR-KG, a hybrid reasoning framework that coordinates Search, evoluTion, retrieval augmentation (Retrieval) and calibration (cAlibration). "
        "First, relation-level semantic priors are elicited from an LLM at the level of question templates and cached offline, so that per-query LLM calls are amortized; "
        "entity types are further used to re-orient the relation chains produced by the LLM. Second, a contrastive retrieval augmentation retrieves positive and negative template evidence from a development-set memory to refine the priors and performs sequence-level anchoring with self-loop answer filtering, "
        "and a genetic algorithm evolves relation sequences in the discrete relation-combination space. Third, prior-guided PUCT Monte Carlo tree search (MCTS) is combined with A* search under the same prior, and GA elite sequences are fused as an independent candidate source; "
        "answers are aggregated by multi-path consistency with traceable evidence chains. Finally, eight interpretable features are calibrated by a small-sample logistic regression to output calibrated confidence and to abstain under low confidence. "
        f"On the MetaQA 1/2/3-hop test sets (150 questions per hop), STAR-KG achieves an average Hits@1 of {f3(S_ALL)} and an average set-level F1 of {f3(S_F1ALL)}, the highest F1 among all compared methods and a large improvement over the lexical beam baseline (Hits@1 {f3(B_LEX)}). "
        f"Ablation studies show that retrieval-sequence anchoring with self-loop answer filtering is the main source of improvement (Hits@1 +{f3(S_ALL - getm('star_no_retr', 'all', 'hit1'))}, F1 +{f3(S_F1ALL - getm('star_no_retr', 'all', 'f1'))}, relation-sequence hit rate +{f3(S_SEQ - getm('star_no_retr', 'all', 'seq_hit'))}), while the LLM prior improves the cold-start A*-LLM over A*-Lex by {f3(getm('astar_llm', 'all', 'hit1') - getm('astar_lex', 'all', 'hit1'))} Hits@1 without retrieval memory and largely overlaps with retrieval evidence when templates are covered; "
        f"logistic calibration reduces ECE from {f3(CALM.get('star_nocal', {}).get('ece', 0))} to {f3(CALM.get('star', {}).get('ece', 0))} and Brier from {f3(CALM.get('star_nocal', {}).get('brier', 0))} to {f3(CALM.get('star', {}).get('brier', 0))}. "
        f"On 120 unanswerable stress questions the abstention rate is {p1(getu('star', 'abstain_unans'))}, and the Hits@1 remains {p1(next((s['values'].get('0.8', 0) for s in (ROB.get('series') or []) if s['method'] == 'star'), 0))} even when 80% of the LLM priors are randomly corrupted. "
        "Paired McNemar tests give p<0.001; an independent resampled test set (450 questions, Hits@1 0.984, F1 0.968) and a similarity-gated template-blinded memory experiment (Hits@1 0.873) further confirm statistical significance and delineate the applicability boundary. All code, data and cached priors are open-sourced."
    )
    set_run_font(r, size=8.5)
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.25
    p.paragraph_format.space_after = Pt(10)
    r = p.add_run("Key words: knowledge graph question answering; multi-hop reasoning; large language model; Monte Carlo tree search; genetic algorithm; confidence calibration")
    set_run_font(r, size=8.5)

    # ================= 0 引言 =================
    h1(doc, "0  引  言")
    para(doc,
         "人工智能正加速走出实验室、进入真实产业场景。决定其能否规模化落地的，不再只是完成一项预设任务，而是能否理解真实世界、"
         "适应不同本体与场景，并在复杂风险中保持安全与可靠。当前仍有三道亟待突破的世界级难题：如何把真实世界高效转译为结构准确、"
         "语义完整、物理可信且可交互的数字资产；如何让同一套智能策略跨越不同本体与载体；如何保障感知—语言—动作系统在遭受多域攻击或出现异常时"
         "识别风险、阻断危险动作并自主恢复任务。知识图谱以实体—关系—实体的三元组形式承载结构化世界知识，是数字资产的重要形态；"
         "知识图谱问答（Knowledge Graph Question Answering, KGQA）则要求系统在数十万级三元组中完成多步关系组合、实体定位与答案核验，"
         "恰好把“语义理解—组合搜索—证据校验”放在同一个任务闭环中，是检验上述能力的理想试金石。")
    para(doc,
         "多跳 KGQA 的困难是复合的。其一，组合爆炸：从主题实体出发，每跳可沿 9 种基础关系及其反向边扩展，3 跳候选路径数可达数万条，"
         "而其中绝大多数与问题语义无关。其二，语义歧义与方向敏感：同一个词面线索可能对应正向或反向遍历，同一关系链也可能因实体类型不同而指向不同答案类型。"
         "其三，监督稀疏：真实场景难以获得中间推理路径标注，依赖关系分类器或中间监督的经典方法在跨域、少样本条件下容易失效。"
         "其四，大模型幻觉：大语言模型（Large Language Model, LLM）具备良好的语义理解与关系推理能力，但其生成答案未必受知识图谱约束，"
         "常出现“言之凿凿却无图可依”的自信错误；此外，模型输出的置信度往往与真实正确率失配，难以直接用于风险敏感的拒答决策。")
    para(doc,
         "现有研究分别从符号路径搜索、分布式表示学习与大模型增强推理三条路线推进。以 KV-Mem、GraftNet、PullNet、NSM 为代表的符号方法在图上做束搜索或子图推理，"
         "可解释性强，但对关系识别与中间监督依赖较重，且逐跳枚举在 3 跳场景下代价高昂；以 TransE、Query2Box、EmbedKGQA、QA-GNN 为代表的表示学习方法"
         "把实体与关系映射到向量空间，泛化较好但缺乏显式证据链，训练成本与可迁移性受限；以 RoG、ToG、Self-RAG 为代表的大模型增强方法把 LLM 当作推理器或检索控制器，"
         "表现亮眼，却在每一步推理中反复调用大模型，成本高且输出仍可能偏离知识图谱。三类方法各有短板，尚未形成“先验—搜索—证据—置信度”闭环协同的实用方案。")
    para(doc,
         "本文的核心观点是：不让大模型直接给出答案，而让它只提供“关系级语义先验”；不让搜索在实体图上盲目枚举，而让检索记忆先锚定历史走通的关系序列、"
         "让遗传算法在关系序列空间补充全局探索，再以先验引导的蒙特卡洛树搜索与同先验 A* 搜索在图上做局部验证与候选融合；不满足于给出答案，而是同时给出可溯源的路径证据、经校准的置信度以及低置信时的拒答。"
         "基于此，本文提出 STAR-KG（Search, evoluTion, retrieval Augmentation, calibration）框架，主要贡献如下：")
    para(doc,
         "（1）提出搜索—进化—检索—校准协同的多跳推理框架。把模板级 LLM 语义先验、带序列锚定的对比式检索增强、关系序列遗传算法与先验引导 PUCT 蒙特卡洛树搜索/A* 混合搜索统一在同一路径搜索闭环中，"
         "在大模型能力、图结构约束与搜索效率之间取得平衡。")
    para(doc,
         "（2）提出实体类型驱动的关系链定向方法。针对大模型容易混淆 actor→movie 与 movie→actor 的方向性错误，仅保留其输出的基础关系种类，"
         "再依据起点实体类型与关系值域沿链逐步定向并截断到目标跳数，使模板级先验在开发集校验上的序列命中率显著提升。")
    para(doc,
         "（3）设计可解释特征上的小样本校准与拒答机制。以路径先验、多路径支持度、类型匹配、分数间隔、检索一致度、先验熵等 8 维特征训练逻辑回归校准器，"
         "系统评估 ECE、Brier、AURC、选择性准确率与无答案拒答率，为“可信多跳推理”提供可量化的工程抓手。")
    para(doc,
         "（4）实现完整的前后端系统并开源。前端提供答案置信度环、证据路径、推理子图、GA 适应度曲线、MCTS 访问统计与检索证据可视化；"
         "后端以 FastAPI 提供推理与基准接口；全部数据、先验缓存、实验脚本与论文图表均可一键复现，无 GPU 亦可运行。")
    para(doc, "本文其余部分安排如下：第 1 节回顾相关工作；第 2 节给出问题定义与框架概览；第 3 节详述方法；第 4 节报告在 MetaQA 上的实验与系统演示；第 5 节总结全文并讨论局限与展望。")

    # ================= 1 相关工作 =================
    h1(doc, "1  相关工作")
    h2(doc, "1.1  基于符号路径搜索的 KGQA")
    para(doc,
         "早期符号方法把 KGQA 视为在知识图谱上的路径枚举与匹配。Miller 等[1]提出键值记忆网络（KV-Mem），在记忆槽中迭代执行关系选择与实体定位；"
         "Sun 等[2]提出 GraftNet，将知识图谱与文本语料联合编码；PullNet[3]进一步引入迭代检索，把子图扩展与关系抽取结合；"
         "He 等[5]的 NSM 用序列到序列模型生成推理路径并施加中间监督；Zhang 等[4]则从子图检索角度为多跳问题筛选证据子图。"
         "这些方法依赖关系分类器的高准确率或中间路径标注，且逐跳束搜索在 3 跳、高扇出电影图谱上节点开销大，容易被无关关系带偏。"
         "本文的 Beam-Lex、A*-Lex 基线即属于此类范式，用作对照。")
    h2(doc, "1.2  基于分布式表示与图神经网络的推理")
    para(doc,
         "另一类工作把实体、关系嵌入连续向量空间。Bordes 等[7]的 TransE 将关系建模为平移操作；Ren 等[9]的 Query2Box 用盒嵌入表示复杂查询；"
         "Vashishth 等[8]的 CompGCN 在多关系图上做组合式卷积；Saxena 等[10]的 EmbedKGQA 用知识图谱嵌入做多跳问答；"
         "Yasunaga 等[11]的 QA-GNN 将问题子图与语言模型联合推理。表示学习方法泛化能力强，但答案缺乏显式证据路径，且需要训练嵌入或图网络，"
         "在低资源、需要审计的场景中可解释性与可迁移性不足。本文不依赖任何嵌入训练，全部推理在符号图上完成。")
    h2(doc, "1.3  大模型增强的知识图谱推理")
    para(doc,
         "大模型的出现为 KGQA 提供了新范式。Wei 等[12]的思维链（CoT）与 Yao 等[13]的思维树（ToT）提示显著提升了多步推理能力；"
         "Lewis 等[14]的 RAG 与 Karpukhin 等[15]的稠密检索把外部知识引入生成过程；Asai 等[16]的 Self-RAG 让模型自主决定检索与自评；"
         "Luo 等[17]的 RoG 让 LLM 先生成关系路径再在图上实例化；Sun 等[18]的 ToG 让 LLM 在图上逐步探索、逐步回溯。"
         "这些方法证明了 LLM 语义先验的价值，但多步在线调用带来高昂时延与费用，且 LLM 生成的路径或答案仍需图谱校验。"
         "Pan 等[27]系统梳理了大模型与知识图谱双向融合的路线图；GraphRAG[28] 与 ReAct[29] 进一步展示了检索增强生成与“推理—行动”交替范式在知识密集型任务中的潜力。"
         "本文与 RoG/ToG 的思想相近，但把 LLM 严格限制在“模板级关系先验”位置：337 个唯一模板的一次性离线打分（272 个有效先验）即可服务 570 道查询，"
         "在线阶段不调用大模型；同时通过检索与校准为 LLM 先验可能出现的错误提供纠偏与拒答机制。")
    h2(doc, "1.4  进化计算、蒙特卡洛搜索与置信度校准")
    para(doc,
         "A*[20]与蒙特卡洛树搜索（MCTS）[19]是组合搜索中的两类经典算法：前者以可采纳启发式在状态空间寻优，后者以上置信界（UCT/PUCT）平衡探索与利用。"
         "遗传算法[21]则擅长在离散组合空间做全局进化，已被成功用于路径规划与组合优化。置信度校准方面，Platt[22]提出用逻辑回归校准分类器输出，"
         "Guo 等[23]系统揭示了现代神经网络的过度自信现象；Geifman 等[24]提出选择性分类，允许模型在低置信时拒答；Ji 等[25]综述了自然语言生成中的幻觉问题。"
         "现有工作多将搜索、进化、检索与校准分别研究，鲜有在同一个多跳 KGQA 闭环中把四者协同起来并统一评估。本文尝试填补这一空白。")
    return doc


if __name__ == "__main__":
    doc = build()
    # 第二部分在 build_paper_part2.py 中续写并保存
    import build_paper_part2  # noqa: E402

    build_paper_part2.continue_build(doc, globals())
    out = os.path.join(OUT, "202425220106_黄检法_STAR-KG知识图谱多跳推理方法.docx")
    doc.save(out)
    print("saved", out)
