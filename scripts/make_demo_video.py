# -*- coding: utf-8 -*-
"""由系统运行截图生成 1 分钟以内的演示视频 docs/demo.mp4（1280x720, 10fps）。

需要：pip install pillow imageio-ffmpeg
截图来源：Edge 无头浏览器访问 http://127.0.0.1:8000 的真实页面（shot_final.png）。
"""
from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOT = os.path.join(ROOT, "docs", "demo_shot_full.png")
OUT = os.path.join(ROOT, "docs", "demo.mp4")
W, H = 1280, 720
FPS = 10

FONT_CN = r"C:\Windows\Fonts\msyh.ttc"
FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"


def font(size, bold=False):
    try:
        return ImageFont.truetype(FONT_BOLD if bold else FONT_CN, size)
    except Exception:
        return ImageFont.load_default()


def lerp(a, b, t):
    return a + (b - a) * t


def ease(t):
    return t * t * (3 - 2 * t)


def title_card(t):
    """t in [0,1]"""
    img = Image.new("RGB", (W, H), (7, 11, 20))
    d = ImageDraw.Draw(img, "RGBA")
    # 渐变光晕
    for y in range(0, H, 4):
        for x in range(0, W, 4):
            pass
    # 用简单径向色块近似背景光晕
    import math

    px = img.load()
    for yy in range(0, H, 2):
        for xx in range(0, W, 2):
            dx1, dy1 = (xx - 220) / 520, (yy - 120) / 420
            dx2, dy2 = (xx - 1050) / 560, (yy - 320) / 460
            g1 = max(0.0, 1 - (dx1 * dx1 + dy1 * dy1)) * 0.55
            g2 = max(0.0, 1 - (dx2 * dx2 + dy2 * dy2)) * 0.5
            r = int(7 + 20 * g1 + 55 * g2)
            g = int(11 + 110 * g1 + 40 * g2)
            b = int(20 + 120 * g1 + 130 * g2)
            for dy in range(2):
                for dx in range(2):
                    if yy + dy < H and xx + dx < W:
                        px[xx + dx, yy + dy] = (min(r, 30), min(g, 80), min(b, 140))
    d = ImageDraw.Draw(img, "RGBA")
    # 网格线
    for gx in range(0, W, 56):
        d.line([(gx, 0), (gx, H)], fill=(148, 163, 184, 14), width=1)
    for gy in range(0, H, 56):
        d.line([(0, gy), (W, gy)], fill=(148, 163, 184, 14), width=1)
    alpha = int(255 * min(1.0, t * 2.5))
    d.text((90, 190), "STAR-KG", font=font(92, True), fill=(103, 232, 249, alpha))
    d.text((94, 306), "知识图谱多跳推理系统 · 项目运行演示", font=font(40, True), fill=(232, 238, 248, alpha))
    d.text((94, 380), "搜索 Search  ·  进化 evoluTion  ·  检索 Retrieval  ·  校准 cAlibration", font=font(24), fill=(147, 164, 189, alpha))
    d.text((94, 470), "融合 A*/MCTS 启发式搜索、遗传算法与大模型语义引导", font=font(26), fill=(203, 213, 225, alpha))
    d.text((94, 520), "对比式检索增强  ·  8 维特征逻辑回归校准  ·  低置信拒答", font=font(26), fill=(203, 213, 225, alpha))
    d.text((94, 630), "2026 秋《人工智能》选修课  ·  黄检法 202425220106  ·  指导教师：王美华 副教授", font=font(20), fill=(100, 116, 139, alpha))
    d.text((W - 300, 630), "github.com/riverandstar/STAR-KG", font=font(20), fill=(103, 232, 249, alpha))
    return img


def caption_bar(img, idx, total, title, desc):
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    # 底部渐变遮罩
    for y in range(H - 150, H):
        a = int(210 * ((y - (H - 150)) / 150) ** 0.8)
        d.line([(0, y), (W, y)], fill=(4, 8, 16, a))
    # 顶部进度条
    d.rectangle([0, 0, W, 4], fill=(15, 23, 42, 220))
    d.rectangle([0, 0, int(W * (idx + 0.5) / total), 4], fill=(34, 211, 238, 255))
    d.text((36, H - 96), title, font=font(30, True), fill=(255, 255, 255, 255))
    d.text((36, H - 52), desc, font=font(20), fill=(203, 213, 225, 230))
    d.text((W - 250, H - 52), f"{idx + 1} / {total}  ·  STAR-KG", font=font(18), fill=(148, 163, 184, 230))
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def slide_frame(src, crop_y, t, zoom_in=True):
    """从整页截图中截取 810 高窗口并做缓慢推拉。"""
    base = src.crop((0, crop_y, 1440, crop_y + 810)).resize((W, H), Image.LANCZOS)
    z = 1.0 + 0.045 * ease(t if zoom_in else 1 - t)
    cw, ch = int(W / z), int(H / z)
    # 聚焦中心随 t 轻微移动
    cx = int(W / 2 + 30 * (t - 0.5) * (1 if zoom_in else -1))
    cy = int(H / 2 + 12 * (t - 0.5))
    x0 = max(0, min(W - cw, cx - cw // 2))
    y0 = max(0, min(H - ch, cy - ch // 2))
    return base.crop((x0, y0, x0 + cw, y0 + ch)).resize((W, H), Image.LANCZOS)


def main():
    import imageio_ffmpeg

    shot = os.path.join(ROOT, "docs", "figures_work", "demo_full.png")
    if not os.path.exists(shot):
        shot = SHOT
    if not os.path.exists(shot):
        print("missing screenshot:", shot)
        sys.exit(1)
    src = Image.open(shot).convert("RGB")
    if src.size != (1440, 3300):
        src = src.resize((1440, 3300), Image.LANCZOS)

    slides = [
        (0, "01  向系统提问", "自然语言问题 + 自动跳数选择 · 示例与 STAR-KG / Beam / A* / MCTS / GA 方法切换"),
        (255, "02  答案 · 证据 · 推理轨迹", "Top-1 答案与校准置信度环 · 8 维特征条 · 可溯源证据路径 · 语义先验 / GA / MCTS 统计"),
        (950, "03  推理子图与对比检索", "按跳数分层的实体关系子图 · 近邻模板与对比支持度修正先验"),
        (1690, "04  基准实验结果", "450 道可答题 × 11 种方法 · Hits@1 / F1 / Seq-Hit / 节点开销（真实运行结果）"),
        (2230, "05  校准、拒答与鲁棒性", "ECE / Brier / AURC · 选择性准确率 · 无答案拒答率 · 先验噪声鲁棒性"),
    ]
    durations = [3.0] + [8.0] * len(slides)
    fps = FPS
    total_frames = int(sum(durations) * fps)
    print("total frames", total_frames, "duration %.1fs" % sum(durations))

    writer = imageio_ffmpeg.write_frames(OUT, (W, H), fps=fps, codec="libx264", bitrate="1400k", output_params=["-pix_fmt", "yuv420p", "-movflags", "+faststart"])
    writer.send(None)
    frame_idx = 0
    t_title = durations[0]
    n_title = int(t_title * fps)
    for i in range(n_title):
        writer.send(title_card(i / max(1, n_title - 1)).tobytes())
        frame_idx += 1
    for si, (cy, title, desc) in enumerate(slides):
        n = int(durations[si + 1] * fps)
        for i in range(n):
            t = i / max(1, n - 1)
            frame = slide_frame(src, cy, t, zoom_in=(si % 2 == 0))
            if i < 4 and si > 0:
                # 与上一帧做简单淡入
                prev = slide_frame(src, slides[si - 1][0], 1.0, zoom_in=((si - 1) % 2 == 0))
                a = i / 4.0
                frame = Image.blend(prev, frame, a)
            frame = caption_bar(frame, si, len(slides), title, desc)
            writer.send(frame.tobytes())
            frame_idx += 1
    writer.close()
    print("saved", OUT, "size %.1f MB" % (os.path.getsize(OUT) / 1e6))


if __name__ == "__main__":
    main()
