"""Make the upload version of the LawBounties cut while there is no new voiceover.

Takes `montaje-v1.mp4` (built by `montar.py`), burns the voiceover text of
`guion.md` in as subtitles, lays `higgsfield/musica-v1.mp3` under it and writes
`lawbounties-youtube.mp4`. Also writes `lawbounties.srt`, to upload to YouTube
as captions once the real voice is in.

Usage (needs ffmpeg on PATH):
    python poc/dev3pack/video/final_youtube.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
VIDEO = HERE / "montaje-v1.mp4"
MUSIC = HERE / "higgsfield" / "musica-v1.mp3"
OUT = HERE / "lawbounties-youtube.mp4"
TOTAL = 174.0
MUSIC_DB = -14  # no voice on top, so louder than under the voiceover

# (start second, line): the timed voiceover of guion.md.
CUES = [
    (0.0, "AI agents now write more code than anyone can review."),
    (5.0, "Companies ship it anyway: into payments, infrastructure, even robots."),
    (10.0, "And when it breaks, there's no clear record of who checked it, or how."),
    (15.5, "Today you pay for code on someone's word: whoever ran the tests says it passed."),
    (21.0, "LawBounties changes that. Buyers freeze laws, authors prove their code obeys them, and Solana pays."),
    (27.0, "The buyer doesn't write tests. They freeze laws."),
    (31.5, "Eleven of them, written in Bend: the speed limit, the step per tick, never moving away from the target."),
    (39.0, "Their fingerprint goes into the bounty. The reward: two SOL."),
    (46.0, "An AI agent writes the code under Harness, our test harness:"),
    (50.5, "protected files, hidden tests, strict types, Hypothesis properties and fuzzing."),
    (57.0, "Hypothesis finds the bug: zero, minus two. The agent fixes it, and all five gates pass."),
    (66.0, "Opening the bounty locks two SOL in a Solana escrow,"),
    (70.5, "bound to the laws, the checker and the verifier's key."),
    (75.0, "Nobody can change them. Not even the buyer."),
    (80.0, "Tests find bugs. They can't prove there are none. So the author delivers a proof:"),
    (87.0, "one proof per law, checked by BendTT, Bend's proof kernel."),
    (92.0, "Eleven laws. All proofs check."),
    (96.0, "The author signs the delivery with their own key."),
    (102.0, "Bad code can't get through."),
    (105.5, "The planted candidate fails: at zero, minus two, it answers plus one. There is no proof for it."),
    (113.5, "Swapped limits fail. So does a proof that leaves one law open."),
    (120.0, "A verifier replays the exact files, and only then signs a receipt:"),
    (126.5, "320 bytes naming the bounty, the author, the laws and the proof."),
    (136.0, "On Solana, the escrow checks that signature with the native Ed25519 program."),
    (142.0, "It rejects other code, another author, another proof and a forged signature."),
    (148.5, "Anyone can relay the right receipt,"),
    (152.5, "and the author is paid two SOL. Exactly once."),
    (159.0, "Tests find the bugs. Proofs release the payment."),
    (164.0, "Frozen laws. Proven code. Paid on Solana."),
    (170.0, "LawBounties: pay for code that proves it obeys."),
]

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, \
Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, \
Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Voice,Bahnschrift,32,&H00F7FAFB,&H00F7FAFB,&H00000000,&HB0000000,0,0,0,0,100,100,0,0,\
3,10,0,2,160,160,18,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def spans() -> list[tuple[float, float, str]]:
    """Every line with its end: the next line's start, a little earlier."""
    ends = [start for start, _ in CUES[1:]] + [TOTAL]
    return [(start, end - 0.15, text) for (start, text), end in zip(CUES, ends, strict=True)]


def ass_time(seconds: float) -> str:
    cs = round(seconds * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def srt_time(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def main() -> int:
    ass = HERE / "locucion-subtitulos.ass"
    events = [
        f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Voice,,0,0,0,,{{\\fad(150,150)}}{text}"
        for a, b, text in spans()
    ]
    ass.write_text(ASS_HEADER + "\n".join(events) + "\n", encoding="utf-8")
    srt = "\n".join(
        f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n" for i, (a, b, text) in enumerate(spans(), 1)
    )
    (HERE / "lawbounties.srt").write_text(srt, encoding="utf-8")

    music = f"[1:a]atrim=0:{TOTAL},volume={MUSIC_DB}dB,afade=t=out:st={TOTAL - 3}:d=3[a]"
    command = ["ffmpeg", "-y", "-v", "error", "-i", VIDEO.name, "-i", str(MUSIC)]
    command += ["-filter_complex", f"[0:v]subtitles={ass.name}[v];{music}"]
    command += ["-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "18", "-preset", "medium"]
    command += ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-t", str(TOTAL)]
    command += ["-movflags", "+faststart", OUT.name]
    subprocess.run(command, check=True, cwd=HERE)  # relative names: the subtitles filter needs them
    print(OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
