"""Make an original stand-in clip and lyric file, for testing without the real ones."""
import math
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

W, H, FPS = 480, 360, 30
LRC = """[00:02.00]tsuki ga noboru
[00:05.00]
[00:06.00]kaze ga fuku
[00:09.00]nami ga <00:10.50>yureru
[00:12.00]
[00:14.00]yoru ga akeru
[00:17.00]
"""


def draw(t):
    img = np.full((H, W), 255, np.uint8)
    cv2.circle(img, (int(60 + 18 * t), int(300 - 210 * math.sin(math.pi * min(t / 20, 1)))), 42, 0, -1, cv2.LINE_AA)
    cv2.circle(img, (int(78 + 18 * t), int(290 - 210 * math.sin(math.pi * min(t / 20, 1)))), 34, 255, -1, cv2.LINE_AA)
    x = np.arange(0, W + 8, 8)
    y = 290 + 14 * np.sin(x / 35 + 2.4 * t) + 6 * np.sin(x / 13 - 3 * t)
    cv2.fillPoly(img, [np.int32([*zip(x, y), (W, H), (0, H)])], 0, cv2.LINE_AA)
    sway = 18 * math.sin(1.7 * t)
    for k in range(7):
        a = -math.pi / 2 + (k - 3) * 0.42
        tip = (int(370 + sway + 105 * math.cos(a)), int(180 + 95 * math.sin(a)))
        cv2.line(img, (370, 300), (int(370 + sway / 2), 190), 0, 12, cv2.LINE_AA)
        cv2.line(img, (int(370 + sway / 2), 190), tip, 0, 6, cv2.LINE_AA)
        cv2.circle(img, tip, 13, 0, -1, cv2.LINE_AA)
    return 255 - img if 9 <= t < 14 else img


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 20
    out = Path("input")
    out.mkdir(exist_ok=True)
    (out / "demo.lrc").write_text(LRC, encoding="utf-8")
    with subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}",
                           "-r", str(FPS), "-i", "-", "-pix_fmt", "yuv420p", str(out / "demo.mp4")],
                          stdin=subprocess.PIPE) as p:
        for n in range(int(seconds * FPS)):
            p.stdin.write(draw(n / FPS).tobytes())
        p.stdin.close()


if __name__ == "__main__":
    main()
