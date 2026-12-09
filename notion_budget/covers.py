"""Flat illustrated cover images for budget cards (one per category).

Each cover is a 1200x480 SVG: a soft tinted background, a few quiet shapes, and a
simple drawing of the category in the middle (Notion crops card covers to the
centre, so the subject stays there). `write_covers()` saves them to
assets/covers/<slug>.svg; the budget sync uploads them as page covers.
"""

from __future__ import annotations

import re
from pathlib import Path

W, H = 1200, 480

# background, soft accent, main ink, light ink
PALETTES = {
    "Eating Out": ("#f6e7da", "#efd5c0", "#b8643a", "#f3b48a"),
    "Groceries": ("#e4eedd", "#d2e3c6", "#4f7f45", "#9cc58a"),
    "Shopping": ("#f4e1e7", "#ebcdd7", "#a94d6a", "#e79bb3"),
    "Transport": ("#dfe9f4", "#cadbed", "#3a6797", "#8db4dd"),
    "Entertainment": ("#ece4f5", "#ddd0ee", "#6f52a0", "#b9a2e0"),
    "Gifts": ("#f8ecd3", "#f1ddb2", "#b7822a", "#ecc36f"),
    "Bills & Subscriptions": ("#ebe9e5", "#dedad3", "#6f695f", "#b7b0a4"),
    "Travel": ("#dcf0ed", "#c6e6e1", "#2f8178", "#86cbc2"),
}
DEFAULT_PALETTE = ("#eceae6", "#dfdcd6", "#6b665e", "#b5afa5")


def slug(category: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", category.lower()).strip("-")


def _backdrop(bg: str, soft: str) -> str:
    # Large soft circles at the edges: texture without competing with the subject.
    return (f'<rect width="{W}" height="{H}" fill="{bg}"/>'
            f'<circle cx="90" cy="70" r="150" fill="{soft}"/>'
            f'<circle cx="1130" cy="430" r="190" fill="{soft}"/>'
            f'<circle cx="1050" cy="80" r="46" fill="{soft}"/>'
            f'<circle cx="170" cy="430" r="30" fill="{soft}"/>')


def _shadow(cx: float, cy: float, rx: float, ink: str) -> str:
    return f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{rx * 0.14:.0f}" fill="{ink}" opacity=".12"/>'


def _eating_out(ink: str, light: str) -> str:
    return (_shadow(600, 372, 190, ink) +
            # steam
            f'<g fill="none" stroke="{light}" stroke-width="12" stroke-linecap="round">'
            '<path d="M545 150 q-22 -30 0 -60 q22 -30 0 -60"/>'
            '<path d="M600 140 q-22 -30 0 -60 q22 -30 0 -60"/>'
            '<path d="M655 150 q-22 -30 0 -60 q22 -30 0 -60"/></g>'
            # chopsticks
            f'<g stroke="{ink}" stroke-width="11" stroke-linecap="round">'
            '<line x1="690" y1="120" x2="790" y2="300"/><line x1="725" y1="110" x2="800" y2="290"/></g>'
            # bowl
            f'<path d="M420 230 h360 a180 150 0 0 1 -360 0 z" fill="{ink}"/>'
            f'<path d="M420 230 h360" stroke="{light}" stroke-width="14" stroke-linecap="round"/>'
            f'<path d="M470 268 a140 90 0 0 0 260 0" fill="none" stroke="{light}" stroke-width="8" opacity=".55"/>'
            f'<rect x="540" y="360" width="120" height="18" rx="9" fill="{ink}"/>')


def _groceries(ink: str, light: str) -> str:
    return (_shadow(600, 392, 170, ink) +
            # produce peeking out
            f'<rect x="640" y="70" width="40" height="190" rx="20" fill="{light}" transform="rotate(14 660 165)"/>'
            f'<circle cx="530" cy="175" r="52" fill="{light}"/>'
            f'<path d="M530 120 q10 -40 40 -46" stroke="{ink}" stroke-width="9" fill="none" stroke-linecap="round"/>'
            f'<ellipse cx="600" cy="150" rx="22" ry="62" fill="{ink}" opacity=".85" transform="rotate(-18 600 150)"/>'
            # bag
            f'<path d="M455 200 h290 l-22 190 h-246 z" fill="{ink}"/>'
            f'<path d="M455 200 h290" stroke="{light}" stroke-width="12" stroke-linecap="round"/>'
            f'<path d="M520 270 h160" stroke="{light}" stroke-width="10" stroke-linecap="round" opacity=".5"/>')


def _shopping(ink: str, light: str) -> str:
    return (_shadow(600, 392, 175, ink) +
            f'<path d="M520 170 v-40 a80 80 0 0 1 160 0 v40" fill="none" stroke="{ink}" stroke-width="16" stroke-linecap="round"/>'
            f'<path d="M440 170 h320 l26 220 h-372 z" fill="{ink}"/>'
            f'<circle cx="520" cy="215" r="11" fill="{light}"/><circle cx="680" cy="215" r="11" fill="{light}"/>'
            f'<path d="M560 300 q40 40 80 0" fill="none" stroke="{light}" stroke-width="12" stroke-linecap="round"/>')


def _transport(ink: str, light: str) -> str:
    return (_shadow(600, 396, 200, ink) +
            f'<rect x="455" y="90" width="290" height="270" rx="48" fill="{ink}"/>'
            f'<rect x="490" y="130" width="220" height="110" rx="18" fill="{light}"/>'
            f'<line x1="600" y1="130" x2="600" y2="240" stroke="{ink}" stroke-width="10"/>'
            f'<circle cx="520" cy="300" r="20" fill="{light}"/><circle cx="680" cy="300" r="20" fill="{light}"/>'
            f'<rect x="560" y="290" width="80" height="16" rx="8" fill="{light}" opacity=".6"/>'
            f'<g stroke="{ink}" stroke-width="14" stroke-linecap="round">'
            '<line x1="500" y1="360" x2="470" y2="395"/><line x1="700" y1="360" x2="730" y2="395"/></g>')


def _entertainment(ink: str, light: str) -> str:
    return (_shadow(600, 380, 210, ink) +
            # ticket with notches
            f'<g transform="rotate(-8 600 240)">'
            f'<path d="M400 150 h400 v50 a40 40 0 0 0 0 80 v50 h-400 v-50 a40 40 0 0 0 0 -80 z" fill="{ink}"/>'
            f'<line x1="680" y1="165" x2="680" y2="315" stroke="{light}" stroke-width="8" stroke-dasharray="14 12"/>'
            f'<polygon points="540,190 560,232 606,236 571,266 582,312 540,288 498,312 509,266 474,236 520,232" fill="{light}"/>'
            f'<rect x="712" y="205" width="52" height="14" rx="7" fill="{light}" opacity=".6"/>'
            f'<rect x="712" y="235" width="40" height="14" rx="7" fill="{light}" opacity=".6"/>'
            '</g>')


def _gifts(ink: str, light: str) -> str:
    return (_shadow(600, 392, 180, ink) +
            f'<rect x="455" y="200" width="290" height="190" rx="16" fill="{ink}"/>'
            f'<rect x="435" y="160" width="330" height="62" rx="14" fill="{ink}"/>'
            f'<rect x="578" y="160" width="44" height="230" fill="{light}"/>'
            f'<path d="M600 160 c-30 -70 -120 -70 -110 -20 c8 32 70 26 110 20 z" fill="{light}"/>'
            f'<path d="M600 160 c30 -70 120 -70 110 -20 c-8 32 -70 26 -110 20 z" fill="{light}"/>')


def _bills(ink: str, light: str) -> str:
    return (_shadow(600, 400, 150, ink) +
            f'<path d="M490 70 h220 v320 l-27 -18 l-27 18 l-28 -18 l-27 18 l-28 -18 l-27 18 l-28 -18 l-28 18 z" fill="{ink}"/>'
            f'<g stroke="{light}" stroke-width="12" stroke-linecap="round">'
            '<line x1="530" y1="130" x2="670" y2="130"/><line x1="530" y1="180" x2="640" y2="180"/>'
            '<line x1="530" y1="230" x2="660" y2="230"/></g>'
            f'<line x1="530" y1="300" x2="670" y2="300" stroke="{light}" stroke-width="16" stroke-linecap="round"/>')


def _travel(ink: str, light: str) -> str:
    return (f'<path d="M300 330 q150 -20 260 -120" fill="none" stroke="{light}" stroke-width="10" '
            'stroke-dasharray="4 22" stroke-linecap="round"/>' +
            f'<g transform="rotate(-24 640 200)">'
            f'<rect x="470" y="180" width="340" height="54" rx="27" fill="{ink}"/>'
            f'<path d="M640 190 l-70 -110 h44 l100 110 z" fill="{ink}"/>'
            f'<path d="M640 224 l-70 110 h44 l100 -110 z" fill="{ink}"/>'
            f'<path d="M490 190 l-30 -56 h34 l44 56 z" fill="{ink}"/>'
            f'<g fill="{light}"><circle cx="700" cy="207" r="9"/><circle cx="730" cy="207" r="9"/><circle cx="760" cy="207" r="9"/></g>'
            '</g>')


def _generic(ink: str, light: str) -> str:
    return (_shadow(600, 380, 150, ink) +
            f'<circle cx="600" cy="230" r="130" fill="{ink}"/>'
            f'<text x="600" y="278" font-family="Helvetica, Arial, sans-serif" font-size="150" '
            f'font-weight="700" text-anchor="middle" fill="{light}">$</text>')


DRAWINGS = {
    "Eating Out": _eating_out, "Groceries": _groceries, "Shopping": _shopping,
    "Transport": _transport, "Entertainment": _entertainment, "Gifts": _gifts,
    "Bills & Subscriptions": _bills, "Travel": _travel,
}


def cover_svg(category: str) -> str:
    bg, soft, ink, light = PALETTES.get(category, DEFAULT_PALETTE)
    body = DRAWINGS.get(category, _generic)(ink, light)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
            f'viewBox="0 0 {W} {H}">{_backdrop(bg, soft)}{body}</svg>')


def write_covers(folder: Path, categories: list[str]) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for cat in categories:
        path = folder / f"{slug(cat)}.svg"
        path.write_text(cover_svg(cat))
        out[cat] = path
    return out


# --- hand-drawn doodles ----------------------------------------------------------
import math
import random


def _wobble(points: list[tuple[float, float]], rng: random.Random, amp: float = 2.2,
            step: float = 14) -> str:
    """A path through `points` with small hand-drawn wobbles between them."""
    out = []
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        dist = math.hypot(x2 - x1, y2 - y1)
        n = max(1, int(dist / step))
        for i in range(n):
            t = i / n
            out.append((x1 + (x2 - x1) * t + rng.uniform(-amp, amp),
                        y1 + (y2 - y1) * t + rng.uniform(-amp, amp)))
    out.append(points[-1])
    d = f"M{out[0][0]:.1f} {out[0][1]:.1f}"
    for (ax, ay), (bx, by) in zip(out[1:], out[2:] + [out[-1]]):
        d += f" Q{ax:.1f} {ay:.1f} {(ax + bx) / 2:.1f} {(ay + by) / 2:.1f}"
    return d


def _ellipse_pts(cx, cy, rx, ry, n=28, start=0.0, end=2 * math.pi):
    return [(cx + rx * math.cos(start + (end - start) * i / n),
             cy + ry * math.sin(start + (end - start) * i / n)) for i in range(n + 1)]


def doodle_eating(seed: int = 7, bg: str = "#f7f5f0", ink: str = "#2b2a28",
                  accent: str = "#e07a3f") -> str:
    """Original doodle: a cheerful stickman at a table, fork and knife up, dinner served."""
    rng = random.Random(seed)
    paths: list[str] = []

    def line(pts, width=5.5, color=ink, amp=2.0):
        paths.append(f'<path d="{_wobble(pts, rng, amp)}" fill="none" stroke="{color}" '
                     f'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"/>')

    # head, face
    line(_ellipse_pts(600, 120, 58, 64), 6)
    paths.append(f'<ellipse cx="580" cy="104" rx="6" ry="9" fill="{ink}"/>'
                 f'<ellipse cx="622" cy="104" rx="6" ry="9" fill="{ink}"/>')
    line(_ellipse_pts(601, 132, 34, 26, 14, 0.15, math.pi - 0.15), 5)      # big grin
    line([(586, 142), (616, 142)], 3.5, amp=1)                              # teeth line
    line([(552, 92), (562, 80)], 3.5, amp=0.8)                              # hair tufts
    line([(598, 58), (600, 44)], 3.5, amp=0.8)
    line([(640, 80), (650, 70)], 3.5, amp=0.8)
    # body and arms (elbows out, hands up)
    line([(600, 184), (602, 330)], 6)
    line([(600, 214), (520, 262), (470, 200)], 6)
    line([(602, 214), (684, 262), (732, 200)], 6)
    # knife (left hand) and fork (right hand)
    line([(468, 214), (462, 118)], 6)
    paths.append(f'<path d="{_wobble([(462, 124), (452, 80), (470, 70), (474, 120)], rng, 1)}" '
                 f'fill="#ffffff" stroke="{ink}" stroke-width="4.5" stroke-linejoin="round"/>')
    line([(734, 214), (740, 118)], 6)
    for dx in (-14, -4, 6, 16):
        line([(740 + dx, 118), (740 + dx * 1.1, 84)], 4, amp=0.7)
    line([(724, 118), (758, 118)], 5, amp=0.7)
    # little motion marks by the fork
    line([(778, 96), (794, 88)], 3.5, amp=0.6)
    line([(782, 116), (800, 116)], 3.5, amp=0.6)
    # table edge
    line([(300, 342), (900, 336)], 6, amp=2.6)
    line([(330, 360), (420, 359)], 3, amp=1.2)
    line([(760, 356), (870, 354)], 3, amp=1.2)
    # plate with food
    line(_ellipse_pts(600, 396, 130, 30), 5)
    line(_ellipse_pts(600, 394, 92, 18), 3.5)
    paths.append(f'<ellipse cx="582" cy="386" rx="40" ry="12" fill="{accent}" opacity=".85"/>'
                 f'<circle cx="632" cy="384" r="11" fill="#7bab5a"/>'
                 f'<circle cx="618" cy="380" r="8" fill="#7bab5a"/>')
    for x in (566, 598, 630):                                                # steam
        line([(x, 352), (x - 8, 336), (x + 4, 320), (x - 4, 306)], 3.5, color="#9c9a94", amp=1.2)
    # glass
    line([(800, 330), (806, 420), (850, 420), (856, 330)], 5)
    paths.append(f'<path d="M808 372 L812 416 L844 416 L849 372 Z" fill="#9fc6e0" opacity=".7"/>')
    line([(800, 330), (856, 330)], 4, amp=1)

    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
            f'<rect width="{W}" height="{H}" fill="{bg}"/>' + "".join(paths) + '</svg>')


# --- doodle from a playground spec (exact port of the doodle playground) ---------------
DOODLE_DEFAULT = {
    "even": False, "width": 5.5, "detail": 3.5, "wobble": 2.0, "seed": 7, "smile": 34,
    "eyes": 6, "arms": 62, "head": 58,
    "parts": {"hair": True, "teeth": True, "motion": True, "steam": True, "glass": True,
              "tableMarks": True, "plateRing": True, "food": True},
    "colors": {"ink": "#2b2a28", "bg": "#f7f5f0", "food": "#e07a3f", "veg": "#7bab5a",
               "water": "#9fc6e0", "steamC": "#9c9a94"},
}


def _mulberry32(seed: int):
    """Same seeded generator as the playground's JavaScript, so drawings match exactly."""
    state = [seed & 0xFFFFFFFF]

    def imul(a: int, b: int) -> int:
        return (a * b) & 0xFFFFFFFF

    def nxt() -> float:
        state[0] = (state[0] + 0x6D2B79F5) & 0xFFFFFFFF
        t = state[0]
        t = imul(t ^ (t >> 15), t | 1)
        t ^= (t + imul(t ^ (t >> 7), t | 61)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296
    return nxt


def _js_wobble(pts, r, amp, step=14):
    out = []
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        n = max(1, int(math.hypot(x2 - x1, y2 - y1) // step))
        for i in range(n):
            t = i / n
            out.append((x1 + (x2 - x1) * t + (r() * 2 - 1) * amp,
                        y1 + (y2 - y1) * t + (r() * 2 - 1) * amp))
    out.append(tuple(pts[-1]))
    d = f"M{out[0][0]:.1f} {out[0][1]:.1f}"
    for i in range(1, len(out)):
        a, b = out[i]
        c, e = out[i + 1] if i + 1 < len(out) else out[i]
        d += f" Q{a:.1f} {b:.1f} {(a + c) / 2:.1f} {(b + e) / 2:.1f}"
    return d


def doodle_from_spec(spec: dict | None = None) -> str:
    p = {**DOODLE_DEFAULT, **(spec or {})}
    p["parts"] = {**DOODLE_DEFAULT["parts"], **(p.get("parts") or {})}
    c = {**DOODLE_DEFAULT["colors"], **(p.get("colors") or {})}
    r = _mulberry32(int(p["seed"]))
    W = p["width"]
    D = p["width"] if p["even"] else p["detail"]
    wob = p["wobble"]
    out: list[str] = []

    def g(v):  # numbers as JS would print them in the attribute
        return f"{v:g}"

    def line(pts, w, col=None, amp=None):
        out.append(f'<path d="{_js_wobble(pts, r, wob if amp is None else amp)}" fill="none" '
                   f'stroke="{col or c["ink"]}" stroke-width="{g(w)}" stroke-linecap="round" '
                   'stroke-linejoin="round"/>')

    hy, h = 120, p["head"]
    neck = hy + h + 6
    lift = p["arms"]
    line(_ellipse_pts(600, hy, h, h * 1.1), W)
    out.append(f'<ellipse cx="{g(600 - h * .35)}" cy="{hy - 16}" rx="{g(p["eyes"])}" ry="{g(p["eyes"] * 1.5)}" fill="{c["ink"]}"/>'
               f'<ellipse cx="{g(600 + h * .38)}" cy="{hy - 16}" rx="{g(p["eyes"])}" ry="{g(p["eyes"] * 1.5)}" fill="{c["ink"]}"/>')
    line(_ellipse_pts(601, hy + 12, p["smile"], p["smile"] * .76, 14, .15, math.pi - .15), D)
    parts = p["parts"]
    if parts["teeth"]:
        line([(601 - p["smile"] * .45, hy + 22), (601 + p["smile"] * .45, hy + 22)], D, amp=wob * .5)
    if parts["hair"]:
        line([(600 - h * .82, hy - h * .48), (600 - h * .65, hy - h * .69)], D, amp=wob * .4)
        line([(598, hy - h * 1.07), (600, hy - h * 1.31)], D, amp=wob * .4)
        line([(600 + h * .69, hy - h * .69), (600 + h * .86, hy - h * .86)], D, amp=wob * .4)
    line([(600, neck), (602, 330)], W)
    shoulder = neck + 30
    elbow_y = shoulder + 48
    hand_y = elbow_y - lift
    line([(600, shoulder), (520, elbow_y), (470, hand_y)], W)
    line([(602, shoulder), (684, elbow_y), (732, hand_y)], W)
    line([(468, hand_y + 14), (462, hand_y - 82)], W)
    out.append(f'<path d="{_js_wobble([(462, hand_y - 76), (452, hand_y - 120), (470, hand_y - 130), (474, hand_y - 80)], r, wob * .5)}" '
               f'fill="{c["bg"]}" stroke="{c["ink"]}" stroke-width="{g(D)}" stroke-linejoin="round"/>')
    line([(734, hand_y + 14), (740, hand_y - 82)], W)
    for dx in (-14, -4, 6, 16):
        line([(740 + dx, hand_y - 82), (740 + dx * 1.1, hand_y - 116)], D, amp=wob * .35)
    line([(724, hand_y - 82), (758, hand_y - 82)], D, amp=wob * .35)
    if parts["motion"]:
        line([(778, hand_y - 104), (794, hand_y - 112)], D, amp=wob * .3)
        line([(782, hand_y - 84), (800, hand_y - 84)], D, amp=wob * .3)
    line([(300, 342), (900, 336)], W, amp=wob * 1.3)
    if parts["tableMarks"]:
        line([(330, 360), (420, 359)], D, amp=wob * .6)
        line([(760, 356), (870, 354)], D, amp=wob * .6)
    line(_ellipse_pts(600, 396, 130, 30), W)
    if parts["plateRing"]:
        line(_ellipse_pts(600, 394, 92, 18), D)
    if parts["food"]:
        out.append(f'<ellipse cx="582" cy="386" rx="40" ry="12" fill="{c["food"]}" opacity=".9"/>'
                   f'<circle cx="632" cy="384" r="11" fill="{c["veg"]}"/><circle cx="618" cy="380" r="8" fill="{c["veg"]}"/>')
    if parts["steam"]:
        for x in (566, 598, 630):
            line([(x, 352), (x - 8, 336), (x + 4, 320), (x - 4, 306)], D, c["steamC"], wob * .6)
    if parts["glass"]:
        line([(800, 330), (806, 420), (850, 420), (856, 330)], W)
        out.append(f'<path d="M808 372 L812 416 L844 416 L849 372 Z" fill="{c["water"]}" opacity=".75"/>')
        line([(800, 330), (856, 330)], D, amp=wob * .5)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="480" viewBox="0 0 1200 480">'
            f'<rect width="1200" height="480" fill="{c["bg"]}"/>' + "".join(out) + "</svg>")


# --- the other categories, same minimal style as the Eating Out doodle ------------------
def doodle_scene(category: str, spec: dict | None = None) -> tuple[str, int]:
    """A simple stickman scene per category. Uses the Eating Out spec for pen, face and
    colours so the set matches. Returns (svg, number_of_strokes)."""
    p = {**DOODLE_DEFAULT, **(spec or {})}
    c = {**DOODLE_DEFAULT["colors"], **(p.get("colors") or {})}
    r = _mulberry32(int(p["seed"]))
    W = p["width"]
    D = p["width"] if p["even"] else p["detail"]
    wob = p["wobble"]
    ink, bg = c["ink"], c["bg"]
    out: list[str] = []
    strokes = [0]

    def g(v):
        return f"{v:g}"

    def line(pts, w=None, fill="none"):
        strokes[0] += 1
        out.append(f'<path d="{_js_wobble(pts, r, wob)}" fill="{fill}" stroke="{ink}" '
                   f'stroke-width="{g(w or W)}" stroke-linecap="round" stroke-linejoin="round"/>')

    def ring(cx, cy, rx, ry, w=None, fill="none", start=0.0, end=2 * math.pi, n=28):
        line(_ellipse_pts(cx, cy, rx, ry, n, start, end), w, fill)

    def figure(cx, hy=120, legs=True, ground=True):
        """Head, face, body and (optionally) legs; arms are drawn per scene."""
        h = p["head"]
        ring(cx, hy, h, h * 1.1)
        out.append(f'<ellipse cx="{g(cx - h * .35)}" cy="{hy - 16}" rx="{g(p["eyes"])}" ry="{g(p["eyes"] * 1.5)}" fill="{ink}"/>'
                   f'<ellipse cx="{g(cx + h * .38)}" cy="{hy - 16}" rx="{g(p["eyes"])}" ry="{g(p["eyes"] * 1.5)}" fill="{ink}"/>')
        ring(cx + 1, hy + 12, p["smile"], p["smile"] * .76, D, start=.15, end=math.pi - .15, n=14)
        neck = hy + h * 1.1
        hip = neck + 140
        line([(cx, neck), (cx, hip)])
        if legs:
            line([(cx, hip), (cx - 38, 440)])
            line([(cx, hip), (cx + 38, 440)])
        if ground:
            line([(cx - 300, 446), (cx + 300, 446)])
        return neck + 30, hip   # shoulder y, hip y

    if category == "Groceries":
        sh, _ = figure(540)
        line([(540, sh), (480, sh + 80), (470, sh + 140)])            # free arm down
        ring(690, 205, 15, 62, D)                                      # baguette (behind the bag)
        line([(730, 250), (722, 196), (744, 172)], D)                  # leafy greens
        line([(742, 250), (762, 200), (784, 192)], D)
        line([(540, sh), (600, sh + 50), (640, 260)])                  # arm to the bag
        line([(625, 250), (790, 250), (775, 400), (640, 400), (625, 250)], fill=bg)   # bag
    elif category == "Shopping":
        sh, _ = figure(600)
        line([(600, sh), (520, sh + 60), (470, sh + 110)])
        line([(600, sh), (680, sh + 60), (730, sh + 110)])
        line([(410, 300), (520, 300), (530, 410), (400, 410), (410, 300)], fill=bg)   # bag left
        ring(465, 300, 26, 34, D, start=math.pi, end=2 * math.pi, n=14)
        line([(680, 300), (790, 300), (800, 410), (670, 410), (680, 300)], fill=bg)   # bag right
        ring(735, 300, 26, 34, D, start=math.pi, end=2 * math.pi, n=14)
    elif category == "Transport":
        # stickman riding a bike
        ring(470, 370, 66, 66)                                         # back wheel
        ring(760, 370, 66, 66)                                         # front wheel
        line([(470, 370), (600, 370), (560, 272), (470, 370)])         # back triangle
        line([(560, 272), (700, 272), (600, 370)])                     # top + down tube
        line([(700, 272), (760, 370)])                                 # fork
        line([(700, 272), (712, 236), (742, 236)])                     # handlebar
        line([(536, 266), (584, 266)])                                 # seat
        h = p["head"] * .8
        hx, hy = 640, 118
        ring(hx, hy, h, h * 1.1)
        out.append(f'<ellipse cx="{g(hx - h * .35)}" cy="{hy - 14}" rx="{g(p["eyes"])}" ry="{g(p["eyes"] * 1.5)}" fill="{ink}"/>'
                   f'<ellipse cx="{g(hx + h * .38)}" cy="{hy - 14}" rx="{g(p["eyes"])}" ry="{g(p["eyes"] * 1.5)}" fill="{ink}"/>')
        ring(hx + 1, hy + 10, p["smile"] * .85, p["smile"] * .65, D, start=.15, end=math.pi - .15, n=14)
        line([(628, hy + h * 1.1), (566, 262)])                        # body leaning forward
        line([(612, 200), (730, 236)])                                 # arm to the handlebar
        line([(566, 262), (640, 320), (612, 384)])                     # leg to the pedal
        line([(330, 438), (900, 438)])                                 # road
    elif category == "Entertainment":
        sh, _ = figure(560)
        line([(560, sh), (620, sh + 70), (670, sh + 40)])              # arm holding popcorn
        line([(560, sh), (500, sh + 70), (470, sh + 30)])              # waving arm
        line([(640, 210), (760, 210), (740, 340), (660, 340), (640, 210)], fill=bg)  # bucket
        line([(680, 214), (688, 336)], D)                              # stripes
        line([(720, 214), (712, 336)], D)
        for cx in (662, 700, 738):                                     # popcorn
            ring(cx, 200, 22, 18, D, start=math.pi, end=2 * math.pi, n=12)
    elif category == "Gifts":
        sh, _ = figure(600)
        line([(600, sh), (530, sh + 60), (505, 350)])                  # arms hold the box sides
        line([(600, sh), (670, sh + 60), (695, 350)])
        line([(500, 300), (700, 300), (700, 410), (500, 410), (500, 300)], fill=bg)  # box
        line([(600, 300), (600, 410)], D)                              # ribbon
        line([(500, 350), (700, 350)], D)
        ring(574, 284, 26, 16, D, fill=bg)                             # bow on the lid
        ring(626, 284, 26, 16, D, fill=bg)
    else:
        sh, _ = figure(600)
        line([(600, sh), (530, sh + 90)])
        line([(600, sh), (670, sh + 90)])
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="480" viewBox="0 0 1200 480">'
           f'<rect width="1200" height="480" fill="{bg}"/>' + "".join(out) + "</svg>")
    return svg, strokes[0]
