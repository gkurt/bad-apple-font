"""Shape text with HarfBuzz and compare the result with the reference model."""
import random
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
import uharfbuzz as hb
from fontTools.ttLib import TTFont

import build
from demo import LRC
from timeline import Timeline, autoplay, parse_lrc

FONT, VIDEO = Path("dist/demo.ttf"), Path("input/demo.mp4")


@pytest.fixture(scope="session")
def font():
    subprocess.run([sys.executable, "demo.py"], check=True)
    subprocess.run([sys.executable, "build.py", str(VIDEO), "input/demo.lrc", "-o", str(FONT)], check=True)
    f = hb.Font(hb.Face(hb.Blob.from_file_path(str(FONT))))
    return f


@pytest.fixture(scope="session")
def timeline():
    return Timeline(parse_lrc(LRC), 30, 600)


def shown(font, text):
    if not text:
        return None
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    frames = [i.codepoint - (font.face.glyph_count - 600) for i, p in
              zip(buf.glyph_infos, buf.glyph_positions) if p.x_advance]
    assert len(frames) <= 1, "more than one frame visible"
    return frames[0] if frames else None


def test_dots_step_one_frame(font):
    assert [shown(font, "." * n) for n in (1, 2, 129, 600, 650)] == [0, 1, 128, 599, 599]


def test_lyrics_hit_their_times(font, timeline):
    typed = "tsuki ga noboru"
    assert shown(font, "t") == 60
    seen = [shown(font, typed[: n + 1]) for n in range(len(typed))]
    assert seen == [timeline.play(typed[: n + 1]) for n in range(len(typed))]
    assert shown(font, typed + "Kaze") == timeline.frames[13 + 3]
    assert shown(font, typed + "..") == shown(font, typed) + 2


def test_fresh_line_resumes(font):
    assert shown(font, "nami ga") > shown(font, "kaze ga") > 0


def test_random_typing_matches_model(font, timeline):
    rng = random.Random(1)
    song = "tsuki ga noboru kaze ga fuku nami ga yureru yoru ga akeru"
    for _ in range(1500):
        text = "".join(
            "." * rng.randint(1, 40) if (r := rng.random()) < 0.08 else
            rng.choice("abkgz ,!X") if r < 0.16 else "" if r < 0.2 else c
            for c in song[rng.choice([0, 0, 16, 29]) : rng.randint(1, len(song))])
        assert shown(font, text) == timeline.play(text), text


def test_autoplay_shows_every_frame_in_order(font, timeline):
    script = autoplay(LRC, timeline)
    keys = [n for n, c in enumerate(script) if c == "." or c.isalpha()]
    assert len(keys) == 600
    assert [shown(font, script[: n + 1]) for n in keys] == list(range(600))
    assert "".join(c for c in script if c.isalpha()) == "".join(timeline.chars)


def rasterize(glyph, glyf, scale=8):
    """Ink coverage per pixel, from the outlines themselves (no hinting)."""
    points, ends, _ = glyph.getCoordinates(glyf)
    winding, start = np.zeros((360 * scale, 480 * scale), int), 0
    for end in ends:
        x, y = np.array(points[start : end + 1], float).T * 0.36 * scale
        y, start = 800 * 0.36 * scale - y, end + 1
        area = np.sum(x * np.roll(y, -1) - y * np.roll(x, -1))
        mask = np.zeros(winding.shape, np.uint8)
        cv2.fillPoly(mask, [np.rint(np.stack([x, y], 1)).astype(np.int32)], 1)
        winding += mask.astype(int) * (1 if area > 0 else -1)
    return (winding != 0).reshape(360, scale, 480, scale).mean((1, 3))


def test_outlines_match_video(font):
    glyphs = TTFont(FONT)
    names = glyphs.getGlyphOrder()[-600:]
    for n, frame in enumerate(build.read_frames(VIDEO, 30, 360)):
        if n % 37:
            continue
        error = np.abs(rasterize(glyphs["glyf"][names[n]], glyphs["glyf"]) - (1 - frame / 255))
        assert error.mean() < 0.01, n
        edges = [error[0], error[-1], error[:, 0], error[:, -1]]
        assert max(e.mean() for e in edges) < 0.1, (n, [e.mean() for e in edges])
