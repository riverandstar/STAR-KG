# -*- coding: utf-8 -*-
"""为 docs/demo.mp4 合成中文旁白并混音（需要联网调用 edge-tts，已带旁白的成片随仓库提供）。

流程：edge-tts 生成 6 段旁白 mp3 → ffmpeg 解码为 wav → 按时间轴拼成 43s 旁白轨 →
与无声视频混流为 docs/demo.mp4（H.264 + AAC）。
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
NARR = os.path.join(DOCS, "narration")
VIDEO = os.path.join(DOCS, "demo.mp4")
VOICE = "zh-CN-YunxiNeural"
TOTAL = 43.0

# (起始秒, 语速, 文本)
SEGMENTS = [
    (0.15, "+10%", "STAR-KG，项目运行演示。"),
    (3.25, "+8%", "第一步，输入自然语言问题，系统自动判断跳数，也可以切换不同的推理方法。"),
    (11.15, "+18%", "第二步，系统给出答案、校准置信度和证据路径，并展示语义先验、遗传进化与树搜索统计。"),
    (19.15, "+14%", "第三步，推理子图按跳数分层展示实体关系，右侧是对比检索到的历史模板与证据。"),
    (27.20, "+8%", "第四步，在 MetaQA 四百五十道测试题上，STAR-KG 的集合级 F1 为所有方法最高。"),
    (35.05, "+28%", "最后，校准把期望校准误差从零点三七一降到零点零八，且可低置信拒答，噪声先验下仍保持鲁棒。"),
]


def ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def synth():
    import edge_tts

    os.makedirs(NARR, exist_ok=True)
    for i, (_st, rate, text) in enumerate(SEGMENTS):
        await edge_tts.Communicate(text, VOICE, rate=rate).save(os.path.join(NARR, f"seg{i}.mp3"))


def main():
    asyncio.run(synth())
    ff = ffmpeg()
    sr = 44100
    buf = [0] * int(TOTAL * sr)
    for i, (st, _rate, _text) in enumerate(SEGMENTS):
        mp3 = os.path.join(NARR, f"seg{i}.mp3")
        wav = os.path.join(NARR, f"seg{i}.wav")
        run([ff, "-y", "-i", mp3, "-ac", "1", "-ar", str(sr), wav])
        with wave.open(wav, "rb") as w:
            frames = w.readframes(w.getnframes())
            import array

            data = array.array("h")
            data.frombytes(frames)
        off = int(st * sr)
        dur = len(data) / sr
        print(f"seg{i}: start {st:.2f}s dur {dur:.2f}s end {st+dur:.2f}s")
        for j, v in enumerate(data):
            k = off + j
            if k >= len(buf):
                break
            buf[k] = max(-32768, min(32767, buf[k] + v))
    mixed = os.path.join(NARR, "narration.wav")
    with wave.open(mixed, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        import array

        w.writeframes(array.array("h", buf).tobytes())
    out = os.path.join(DOCS, "demo_voiced.mp4")
    run([ff, "-y", "-i", VIDEO, "-i", mixed, "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", out])
    print("saved", out, "%.1f MB" % (os.path.getsize(out) / 1e6))


if __name__ == "__main__":
    main()
