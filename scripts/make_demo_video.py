# -*- coding: utf-8 -*-
"""STAR-KG 真实运行演示视频录制与合成（≤60s，1280x720，H.264 + AAC 中文旁白）。

流程：
  1) Playwright 驱动本机 Edge（headless）访问 http://127.0.0.1:8000/?splash=1，真实执行
     “输入 3 跳问题 → 点击 3 跳 → 开始推理 → 滚动查看结果/子图/基准/校准 → 开源收尾”，
     同时注入可见光标、点击涟漪与底部字幕条，录制成 webm；
  2) 按各阶段实际时间戳用 edge-tts 生成中文旁白（自动调速以适配阶段时长）；
  3) ffmpeg 将 webm 转 H.264，并与旁白轨混流为 docs/demo.mp4。

运行前：先启动服务（python -m star_kg.server）。
用法：python scripts/make_demo_video.py
"""
from __future__ import annotations

import array
import asyncio
import json
import os
import re
import shutil
import subprocess
import time
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
TMP = os.path.join(DOCS, "_demo_tmp")
OUT = os.path.join(DOCS, "demo.mp4")
URL = os.environ.get("STARKG_DEMO_URL", "http://127.0.0.1:8000/?splash=1")
VOICE = "zh-CN-YunxiNeural"
QUESTION = "when did the movies starred by [The Lovely Bones] actors release"

# ---------------------------------------------------------------------------
# 注入页面的样式与脚本：光标、涟漪、字幕条、结尾卡片
# ---------------------------------------------------------------------------
CSS_OVERLAY = """
#__cur{position:fixed;left:0;top:0;width:26px;height:26px;z-index:2147483646;pointer-events:none;opacity:0;transition:opacity .25s;filter:drop-shadow(0 2px 4px rgba(0,0,0,.55));will-change:transform}
#__ripple{position:fixed;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50%;border:2px solid #67e8f9;background:rgba(34,211,238,.18);z-index:2147483645;pointer-events:none;animation:__rip .55s ease-out forwards}
@keyframes __rip{from{transform:scale(.35);opacity:.95}to{transform:scale(1.9);opacity:0}}
#__cap{position:fixed;left:0;right:0;bottom:0;z-index:2147483640;pointer-events:none;opacity:0;transition:opacity .32s;background:linear-gradient(180deg,rgba(4,8,18,0) 0%,rgba(4,8,18,.86) 42%,rgba(4,8,18,.97) 100%);font-family:"Segoe UI","Microsoft YaHei",sans-serif;color:#fff;padding:34px 40px 18px 40px;display:flex;align-items:flex-end;gap:14px;box-sizing:border-box}
#__cap.on{opacity:1}
#__capStep{flex:0 0 auto;font:700 12px Consolas,monospace;letter-spacing:.12em;color:#04121a;background:linear-gradient(135deg,#67e8f9,#a78bfa);padding:4px 10px;border-radius:999px;margin-bottom:3px;white-space:nowrap}
#__capTitle{font-size:20px;font-weight:700;letter-spacing:.02em;margin-bottom:3px;text-shadow:0 2px 8px rgba(0,0,0,.6)}
#__capText{font-size:13.5px;color:#a9b8ce;line-height:1.45;letter-spacing:.01em}
#__capRight{margin-left:auto;font:12px Consolas,monospace;color:#64748b;margin-bottom:4px;white-space:nowrap}
#__outro{position:fixed;inset:0;z-index:2147483641;display:flex;align-items:center;justify-content:center;background:radial-gradient(ellipse at 30% 25%,rgba(34,211,238,.16),transparent 55%),radial-gradient(ellipse at 72% 70%,rgba(139,92,246,.2),transparent 55%),rgba(6,10,19,.975);opacity:0;transition:opacity .55s ease;pointer-events:none;font-family:"Segoe UI","Microsoft YaHei",sans-serif;color:#fff}
#__outro.on{opacity:1}
#__outro .o-in{text-align:center;transform:translateY(10px);transition:transform .6s ease}
#__outro.on .o-in{transform:none}
#__outro h1{font-size:74px;font-weight:800;letter-spacing:.04em;margin:0 0 8px;background:linear-gradient(100deg,#67e8f9,#a78bfa 55%,#f0abfc);-webkit-background-clip:text;background-clip:text;color:transparent}
#__outro .o-sub{font-size:20px;color:#e2e8f0;letter-spacing:.1em;margin-bottom:26px}
#__outro .o-link{display:inline-block;font:600 22px Consolas,monospace;color:#67e8f9;padding:10px 24px;border:1px solid rgba(103,232,249,.4);border-radius:999px;background:rgba(34,211,238,.08)}
#__outro .o-foot{margin-top:26px;font-size:14px;color:#7c8ca5;letter-spacing:.06em}
#__outro .o-tags{margin-top:14px;font-size:13px;color:#94a3b8;letter-spacing:.14em}
"""

JS_OVERLAY = r"""
() => {
  if (window.__demoReady) return;
  window.__demoReady = true;
  const style = document.createElement('style'); style.textContent = __CSS__; document.head.appendChild(style);
  const cur = document.createElement('div'); cur.id='__cur';
  cur.innerHTML = '<svg viewBox="0 0 24 24" width="26" height="26"><path d="M5 2 L5 20.2 L10.3 15.7 L13.6 22.2 L16.4 20.9 L13.1 14.5 L19.6 14.2 Z" fill="#ffffff" stroke="#0b1220" stroke-width="1.5" stroke-linejoin="round"/></svg>';
  document.body.appendChild(cur);
  document.addEventListener('mousemove', e => { cur.style.transform = `translate(${e.clientX-4}px, ${e.clientY-2}px)`; }, true);
  document.addEventListener('mousedown', e => {
    const r=document.createElement('div'); r.id='__ripple'; r.style.left=e.clientX+'px'; r.style.top=e.clientY+'px'; document.body.appendChild(r); setTimeout(()=>r.remove(), 600);
  }, true);
  const cap = document.createElement('div'); cap.id='__cap';
  cap.innerHTML = '<span id="__capStep"></span><div><div id="__capTitle"></div><div id="__capText"></div></div><span id="__capRight">STAR-KG · LIVE DEMO</span>';
  document.body.appendChild(cap);
  window.__cursor = (on) => { cur.style.opacity = on ? '1' : '0'; };
  window.__cap = (step, total, title, text) => {
    cap.classList.add('on');
    document.getElementById('__capStep').textContent = step + ' / ' + total;
    document.getElementById('__capTitle').textContent = title;
    document.getElementById('__capText').textContent = text;
  };
  window.__capOff = () => cap.classList.remove('on');
  window.__smooth = (y, dur) => new Promise(res => {
    const s = window.scrollY, t = Math.max(0, Math.min(y, document.documentElement.scrollHeight - window.innerHeight)), st = performance.now();
    const f = (now) => { const p = Math.min(1, (now - st) / dur); const e = p < .5 ? 4*p*p*p : 1 - Math.pow(-2*p+2, 3)/2; window.scrollTo(0, s + (t - s) * e); if (p < 1) requestAnimationFrame(f); else res(); };
    requestAnimationFrame(f);
  });
  window.__outro = () => {
    if (document.getElementById('__outro')) { document.getElementById('__outro').classList.add('on'); return; }
    const o = document.createElement('div'); o.id = '__outro';
    o.innerHTML = `<div class="o-in"><h1>STAR-KG</h1><div class="o-sub">搜索 · 进化 · 检索 · 校准，协同闭环</div><div class="o-link">github.com/riverandstar/STAR-KG</div><div class="o-tags">SEARCH · EVOLUTION · RETRIEVAL · CALIBRATION</div><div class="o-foot">2026 秋《人工智能》期末课程论文 · 黄检法 202425220106 · 指导教师：王美华 副教授</div></div>`;
    document.body.appendChild(o); requestAnimationFrame(() => o.classList.add('on'));
  };
}
""".replace("__CSS__", json.dumps(CSS_OVERLAY))


def ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------------------
# 录制
# ---------------------------------------------------------------------------
def record():
    from playwright.sync_api import sync_playwright

    if os.path.isdir(TMP):
        shutil.rmtree(TMP, ignore_errors=True)
    os.makedirs(os.path.join(TMP, "rec"), exist_ok=True)
    phases = []
    laps = []

    def lap(name):
        laps.append((name, round(now(), 2)))

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True, args=["--hide-scrollbars", "--disable-gpu", "--force-device-scale-factor=1"])
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 720},
            device_scale_factor=1,
            record_video_dir=os.path.join(TMP, "rec"),
            record_video_size={"width": 1280, "height": 720},
        )
        t0 = time.time()
        page = ctx.new_page()
        page.goto(URL, wait_until="domcontentloaded")
        page.wait_for_timeout(350)
        page.evaluate(JS_OVERLAY)

        def now():
            return round(time.time() - t0, 2)

        lap("ready")

        def move_to(x, y, dur=0.65):
            # 光标用页面内 rAF 动画平滑移动（不走逐帧 CDP），落点再用真实指针同步一次，供 hover/click 使用
            page.evaluate(
                """([x, y, d]) => new Promise((res) => {
                  const cur = document.getElementById('__cur');
                  const sx = window.__mouse ? window.__mouse[0] : 920;
                  const sy = window.__mouse ? window.__mouse[1] : 430;
                  const st = performance.now();
                  const f = (n) => {
                    const p = Math.min(1, (n - st) / (d * 1000));
                    const e = p * p * (3 - 2 * p);
                    cur.style.transform = `translate(${sx + (x - sx) * e - 4}px, ${sy + (y - sy) * e - 2}px)`;
                    if (p < 1) requestAnimationFrame(f); else { window.__mouse = [x, y]; res(); }
                  };
                  requestAnimationFrame(f);
                })""",
                [x, y, dur],
            )
            page.mouse.move(x, y)

        def click_at(x, y, dwell=140):
            move_to(x, y, 0.55)
            page.wait_for_timeout(160)
            page.mouse.down()
            page.wait_for_timeout(70)
            page.mouse.up()
            page.wait_for_timeout(dwell)

        def scroll_to(y, dur=1100):
            # 注意：不 await 页面内的平滑滚动 Promise，否则 evaluate 会阻塞 dur 秒再叠加下方等待
            page.evaluate("([y,d]) => { window.__smooth(y, d); }", [float(y), float(dur)])
            page.wait_for_timeout(dur + 130)

        def mark(name, title, desc, narr):
            phases.append({"name": name, "t": now(), "title": title, "desc": desc, "narr": narr})
            page.evaluate("([s,n,t,d]) => window.__cap(s,n,t,d)", [str(len(phases) - 1), "8", title, desc])

        def top(sel):
            """实时读取元素在文档中的绝对纵坐标（对比卡片展开后各区块位置上移，必须现取现用）。"""
            return page.evaluate(
                "(s) => { const el = document.querySelector(s); return el ? el.getBoundingClientRect().top + window.scrollY : 0; }",
                sel,
            )

        # ---------- 0. 片头（页面自带 splash，约 2.5s 淡出） ----------
        phases.append({"name": "intro", "t": 0.0, "title": "", "desc": "", "narr": "STAR-KG，知识图谱多跳推理系统。"})

        # ---------- 1. 输入问题（等待片头完全淡出后再开始，避免字幕压在片头上） ----------
        page.wait_for_timeout(3250)
        page.evaluate("() => window.__cursor(true)")
        page.wait_for_timeout(300)
        mark("type", "输入问题", "输入一个 3 跳自然语言问题，系统自动识别主题实体并设置跳数",
             "输入一个三跳问题，系统自动识别实体与跳数。")
        ta = page.locator("#question-input").bounding_box()
        click_at(ta["x"] + ta["width"] * 0.35, ta["y"] + ta["height"] * 0.45, 160)
        lap("type:input_click")
        page.keyboard.type(QUESTION, delay=20)
        lap("type:typed")
        page.wait_for_timeout(420)
        box = page.locator('#hop-seg .seg[data-hop="3"]').bounding_box()
        click_at(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, 220)
        lap("type:hop_click")

        # ---------- 2. 开始推理 ----------
        rb = page.locator("#run-btn").bounding_box()
        mark("run", "开始推理", "实体链接 → 语义先验 → 遗传进化 → MCTS/A* 混合搜索 → 特征校准",
             "点击开始推理，搜索随即展开。")
        click_at(rb["x"] + rb["width"] / 2, rb["y"] + rb["height"] / 2, 80)
        lap("run:clicked")
        page.wait_for_selector("#result:not(.hidden)", timeout=30000)
        lap("run:result_shown")
        page.wait_for_timeout(1800)  # 等待自动滚动到结果 + 置信度环动画
        lap("run:settled")

        # ---------- 3. 结果：答案/证据/轨迹 ----------
        page.evaluate("() => window.__capOff()")
        page.wait_for_timeout(240)
        conf_txt = page.locator("#conf-num").inner_text().strip()  # 动态读取页面显示的校准置信度，保证字幕/旁白与画面一致
        top_txt = page.locator("#top-answer").inner_text().strip()
        mark("result", "答案 · 证据 · 推理轨迹", f"Top-1 答案 {top_txt}，校准置信度 {conf_txt}，可溯源证据路径；右侧为语义先验、GA 适应度与 MCTS 统计",
             f"推理完成：首选答案 {top_txt}，校准置信度 {conf_txt}，证据路径逐跳可溯源。")
        scroll_to(max(0.0, top("#result") - 76), 600)
        lap("result:scrolled")
        page.wait_for_timeout(3000)
        lap("result:held")

        # ---------- 4. 一键方法对比（实时运行 11 种方法） ----------
        cb = page.locator("#compare-btn-2").bounding_box()
        click_at(cb["x"] + cb["width"] / 2, cb["y"] + cb["height"] / 2, 80)
        lap("compare:clicked")
        page.wait_for_selector("#compare-card:not(.hidden)", timeout=20000)
        lap("compare:visible")
        page.wait_for_timeout(650)
        # 对比卡片渲染后页面高度增加约 586px：现取坐标，把卡片固定在字幕条上方（标题/表头/11 行全部可见）
        scroll_to(max(0.0, top("#compare-card") - 58), 420)
        page.wait_for_timeout(420)
        mark("compare", "一键方法对比（实时 11 种）", "同一问题并行运行 11 种方法：答案 / 校准置信度 / 耗时 / 节点，高亮 STAR-KG",
             "一键对比十一种方法的答案、置信度与耗时。")
        lap("compare:marked")
        row = page.locator("#compare-body tr.me").bounding_box()
        if row:
            move_to(row["x"] + row["width"] * 0.42, row["y"] + row["height"] * 0.55, 0.75)
        lap("compare:moved")
        page.wait_for_timeout(3900)

        # ---------- 5. 推理子图 + 检索证据 ----------
        mark("graph", "推理子图与对比检索", "按跳数分层的实体关系子图；近邻历史模板与对比支持度修正先验",
             "下方是按跳数分层的推理子图，以及对比检索命中的历史模板与对比支持度证据；金色路径即首选证据链。")
        scroll_to(max(0.0, top(".graph-card") - 74), 1000)
        lap("graph:scrolled")
        page.wait_for_timeout(3000)
        lap("graph:wait1")
        # 光标从子图滑向右侧检索证据，保持画面有轻微运动
        gc = page.locator(".graph-card").bounding_box()
        if gc:
            move_to(gc["x"] + gc["width"] * 0.34, gc["y"] + gc["height"] * 0.42, 0.9)
            lap("graph:move1")
            page.wait_for_timeout(500)
            move_to(gc["x"] + gc["width"] * 0.80, gc["y"] + gc["height"] * 0.50, 0.9)
            lap("graph:move2")
        page.wait_for_timeout(3600)
        lap("graph:held")

        # ---------- 6. 基准实验结果 ----------
        mark("bench", "基准实验结果", "MetaQA 450 道可答题 × 11 种方法：STAR-KG 平均 Hits@1 0.991 / F1 0.982，3 跳 150 题全部答对",
             "在 MetaQA 测试集上，Hits@1 为 0.991，三跳全部答对。")
        scroll_to(max(0.0, top("#benchmark") - 78), 1000)
        lap("bench:scrolled")
        page.wait_for_timeout(6000)
        lap("bench:held")

        # ---------- 7. 校准 / 拒答 / 鲁棒性 ----------
        mark("calib", "校准 · 拒答 · 鲁棒性", "选择性准确率 99.4%，无答案题拒答率 83.3%；先验噪声下仍为全部方法最佳",
             "校准后选择性准确率 99.4%，无答案拒答率 83.3%。")
        scroll_to(max(0.0, top(".bench-grid.two") - 86), 900)
        lap("calib:scrolled")
        page.wait_for_timeout(6000)
        lap("calib:held")

        # ---------- 8. 开源收尾 ----------
        mark("outro", "开源与一键复现", "代码 / 数据 / 论文 / 一键脚本：github.com/riverandstar/STAR-KG",
             "代码、论文与一键脚本已在 GitHub 开源。")
        scroll_to(max(0.0, top("#about") - 80), 900)
        lap("outro:scrolled")
        page.wait_for_timeout(850)
        page.evaluate("() => { window.__capOff(); window.__outro(); }")
        lap("outro:overlay")
        page.wait_for_timeout(4200)
        lap("outro:held")
        t_end = now()
        ctx.close()
        browser.close()

    rec_dir = os.path.join(TMP, "rec")
    webms = [os.path.join(rec_dir, f) for f in os.listdir(rec_dir) if f.endswith(".webm")]
    if not webms:
        raise RuntimeError("no recorded webm found")
    webm = max(webms, key=os.path.getmtime)
    print(json.dumps({"t_end": t_end, "phases": [(p["name"], p["t"]) for p in phases]}, ensure_ascii=False))
    print("LAPS " + " | ".join(f"{n}@{t}" for n, t in laps))
    return {"phases": phases, "t_end": t_end, "webm": webm}


# ---------------------------------------------------------------------------
# 旁白合成与混音
# ---------------------------------------------------------------------------
def wav_duration(path):
    with wave.open(path, "rb") as w:
        return w.getnframes() / w.getframerate()


async def _synth(text, rate, mp3_path):
    import edge_tts

    await edge_tts.Communicate(text, VOICE, rate=f"+{rate}%").save(mp3_path)


def synth_fit(text, max_dur, base_rate, idx, ff):
    mp3 = os.path.join(TMP, f"n{idx}.mp3")
    wav = os.path.join(TMP, f"n{idx}.wav")
    rate = base_rate
    dur = 0.0
    import time as _time

    for _ in range(7):
        # 语音服务偶发断连（close code 1006）：重试几次，仍失败则换备用中文音色
        ok = False
        for attempt in range(4):
            try:
                asyncio.run(_synth(text, rate, mp3))
                ok = True
                break
            except Exception as e:  # noqa: BLE001
                print(f"  tts retry {attempt+1} (rate +{rate}%): {type(e).__name__}", flush=True)
                _time.sleep(1.5)
        if not ok:
            raise RuntimeError("edge-tts failed after retries")
        run([ff, "-y", "-i", mp3, "-ac", "1", "-ar", "44100", wav])
        dur = wav_duration(wav)
        if dur <= max_dur:
            return wav, dur, rate
        rate += 10
    return wav, dur, rate


def build_audio(meta, total_dur, trim=0.0):
    ff = ffmpeg()
    phases = meta["phases"]
    sr = 44100
    total = int((total_dur + 0.3) * sr)
    buf = [0.0] * total
    info = []
    t_end = meta["t_end"] - trim
    for i, ph in enumerate(phases):
        pt = max(0.0, ph["t"] - trim)
        nxt = (phases[i + 1]["t"] - trim) if i + 1 < len(phases) else t_end
        gap = max(1.2, nxt - pt)
        start = 0.18 if i == 0 else pt + 0.12
        max_dur = (gap - 0.15) if i == 0 else (gap - 0.12)
        wav, dur, rate = synth_fit(ph["narr"], max_dur, 6 if i == 0 else 8, i, ff)
        with wave.open(wav, "rb") as w:
            data = array.array("h")
            data.frombytes(w.readframes(w.getnframes()))
        off = int(start * sr)
        for j, v in enumerate(data):
            k = off + j
            if k >= total:
                break
            buf[k] += float(v)
        info.append({"name": ph["name"], "start": round(start, 2), "dur": round(dur, 2), "rate": rate, "gap": round(gap, 2)})
    mx = max(1.0, max(abs(x) for x in buf))
    scale = 0.92 * 32767 / mx if mx > 32767 else 1.0
    out = array.array("h", [int(max(-32768, min(32767, x * scale))) for x in buf])
    path = os.path.join(TMP, "narration.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(out.tobytes())
    for x in info:
        print(f"  narr {x['name']:7s} start={x['start']:5.2f}s dur={x['dur']:4.2f}s gap={x['gap']:4.2f}s rate=+{x['rate']}%")
    return path


def mux(webm, wav, total_dur, out, trim=0.0):
    ff = ffmpeg()
    # 音频统一到约 -16 LUFS（手机/投影播放时人声清晰不偏小），真峰值 -1.5dB 限幅
    run([
        ff, "-y", "-ss", f"{trim:.3f}", "-i", webm, "-i", wav,
        "-filter_complex", "[0:v]fps=25,scale=1280:720[v];[1:a]aresample=44100,loudnorm=I=-16:TP=-1.5:LRA=9,aresample=44100[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "1",
        "-t", f"{total_dur:.2f}", "-movflags", "+faststart", out,
    ])


def probe_duration(path):
    ff = ffmpeg()
    p = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", p.stderr or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def main():
    meta = record()
    rec_dur = probe_duration(meta["webm"])
    trim = 1.00  # 去掉浏览器导航与片头淡入阶段（约 0.55s 淡入 + 内部动画），首帧即为完整不透明的品牌片头
    total = min(59.0, max(rec_dur - trim, meta["t_end"] - trim))
    print(f"recorded duration {rec_dur:.2f}s, timeline end {meta['t_end']:.2f}s, trim {trim:.2f}s, using {total:.2f}s")
    wav = build_audio(meta, total, trim=trim)
    mux(meta["webm"], wav, total, OUT, trim=trim)
    print("saved", OUT, "%.2f MB" % (os.path.getsize(OUT) / 1e6), "duration %.2fs" % probe_duration(OUT))
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
