"""Convert styled YouTube captions (json3) to timed lyrics (LRC).

    uv run captions.py input/captions.en.json3 input/lyrics.lrc --position 2 --start 29

Animated captions repeat a line many times with different styling. Consecutive
events with the same letters become one line, stamped with its start and end.
"""
import argparse
import json
from pathlib import Path

from timeline import letters


def convert(captions, position=None, start=0.0):
    lines = []  # [start ms, end ms, text]
    for event in sorted(captions["events"], key=lambda e: e.get("tStartMs", 0)):
        text = "".join(s.get("utf8", "") for s in event.get("segs", []))
        text = " ".join("".join(c for c in text if c == " " or c.isprintable()).split())
        begin = event.get("tStartMs", 0)
        if (not letters(text) or begin < start * 1000
                or position is not None and event.get("wpWinPosId") != position):
            continue
        end = begin + event.get("dDurationMs", 0)
        if lines and letters(lines[-1][2]) == letters(text) and begin <= lines[-1][1] + 50:
            lines[-1][1] = max(lines[-1][1], end)
        else:
            lines.append([begin, end, text])
    out = []
    for begin, end, text in lines:
        out += [f"{stamp(begin)}{text}", stamp(end)]
    return "\n".join(out) + "\n", len(lines)


def stamp(ms):
    return f"[{ms // 60000:02d}:{ms % 60000 / 1000:06.3f}]"


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("captions", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--position", type=int, help="only captions at this window position id")
    p.add_argument("--start", type=float, default=0, help="skip captions before this second")
    a = p.parse_args()
    text, count = convert(json.loads(a.captions.read_text(encoding="utf-8")), a.position, a.start)
    if not count:
        raise SystemExit("no matching captions")
    a.output.write_text(text, encoding="utf-8", newline="\n")
    print(f"{a.output}: {count} lines")


if __name__ == "__main__":
    main()
