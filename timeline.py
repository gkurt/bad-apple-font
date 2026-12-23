"""Timed lyrics (LRC) -> one frame number per typed letter, plus a reference
model of what the font is supposed to do (the tests compare the font to it)."""
import re
import unicodedata
from bisect import bisect_right

STAMP = re.compile(r"[\[<](\d+):(\d+(?:\.\d+)?)[\]>]")


def letters(text):
    """Lowercase a-z only; accents and macrons are stripped."""
    text = unicodedata.normalize("NFKD", text).lower()
    return "".join(c for c in text if "a" <= c <= "z")


def parse_lrc(text, max_char=0.4):
    """Return [[(letter, seconds), ...] per line].

    Letters are spread evenly between a stamp and the next one. Both [mm:ss.xx]
    line stamps and inline <mm:ss.xx> word stamps count. A stamp with no text
    marks where the previous phrase ends. max_char caps the time per letter so
    a phrase does not stretch across an instrumental break.
    """
    segments = []  # (seconds, letters, line index)
    for n, line in enumerate(text.lstrip("\ufeff").splitlines()):
        marks = list(STAMP.finditer(line))
        for m, following in zip(marks, marks[1:] + [None]):
            chunk = line[m.end() : following.start() if following else None]
            segments.append((int(m[1]) * 60 + float(m[2]), letters(chunk), n))
    segments.sort(key=lambda s: s[0])
    lines = {}
    for i, (start, chars, n) in enumerate(segments):
        if not chars:
            continue
        step = max_char
        if i + 1 < len(segments):
            step = min(step, (segments[i + 1][0] - start) / len(chars))
        lines.setdefault(n, []).extend((c, start + k * step) for k, c in enumerate(chars))
    return sorted(lines.values(), key=lambda line: line[0][1])


def autoplay(text, timeline):
    """The keys that play the whole video in time: one per frame, either the
    lyric letter due on that frame or a dot. Spaces and punctuation ride along."""
    lines = [(STAMP.search(line), STAMP.sub("", line)) for line in text.splitlines()]
    lines = sorted(((int(m[1]) * 60 + float(m[2]), line) for m, line in lines
                    if m and letters(line)), key=lambda item: item[0])
    keys, frame, i = [], 0, 0
    for c in " ".join(line for _, line in lines):
        if letters(c):
            if i == len(timeline.chars) or letters(c) != timeline.chars[i]:
                raise ValueError("lyric lines overlap, so there is no single order to type them")
            keys.append("." * (timeline.frames[i] - frame) + c)
            frame, i = timeline.frames[i] + 1, i + 1
        elif c not in ".\u2026":
            keys.append(c)
    return "".join(keys) + "." * (timeline.frame_count - frame)


class Timeline:
    def __init__(self, lines, fps, frame_count, window=2, prefix=12):
        self.frame_count, self.window = frame_count, window
        self.chars, self.frames = [], []
        starts = []
        for line in lines:
            starts.append(len(self.chars))
            for c, t in line:
                previous = self.frames[-1] if self.frames else -1
                self.chars.append(c)
                self.frames.append(max(round(t * fps), previous + 1))
        if self.frames and self.frames[-1] >= frame_count:
            raise ValueError(
                f"lyrics run to frame {self.frames[-1]} but the video has {frame_count}"
            )
        # Opening letters of each line -> frame, so a new line of text (which a
        # font sees with no memory of the line before) starts in the right place.
        self.prefixes = {}
        for start, line in zip(starts, lines):
            word = "".join(c for c, _ in line)[:prefix]
            for n in range(1, len(word) + 1):
                self.prefixes.setdefault(word[:n], self.frames[start])

    def transitions(self):
        """Yield (letters passed so far, typed letter, resulting frame)."""
        for i in range(len(self.chars)):
            seen = set()
            for j in range(i, min(i + self.window, len(self.chars))):
                if self.chars[j] not in seen:
                    seen.add(self.chars[j])
                    yield i, self.chars[j], self.frames[j]

    def play(self, text):
        """Reference model: the frame shown after typing text, or None."""
        table = {(i, c): f for i, c, f in self.transitions()}
        keys = [k for k in unicodedata.normalize("NFKD", text).lower()
                if k == "." or "a" <= k <= "z"]
        state = None
        for n, key in enumerate(keys):
            if key == ".":
                state = 0 if state is None else min(state + 1, self.frame_count - 1)
            elif state is not None:
                state = table.get((bisect_right(self.frames, state), key), state)
            else:
                rest = "".join(keys[n:])
                for size in range(min(len(rest), 64), 0, -1):
                    if rest[:size] in self.prefixes:
                        state = self.prefixes[rest[:size]]
                        break
        return state
