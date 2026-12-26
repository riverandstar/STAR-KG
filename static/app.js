/* STAR-KG 前端交互逻辑：无需任何外部依赖 */
(function () {
  "use strict";

  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x) => (Math.round((Number(x) || 0) * 1000) / 10).toFixed(1) + "%";
  const fixed = (x, n = 3) => (Number(x) || 0).toFixed(n);

  const state = {
    hop: null,
    method: "star",
    meta: null,
    relationZh: {},
    busy: false,
  };

  const NODE_COLORS = { movie: "#22d3ee", person: "#fbbf24", year: "#34d399", genre: "#a78bfa", language: "#f472b6", other: "#94a3b8" };

  // ------------------------------------------------------------------ init
  async function init() {
    bindEvents();
    // 演示模式：?splash=1 时先显示 2.6 秒品牌片头再淡出（录屏演示用）
    const urlParams = new URLSearchParams(location.search);
    if (urlParams.get("splash")) {
      const sp = $("#splash");
      if (sp) {
        sp.classList.remove("hidden");
        setTimeout(() => sp.classList.add("fade"), 2500);
        setTimeout(() => sp.classList.add("hidden"), 3150);
      }
    }
    try {
      const [meta, ex] = await Promise.all([fetch("/api/meta").then((r) => r.json()), fetch("/api/examples").then((r) => r.json())]);
      state.meta = meta;
      state.relationZh = meta.relation_zh || {};
      $("#stat-triples").textContent = meta.triples.toLocaleString();
      $("#stat-entities").textContent = meta.entities.toLocaleString();
      $("#stat-templates").textContent = meta.llm_templates_cached;
      $("#stat-memory").textContent = meta.retrieval_memory;
      if (meta.github) {
        $("#github-link").href = meta.github;
      }
      // 方法下拉：突出显示完整方法
      const sel = $("#method-select");
      sel.innerHTML = meta.methods
        .map((m) => `<option value="${esc(m.id)}" ${m.id === "star" ? "selected" : ""}>${esc(m.label)}</option>`)
        .join("");
      // 示例
      const chips = $("#example-chips");
      chips.innerHTML = ex.examples
        .map((e, i) => `<button class="example-chip" data-i="${i}" title="${esc(e.question)}"><b>${esc(e.tag)}</b>${esc(e.question)}</button>`)
        .join("");
      chips.addEventListener("click", (ev) => {
        const btn = ev.target.closest(".example-chip");
        if (!btn) return;
        const item = ex.examples[Number(btn.dataset.i)];
        $("#question-input").value = item.question;
        setHop(item.hop ? String(item.hop) : "auto");
        runQuery();
      });
      loadBenchmark();
      // 支持通过 URL 参数直接发起查询（便于分享与演示录制）：?q=...&method=star&hop=2
      const params = new URLSearchParams(location.search);
      const q = params.get("q");
      if (q) {
        $("#question-input").value = q;
        if (params.get("method")) {
          state.method = params.get("method");
          sel.value = state.method;
        }
        if (params.get("hop")) setHop(params.get("hop"));
        setTimeout(runQuery, 250);
      }
    } catch (e) {
      console.error(e);
    }
  }

  function bindEvents() {
    $$("#hop-seg .seg").forEach((b) => b.addEventListener("click", () => setHop(b.dataset.hop)));
    $("#run-btn").addEventListener("click", runQuery);
    ["#compare-btn", "#compare-btn-2"].forEach((sel) => {
      const cbtn = $(sel);
      if (cbtn) cbtn.addEventListener("click", runCompare);
    });
    $("#question-input").addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") runQuery();
    });
    $("#method-select").addEventListener("change", (ev) => {
      state.method = ev.target.value;
      if (!$("#result").classList.contains("hidden")) runQuery();
    });
  }

  function setHop(v) {
    state.hop = v === "auto" ? null : Number(v);
    $$("#hop-seg .seg").forEach((b) => b.classList.toggle("active", b.dataset.hop === String(v)));
  }

  // ------------------------------------------------------------------ query
  async function runQuery() {
    if (state.busy) return;
    const q = $("#question-input").value.trim();
    if (!q) {
      $("#question-input").focus();
      return;
    }
    state.busy = true;
    const btn = $("#run-btn");
    btn.disabled = true;
    $(".run-label", btn).textContent = "推理中…";
    $("#loading").classList.remove("hidden");
    $("#result").classList.add("hidden");
    const stages = ["解析问题与实体链接…", "读取大模型语义先验…", "遗传算法进化关系序列…", "MCTS 展开路径搜索…", "对比检索与置信度校准…"];
    let si = 0;
    const timer = setInterval(() => {
      si = (si + 1) % stages.length;
      $("#loading-stage").textContent = stages[si];
    }, 420);
    try {
      const resp = await fetch("/api/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: q, method: state.method, hop: state.hop }),
      });
      const data = await resp.json();
      $("#loading").classList.add("hidden");
      $("#result").classList.remove("hidden");
      if (!data.ok) {
        $("#error-banner").textContent = data.error || "推理失败";
        $("#error-banner").classList.remove("hidden");
        $("#result-question").textContent = q;
        return;
      }
      $("#error-banner").classList.add("hidden");
      renderResult(data);
      $("#result").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      $("#loading").classList.add("hidden");
      $("#result").classList.remove("hidden");
      $("#error-banner").textContent = "请求失败：" + e;
      $("#error-banner").classList.remove("hidden");
    } finally {
      clearInterval(timer);
      state.busy = false;
      btn.disabled = false;
      $(".run-label", btn).textContent = "开始推理";
    }
  }

  // ------------------------------------------------------------------ render
  function renderResult(r) {
    $("#result-question").textContent = r.question;
    $("#tag-hop").textContent = `${r.hop} 跳推理`;
    $("#tag-qtype").textContent = "期望类型 · " + ({ movie: "电影", person: "人物", year: "年份", genre: "类型", language: "语言", rating: "评分", votes: "票数", tag: "标签" }[r.qtype] || r.qtype);
    $("#tag-method").textContent = r.method_label || r.method;
    $("#tag-prior").textContent = "先验来源 · " + ({ llm: "大模型（模板缓存）", lexical: "词法规则", noisy: "退化先验" }[r.prior_source] || r.prior_source);
    $("#tag-time").textContent = "用时 " + (r.stats && r.stats.time_ms ? Math.round(r.stats.time_ms) + " ms" : "—");

    renderAnswer(r);
    renderPaths(r);
    renderTrace(r);
    renderGraph(r);
    renderRetrieval(r);
  }

  function renderAnswer(r) {
    const conf = Math.max(0, Math.min(1, Number(r.confidence) || 0));
    const circ = 2 * Math.PI * 52;
    const ring = $("#ring-fg");
    ring.style.strokeDasharray = circ.toFixed(1);
    ring.style.strokeDashoffset = (circ * (1 - conf)).toFixed(1);
    ring.style.stroke = conf >= 0.66 ? "#22d3ee" : conf >= 0.4 ? "#fbbf24" : "#f87171";
    $("#conf-num").textContent = pct(conf);
    const ans = r.answers || [];
    const top = ans[0];
    $("#top-answer").textContent = top && !r.abstain ? top.answer : r.abstain && top ? "已拒答（低置信）" : "未找到答案";
    $("#badge-calibrated").classList.toggle("hidden", !r.calibrated);
    $("#badge-abstain").classList.toggle("hidden", !r.abstain);
    $("#answer-list").innerHTML = ans
      .slice(0, 6)
      .map((a, i) => `<span class="cand" title="得分 ${fixed(a.score, 4)} · 支持路径 ${a.support}">${i === 0 ? "" : "#" + (i + 1) + " "}${esc(a.answer)} <b style="color:#64748b;font-weight:400">· ${fixed(a.score, 2)}</b></span>`)
      .join("") || `<span class="empty-hint">当前设置下没有找到满足条件的答案</span>`;

    // 特征条
    const f = r.features || {};
    const defs = [
      ["top1_score", "Top-1 路径得分"],
      ["log_support", "多路径支持（log）"],
      ["type_match", "类型匹配"],
      ["margin", "领先优势"],
      ["seq_prior", "序列先验"],
      ["retrieval_support", "检索支持度"],
      ["neg_entropy", "先验确定性"],
      ["hop_norm", "归一化跳数"],
    ];
    const maxes = { log_support: 3.5, hop_norm: 1 };
    $("#feature-bars").innerHTML = defs
      .map(([k, label]) => {
        const v = Number(f[k] ?? 0);
        const w = Math.max(0, Math.min(1, v / (maxes[k] || 1)));
        return `<div class="fbar"><div class="frow"><span>${label}</span><span>${fixed(v, 3)}</span></div><div class="track"><div class="fill" style="width:${(w * 100).toFixed(1)}%"></div></div></div>`;
      })
      .join("");
  }

  function renderPaths(r) {
    const ans = r.answers || [];
    let paths = (r.evidence_paths || []).map((p) => ({ answer: p.answer, seq: p.seq, entities: p.entities, score: p.score }));
    if (!paths.length) {
      // 兼容旧接口：无 evidence_paths 时退回从答案路径构造
      ans.slice(0, 3).forEach((a, ai) => (a.paths || []).slice(0, ai === 0 ? 1 : 1).forEach((p) => paths.push({ answer: a.answer, ...p })));
    }
    $("#path-count").textContent = `${paths.length} 条候选证据`;
    const wrap = $("#path-list");
    if (!paths.length) {
      wrap.innerHTML = `<div class="empty-hint">没有可展示的证据路径</div>`;
      return;
    }
    wrap.innerHTML = paths
      .map((p, idx) => {
        const ents = p.entities || [];
        const seq = p.seq || [];
        const chain = [];
        ents.forEach((e, i) => {
          chain.push(`<span class="node-chip ${i === 0 ? "start" : i === ents.length - 1 ? "end" : ""}">${esc(e)}</span>`);
          if (i < seq.length) chain.push(`<span class="rel-chip">${esc(seq[i])}</span><span class="arrow">→</span>`);
        });
        return `<div class="path-item ${idx === 0 ? "best" : ""}">
          <div class="path-head"><span class="path-answer">${idx === 0 ? "首选 · " : ""}${esc(p.answer)}</span><span class="path-score">score ${fixed(p.score, 4)}</span></div>
          <div class="path-chain">${chain.join("")}</div>
        </div>`;
      })
      .join("");
  }

  function renderTrace(r) {
    // 先验条形
    const prior = r.prior || {};
    const top = Object.entries(prior)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 6);
    const mx = top.length ? top[0][1] : 1;
    $("#prior-bars").innerHTML = top
      .map(([k, v]) => `<div class="pbar" title="${esc(state.relationZh[k] || k)}"><span class="name">${esc(k)}</span><span class="track"><span class="fill" style="display:block;width:${((v / mx) * 100).toFixed(1)}%"></span></span><span class="val">${(v * 100).toFixed(1)}%</span></div>`)
      .join("");

    // GA 曲线
    const svg = $("#ga-chart");
    const ga = r.ga;
    if (ga && ga.trace && ga.trace.length) {
      const tr = ga.trace;
      const w = 240, h = 96, pad = 12;
      const vals = tr.map((t) => t.best).concat(tr.map((t) => t.mean));
      const lo = Math.min(...vals) - 0.02;
      const hi = Math.max(...vals) + 0.02;
      const x = (i) => pad + (i / Math.max(1, tr.length - 1)) * (w - pad * 2);
      const y = (v) => h - pad - ((v - lo) / (hi - lo || 1)) * (h - pad * 2);
      const line = (key, color, dash) => {
        const pts = tr.map((t, i) => `${x(i).toFixed(1)},${y(t[key]).toFixed(1)}`).join(" ");
        return `<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" ${dash ? 'stroke-dasharray="3 3"' : ""} stroke-linejoin="round" stroke-linecap="round"/>`;
      };
      svg.innerHTML = `<line x1="${pad}" y1="${h - pad}" x2="${w - pad}" y2="${h - pad}" stroke="rgba(148,163,184,.25)" stroke-width="1"/>
        ${line("mean", "rgba(148,163,184,.75)", true)}${line("best", "#a78bfa", false)}
        ${tr.map((t, i) => `<circle cx="${x(i).toFixed(1)}" cy="${y(t.best).toFixed(1)}" r="2.2" fill="#c4b5fd"/>`).join("")}`;
      const last = tr[tr.length - 1];
      $("#ga-stats").innerHTML = `最优适应度 <b>${fixed(last.best, 4)}</b> · 进化 <b>${tr.length - 1}</b> 代 · 序列评估 <b>${ga.stats.evaluations}</b> 次<br/>最优序列 <code>${esc((ga.best_seq || []).join(" → "))}</code>`;
    } else {
      svg.innerHTML = `<text x="120" y="52" text-anchor="middle" fill="#64748b" font-size="11">当前方法未启用遗传进化</text>`;
      $("#ga-stats").textContent = "切换为 STAR-KG / GA-LLM 可查看进化曲线";
    }

    // MCTS
    const st = (r.search && r.search.stats) || {};
    if (r.search && r.search.type === "mcts") {
      const kids = st.top_root_children || [];
      const kmx = Math.max(1, ...kids.map((k) => k.N));
      $("#mcts-stats").innerHTML = `模拟次数 <b>${st.simulations || 0}</b> · 树节点 <b>${st.nodes || 0}</b> · 用时 <b>${Math.round(st.time_ms || 0)} ms</b>`;
      $("#mcts-bars").innerHTML = kids
        .slice(0, 4)
        .map((k) => `<div class="pbar"><span class="name" title="${esc(k.rel)} → ${esc(k.next)}">${esc(k.rel)}</span><span class="track"><span class="fill" style="display:block;width:${((k.N / kmx) * 100).toFixed(1)}%"></span></span><span class="val">${k.N}次</span></div>`)
        .join("");
    } else {
      $("#mcts-stats").innerHTML = r.search ? `搜索节点 <b>${st.nodes || 0}</b> · 用时 <b>${Math.round(st.time_ms || 0)} ms</b>` : "—";
      $("#mcts-bars").innerHTML = "";
    }
  }

  // ------------------------------------------------------------------ graph
  function renderGraph(r) {
    const svg = $("#kg-graph");
    const paths = [];
    (r.answers || []).slice(0, 3).forEach((a) => (a.paths || []).slice(0, 1).forEach((p) => paths.push(p)));
    // 只用有实体链的路径
    const valid = paths.filter((p) => (p.entities || []).length >= 2);
    if (!valid.length) {
      svg.innerHTML = `<text x="490" y="190" text-anchor="middle" fill="#64748b" font-size="15">暂无可视化的实体路径</text>`;
      return;
    }
    const W = 980, H = 380, padX = 92, padY = 46;
    const hop = Math.max(1, (valid[0].entities || []).length - 1);
    const layers = Array.from({ length: hop + 1 }, () => []);
    const nodePos = new Map();
    const edges = [];
    const edgeSeen = new Set();
    valid.forEach((p, pi) => {
      const ents = p.entities || [];
      ents.forEach((e) => {
        if (!layers[Math.min(hop, ents.indexOf(e))].includes(e)) {
          // 按首次出现的路径位置分层
        }
      });
      ents.forEach((e, i) => {
        if (!layers[i].includes(e)) layers[i].push(e);
      });
      for (let i = 0; i < ents.length - 1; i++) {
        const key = `${ents[i]}||${p.seq[i]}||${ents[i + 1]}`;
        if (!edgeSeen.has(key)) {
          edgeSeen.add(key);
          edges.push({ from: ents[i], to: ents[i + 1], rel: p.seq[i], primary: pi === 0, layer: i });
        }
      }
    });
    layers.forEach((arr, li) => {
      arr.sort((a, b) => a.localeCompare(b));
      arr.forEach((e, i) => {
        const x = padX + (li / hop) * (W - padX * 2);
        const y = arr.length === 1 ? H / 2 : padY + (i / (arr.length - 1)) * (H - padY * 2);
        nodePos.set(e, { x, y, layer: li });
      });
    });
    const nodeColor = (e) => {
      const t = (r.node_types && r.node_types[e]) || "other";
      return NODE_COLORS[t] || NODE_COLORS.other;
    };
    const cols = layers.map((l) => l.length || 1);
    const maxCol = Math.max(...cols);
    const rad = maxCol <= 3 ? 26 : maxCol <= 5 ? 22 : maxCol <= 7 ? 18 : 15;
    const fs = maxCol <= 5 ? 11 : 9.5;
    const short = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

    // 边
    let edgeSvg = "";
    edges.forEach((ed) => {
      const a = nodePos.get(ed.from), b = nodePos.get(ed.to);
      if (!a || !b) return;
      const dx = b.x - a.x, dy = b.y - a.y;
      const len = Math.hypot(dx, dy) || 1;
      const ux = dx / len, uy = dy / len;
      // 同一对节点间的多条边做垂直偏移
      const same = edges.filter((e2) => e2.from === ed.from && e2.to === ed.to);
      const idx = same.indexOf(ed);
      const off = (idx - (same.length - 1) / 2) * 26;
      const nx = -uy, ny = ux;
      const x1 = a.x + ux * (rad + 3) + nx * off * 0.55;
      const y1 = a.y + uy * (rad + 3) + ny * off * 0.55;
      const x2 = b.x - ux * (rad + 8) + nx * off * 0.55;
      const y2 = b.y - uy * (rad + 8) + ny * off * 0.55;
      const mx = (a.x + b.x) / 2 + nx * off;
      const my = (a.y + b.y) / 2 + ny * off - 4;
      const color = ed.primary ? "#fbbf24" : "rgba(148,163,184,.45)";
      const labelW = Math.max(34, ed.rel.length * 5.4 + 10);
      edgeSvg += `<g>
        <line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${color}" stroke-width="${ed.primary ? 1.8 : 1}" ${ed.primary ? "" : 'stroke-dasharray="3 4"'} marker-end="url(#${ed.primary ? "arrP" : "arrS"})" opacity="${ed.primary ? 0.95 : 0.7}"/>
        <rect x="${(mx - labelW / 2).toFixed(1)}" y="${(my - 9).toFixed(1)}" width="${labelW.toFixed(1)}" height="15" rx="7" fill="#0b1324" stroke="${ed.primary ? "rgba(251,191,36,.45)" : "rgba(148,163,184,.22)"}"/>
        <text x="${mx.toFixed(1)}" y="${(my + 2).toFixed(1)}" text-anchor="middle" font-size="9" fill="${ed.primary ? "#fde68a" : "#94a3b8"}" font-family="Consolas, monospace">${esc(short(ed.rel, 26))}</text>
      </g>`;
    });

    // 节点
    let nodeSvg = "";
    layers.forEach((arr, li) => {
      arr.forEach((e) => {
        const p = nodePos.get(e);
        if (!p) return;
        const c = nodeColor(e);
        const isStart = li === 0;
        const isEnd = li === hop;
        nodeSvg += `<g>
          <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${rad}" fill="#0b1324" stroke="${c}" stroke-width="${isStart || isEnd ? 2.4 : 1.6}" opacity="0.98"/>
          <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${rad - 5}" fill="${c}" opacity="0.16"/>
          <text x="${p.x.toFixed(1)}" y="${(p.y + rad + fs + 3).toFixed(1)}" text-anchor="middle" font-size="${fs}" fill="#dbeafe" font-weight="500">${esc(short(e, maxCol > 6 ? 15 : 22))}</text>
        </g>`;
      });
    });

    svg.innerHTML = `
      <defs>
        <marker id="arrP" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#fbbf24"/></marker>
        <marker id="arrS" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#94a3b8"/></marker>
      </defs>
      ${[0, 1, 2, 3].slice(0, hop + 1).map((li) => {
        const x = padX + (li / hop) * (W - padX * 2);
        return `<line x1="${x}" y1="18" x2="${x}" y2="${H - 12}" stroke="rgba(148,163,184,.09)" stroke-dasharray="4 6"/><text x="${x}" y="16" text-anchor="middle" font-size="10" fill="#475569" letter-spacing="2">${li === 0 ? "主题实体" : "第 " + li + " 跳"}</text>`;
      }).join("")}
      ${edgeSvg}${nodeSvg}`;
  }

  function renderRetrieval(r) {
    const rv = r.retrieval;
    const list = $("#retrieval-list");
    const bars = $("#contrast-bars");
    if (!rv) {
      list.innerHTML = `<div class="empty-hint">当前方法未启用对比检索增强</div>`;
      bars.innerHTML = "";
      return;
    }
    list.innerHTML =
      (rv.neighbors || [])
        .slice(0, 5)
        .map(
          (n) => `<div class="r-item"><div class="r-top"><span class="r-tmpl" title="${esc(n.template)}">${esc(n.template)}</span><span class="r-sim">sim ${fixed(n.sim, 3)}</span></div><div class="r-seq">${esc((n.seq || []).join(" → "))}</div><div class="r-bar"><i style="width:${Math.min(100, n.sim * 100).toFixed(1)}%"></i></div></div>`
        )
        .join("") || `<div class="empty-hint">无相近历史模板</div>`;
    const contrast = rv.contrast || {};
    const top = Object.entries(contrast)
      .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
      .slice(0, 5);
    const mx = Math.max(0.001, ...top.map(([, v]) => Math.abs(v)));
    bars.innerHTML = top
      .map(
        ([k, v]) => `<div class="pbar ${v < 0 ? "neg" : ""}" title="${esc(k)}"><span class="name">${esc(k)}</span><span class="track"><span class="fill" style="display:block;width:${(Math.abs(v) / mx * 100).toFixed(1)}%"></span></span><span class="val">${v > 0 ? "+" : ""}${fixed(v, 2)}</span></div>`
      )
      .join("") || `<div class="empty-hint">无显著对比证据</div>`;
  }

  // ------------------------------------------------------------------ compare all methods
  async function runCompare() {
    if (state.busy) return;
    const q = $("#question-input").value.trim();
    if (!q) { $("#question-input").focus(); return; }
    state.busy = true;
    const btn = $("#compare-btn");
    const btn2 = $("#compare-btn-2");
    if (btn) { btn.disabled = true; $(".run-label", btn).textContent = "对比中…"; }
    if (btn2) { btn2.disabled = true; btn2.textContent = "对比中…"; }
    try {
      const resp = await fetch("/api/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: q, hop: state.hop }),
      });
      const data = await resp.json();
      const card = $("#compare-card");
      if (!card) return;
      if (!data.ok) {
        $("#error-banner").textContent = data.error || "对比失败";
        $("#error-banner").classList.remove("hidden");
        $("#result").classList.remove("hidden");
        return;
      }
      $("#error-banner").classList.add("hidden");
      $("#result").classList.remove("hidden");
      $("#compare-meta").textContent = `[${data.entity}] · ${data.hop} 跳 · 期望类型 ${data.qtype} · 实时运行 ${data.results.length} 种方法`;
      const rows = data.results || [];
      document.getElementById("compare-body").innerHTML = rows.map((r) => {
        const top = (r.top || []).slice(0, 3);
        const cands = top.map((t, i) => `<span class="cmp-cand" title="${esc(t)}">${esc(t.length > 24 ? t.slice(0, 23) + "…" : t)}</span>`).join("") || `<span class="cmp-cand">—</span>`;
        const pct = Math.max(0, Math.min(1, Number(r.confidence) || 0)) * 100;
        const status = r.abstain ? `<span class="cmp-abstain">拒答（c&lt;τ）</span>` : `<span class="cmp-ok">给出答案</span>`;
        return `<tr class="${r.method === "star" ? "me" : ""}">
          <td>${esc(r.label)}</td>
          <td><div class="cmp-cands">${cands}</div></td>
          <td><div class="cmp-conf"><span class="cmp-bar"><i style="width:${pct.toFixed(1)}%"></i></span><span>${pct.toFixed(1)}%</span></div></td>
          <td>${Number(r.time_ms || 0).toFixed(0)} ms</td>
          <td>${r.nodes || 0}</td>
          <td>${status}</td>
        </tr>`;
      }).join("");
      card.classList.remove("hidden");
      card.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      $("#error-banner").textContent = "对比请求失败：" + e;
      $("#error-banner").classList.remove("hidden");
    } finally {
      state.busy = false;
      if (btn) { btn.disabled = false; $(".run-label", btn).textContent = "对比全部方法"; }
      if (btn2) { btn2.disabled = false; btn2.textContent = "对比全部方法 ↓"; }
    }
  }

  // ------------------------------------------------------------------ benchmark
  async function loadBenchmark() {
    let data;
    try {
      data = await fetch("/api/benchmark").then((r) => r.json());
    } catch (e) {
      $("#bench-note").textContent = "尚未生成实验结果，请先运行 scripts/run_experiments.py";
      return;
    }
    const test = data.test;
    if (!test) {
      $("#bench-note").textContent = "尚未生成实验结果，请先运行 scripts/run_experiments.py";
      return;
    }
    const order = (state.meta && state.meta.methods ? state.meta.methods.map((m) => m.id) : Object.keys(test)).filter((m) => test[m]);
    // 表格
    const tbody = $("#bench-table tbody");
    tbody.innerHTML = order
      .map((m) => {
        const cur = test[m];
        const bh = cur.by_hop || {};
        const cell = (h) => {
          const x = bh[h];
          return x ? `<b>${fixed(x.hit1, 2)}</b> <span class="muted">/ ${fixed(x.f1, 2)}</span>` : "—";
        };
        return `<tr class="${m === "star" ? "me" : ""}"><td>${esc(cur.label || m)}</td><td>${cell("1")}</td><td>${cell("2")}</td><td>${cell("3")}</td><td>${fixed((cur.by_hop.all || {}).f1, 3)}</td><td>${fixed((cur.by_hop.all || {}).avg_nodes, 0)}</td></tr>`;
      })
      .join("");

    // 横向条形
    const sorted = order.slice().sort((a, b) => ((test[b].by_hop.all || {}).hit1 || 0) - ((test[a].by_hop.all || {}).hit1 || 0));
    $("#bench-bars").innerHTML = sorted
      .map((m) => {
        const x = test[m].by_hop.all || {};
        return `<div class="bbar ${m === "star" ? "me" : ""}"><span class="label" title="${esc(test[m].label)}">${esc(test[m].label)}</span><span class="track"><span class="fill" style="display:block;width:${Math.max(2, (x.hit1 || 0) * 100).toFixed(1)}%"></span></span><span class="nums">H@1 ${fixed(x.hit1, 3)} · F1 ${fixed(x.f1, 3)}</span></div>`;
      })
      .join("");
    $("#bench-note").textContent = `测试集：${(test.star && test.star.by_hop.all ? test.star.by_hop.all.n_answerable : 450)} 道可答题；无答案压力集：${data.unanswerable && data.unanswerable.star ? data.unanswerable.star.by_hop.all.n_unanswerable : 120} 道。数值为真实运行结果，统计检验与泛化验证如下。`;
    const bs = $("#bench-stats");
    if (bs) {
      const cards = [];
      const sig = data.significance && data.significance.comparisons && data.significance.comparisons.astar_llm;
      if (sig) cards.push(["vs A*-LLM（最强单方法）", `ΔHits@1 ${sig.delta_hit1 >= 0 ? "+" : ""}${sig.delta_hit1.toFixed(3)}`,
        `95% CI [${sig.ci95_hit1[0].toFixed(3)}, ${sig.ci95_hit1[1].toFixed(3)}] · McNemar p=${sig.mcnemar_p < 1e-4 ? sig.mcnemar_p.toExponential(1) : sig.mcnemar_p.toFixed(3)}`]);
      const s2 = data.second_sample && data.second_sample.star && data.second_sample.star.by_hop && data.second_sample.star.by_hop.all;
      if (s2) cards.push(["独立重复采样（新种子 450 题）", `Hits@1 ${(s2.hit1 * 100).toFixed(1)}% · F1 ${(s2.f1 * 100).toFixed(1)}%`, "沿用同一校准器与实现 · 方法与排序结论一致"]);
      const bl = data.blind && data.blind.blind_star && data.blind.blind_star.all;
      if (bl) cards.push(["模板盲化（剔除 337 个评测模板）", `Hits@1 ${(bl.hit1 * 100).toFixed(1)}% · F1 ${(bl.f1 * 100).toFixed(1)}%`, `仅剩 ${data.blind.memory_blind} 个他模板 · 最近邻均值 sim ${(data.blind.mean_top_sim_blind || 0).toFixed(2)}`]);
      bs.innerHTML = cards.map(([t, v, d]) => `<div class="bstat"><div class="k">${esc(t)}</div><div class="v">${esc(v)}</div><div class="d">${esc(d)}</div></div>`).join("");
    }

    // 校准
    const cal = data.calibration;
    const grid = $("#calib-grid");
    if (cal && cal.methods) {
      const s = cal.methods.star || cal.methods.star_nocal || {};
      const base = cal.methods.star_nocal || {};
      const items = [
        ["ECE ↓", s.ece, "期望校准误差（越低越好）"],
        ["Brier ↓", s.brier, "概率预测均方误差"],
        ["AURC ↓", s.aurc, "风险—覆盖率曲线下面积"],
        ["选择性准确率", s.sel_acc_80, "80% 覆盖率下的准确率"],
        ["无答案拒答率", s.abstain_unans, "120 道无答案题上的拒答比例"],
        ["可答题覆盖率", s.coverage, "未拒答的可答题比例"],
      ];
      grid.innerHTML = items
        .map(([k, v, d]) => `<div class="calib-item"><div class="k">${k}</div><div class="v">${v == null ? "—" : (k.includes("准确率") || k.includes("率") || k.includes("覆盖") ? pct(v) : fixed(v, 3))}</div><div class="d">${d}</div></div>`)
        .join("");
      if (base && base.ece != null) {
        grid.innerHTML += `<div class="calib-item" style="grid-column:span 2"><div class="k">校准前后对比（完整 STAR-KG vs 去校准）</div><div class="d">ECE：${fixed(base.ece, 3)} → ${fixed(s.ece, 3)}；Brier：${fixed(base.brier, 3)} → ${fixed(s.brier, 3)}；AURC：${fixed(base.aurc, 3)} → ${fixed(s.aurc, 3)}</div></div>`;
      }
    } else {
      grid.innerHTML = `<div class="empty-hint">校准评估结果尚未生成</div>`;
    }

    // 鲁棒性
    const rob = data.robustness;
    const rc = $("#robust-chart");
    if (rob && rob.series && rob.series.length) {
      const levels = rob.levels || [];
      const colors = ["#22d3ee", "#a78bfa", "#fbbf24", "#f472b6", "#34d399", "#94a3b8"];
      const W = 420, H = 130, pad = 26;
      const x = (i) => pad + (i / Math.max(1, levels.length - 1)) * (W - pad * 2);
      const y = (v) => H - pad - v * (H - pad * 2);
      let svg = `<line x1="${pad}" y1="${H - pad}" x2="${W - pad}" y2="${H - pad}" stroke="rgba(148,163,184,.25)"/><line x1="${pad}" y1="${pad}" x2="${pad}" y2="${H - pad}" stroke="rgba(148,163,184,.25)"/>`;
      levels.forEach((lv, i) => {
        svg += `<text x="${x(i)}" y="${H - 8}" text-anchor="middle" font-size="10" fill="#64748b">${Math.round(lv * 100)}%</text>`;
      });
      [0, 0.5, 1].forEach((t) => {
        svg += `<text x="${pad - 6}" y="${y(t) + 3}" text-anchor="end" font-size="10" fill="#64748b">${t.toFixed(1)}</text>`;
      });
      // 结果 JSON 的键为 "0.0"/"0.2"/…（toFixed(1)），必须与 levels 的数值逐一对应，不能直接用 String(0)="0" 取值
      const valOf = (se, lv) => {
        const raw = se.values[Number(lv).toFixed(1)] ?? se.values[String(lv)] ?? se.values[lv];
        return raw == null ? 0 : Number(raw);
      };
      const colorOf = (se, si) => (se.method === "star" ? "#34d399" : colors[si % colors.length]);
      rob.series.forEach((se, si) => {
        const pts = levels.map((lv, i) => `${x(i).toFixed(1)},${y(valOf(se, lv)).toFixed(1)}`).join(" ");
        const col = colorOf(se, si), sw = se.method === "star" ? 3.4 : 2.2;
        svg += `<polyline points="${pts}" fill="none" stroke="${col}" stroke-width="${sw}" stroke-linejoin="round" stroke-linecap="round"/>`;
        levels.forEach((lv, i) => {
          svg += `<circle cx="${x(i).toFixed(1)}" cy="${y(valOf(se, lv)).toFixed(1)}" r="${se.method === "star" ? 3.6 : 3}" fill="${col}"/>`;
        });
      });
      rc.innerHTML = `<div class="robust-line"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${svg}</svg></div>` +
        rob.series.map((se, si) => `<span style="display:inline-flex;align-items:center;gap:5px;margin-right:12px;font-size:.72rem;color:${se.method === "star" ? "#a7f3d0" : "#94a3b8"}"><i style="display:inline-block;width:9px;height:9px;border-radius:50%;background:${colorOf(se, si)}"></i>${esc(se.name)}</span>`).join("");
    } else {
      rc.innerHTML = `<div class="empty-hint">鲁棒性实验结果尚未生成</div>`;
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
