"""Lay the voiceover on the rough cut, block by block.

The voiceover is one 117.9 s take and the video lasts 174 s, so the take is cut
at its pauses and every block starts at its moment of `guion.md`. Writes
`locucion-174s.m4a` (the voice alone, on the video timeline) and
`montaje-v2.mp4` (the video of `montaje-v1.mp4` with that voice).

Usage (needs ffmpeg on PATH):
    python poc/dev3pack/video/mezclar_voz.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
VOICE = HERE / "higgsfield" / "locucion-v2.mp3"
VIDEO = HERE / "montaje-v1.mp4"
TOTAL = 174

# (start in the take, end in the take, start on the video timeline), seconds.
# The cuts sit in the pauses found with ffmpeg's silencedetect.
BLOCKS = [
    (0.00, 16.97, 0.2),  # the problem
    (17.17, 23.57, 20.4),  # "Harness changes that..."
    (23.77, 36.18, 29.0),  # step 1: the buyer writes facts; "two SOL"
    (36.40, 49.40, 46.3),  # step 2: the agent prepares the environment
    (49.55, 57.85, 66.3),  # step 3: the bounty opens
    (57.96, 70.87, 80.5),  # step 4: candidate and verdict; gates run at 1:25
    (71.07, 80.02, 102.5),  # step 5: "that verdict is false", the input
    (80.13, 88.55, 115.0),  # the program runs it; the rule breaks
    (88.69, 93.67, 126.2),  # the bond goes to the challenger at 2:06
    (93.80, 97.80, 136.5),  # step 6: a correct candidate
    (97.90, 103.81, 142.0),  # the same input; the rule holds
    (103.90, 106.58, 151.5),  # the program pays the author at 2:34
    (106.73, 110.29, 159.5),  # closing
    (110.46, 115.12, 164.5),
    (115.26, 117.92, 169.8),
]


def voice_filter() -> str:
    """The filter graph that cuts the take and places every block."""
    chains = []
    for i, (start, end, at) in enumerate(BLOCKS):
        length = end - start
        chains.append(
            f"[0:a]atrim={start}:{end},asetpts=PTS-STARTPTS,"
            f"afade=t=in:d=0.04,afade=t=out:st={length - 0.08:.2f}:d=0.08,"
            f"adelay={round(at * 1000)}:all=1[b{i}]"
        )
    inputs = "".join(f"[b{i}]" for i in range(len(BLOCKS)))
    mix = f"{inputs}amix=inputs={len(BLOCKS)}:normalize=0,apad,atrim=duration={TOTAL}[voice]"
    return ";".join([*chains, mix])


def main() -> int:
    track = HERE / "locucion-174s.m4a"
    cut = ["ffmpeg", "-y", "-v", "error", "-i", str(VOICE), "-filter_complex", voice_filter()]
    cut += ["-map", "[voice]", "-c:a", "aac", "-b:a", "192k", str(track)]
    subprocess.run(cut, check=True)

    out = HERE / "montaje-v2.mp4"
    mux = ["ffmpeg", "-y", "-v", "error", "-i", str(VIDEO), "-i", str(track)]
    mux += ["-map", "0:v", "-map", "1:a", "-c", "copy", "-movflags", "+faststart", str(out)]
    subprocess.run(mux, check=True)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
