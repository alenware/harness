"""Build the rough cut of the video with its captions burnt in.

Reads the clips and key images in `higgsfield/`, lays them on the 2:54
timeline of `guion.md`, writes the captions to `rotulos.ass` and renders
`montaje-v1.mp4` (1920x1080, 25 fps, no audio), with the terminals of
`terminales.py` drawn on shots 6 to 11. The voiceover is added later.

Usage (needs ffmpeg on PATH):
    python poc/dev3pack/video/montar.py [--tmp DIR] [--no-captions]
"""

from __future__ import annotations

import argparse
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import terminales

HERE = Path(__file__).resolve().parent
SRC = HERE / "higgsfield"
FPS = 25
CLIP_SECONDS = 5.2

# ASS colors are &HBBGGRR.
LIGHT = "&HF7FAFB&"
MINT = "&HA4E34B&"
RED = "&H4D5AFF&"
HIDDEN = r"{\alpha&HFF&}"
SHOWN = r"{\alpha&H00&}"


@dataclass(frozen=True)
class Shot:
    """One stretch of the timeline. `hold` freezes the first frame of a clip."""

    source: str
    seconds: float
    hold: float = 0.0
    stretch: bool = False


SHOTS = [
    Shot("plano-01-clip.mp4", 5),
    Shot("plano-02-clip.mp4", 5),
    Shot("plano-03-clip.mp4", 5),
    Shot("plano-04-clip.mp4", 6, stretch=True),
    Shot("plano-05-prueba-v2.mp4", 6, stretch=True),
    Shot("plano-06-clave.png", 19),
    Shot("plano-07-clave.png", 20),
    Shot("plano-08-clip.mp4", 14),  # the vault closes as the bounty opens
    Shot("plano-09-clip.mp4", 22, hold=8),  # the laws light up as the proofs check, 1:30
    # A still: the clip shows a bond flying to a challenger, which LawBounties has not.
    Shot("plano-10-clave.png", 34),
    Shot("plano-11-clip.mp4", 23, hold=17),  # the vault opens as the author is paid, 2:33
    Shot("plano-12-clip.mp4", 5),
    Shot("plano-13-clip.mp4", 6, stretch=True),
    Shot("plano-14-clave.png", 4),
]

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Banner,{font},60,&H00F7FAFB,&H00F7FAFB,&H0016110E,&HA016110E,1,0,0,0,100,100,2,0,1,4,3,2,120,120,84,1
Style: Title,{font},150,&H00F7FAFB,&H00F7FAFB,&H0016110E,&HA016110E,1,0,0,0,100,100,14,0,1,4,3,8,120,120,90,1
Style: Tag,{font},30,&H00A4E34B,&H00A4E34B,&H0016110E,&HA016110E,1,0,0,0,100,100,5,0,1,3,2,7,84,84,64,1
Style: Counter,Consolas,54,&H00F7FAFB,&H00F7FAFB,&H0016110E,&HA016110E,1,0,0,0,100,100,1,0,1,4,3,9,84,84,64,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def stamp(seconds: float) -> str:
    """Format seconds as an ASS time, h:mm:ss.cc."""
    cs = round(seconds * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def mark(text: str, color: str = MINT) -> str:
    """Turn `{word}` into that word in the highlight color."""
    tag = "{" + chr(92) + "c"  # ASS color override, written without a literal backslash
    return re.sub(
        "[{]([^{}]*)[}]",
        lambda m: f"{tag}{color}}}{m.group(1)}{tag}{LIGHT}}}",
        text,
    )


def event(start: float, end: float, style: str, text: str, fade: tuple[int, int]) -> str:
    """One ASS dialogue line with a fade in and out (milliseconds)."""
    body = rf"{{\fad({fade[0]},{fade[1]})\blur0.6}}{text}"
    return f"Dialogue: 0,{stamp(start)},{stamp(end)},{style},,0,0,0,,{body}"


def banner(start: float, end: float, text: str, color: str = MINT, size: int = 0) -> str:
    """A caption at the bottom of the frame."""
    prefix = rf"{{\fs{size}}}" if size else ""
    pop = r"{\fscx82\fscy82\t(0,220,\fscx104\fscy104)\t(220,340,\fscx100\fscy100)}"
    return event(start, end, "Banner", pop + prefix + mark(text, color), (150, 400))


def reveal(times: list[float], end: float, parts: list[str], size: int = 0) -> list[str]:
    """Show `parts` one after another without the line moving.

    Every event holds the whole line; the parts that are not due yet are
    transparent, so the layout stays the same from the first word on.
    """
    lines = []
    for i, start in enumerate(times):
        stop = times[i + 1] if i + 1 < len(times) else end
        text = "".join(
            (SHOWN if j <= i else HIDDEN) + mark(part) for j, part in enumerate(parts)
        )
        prefix = rf"{{\fs{size}}}" if size else ""
        fade = (400 if i == 0 else 0, 400 if stop == end else 0)
        lines.append(event(start, stop, "Banner", prefix + text, fade))
    return lines


def captions() -> list[str]:
    """Every caption of the video, as ASS dialogue lines."""
    three = ["FROZEN {LAWS}", "  ·  PROVEN {CODE}", "  ·  PAID ON {SOLANA}"]
    title = r"{\fs120}LAWBOUNTIES"
    lines = [
        banner(0.4, 4.8, "AI WRITES MORE CODE THAN ANYONE CAN {REVIEW}."),
        *reveal([5.3, 6.6, 7.9], 9.8, ["PAYMENTS", "  ·  INFRASTRUCTURE", "  ·  {ROBOTS}"]),
        banner(10.3, 14.8, "WHO CHECKED IT? {NO RECORD.}"),
        banner(15.3, 20.8, "TODAY YOU PAY ON SOMEONE'S {WORD}."),
        event(21.3, 26.8, "Title", title, (500, 400)),
        *reveal([22.4, 23.7, 25.0], 26.8, three, size=46),
        event(92.0, 101.8, "Counter", mark("{11/11} PROOFS"), (300, 300)),
        banner(107.0, 113.0, "NO PROOF, {NO PAYMENT}."),
        banner(130.6, 135.6, "{320} BYTES, {ONE} SIGNATURE."),
        banner(143.0, 148.0, "WRONG CODE, AUTHOR OR PROOF: {REJECTED}."),
        event(153.4, 158.8, "Counter", mark("{2 SOL} → AUTHOR"), (300, 300)),
        banner(159.3, 163.8, "TESTS FIND THE BUGS. PROOFS {RELEASE} THE PAYMENT."),
        banner(164.3, 169.8, "".join(three), size=46),
        event(170.2, 174.0, "Title", title, (500, 0)),
        banner(170.8, 174.0, "PAY FOR CODE THAT {PROVES} IT OBEYS.", size=46),
    ]
    tags = [
        (0, 21, "THE PROBLEM"),
        (27, 46, "STEP 1/6  ·  THE BUYER FREEZES THE LAWS"),
        (46, 66, "STEP 2/6  ·  AN AGENT CODES UNDER HARNESS"),
        (66, 80, "STEP 3/6  ·  THE BOUNTY LOCKS"),
        (80, 102, "STEP 4/6  ·  CODE PLUS PROOF"),
        (102, 136, "STEP 5/6  ·  BAD CODE CAN'T BE PROVEN"),
        (136, 159, "STEP 6/6  ·  THE ESCROW PAYS"),
        (159, 170, "LAWBOUNTIES"),
    ]
    lines += [event(a + 0.3, b - 0.2, "Tag", text, (300, 300)) for a, b, text in tags]
    return lines


def shot_command(shot: Shot, out: Path) -> list[str]:
    """The ffmpeg command that renders one shot at its timeline length."""
    path = SRC / shot.source
    frames = round(shot.seconds * FPS)
    if path.suffix == ".png":
        # Slow push-in on a still; upscaled first so the zoom does not jitter.
        chain = (
            "scale=3840:2160:force_original_aspect_ratio=increase,crop=3840:2160,"
            f"zoompan=z='1+0.06*on/{frames}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":s=1920x1080:fps={FPS}"
        )
        source = ["-loop", "1", "-framerate", str(FPS), "-i", str(path)]
    else:
        steps = []
        if shot.stretch:
            steps.append(f"setpts=PTS*{shot.seconds / CLIP_SECONDS:.5f}")
        steps.append(f"fps={FPS}")
        if shot.hold:
            steps.append(f"tpad=start_mode=clone:start_duration={shot.hold}")
        steps.append(f"tpad=stop_mode=clone:stop_duration={shot.seconds}")
        chain = ",".join(steps)
        source = ["-i", str(path)]
        # A slow push-in, so no generated clip sits still either.
        chain += (
            ",scale=2880:1620:flags=lanczos,"
            f"zoompan=z='1+0.07*on/{frames}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":s=1920x1080:fps={FPS}"
        )
    chain += f",trim=duration={shot.seconds},setpts=PTS-STARTPTS,format=yuv420p"
    encode = ["-an", "-r", str(FPS), "-c:v", "libx264", "-crf", "16", "-preset", "fast"]
    encode += ["-frames:v", str(frames)]
    return ["ffmpeg", "-y", "-v", "error", *source, "-vf", chain, *encode, str(out)]


def scene_source(shot: Shot) -> tuple[list[str], str]:
    """The ffmpeg input and timing chain of a shot that gets a terminal overlay."""
    path = SRC / shot.source
    if path.suffix == ".png":
        return ["-loop", "1", "-framerate", str(FPS), "-i", str(path)], f"fps={FPS}"
    steps = [f"fps={FPS}"]
    if shot.hold:
        steps.append(f"tpad=start_mode=clone:start_duration={shot.hold}")
    steps.append(f"tpad=stop_mode=clone:stop_duration={shot.seconds}")
    steps.append(f"trim=duration={shot.seconds},setpts=PTS-STARTPTS")
    return ["-i", str(path)], ",".join(steps)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tmp", type=Path, help="folder for the intermediate files")
    parser.add_argument("--font", default="Space Grotesk", help="caption font, installed")
    parser.add_argument("--no-captions", action="store_true", help="render without text")
    args = parser.parse_args(argv)

    tmp = args.tmp or Path(tempfile.mkdtemp(prefix="montaje-"))
    tmp.mkdir(parents=True, exist_ok=True)
    parts = []
    for i, shot in enumerate(SHOTS, start=1):
        part = tmp / f"part-{i:02d}.mp4"
        if i in terminales.SCENES:
            inputs, chain = scene_source(shot)
            terminales.render_scene(i, inputs, chain, shot.seconds, part)
        else:
            subprocess.run(shot_command(shot, part), check=True)
        parts.append(part)
    listing = tmp / "parts.txt"
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")

    ass = HERE / "rotulos.ass"
    text = ASS_HEADER.format(font=args.font) + "\n".join(captions()) + "\n"
    ass.write_text(text, encoding="utf-8")

    total = sum(shot.seconds for shot in SHOTS)
    filters = [f"fade=t=out:st={total - 1}:d=1"]
    if not args.no_captions:
        filters.insert(0, f"subtitles={ass.name}")  # relative: run from HERE
    out = HERE / ("montaje-sin-texto.mp4" if args.no_captions else "montaje-v1.mp4")
    final = ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing)]
    final += ["-vf", ",".join(filters), "-an", "-c:v", "libx264", "-crf", "17"]
    final += ["-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out.name]
    subprocess.run(final, check=True, cwd=HERE)
    print(f"{out}  ({total:.0f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
