"""Put the music under the voiceover and write the final cut.

The music is ducked by the voice (sidechain compression), held lower still
over the dispute (1:42 - 2:16, where `guion.md` asks for no swell) and faded
in and out. Writes `montaje-v3.mp4`: the video of `montaje-v1.mp4` with voice
and music. Run `mezclar_voz.py` first.

Usage (needs ffmpeg on PATH):
    python poc/dev3pack/video/mezclar_musica.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
VIDEO = HERE / "montaje-v1.mp4"
VOICE = HERE / "locucion-174s.m4a"
MUSIC = HERE / "higgsfield" / "musica-v1.mp3"
TOTAL = 174
MUSIC_GAIN = 0.32
DISPUTE = (102, 136)  # seconds; the music drops to DISPUTE_GAIN inside
DISPUTE_GAIN = 0.55


def mix_filter() -> str:
    """The filter graph: level, duck under the voice, fade, mix."""
    start, end = DISPUTE
    # A two-second ramp into and out of the dispute level.
    dip = (
        f"volume='1-{1 - DISPUTE_GAIN}*min(1,max(0,(t-{start})/2))"
        f"*min(1,max(0,({end + 2}-t)/2))':eval=frame"
    )
    music = (
        f"[2:a]atrim=duration={TOTAL},volume={MUSIC_GAIN},{dip},"
        f"afade=t=in:d=1.5,afade=t=out:st={TOTAL - 3}:d=3[bed]"
    )
    duck = (
        "[1:a]asplit=2[voice][key];"
        "[bed][key]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=450[ducked]"
    )
    mix = (
        f"[voice][ducked]amix=inputs=2:normalize=0,alimiter=limit=0.95,"
        f"apad,atrim=duration={TOTAL}[out]"
    )
    return ";".join([music, duck, mix])


def main() -> int:
    out = HERE / "montaje-v3.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(VIDEO), "-i", str(VOICE), "-i", str(MUSIC)]
    cmd += ["-filter_complex", mix_filter(), "-map", "0:v", "-map", "[out]"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
