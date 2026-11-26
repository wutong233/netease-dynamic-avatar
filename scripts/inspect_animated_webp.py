#!/usr/bin/env python3
"""检查动画 WebP 的结构：帧数、画布、是否全画布帧、是否带 alpha、每帧时延。

用途：网易云动态头像「小圆形头像抽搐」的定位工具。
      ANMF 帧数正确不代表没问题——部分更新帧会让小尺寸缩放炸掉。

用法:
    python inspect_animated_webp.py avatar.webp [more.webp ...]

退出码:
    0  结构干净（全部全画布帧，无 alpha）
    2  存在部分更新帧
    3  不是动画 WebP
    4  带 alpha 通道（不致命，但不透明底图更稳）
"""

import struct
import sys
from collections import Counter


def analyze(path):
    data = open(path, "rb").read()
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not RIFF/WEBP, head=%r" % data[:12])

    i = 12
    canvas = alpha = None
    rects, durations = [], []
    flags = []
    while i + 8 <= len(data):
        cid = data[i:i + 4]
        size = struct.unpack("<I", data[i + 4:i + 8])[0]
        pay = data[i + 8:i + 8 + size]
        if cid == b"VP8X" and len(pay) >= 10:
            alpha = (pay[0] >> 4) & 1
            canvas = (1 + (pay[4] | pay[5] << 8 | pay[6] << 16),
                      1 + (pay[7] | pay[8] << 8 | pay[9] << 16))
        elif cid == b"ANMF" and len(pay) >= 16:
            rects.append(((pay[0] | pay[1] << 8 | pay[2] << 16) * 2,
                          (pay[3] | pay[4] << 8 | pay[5] << 16) * 2,
                          1 + (pay[6] | pay[7] << 8 | pay[8] << 16),
                          1 + (pay[9] | pay[10] << 8 | pay[11] << 16)))
            durations.append(pay[12] | pay[13] << 8 | pay[14] << 16)
            flags.append(pay[15])
        i += 8 + size + (size & 1)

    full = sum(1 for r in rects if canvas and r == (0, 0, canvas[0], canvas[1]))
    return {
        "path": path,
        "bytes": len(data),
        "frames": len(rects),
        "canvas": canvas,
        "alpha": alpha,
        "full_frames": full,
        "partial_frames": len(rects) - full,
        "rects": Counter(rects),
        "durations": Counter(durations),
        "total_ms": sum(durations),
        "blend": Counter(f & 1 for f in flags),
        "dispose": Counter((f >> 1) & 1 for f in flags),
    }


def main(argv):
    if len(argv) < 2:
        sys.stderr.write(__doc__)
        return 1

    worst = 0
    for p in argv[1:]:
        try:
            r = analyze(p)
        except Exception as e:
            print("%s\n  读取失败: %s" % (p, e))
            worst = max(worst, 3)
            continue

        if r["frames"] <= 1:
            hint = "非动画（0/1 帧）"
            worst = max(worst, 3)
        elif r["partial_frames"]:
            hint = "有部分更新帧 -> 小尺寸缩放会抽搐"
            worst = max(worst, 2)
        elif r["alpha"]:
            hint = "全画布但带 alpha（不致命，建议输出不透明）"
            worst = max(worst, 4)
        else:
            hint = "干净"

        print("%s  %.1f KB  [%s]" % (p, r["bytes"] / 1024.0, hint))
        print("  帧数=%d 画布=%s 全画布=%d 部分帧=%d"
              % (r["frames"], r["canvas"], r["full_frames"], r["partial_frames"]))
        print("  alpha=%s 时延=%s 总=%dms  blend=%s dispose=%s"
              % (r["alpha"], dict(r["durations"]), r["total_ms"],
                 dict(r["blend"]), dict(r["dispose"])))
        if r["partial_frames"]:
            kinds = r["rects"].most_common(4)
            print("  矩形样例=%s" % (kinds,))
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv))