"""Build a font that plays a video as its lyrics are typed.

    uv run build.py input/video.mp4 input/lyrics.lrc
"""
import argparse
import string
import subprocess
import unicodedata
from pathlib import Path

import contourpy
import cv2
import numpy as np
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import newTable
from fontTools.ttLib.tables import otTables as ot
from fontTools.otlLib.builder import buildCoverage, buildLookup, buildSingleSubstSubtable

from timeline import Timeline, autoplay, parse_lrc

UPM, DESCENT = 1000, 200
IGNORE_MARKS = 8
SPLIT = 128  # frame number = high * SPLIT + low
CHUNK = 1500  # rules per subtable, keeps 16-bit offsets in range


def read_frames(path, fps, height, crop=None, end=None):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "csv=p=0:s=x", str(path)],
        check=True, capture_output=True, text=True).stdout.split()[0]
    w, h = map(int, probe.split("x")[:2])
    if crop:
        w, h = crop
    width = round(w * height / h)
    cut = f"crop={w}:{h}," if crop else ""
    with subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(path), "-an",
         *(["-t", str(end)] if end else []), "-vf",
         f"fps={fps},{cut}scale={width}:{height}:flags=area", "-pix_fmt", "gray",
         "-f", "rawvideo", "-"], stdout=subprocess.PIPE) as process:
        while len(data := process.stdout.read(width * height)) == width * height:
            yield np.frombuffer(data, np.uint8).reshape(height, width)
    if process.returncode:
        raise SystemExit("ffmpeg could not read the video")


def trace(frame, ink, tolerance, min_area):
    """Vectorise the ink of a grayscale frame into a TrueType glyph."""
    height, width = frame.shape
    level = frame.astype(np.float32)
    level = 255 - level if ink == "dark" else level
    # Repeat the edge pixels before closing the shape, so ink that reaches the
    # border is clipped exactly on it instead of stopping just short.
    level = np.pad(np.pad(cv2.GaussianBlur(level, (3, 3), 0), 1, "edge"), 1)
    pen = TTGlyphPen(None)
    scale = UPM / height
    for line in contourpy.contour_generator(z=level).lines(127.5):
        line = line.astype(np.float32)
        if cv2.contourArea(line) < min_area:
            continue
        points = cv2.approxPolyDP(line, tolerance, True)[:, 0]
        x = np.clip(points[:, 0] - 1.5, 0, width) * scale
        y = UPM - DESCENT - np.clip(points[:, 1] - 1.5, 0, height) * scale
        points = list(dict.fromkeys(zip(np.rint(x).astype(int).tolist(),
                                        np.rint(y).astype(int).tolist())))
        if len(points) < 3:
            continue
        pen.moveTo(points[0])
        for p in points[1:]:
            pen.lineTo(p)
        pen.closePath()
    return pen.glyph()


def frame_name(n):
    return f"f{n:05d}"


class Substitutions:
    """The GSUB table: a state machine whose state is the last frame glyph."""

    def __init__(self, timeline, order):
        self.t, self.order = timeline, order
        self.gid = {name: i for i, name in enumerate(order)}
        self.lookups = []

    def add(self, subtables, flags=0):
        self.lookups.append(buildLookup(subtables, flags))
        return len(self.lookups) - 1

    def coverage(self, glyphs):
        return buildCoverage(set(glyphs), self.gid)

    def single(self, mapping):
        return self.add([buildSingleSubstSubtable(mapping)])

    def jump(self, frame):
        """Records that turn any key into a frame glyph. Going through a
        'high' glyph needs ~2*sqrt(n) lookups instead of one per frame."""
        records = []
        for lookup in (self.high[frame // SPLIT], self.low[frame % SPLIT]):
            record = ot.SubstLookupRecord()
            record.SequenceIndex, record.LookupListIndex = 0, lookup
            records.append(record)
        return records

    def records(self, lookup):
        record = ot.SubstLookupRecord()
        record.SequenceIndex, record.LookupListIndex = 0, lookup
        return [record]

    def by_coverage(self, before, key, after, records):
        s = ot.ChainContextSubst()
        s.Format = 3
        s.BacktrackCoverage = [self.coverage(g) for g in before]
        s.InputCoverage = [self.coverage(key)]
        s.LookAheadCoverage = [self.coverage(g) for g in after]
        s.BacktrackGlyphCount, s.InputGlyphCount, s.LookAheadGlyphCount = (
            len(before), 1, len(after))
        s.SubstLookupRecord, s.SubstCount = records, len(records)
        return s

    def dot_rules(self):
        """frame n followed by '.' -> frame n+1. Rules are searched one by one, so
        first pick the block of frames, then the frame within it."""
        last = self.t.frame_count - 1
        for first in range(0, last + 1, SPLIT):
            block = range(first, min(first + SPLIT, last + 1))
            rules = []
            for n in block:
                r = ot.ChainSubRule()
                r.Backtrack, r.Input, r.LookAhead = [frame_name(n)], [], []
                r.SubstLookupRecord = self.jump(min(n + 1, last))
                rules.append(r)
            rule_set = ot.ChainSubRuleSet()
            rule_set.ChainSubRule = rules
            s = ot.ChainContextSubst()
            s.Format = 1
            s.Coverage = self.coverage(["period"])
            s.ChainSubRuleSet = [rule_set]
            yield self.by_coverage([[frame_name(n) for n in block]], ["period"], [],
                                   self.records(self.add([s], IGNORE_MARKS)))

    def letter_rules(self):
        """A frame between lyric letters i-1 and i, then letter i -> its frame.
        Backtrack class = i + 1, input class = the letter."""
        marks = self.t.frames + [self.t.frame_count]
        classes, start = {}, 0
        for i, end in enumerate(marks):
            classes.update((frame_name(n), i + 1) for n in range(start, end))
            start = end
        rules = list(self.t.transitions())
        for first in range(0, len(rules), CHUNK):
            sets = [None] * 27
            for i, c, frame in rules[first : first + CHUNK]:
                k = ord(c) - 96
                if sets[k] is None:
                    sets[k] = ot.ChainSubClassSet()
                    sets[k].ChainSubClassRule = []
                r = ot.ChainSubClassRule()
                r.Backtrack, r.Input, r.LookAhead = [i + 1], [], []
                r.SubstLookupRecord = self.jump(frame)
                sets[k].ChainSubClassRule.append(r)
            s = ot.ChainContextSubst()
            s.Format = 2
            s.Coverage = self.coverage(c for _, c, _ in rules[first : first + CHUNK])
            s.BacktrackClassDef, s.InputClassDef, s.LookAheadClassDef = (
                ot.BacktrackClassDef(), ot.InputClassDef(), ot.LookAheadClassDef())
            s.BacktrackClassDef.classDefs = classes
            s.InputClassDef.classDefs = {c: ord(c) - 96 for c in string.ascii_lowercase}
            s.LookAheadClassDef.classDefs = {}
            s.ChainSubClassSet = sets
            yield s

    def build(self):
        count, abc = self.t.frame_count, string.ascii_lowercase
        frames = [frame_name(n) for n in range(count)]
        keys = [*abc, "period"]
        highs = -(-count // SPLIT)
        self.high = [self.single({k: f"high{h}" for k in keys}) for h in range(highs)]
        self.low = [
            self.single({f"high{h}": frame_name(h * SPLIT + low)
                         for h in range(highs) if h * SPLIT + low < count})
            for low in range(min(SPLIT, count))]
        hide = self.single({g: "skip" for g in [*frames, *abc]})
        spaces = self.single({"space": "skip"})

        # Order matters: the first subtable that matches wins.
        machine = [*self.dot_rules(), self.by_coverage([], ["period"], [], self.jump(0)),
                   *self.letter_rules(),
                   self.by_coverage([frames], abc, [], self.records(hide))]
        for word, frame in sorted(self.t.prefixes.items(), key=lambda p: -len(p[0])):
            machine.append(self.by_coverage([], [word[0]], [[c] for c in word[1:]],
                                            self.jump(frame)))
        machine.append(self.by_coverage([], abc, [], self.records(hide)))
        run = self.add(machine, IGNORE_MARKS)
        # Only the newest frame stays visible.
        last_only = self.add([self.by_coverage([], frames, [frames], self.records(hide))],
                             IGNORE_MARKS)

        table = ot.GSUB()
        table.Version = 0x00010000
        table.LookupList = ot.LookupList()
        table.LookupList.Lookup = self.lookups
        feature = ot.FeatureRecord()
        feature.FeatureTag, feature.Feature = "ccmp", ot.Feature()
        feature.Feature.FeatureParams = None
        feature.Feature.LookupListIndex = [spaces, run, last_only]
        table.FeatureList = ot.FeatureList()
        table.FeatureList.FeatureRecord = [feature]
        table.ScriptList = ot.ScriptList()
        table.ScriptList.ScriptRecord = []
        for tag in ("DFLT", "latn"):
            record = ot.ScriptRecord()
            record.ScriptTag, record.Script = tag, ot.Script()
            language = ot.DefaultLangSys()
            language.ReqFeatureIndex, language.FeatureIndex = 0xFFFF, [0]
            record.Script.DefaultLangSys, record.Script.LangSysRecord = language, []
            table.ScriptList.ScriptRecord.append(record)
        gsub = newTable("GSUB")
        gsub.table = table
        return gsub


def character_map():
    """Upper case and accented letters act as plain letters; anything else in
    Latin text is silently ignored."""
    cmap = {0x20: "space", 0xA0: "space", 0x2E: "period", 0x2026: "period"}
    for code in [*range(0x21, 0x7F), *range(0xA1, 0x180), *range(0x2010, 0x2028)]:
        base = unicodedata.normalize("NFKD", chr(code))[0].lower()
        cmap.setdefault(code, base if "a" <= base <= "z" else "skip")
    return cmap


def build_font(frames, lines, fps, family, ink="dark", tolerance=0.6, min_area=3, window=2):
    glyphs, aspect = [], None
    for frame in frames:
        aspect = frame.shape[1] / frame.shape[0]
        glyphs.append(trace(frame, ink, tolerance, min_area))
        if len(glyphs) % 500 == 0:
            print(f"  traced {len(glyphs)} frames")
    count = len(glyphs)
    if not count:
        raise SystemExit("no frames in the video")
    timeline = Timeline(lines, fps, count, window)
    names = [frame_name(n) for n in range(count)]
    helpers = [*string.ascii_lowercase, "period", "space", "skip",
               *(f"high{h}" for h in range(-(-count // SPLIT)))]
    order = [".notdef", *helpers, *names]
    if len(order) > 65535:
        raise SystemExit(f"{count} frames will not fit in one font; lower --fps")
    empty = TTGlyphPen(None).glyph()
    fb = FontBuilder(UPM, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(character_map())
    fb.setupGlyf({g: empty for g in [".notdef", *helpers]} | dict(zip(names, glyphs)))
    width = round(UPM * aspect)
    glyf = fb.font["glyf"]
    metrics = {g: (0, 0) for g in [".notdef", *helpers]}
    metrics |= {g: (width, getattr(glyf[g], "xMin", 0)) for g in names}
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=UPM - DESCENT, descent=-DESCENT)
    fb.setupOS2(version=4, sTypoAscender=UPM - DESCENT, sTypoDescender=-DESCENT, sTypoLineGap=0,
                usWinAscent=UPM - DESCENT, usWinDescent=DESCENT, fsSelection=0x40 | 0x80)
    fb.setupNameTable({"familyName": family, "styleName": "Regular",
                       "uniqueFontIdentifier": f"{family} Regular", "fullName": family,
                       "psName": family.replace(" ", "") + "-Regular", "version": "Version 1.0"})
    fb.setupPost(keepGlyphNames=False)
    gdef = newTable("GDEF")
    gdef.table = ot.GDEF()
    gdef.table.Version = 0x00010000
    gdef.table.GlyphClassDef = ot.GlyphClassDef()
    gdef.table.GlyphClassDef.classDefs = {g: 1 for g in order[1:]} | {"skip": 3}
    fb.font["GDEF"] = gdef
    fb.font["GSUB"] = Substitutions(timeline, order).build()
    return fb.font, timeline


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("video", type=Path)
    p.add_argument("lyrics", type=Path, nargs="?",
                   help="timed romaji lyrics, .lrc; without them only '.' plays the video")
    p.add_argument("-o", "--output", type=Path, default=Path("dist/font.ttf"))
    p.add_argument("--family", default="Lyric Video")
    p.add_argument("--fps", type=float, default=30)
    p.add_argument("--height", type=int, default=360, help="tracing resolution")
    p.add_argument("--crop", type=lambda s: tuple(map(int, s.split(":"))), metavar="W:H",
                   help="keep only the centre of the picture, to cut off black bars")
    p.add_argument("--end", type=float, help="stop at this second of the video")
    p.add_argument("--tolerance", type=float, default=0.6, help="outline simplification, px")
    p.add_argument("--ink", choices=["dark", "light"], default="dark",
                   help="which part of the picture takes the text colour")
    a = p.parse_args()
    text = a.lyrics.read_text(encoding="utf-8") if a.lyrics else ""
    lines = parse_lrc(text)
    if a.lyrics and not lines:
        raise SystemExit("no [mm:ss.xx] timed lines in the lyrics file")
    font, timeline = build_font(read_frames(a.video, a.fps, a.height, a.crop, a.end), lines,
                                a.fps, a.family, a.ink, a.tolerance)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    font.save(a.output)
    size = a.output.stat().st_size
    font.flavor = "woff2"
    font.save(a.output.with_suffix(".woff2"))
    a.output.with_suffix(".txt").write_text(autoplay(text, timeline), encoding="utf-8", newline="\n")
    print(f"{a.output}: {timeline.frame_count} frames, {len(timeline.chars)} lyric letters, "
          f"{size / 1e6:.1f} MB (woff2 {a.output.with_suffix('.woff2').stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
