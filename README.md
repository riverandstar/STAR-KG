# STAR-KG：融合启发式搜索、遗传进化与大模型语义引导的知识图谱多跳推理系统

> 2026 秋《人工智能》选修课期末课程论文配套系统实现  
> 数学与信息学院（软件学院） · 黄检法 · 202425220106 · 指导教师：王美华 副教授

STAR-KG 面向多跳知识图谱问答（KGQA），把 **搜索（Search）—进化（evoluTion）—检索增强（Retrieval）—校准（cAlibration）** 组织为同一套真实任务闭环：

1. **大模型语义引导**：以问题模板为输入，让大模型给出可遍历关系（含反向边）的语义先验，并按模板缓存，摊销调用成本；
2. **遗传算法进化**：在“关系序列”空间进化候选路径模板，适应度由语义先验与 KG 执行支持度共同决定；
3. **MCTS / A\* 混合搜索与候选融合**：以语义先验引导 PUCT 蒙特卡洛树搜索，并与同先验下的确定性 A* 搜索互补；检索锚点序列与 GA 精英序列的实例化答案一并进入候选池，按多路径一致性聚合排序；
4. **对比式检索（先验修正 + 序列锚定 + 自环过滤 + 相似度门控）与特征校准**：从开发集模板记忆中检索正/负证据修正关系先验，把最相似模板的锚点关系序列直接在 KG 上实例化（剔除只能经中途回到主题实体到达的自环答案）、按支持度加分并入候选答案；最近邻相似度低于 0.80 时放弃检索证据，交由大模型先验与搜索接管；用 8 维可解释特征上的逻辑回归校准置信度，低置信自动拒答。

---

## 1. 目录结构

```
STAR-KG/
├── data/
│   ├── metaqa/                 # MetaQA 知识图谱与问答数据（kb.txt, 1/2/3-hop qa_test/dev）
│   └── samples/                # 主测试集/无答案集/独立重复采样集、开发集记忆与盲化记忆、LLM 先验缓存
├── star_kg/
│   ├── kg.py                   # 带反向边的知识图谱与路径工具
│   ├── qa.py                   # 问题解析、实体链接、类型推断、词法先验
│   ├── llm.py                  # 大模型语义先验客户端与模板缓存
│   ├── search.py               # Beam / A* / PUCT-MCTS 路径搜索
│   ├── genetic.py              # 关系序列遗传算法
│   ├── retrieval.py            # 对比式检索增强与逻辑回归校准、ECE/AURC 指标
│   ├── pipeline.py             # STAR-KG 管线与 11 个对比/消融方法
│   ├── evaluate.py             # 指标与汇总
│   └── server.py               # FastAPI 后端（/api/query, /api/benchmark）
├── static/                     # 前端（原生 HTML/CSS/JS，无外部 CDN 依赖）
├── scripts/
│   ├── prepare_samples.py      # 采样测试集/无答案集、构造开发集模板记忆
│   ├── build_llm_priors.py     # 调用本地/在线大模型生成模板级先验缓存
│   ├── fit_calibrators.py      # 开发集小样本置信度校准
│   ├── run_experiments.py      # 主实验 / 消融 / 无答案压力测试
│   ├── run_robustness.py       # 先验噪声鲁棒性实验
│   ├── statistical_tests.py    # 配对 bootstrap CI 与精确 McNemar 检验
│   ├── run_second_sample.py    # 独立重复采样（新种子 450 题）全方法复验
│   ├── run_blind_memory.py     # 模板盲化（冷启动）+ 相似度门控记忆覆盖度实验
│   ├── blind_calibration.py    # 分布偏移下的校准迁移与 30 样本重校准
│   ├── make_manifest.py        # 复现清单（环境/种子/超参/文件 SHA-256）
│   ├── summarize_calibration.py# 校准指标汇总
│   ├── make_figures.py         # 论文图表生成
│   └── make_demo_video.py      # Playwright 真实操作录屏 + 字幕 + edge-tts 旁白 → docs/demo.mp4
├── results/                    # 指标 JSON、校准器、论文图表
├── docs/                       # 课程论文（docx / pdf）与架构图
├── requirements.txt
├── start.bat                   # Windows 一键启动 Web 演示
└── run_experiments.bat         # Windows 一键复现实验
```

## 2. 快速开始

环境要求：Python 3.10+（已在 3.13 验证）、Windows / Linux / macOS 均可。

```bash
pip install -r requirements.txt

# 启动 Web 演示（含后端与前端）
python -m star_kg.server
# 浏览器访问 http://127.0.0.1:8000
```

Windows 可直接双击 `start.bat`。

### 复现实验

数据与 LLM 先验缓存已随仓库提供，可直接复现（无需 GPU）：

```bash
# 1) 拟合置信度校准器（约 2~4 分钟）
python scripts/fit_calibrators.py

# 2) 可答题测试集（450 题）与无答案集（120 题）
python scripts/run_experiments.py --split test
python scripts/run_experiments.py --split unanswerable

# 3) 校准指标汇总 + 先验噪声鲁棒性
python scripts/summarize_calibration.py
python scripts/run_robustness.py

# 4) 统计显著性、独立重复采样、模板盲化与分布偏移校准实验
python scripts/statistical_tests.py
python scripts/run_second_sample.py
python scripts/run_blind_memory.py
python scripts/blind_calibration.py

# 5) 重建图表与复现清单
python scripts/make_figures.py
python scripts/make_manifest.py
```

### 可选：重新生成 LLM 语义先验

仓库内的 `data/samples/llm_priors.json` 由 **Qwen2.5-7B-Instruct（GGUF Q4_K_M 量化，llama.cpp 本地 CPU 推理）** 对 337 个唯一问题模板批量生成并缓存。若需重新生成，可用任意 OpenAI 兼容接口：

```bash
# 以本地 llama-server 为例：
python scripts/build_llm_priors.py \
  --base-url http://127.0.0.1:8080/v1/chat/completions \
  --model qwen2.5-7b-instruct --api-key sk-local --batch 8 --interval 0
```

也可通过环境变量 `STARKG_LLM_URL`、`STARKG_LLM_MODEL`、`STARKG_LLM_KEY` 指向 DeepSeek / Qwen 等在线服务。

## 3. 数据集与实验设置

* **知识图谱**：MetaQA 电影知识图谱，134,741 条三元组、43,234 个实体、9 种基础关系（加载时扩展为 18 种可遍历关系，含反向边）。
* **可答题测试集**：MetaQA Vanilla 测试集，1/2/3 跳各随机采样 150 题，共 450 题（seed 固定）。
* **无答案压力集**：120 题（每跳 40 题），把某模板的主题实体替换为随机实体，并确保该模板的预期关系序列在替换后的实体上无结果，用于评估拒答与幻觉抑制。
* **开发集**：每跳 100 题用于拟合校准器；开发集 518 个唯一模板及其金标关系序列构成对比检索记忆库。
* **对比方法**：`Beam-Lex`（词法基线）、`A*-Lex`、`Beam-LLM`、`A*-LLM`、`MCTS-LLM`、`GA-LLM`，以及完整 `STAR-KG` 与三个消融变体（去校准、去 GA、去检索、去 LLM）。
* **评价指标**：Hits@1、集合级 F1、Exact-Set、金标关系序列命中率（Seq-Hit）、平均搜索节点数、ECE / Brier / AURC、80% 覆盖率下选择性准确率、无答案集拒答率。

> 所有指标均由本仓库脚本在真实运行中产生，结果文件见 `results/`。

## 3.1 主要实验结果（450 道可答题 + 120 道无答案题）

| 方法 | 1-hop Hits@1 / F1 | 2-hop Hits@1 / F1 | 3-hop Hits@1 / F1 | 平均 Hits@1 | 平均 F1 |
|---|---|---|---|---|---|
| Beam-Lex（词法基线） | 0.860 / 0.895 | 0.933 / 0.841 | 0.340 / 0.276 | 0.711 | 0.671 |
| Beam-LLM | 0.953 / 0.965 | 0.960 / 0.914 | 0.353 / 0.310 | 0.756 | 0.730 |
| A*-Lex | 0.860 / 0.893 | 0.947 / 0.848 | 0.580 / 0.529 | 0.796 | 0.756 |
| A*-LLM | 0.953 / 0.965 | 0.960 / 0.914 | 0.580 / 0.554 | 0.831 | 0.811 |
| MCTS-LLM | 0.953 / 0.970 | 0.960 / 0.950 | 0.487 / 0.543 | 0.800 | 0.821 |
| GA-LLM | 0.953 / 0.970 | 0.927 / 0.917 | 0.560 / 0.546 | 0.813 | 0.811 |
| **STAR-KG（完整）** | **0.973 / 0.990** | **1.000 / 0.987** | **1.000 / 0.968** | **0.991** | **0.982** |

* 完整 STAR-KG 的平均 Hits@1 **0.991**、集合级 F1 **0.982**、Seq-Hit **1.000**（首选关系序列 450 题全部命中金标序列），均为全部方法最高；相对最强单方法 A*-LLM，Hits@1 +0.160、F1 +0.171；450 题中仅 4 道错题（全部为 1 跳同名实体合并，如 The Stepfather 同时挂 1987/2009 两个年份），**3 跳 150 题全部答对**。
* 关键组件是**检索序列锚定 + 自环答案过滤 + 回答关系提示**：去掉对比检索后 Hits@1 0.822（−0.169）、F1 0.846（−0.136）、Seq-Hit 0.887（−0.113）。自环过滤剔除“中途回到主题实体自身”路径派生的伪答案（如 E 自己的类型/年份），回答关系提示（who wrote/directed/starred → 末跳 written_by/directed_by/starred_actors）修正词面平票模板；检索相似度门控 τ_sim=0.80 在冷启动时回退到 LLM+搜索。
* 冷启动（无检索记忆）下大模型先验价值明显：A*-LLM 相对 A*-Lex 的 Hits@1 +0.036、F1 +0.055；模板已被记忆覆盖时 LLM 先验与检索证据高度重合（去 LLM 变体 0.991 / 0.982，差异 ≤0.001）。
* 校准（按方法各自标签正确拟合）：ECE 由未校准的 0.220 降至 **0.002**，Brier 0.091 → **0.009**，AURC 0.013 → **0.009**，80% 覆盖率下选择性准确率 **99.4%**；默认阈值 τ=0.95 时可答题覆盖率 **97.1%**、无答案题拒答率 **83.3%**（其余方法 0%–23.3%）；τ=0.97 时拒答率 85.8%、覆盖率 96.9%。
* 先验噪声（ρ=80%）：STAR-KG Hits@1 0.626，全部方法最高（A*-LLM 0.581、去检索变体 0.544、Beam-LLM 0.500、MCTS-LLM 0.493、GA-LLM 0.304）。
* 统计检验（配对 bootstrap 10 000 次 + 精确 McNemar）：STAR-KG 相对 6 个单组件基线与去检索消融的 ΔHits@1 95% CI 均为正（vs A*-LLM +0.160 [+0.127,+0.193]，p=4.2e-22；vs 去检索 +0.169 [+0.136,+0.204]，p=2.6e-23）；vs 去 LLM / 去 GA 差异为 0（p=1）。
* 独立重复采样（新种子 777+hop，另 450 题）：STAR-KG Hits@1 0.984 / F1 0.968 / Seq-Hit 0.964，A*-LLM 0.831/0.765，Beam-Lex 0.733/0.672，去检索 0.822/0.808，方法与排序结论与主测试一致。
* 模板盲化实验（剔除全部 337 个评测模板，仅留 181 个他模板、最近邻平均相似度 0.756，启用相似度门控）：STAR-KG 仍达 Hits@1 0.873 / F1 0.870 / Seq-Hit 0.924，高于无检索 0.822/0.846 与 A*-LLM 0.831/0.811；较完整记忆下降 0.118/0.109，诚实量化记忆覆盖的贡献与开放域适用边界。
* 分布偏移校准实验（盲化分布）：沿用完整记忆校准器 ECE 0.035 / AURC 0.070 / SelAcc@80 91.9%，但平均置信度降至 0.906 使固定 τ=0.95 覆盖率仅 44.4%（无答案拒答 87.5%）；仅用 30 条盲化标注重训后 Brier 0.104→0.085、AURC 0.070→0.043、SelAcc@80 96.1%；按 90% 目标覆盖率重选 τ=0.55 时覆盖率 94.9%、准确率 89.0%，但无答案拒答率仅 4.2%——证明排序可小样本恢复、拒答阈值必须按部署分布重定且无答案识别仍依赖模板覆盖。
* 单元测试 17 项（覆盖 KG、词法/定向、Beam/A*/MCTS/GA、自环过滤、证据路径、相似度门控、校准器、McNemar 检验）全部通过；`results/run_manifest.json` 记录环境版本、随机种子、超参数与关键文件 SHA-256。

> 说明：LLM 语义先验由 Qwen2.5-7B-Instruct 对 337 个唯一模板离线生成；其中 272 个（80.7%）通过跳数一致性校验进入缓存，其余 65 个在推理时回退到词法先验与检索增强。所有数值均为本仓库脚本真实运行结果，详见 `results/` 与课程论文。

## 4. 系统演示

* 前端：`static/index.html`，支持方法切换、跳数自动推断、答案置信度环、证据路径、推理子图、GA 适应度曲线、MCTS 访问统计与对比检索证据展示；新增 **“一键方法对比”**（`docs/figures/fig_compare.png`）——同一问题实时并行运行全部 11 种方法，对比 Top 候选、校准置信度、耗时与节点数。
* 后端：`star_kg/server.py`（FastAPI），提供 `/api/query`、`/api/compare`、`/api/meta`、`/api/examples`、`/api/benchmark`。
* 演示视频：见仓库 `docs/demo.mp4`（56 秒，1280×720，H.264 + AAC 44.1kHz，响度约 −17.8 LUFS）。由 Playwright 驱动真实浏览器操作录制：片头 → 输入 3 跳问题 → 点击推理 → 查看答案/证据/推理轨迹 → **一键对比 11 种方法** → 推理子图与检索证据 → 基准实验结果 → 校准·拒答·鲁棒性 → 开源收尾，带可见光标、底部字幕与中文旁白。

### 重新录制演示视频（可选）

```bash
# 1) 启动服务（另开一个终端）
python -m star_kg.server
# 2) 安装录制依赖（使用本机已安装的 Edge，无需额外下载浏览器；首次需装 Playwright 自带 ffmpeg）
pip install imageio-ffmpeg edge-tts playwright
python -m playwright install ffmpeg
# 3) 录制 + 旁白 + 混流（约 2 分钟）
python scripts/make_demo_video.py
```

## 5. 课程论文

论文（Word / PDF）位于 `docs/`：`202425220106_黄检法_STAR-KG知识图谱多跳推理方法.docx` 与同名 `.pdf`。GitHub 链接：<https://github.com/riverandstar/STAR-KG>。

## 6. 许可

代码采用 MIT License；MetaQA 数据遵循其原始知识共享许可（CC BY 4.0），仅用于课程学习与研究。
