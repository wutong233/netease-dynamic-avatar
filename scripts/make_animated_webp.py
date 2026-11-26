#!/usr/bin/env python3
"""GIF / 动图 -> 动画 WebP，专为网易云音乐动态头像准备。

用法:
    python make_animated_webp.py input.gif output.webp [--size 240] [--quality 75]
                                                      [--speed 1.0] [--no-square]
                                                      [--max-frames N] [--max-kb 4800]
                                                      [--no-keyframe]

依赖: Pillow (需带 webp 支持)
    python -m pip install --no-user --target ./pylibs pillow
    export PYTHONPATH=./pylibs

为什么默认强制「全关键帧 + 无 alpha」:
    libwebp 的 WebPAnimEncoder 默认会把每帧裁成「相对上一帧发生变化的区域」，
    存成部分更新帧（ANMF 矩形小于画布），靠 alpha 混合叠在保留的画布上。
    浏览器播放原图没问题，但网易云对 ?param=60y60 这类小尺寸做服务端二次缩放时
    合成不了这些矩形——把每条横条单独缩放再贴回，结果就是头像块状上下抽搐。
    传原图正常、只有小圆形头像抽搐，就是这个症状。
    用 kmin=kmax=1 强制每帧完整关键帧即可根治。详见 references/partial-frames.md。

退出码:
    0  成功且结构校验通过（全画布帧、无 alpha）
    1  参数/输入错误
    2  输出不是合法动画 WebP，或结构不干净（存在部分更新帧）
    3  体积超限
"""

import argparse
import os
import struct
import sys
from collections import Counter

try:
    from PIL import Image
except ImportError:
    sys.stderr.write("缺少 Pillow。安装: python -m pip install --no-user --target ./pylibs pillow\n")
    sys.exit(1)


def load_frames(path):
    """返回 (size, frames[RGBA], durations[], has_alpha)"""
    im = Image.open(path)
    n = getattr(im, "n_frames", 1)
    frames, durations = [], []
    has_alpha = False
    for i in range(n):
        im.seek(i)
        f = im.convert("RGBA")
        if f.getchannel("A").getextrema()[0] < 255:
            has_alpha = True
        frames.append(f)
        durations.append(im.info.get("duration", 100) or 100)
    return im.size, frames, durations, has_alpha


def to_square(frame, size):
    w, h = frame.size
    s = min(w, h)
    left = (w - s) // 2
    top = (h - s) // 2
    return frame.crop((left, top, left + s, top + s)).resize((size, size), Image.LANCZOS)


def scale_durations(durations, speed):
    """按倍速缩放每帧时延。用累计取整，保证总时长 = round(原总时长 / speed),
    避免每帧独立四舍五入累积出来的偏差（1.5x 会自然得到 33/34ms 交替）。"""
    if speed <= 0:
        raise ValueError("speed 必须 > 0")
    out, cum, prev = [], 0.0, 0
    for d in durations:
        cum += d / speed
        cur = int(round(cum))
        out.append(max(1, cur - prev))
        prev = cur
    return out


def normalize_frame_flags(path):
    """把每帧 ANMF 的 blend/dispose 标志字节归零（alpha-blend + dispose-none）。

    全画布不透明帧在语义上等价，但能消除 dispose-to-background 在实现不完整的
    渲染器上的边角情况。改的是 1 字节/帧，不重新编码，像素不变。
    """
    data = bytearray(open(path, "rb").read())
    i = 12
    n = 0
    while i + 8 <= len(data):
        cid = bytes(data[i:i + 4])
        size = struct.unpack("<I", bytes(data[i + 4:i + 8]))[0]
        if cid == b"ANMF" and i + 8 + 16 <= len(data):
            off = i + 8 + 15
            if data[off] != 0:
                data[off] = 0
                n += 1
        i += 8 + size + (size & 1)
    if n:
        open(path, "wb").write(bytes(data))
    return n


def analyze(path):
    """解析 VP8X / ANMF，返回结构信息。这是判断「小头像会不会抽搐」的唯一可靠依据。"""
    data = open(path, "rb").read()
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not a RIFF/WEBP file, head=%r" % data[:12])

    i = 12
    canvas = None
    alpha = None
    rects = []
    durations = []
    while i + 8 <= len(data):
        cid = data[i:i + 4]
        size = struct.unpack("<I", data[i + 4:i + 8])[0]
        pay = data[i + 8:i + 8 + size]
        if cid == b"VP8X" and len(pay) >= 10:
            alpha = (pay[0] >> 4) & 1
            canvas = (
                1 + (pay[4] | pay[5] << 8 | pay[6] << 16),
                1 + (pay[7] | pay[8] << 8 | pay[9] << 16),
            )
        elif cid == b"ANMF" and len(pay) >= 16:
            x = (pay[0] | pay[1] << 8 | pay[2] << 16) * 2
            y = (pay[3] | pay[4] << 8 | pay[5] << 16) * 2
            w = 1 + (pay[6] | pay[7] << 8 | pay[8] << 16)
            h = 1 + (pay[9] | pay[10] << 8 | pay[11] << 16)
            rects.append((x, y, w, h))
            durations.append(pay[12] | pay[13] << 8 | pay[14] << 16)
        i += 8 + size + (size & 1)

    full = sum(1 for r in rects if canvas and r == (0, 0, canvas[0], canvas[1]))
    return {
        "frames": len(rects),
        "canvas": canvas,
        "alpha": alpha,
        "full_frames": full,
        "partial_frames": len(rects) - full,
        "rect_kinds": len(set(rects)),
        "durations": durations,
        "bytes": len(data),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--size", type=int, default=240, help="输出边长(正方形)，默认 240")
    ap.add_argument("--quality", type=int, default=75, help="WebP 质量，默认 75")
    ap.add_argument("--method", type=int, default=4, help="压缩方法 0-6，默认 4")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="播放倍速，1.5 表示快 1.5 倍（缩放帧时延，不抽帧）")
    ap.add_argument("--no-square", action="store_true", help="不做居中正方形裁切")
    ap.add_argument("--max-frames", type=int, default=0, help="抽帧上限，0 表示不抽帧")
    ap.add_argument("--max-kb", type=int, default=4800, help="体积上限 KB，默认 4800(<5MB)")
    ap.add_argument("--no-keyframe", action="store_true",
                    help="保留 libwebp 的部分更新帧优化：体积小 30%%~40%%，"
                         "但小尺寸缩放会抽搐，仅在你确认不用小头像时使用")
    args = ap.parse_args()

    if not os.path.exists(args.src):
        sys.stderr.write("源文件不存在: %s\n" % args.src)
        return 1

    size, frames, durations, has_alpha = load_frames(args.src)
    print("源图: %s  尺寸=%dx%d  帧数=%d  单帧=%sms  总时长=%sms  透明=%s"
          % (args.src, size[0], size[1], len(frames), durations[0],
             sum(durations), "有" if has_alpha else "无"))

    if args.max_frames and len(frames) > args.max_frames:
        step = max(1, len(frames) // args.max_frames)
        keep = list(range(0, len(frames), step))[:args.max_frames]
        frames = [frames[i] for i in keep]
        durations = [durations[i] * step for i in keep]
        print("抽帧后: %d 帧（注意：帧数降到个位数会明显顿，见 references/partial-frames.md）"
              % len(frames))

    # 默认输出无 alpha 的 RGB：alpha 会让部分解码器走混合路径，小尺寸更容易出问题
    if has_alpha:
        out_frames = frames
        print("提示: 源图带透明，输出保留 alpha（动图头像建议用不透明底图）")
    else:
        out_frames = [f.convert("RGB") for f in frames]

    if args.no_square:
        scaled = []
        for f in out_frames:
            w, h = f.size
            s = args.size / max(w, h)
            scaled.append(f.resize((max(1, int(w * s)), max(1, int(h * s))), Image.LANCZOS))
        out_frames = scaled
    else:
        out_frames = [to_square(f, args.size) for f in out_frames]

    durations = scale_durations(durations, args.speed)
    if args.speed != 1.0:
        print("倍速: %.3fx -> 每帧 %s ms，总时长 %sms"
              % (args.speed, "%d~%d" % (min(durations), max(durations)), sum(durations)))

    save_kw = dict(save_all=True, append_images=out_frames[1:], duration=durations,
                   loop=0, quality=args.quality, method=args.method, alpha_quality=100)
    if not args.no_keyframe:
        try:
            save_kw.update(kmin=1, kmax=1)  # 每帧强制完整关键帧
        except TypeError:
            pass

    try:
        out_frames[0].save(args.dst, "WEBP", **save_kw)
    except TypeError as e:
        if "kmin" in str(e):
            sys.stderr.write("当前 Pillow 不支持 kmin/kmax，无法保证全关键帧，请升级 Pillow\n")
            return 1
        raise

    kb = os.path.getsize(args.dst) / 1024.0
    n_flags = normalize_frame_flags(args.dst)
    info = analyze(args.dst)
    durs = Counter(info["durations"])
    print("输出: %s  %.1f KB" % (args.dst, kb))
    print("标志: %d 帧 blend/dispose 归零" % n_flags)
    print("结构: 帧=%d 画布=%s 全画布帧=%d 部分帧=%d 矩形种类=%d alpha=%s 时延=%s"
          % (info["frames"], info["canvas"], info["full_frames"], info["partial_frames"],
             info["rect_kinds"], info["alpha"], dict(durs)))

    if info["frames"] <= 1:
        sys.stderr.write("输出不是动画 WebP。源文件可能只有 1 帧。\n")
        return 2

    if info["partial_frames"] > 0:
        sys.stderr.write(
            "结构不干净：%d/%d 帧是部分更新帧（矩形小于画布）。\n"
            "这种文件在原图尺寸下正常，但网易云给 ?param=60y60 做二次缩放时会变成块状抽搐。\n"
            "去掉 --no-keyframe 重跑即可（脚本默认就强制全关键帧）。\n"
            % (info["partial_frames"], info["frames"]))
        return 2

    if kb > args.max_kb:
        sys.stderr.write("体积超限 %.1f KB > %d KB，请降 --size / --quality / 加 --max-frames\n"
                         % (kb, args.max_kb))
        return 3

    print("OK: 全画布帧 + %salpha，可直接用于网易云动态头像"
          % ("带" if info["alpha"] else "无"))
    return 0


if __name__ == "__main__":
    sys.exit(main())