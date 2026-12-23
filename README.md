# Lyric video font

Builds an OpenType font that plays a video while you type its lyrics.
All the logic is in the font; the web page is only a place to type.

## Build

You supply both inputs:

- `input/video.mp4`: high-contrast footage works best
- `input/lyrics.lrc`: romaji with timestamps

```
uv run build.py input/video.mp4 input/lyrics.lrc
```

The lyrics file is optional: without it, letters do nothing and only `.` plays the video.
This needs `ffmpeg` on the PATH and writes `dist/font.ttf`, `dist/font.woff2` and
`dist/font.txt`, the keys for the page's Play button: one per video frame.
Play types only the letters, unless “Smooth video” is ticked, which types the periods too.
To try it, run `python -m http.server 8123 --bind 127.0.0.1` and open
`http://localhost:8123/docs/?font=../dist/font.woff2`.

GitHub Pages serves `docs/`. To publish a build, copy `font.woff2` and `font.txt` there.
A `font.txt` of only periods plays the video without lyrics.

Lyrics format (`uv run demo.py` writes an original example to `input/demo.lrc`):

```
[00:06.00]first phrase
[00:09.00]second <00:10.50>phrase
[00:12.00]
```

`captions.py` converts YouTube captions (json3) to this format; see its `--help`.

Letters are spread evenly between stamps. Inline `<mm:ss.xx>` stamps are optional
and tighten the timing. An empty stamp ends a phrase. No letter takes over 0.4 s.

## Typing

- The next lyric letter jumps to that letter's moment in the video.
- `.` always shows the next frame, so holding it down plays the video.
- Wrong letters, spaces and other punctuation change nothing. Skipping one letter is fine.
- After dots, the font expects the lyric that comes next at that point in the video.
- A new line of text starts fresh and finds its place from its opening letters.
  Repeated lyric lines always resolve to the first one.

## Useful options

`--fps 15` halves the frames, `--tolerance 1` gives smaller, rougher outlines,
`--crop 960:720` cuts black bars off the sides, `--end 218` stops early, `--ink light` draws the light areas instead of the dark ones.

## Tests

`uv run pytest` compares the font, shaped by HarfBuzz, with a reference model.

## Credits

The published font is traced from the Bad Apple!! shadow-art video (Touhou Project fan work).
The song is by ZUN, arranged by Masayoshi Minoshima, with lyrics by Haruka and vocals by nomico.
All rights stay with their owners. The source video is not in this repository.
