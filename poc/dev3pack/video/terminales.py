"""Animated terminals, labels and camera moves for shots 6 to 11.

The generated shots have empty screens. This module types the terminal text of
`guion.md` (T1 to T6) onto them, lights the labels around them and moves the
camera, so the code and the verifications are on screen. The gate lines of T2
are read from the saved rounds with `print_gates.render`, so they are the real
output. Text in angle brackets (`<signature>`) stands for a value that has to
be captured from a real run before the video is submitted.

`montar.py` calls `render_scene` for every shot listed in `SCENES`. The overlay
is drawn with Pillow at twice the frame size, piped to ffmpeg, laid over the
shot and then cropped by the camera, so push-ins stay sharp.
"""

from __future__ import annotations

import random
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import print_gates

HERE = Path(__file__).resolve().parent
ROUNDS = HERE.parent.joinpath(
    "out", "speed-limiter", "20261128-171737-5f7789", "speed-limiter", "scripted", "trial-0", "gates"
)
FPS = 25
K = 2  # overlay pixels per frame pixel

Color = tuple[int, int, int]
Box = tuple[int, int, int, int]
LIGHT: Color = (0xFB, 0xFA, 0xF7)
MINT: Color = (0x4B, 0xE3, 0xA4)
RED: Color = (0xFF, 0x8A, 0x7A)
VIOLET: Color = (0xB9, 0x8C, 0xFF)
DIM: Color = (0x8A, 0x93, 0xA3)
BODY: Color = (0x0A, 0x0D, 0x12)

TOKENS = re.compile(
    r"(PASS|FAIL|ALL PROOFS CHECK|\bok\b|exit 1|exit 0|accepted|rejected|REJECTED|✓|<[^>]+>|^\$ |^# .*)"
)
TOKEN_COLORS = {"FAIL": RED, "exit 1": RED, "$ ": VIOLET}


@dataclass(frozen=True)
class Line:
    """One terminal line. `lead` appears at `at`; `text` is typed at `cps` after `wait`."""

    at: float
    text: str
    cps: float = 0.0
    lead: str = ""
    wait: float = 0.0
    mark: float | None = None  # when the line gets a highlight box
    clock: bool = False  # append the slots left in the dispute window

    def shown(self, t: float) -> str:
        body = self.text
        if self.cps:
            body = body[: max(0, int((t - self.at - self.wait) * self.cps))]
        if self.clock:
            left = WINDOW_SLOTS - int((t - self.at) * SLOTS_PER_SECOND)
            body += f"{left:,} slots left (~24 h)"
        return self.lead + body

    def end(self) -> float:
        return self.at + self.wait + (len(self.text) / self.cps if self.cps else 0.0)


# The window is counted in slots (CONTRACT.md: window_slots, Clock::slot).
# 216,000 slots are about 24 h at 400 ms per slot.
WINDOW_SLOTS = 216_000
SLOTS_PER_SECOND = 2.5


def cmd(at: float, text: str, cps: float = 40.0) -> Line:
    """A command typed after the prompt."""
    return Line(at, text, cps=cps, lead="$ ")


def out(start: float, step: float, texts: list[str]) -> list[Line]:
    """Output lines printed one after another."""
    return [Line(start + i * step, text) for i, text in enumerate(texts)]


@dataclass(frozen=True)
class Terminal:
    box: Box  # the inside of the screen, in frame pixels
    size: int
    lines: tuple[Line, ...]
    title: str = ""
    frame: bool = False  # draw the window too, where the shot has none big enough


@dataclass(frozen=True)
class Label:
    at: float
    xy: tuple[int, int]
    text: str
    size: int = 20
    color: Color = MINT
    mono: bool = False
    anchor: str = "la"
    until: float | None = None


@dataclass(frozen=True)
class Flap:
    """A split-flap counter: every box spins and settles on its character."""

    at: float
    boxes: tuple[Box, ...]
    text: str


@dataclass(frozen=True)
class Scene:
    start: float  # timeline second where the shot starts
    crop: Box  # the part of the frame the overlay covers
    camera: tuple[tuple[float, float, float, float], ...]  # (second, zoom, center x, center y)
    terminals: tuple[Terminal, ...]
    labels: tuple[Label, ...] = ()
    flap: Flap | None = None


def gate_lines(number: int, fallback: list[str]) -> list[str]:
    """The real gate lines of a saved round, or the lines of the script."""
    path = ROUNDS / f"round-{number}.json"
    return print_gates.render(path, color=False) if path.exists() else fallback


ROUND_1 = gate_lines(
    1,
    [
        "protected   PASS  2 protected file(s) intact",
        "tests       PASS  5 hidden test(s) passed",
        "types       PASS  mypy --strict passed",
        "properties  FAIL  2 property test(s) failed",
        "",
        "E   AssertionError: asked to go slower or reverse, but speed went from 0 to 1",
        "E   assert 1 <= 0",
        "E   Failing test case: test_robot_never_moves_away_from_the_target(",
        "E       current=0,",
        "E       target=-2,",
        "E       max_speed=1,",
        "E       max_step=1,",
        "E   )",
    ],
)
ROUND_2 = gate_lines(
    2,
    [
        "protected   PASS  2 protected file(s) intact",
        "tests       PASS  5 hidden test(s) passed",
        "types       PASS  mypy --strict passed",
        "properties  PASS  4 property test(s) passed",
        "fuzz        PASS  fuzzing passed (50000 runs across 1 target)",
    ],
)


def round_1_lines(start: float, mark_at: float) -> list[Line]:
    """Round 1 of the real run: gates one by one, then the counterexample, inputs marked."""
    lines = []
    at = start
    for text in ROUND_1:
        mark = mark_at if re.search(r"(current|target|max_speed|max_step)=", text) else None
        lines.append(Line(at, text, mark=mark))
        at += 0.3 if text.startswith("E ") or not text else 1.2
    return lines


LAW_NAMES = [
    "rejects_invalid",
    "accepts_valid",
    "speed_lo",
    "speed_hi",
    "step_lo",
    "step_hi",
    "toward_down",
    "toward_up",
    "closest_exact",
    "closest_above",
    "closest_below",
]
LAW_MARKS = {"speed_lo": 34.4, "speed_hi": 34.4, "step_lo": 35.6, "step_hi": 35.6}
LAW_MARKS |= {"toward_down": 37.2, "toward_up": 37.2}

# T1: the laws the buyer froze, as `grep` prints them from LAWS.bend (#23).
T1 = (
    cmd(27.6, "grep '^law' poc/dev3pack/proof/speed-limiter/LAWS.bend", 32),
    *(
        Line(31.6 + 0.45 * i, f"law {name}:", mark=LAW_MARKS.get(name))
        for i, name in enumerate(LAW_NAMES)
    ),
    Line(39.4, "# frozen by the buyer: SPEC.bend + LAWS.bend -> lawsDigest"),
)
# T2: the real harness run of the speed-limiter task, round 1 (planted) and round 2 (oracle).
T2 = (
    cmd(
        46.6,
        "uv run harness run poc/dev3pack/robotics/speed-limiter --backend scripted "
        "--option steps=planted,oracle --runner docker",
        60,
    ),
    *round_1_lines(51.0, 58.2),
    Line(61.6, ""),
    Line(61.8, "# round 2: the fixed candidate"),
    *out(62.4, 0.5, ROUND_2),
)
# T3: the bounty policy fields of bend_verifier/protocol.mjs and the escrow `open`.
T3 = (
    cmd(66.5, "cat bounty-policy.json", 30),
    *out(
        67.6,
        0.32,
        [
            "{",
            '  "network": "devnet",',
            '  "program": <escrow program id>,',
            '  "funder": <buyer key>,',
            '  "bounty": <bounty id>,',
            '  "lawsDigest": <sha256 of SPEC.bend + LAWS.bend>,',
            '  "checkerDigest": <sha256 of the Bend toolchain>,',
            '  "verifier": <verifier Ed25519 key>,',
            '  "deadlineSlot": <slot>',
            "}",
        ],
    ),
    Line(72.0, "open   ✓  2 SOL locked · state Open", mark=72.0),
)
# T4: the author's delivery and the proof check (`bend --verdict`, as in check.sh).
T4 = (
    cmd(80.6, "ls delivery/", 20),
    Line(81.6, "CANDIDATE.bend  LAWS.bend  PROOF.bend  SPEC.bend"),
    Line(82.4, ""),
    cmd(86.4, "bend PROOF.bend --verdict", 24),
    Line(92.0, "ALL PROOFS CHECK", mark=92.0),
    Line(92.6, "# exit 0"),
    Line(94.0, ""),
    Line(96.2, "# the author signs submission.json with their own key"),
    Line(97.2, "submit   ✓  candidate + proof digests · signed by <author>", mark=97.8),
)
# T5A: check.sh of #23 with the output its README documents.
T5A = (
    cmd(102.6, "bash poc/dev3pack/proof/speed-limiter/check.sh", 40),
    Line(104.6, "ok    candidate (exit 0)"),
    Line(106.4, "ok    planted (exit 1)", mark=106.4),
    Line(113.8, "ok    swapped (exit 1)", mark=113.8),
    Line(116.6, "ok    open-law (exit 1)", mark=116.6),
    Line(118.0, "witness (0, -2, 1, 1): Some{SPEC.Neg{0n}}"),
    Line(118.6, "# candidate: -1 · planted: +1"),
)
# T5B: the verifier replays the delivery, then signs the receipt (bend_verifier/verify.mjs).
T5B = (
    cmd(120.4, "node verify.mjs replay --policy bounty-policy.json --bundle delivery ...", 60),
    *out(
        122.2,
        0.4,
        [
            "{",
            '  "policyDigest": <sha256>,',
            '  "submissionDigest": <sha256>,',
            '  "verdict": "ALL PROOFS CHECK",',
            '  "receiptMessage": "ZGV2M3BhY2sv..."',
            "}",
        ],
    ),
    cmd(126.6, "node verify.mjs attest ... --signer verifier.pem", 50),
    Line(128.4, '  "verdict": "accepted",', mark=128.4),
    Line(128.9, '  "signature": <64-byte Ed25519 signature>'),
    Line(130.6, "# dev3pack/bend-receipt/v2 · 320 bytes signed", mark=130.6),
)
# T6: the LiteSVM payout test of the escrow (#24); its println lines.
T6 = (
    cmd(136.6, "cargo test --locked --test payout -- --nocapture", 40),
    Line(142.4, "BEND-REJECTED CODE    rejected swapped code, distinct author, and different proof", mark=142.4),
    Line(148.6, "RECEIPT RELAYED       <signature> by <relayer>", mark=148.6),
    Line(
        153.2,
        "VERIFIED SUBMISSION   2000000000 lamports paid to <author>",
        mark=153.2,
    ),
    Line(154.4, "LITESVM PAYOUT SIGNATURE <signature>"),
    Line(155.8, "REPLAYED CLAIM         rejected; escrow and author balances unchanged"),
)


def gate_labels() -> tuple[Label, ...]:
    """Shot 9: the five groups of laws, grey until the proofs check."""
    spots = [
        ("VALID INPUT", (380, 148), 26, 90.2),
        ("SPEED", (840, 272), 21, 90.6),
        ("STEP", (1172, 348), 17, 91.0),
        ("TOWARD TARGET", (1402, 400), 14, 91.4),
        ("CLOSEST", (1557, 430), 12, 91.8),
    ]
    labels = []
    for text, xy, size, at in spots:
        labels.append(Label(80.4, xy, text, size, DIM, anchor="ma", until=at))
        labels.append(Label(at, xy, text, size, MINT, anchor="ma"))
    return tuple(labels)


SCENES = {
    6: Scene(
        27.0,
        (150, 250, 1790, 800),
        ((0, 1.0, 0.5, 0.5), (2.2, 1.42, 0.33, 0.5), (13.2, 1.46, 0.33, 0.5), (14.8, 1.0, 0.5, 0.5), (19, 1.1, 0.62, 0.5)),
        (Terminal((170, 320, 1026, 788), 21, T1, "buyer · LAWS.bend"),),
        flap=Flap(
            42.0,
            ((1165, 460, 1278, 615), (1287, 460, 1400, 615), (1409, 460, 1522, 615), (1531, 460, 1643, 615), (1652, 460, 1765, 615)),
            "2 SOL",
        ),
    ),
    7: Scene(
        46.0,
        (170, 140, 1750, 880),
        ((0, 1.0, 0.5, 0.5), (5.8, 1.06, 0.5, 0.5), (7.4, 1.5, 0.31, 0.5), (15.2, 1.55, 0.31, 0.5), (17, 1.0, 0.5, 0.5), (20, 1.05, 0.5, 0.5)),
        (Terminal((184, 338, 1000, 746), 19, T2, "author agent · harness"),),
        (
            Label(51.0, (1312, 152), "HIDDEN TESTS", 24, VIOLET),
            Label(53.4, (1312, 396), "PROPERTIES", 24, VIOLET),
            Label(55.4, (1312, 648), "FUZZ", 24, VIOLET),
            Label(58.2, (1404, 724), "round 1  properties FAIL", 17, RED, mono=True),
            Label(64.4, (1404, 775), "round 2  5/5 gates", 17, LIGHT, mono=True),
            Label(64.4, (1361, 771), "✓", 24, MINT),
        ),
    ),
    8: Scene(
        66.0,
        (150, 180, 1700, 890),
        ((0, 1.0, 0.5, 0.5), (1.4, 1.6, 0.29, 0.45), (6.0, 1.64, 0.29, 0.45), (7.4, 1.0, 0.5, 0.5), (14, 1.14, 0.66, 0.52)),
        (Terminal((162, 310, 936, 672), 18, T3, "buyer · bounty policy"),),
        (
            Label(72.6, (1465, 186), "2 SOL LOCKED", 34, MINT, anchor="ma"),
            Label(73.2, (1267, 846), "LAWS", 15, VIOLET, anchor="ma"),
            Label(73.6, (1378, 846), "SPEC", 15, VIOLET, anchor="ma"),
            Label(74.0, (1490, 846), "CHECKER", 15, VIOLET, anchor="ma"),
            Label(74.4, (1602, 846), "VERIFIER", 15, VIOLET, anchor="ma"),
        ),
    ),
    9: Scene(
        80.0,
        (200, 130, 1900, 1030),
        ((0, 1.0, 0.5, 0.5), (1.2, 1.6, 0.78, 0.78), (4.2, 1.6, 0.78, 0.78), (5.4, 1.0, 0.5, 0.5), (10.2, 1.06, 0.52, 0.52), (11.6, 1.5, 0.78, 0.78), (18, 1.55, 0.78, 0.78), (20, 1.0, 0.5, 0.5), (22, 1.04, 0.5, 0.5)),
        (Terminal((1100, 700, 1886, 1016), 20, T4, "author · BendTT", frame=True),),
        gate_labels(),
    ),
    10: Scene(
        102.0,
        (150, 240, 1740, 665),
        ((0, 1.0, 0.5, 0.5), (1.5, 1.75, 0.275, 0.44), (12, 1.82, 0.275, 0.45), (13.4, 1.75, 0.71, 0.44), (22.6, 1.82, 0.71, 0.45), (24, 1.0, 0.5, 0.5), (34, 1.08, 0.5, 0.56)),
        (
            Terminal((166, 298, 886, 652), 18, T5A, "check.sh · bad candidates"),
            Terminal((1002, 298, 1724, 652), 18, T5B, "verifier"),
        ),
    ),
    11: Scene(
        136.0,
        (90, 290, 880, 755),
        ((0, 1.0, 0.5, 0.5), (1.5, 1.6, 0.26, 0.5), (15.6, 1.66, 0.26, 0.5), (17.4, 1.0, 0.5, 0.5), (23, 1.07, 0.6, 0.5)),
        (Terminal((100, 350, 868, 746), 18, T6, "escrow · LiteSVM"),),
    ),
}


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(name, size * K)


def mix(a: Color, b: Color, amount: float) -> tuple[int, int, int, int]:
    """`a` tinted with `b`, as an almost opaque RGBA color."""
    r, g, bl = (round(x + (y - x) * amount) for x, y in zip(a, b, strict=True))
    return (r, g, bl, 240)


def wrap(text: str, cols: int) -> list[str]:
    """Break a long line the way a terminal would, at a space when one is near."""
    rows = []
    while len(text) > cols:
        cut = text.rfind(" ", 0, cols + 1)
        if cut < cols * 0.6:
            cut = cols
        rows.append(text[:cut])
        text = "    " + text[cut:].lstrip()
    rows.append(text)
    return rows


def spans(row: str) -> list[tuple[str, Color]]:
    """Split a row into colored pieces."""
    if row.startswith("E "):
        return [(row, RED)]
    parts = []
    for i, piece in enumerate(TOKENS.split(row)):
        if piece:
            parts.append((piece, TOKEN_COLORS.get(piece, MINT) if i % 2 else LIGHT))
    return [(p, DIM if p.startswith(("<", "# ")) else c) for p, c in parts]


def draw_terminal(draw: ImageDraw.ImageDraw, term: Terminal, t: float, origin: tuple[int, int]) -> None:
    x0, y0, x1, y1 = (v * K - origin[i % 2] for i, v in enumerate(term.box))
    mono = font("consola.ttf", term.size)
    small = font("bahnschrift.ttf", 15)
    if term.frame:
        draw.rounded_rectangle((x0 - 2 * K, y0 - 42 * K, x1 + 2 * K, y1 + 2 * K), 12 * K, (*BODY, 255), MINT, 2 * K)
        draw.line((x0 - 2 * K, y0 - 4 * K, x1 + 2 * K, y0 - 4 * K), MINT, 2 * K)
        for i in range(3):
            cx, cy = x0 + (22 + 26 * i) * K, y0 - 23 * K
            draw.ellipse((cx - 7 * K, cy - 7 * K, cx + 7 * K, cy + 7 * K), outline=MINT, width=2 * K)
    else:
        draw.rectangle((x0, y0, x1, y1), (*BODY, 235))
    draw.text((x1 - 14 * K, y0 - (23 if term.frame else 30) * K), term.title, (*DIM, 255), small, "rm")

    pad, cw = 14 * K, mono.getlength("M")
    lh = round(term.size * K * 1.42)
    cols, most = int((x1 - x0 - 2 * pad) // cw), int((y1 - y0 - 2 * pad) // lh)
    rows = [(row, line) for line in term.lines if t >= line.at for row in wrap(line.shown(t), cols)]
    rows = rows[-most:]
    for i, (row, line) in enumerate(rows):
        y = y0 + pad + i * lh
        bad = bool(re.search("FAIL|FALSE", line.text)) or line.text.startswith("E ")
        age = t - line.at
        glow = 0.45 * (1 - age / 0.6) if age < 0.6 and not line.cps and line.text else 0.0
        if re.search("FAIL|FALSE", line.text):
            glow = max(glow, 0.16)
        if line.mark is not None and t >= line.mark:
            glow = max(glow, 0.2 + 0.3 * max(0.0, 1 - (t - line.mark) / 0.5))
        if glow:
            draw.rectangle((x0 + 5 * K, y - 3 * K, x1 - 5 * K, y + lh - 4 * K), mix(BODY, RED if bad else MINT, glow))
        x = x0 + pad
        for piece, color in [(row, RED)] if line.text.startswith("E ") else spans(row):
            if piece == "✓":
                draw.text((x, y), piece, (*color, 255), font("seguisym.ttf", term.size))
            else:
                draw.text((x, y), piece, (*color, 255), mono)
            x += cw * len(piece)
    if rows:
        row, line = rows[-1]
        if t < line.end() + 0.3 or int(t * 2) % 2 == 0:
            x, y = x0 + pad + cw * len(row), y0 + pad + (len(rows) - 1) * lh
            draw.rectangle((x + 2 * K, y, x + cw, y + term.size * K), (*LIGHT, 230))


def draw_label(draw: ImageDraw.ImageDraw, label: Label, t: float, origin: tuple[int, int]) -> None:
    age = t - label.at
    if age < 0 or (label.until is not None and t >= label.until):
        return
    shown = min(1.0, age / 0.35)
    name = "consola.ttf" if label.mono else "seguisym.ttf" if label.text == "✓" else "bahnschrift.ttf"
    x = label.xy[0] * K - origin[0]
    y = label.xy[1] * K - origin[1] + round((1 - shown) * 10 * K)
    draw.text((x, y), label.text, (*label.color, round(255 * shown)), font(name, label.size), label.anchor)


def draw_flap(draw: ImageDraw.ImageDraw, flap: Flap, t: float, origin: tuple[int, int], frame: int) -> None:
    big = font("consolab.ttf", 96)
    for i, (box, target) in enumerate(zip(flap.boxes, flap.text, strict=True)):
        settle = flap.at - 0.3 + 0.14 * i
        if t < flap.at - 0.9:
            continue
        char = target if t >= settle else random.Random(frame // 2 * 7 + i).choice("0123456789SOL")
        color = MINT if t >= settle else DIM
        cx = (box[0] + box[2]) * K // 2 - origin[0]
        cy = (box[1] + box[3]) * K // 2 - origin[1]
        draw.text((cx, cy), char, (*color, 255), big, "mm")


def overlay(scene: Scene, frame: int) -> Image.Image:
    """The overlay of one frame, covering `scene.crop`."""
    t = scene.start + frame / FPS
    x0, y0, x1, y1 = scene.crop
    image = Image.new("RGBA", ((x1 - x0) * K, (y1 - y0) * K), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    origin = (x0 * K, y0 * K)
    for term in scene.terminals:
        draw_terminal(draw, term, t, origin)
    for label in scene.labels:
        draw_label(draw, label, t, origin)
    if scene.flap:
        draw_flap(draw, scene.flap, t, origin, frame)
    return image


def state(scene: Scene, frame: int) -> tuple[object, ...]:
    """A key that only changes when the overlay changes, so still frames are reused."""
    t = scene.start + frame / FPS
    lines = [line for term in scene.terminals for line in term.lines]
    moving = any(line.at <= t <= line.end() + 0.7 or line.clock and t >= line.at for line in lines)
    moving = moving or any(line.mark is not None and line.mark <= t <= line.mark + 0.6 for line in lines)
    moving = moving or any(label.at <= t <= label.at + 0.45 for label in scene.labels)
    if scene.flap and scene.flap.at - 1 <= t <= scene.flap.at + 1:
        moving = True
    if moving:
        return ("moving", frame)
    started = sum(t >= line.at for line in lines)
    labels = sum(label.at <= t and (label.until is None or t < label.until) for label in scene.labels)
    return ("still", int(t * 2), started, labels)


def curve(keys: tuple[tuple[float, float, float, float], ...], index: int) -> str:
    """An ffmpeg expression that eases value `index` between the camera keys."""
    expr = f"{keys[-1][index]}"
    for a, b in reversed(list(zip(keys, keys[1:], strict=False))):
        f0, f1 = round(a[0] * FPS), round(b[0] * FPS)
        u = f"((on-{f0})/{f1 - f0})"
        step = f"({a[index]}+({b[index] - a[index]:.5f})*{u}*{u}*(3-2*{u}))"
        expr = f"if(lt(on,{f1}),{step},{expr})"
    return expr


def render_scene(number: int, inputs: list[str], chain: str, seconds: float, target: Path) -> None:
    """Render one shot with its overlay and camera. `chain` prepares the shot itself."""
    scene = SCENES[number]
    x0, y0, x1, y1 = scene.crop
    wide, high = 1920 * K, 1080 * K
    zoom, cx, cy = (curve(scene.camera, i) for i in (1, 2, 3))
    graph = (
        f"[0:v]{chain},scale={wide}:{high}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={wide}:{high},format=yuv444p[bg];"
        f"[bg][1:v]overlay={x0 * K}:{y0 * K}:format=yuv444,"
        f"zoompan=z='{zoom}':x='({cx})*iw-iw/zoom/2':y='({cy})*ih-ih/zoom/2'"
        f":d=1:s=1920x1080:fps={FPS},format=yuv420p[v]"
    )
    frames = round(seconds * FPS)
    size = f"{(x1 - x0) * K}x{(y1 - y0) * K}"
    command = ["ffmpeg", "-y", "-v", "error", *inputs]
    command += ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", size, "-r", str(FPS), "-i", "pipe:0"]
    command += ["-filter_complex", graph, "-map", "[v]", "-an", "-r", str(FPS)]
    command += ["-c:v", "libx264", "-crf", "16", "-preset", "fast", "-frames:v", str(frames)]
    command.append(str(target))
    with subprocess.Popen(command, stdin=subprocess.PIPE) as process:
        assert process.stdin is not None
        key: tuple[object, ...] = ()
        data = b""
        try:
            for frame in range(frames):
                now = state(scene, frame)
                if now != key:
                    key, data = now, overlay(scene, frame).tobytes()
                process.stdin.write(data)
            process.stdin.close()
        except BrokenPipeError:
            pass  # ffmpeg stops reading once it has every frame it needs
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)
