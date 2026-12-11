"""ShiftFlow brand: palette and the logo mark, with no Qt dependency so the desktop app and the web edition share it.

The mark is a "leaf cycle": three leaves turning around one centre, one for each shift (day, evening, night). It reads
as growth and sustainability and, because the leaves chase each other, as the weekly rotation S1 -> S2 -> S3 -> S1.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Point = tuple[float, float]

# Palette (light). Names describe the colour, values are what every surface uses.
FOREST = "#14432F"  # header, navigation, headings
CANOPY = "#1E6B47"  # primary action
FERN = "#2F8A56"  # hover / highlights
LEAF = "#5DAE6B"  # success, positive bars
SAGE = "#EEF3EC"  # page background
MOSS_LINE = "#CFDCCB"  # borders
SUN = "#E3A93A"  # evening shift, attention
RIVER = "#3D8DB5"  # day shift
DUSK = "#6E66B8"  # night shift
CLAY = "#B4472F"  # problems

TILE = ("#123D2A", "#2F8A56")  # logo tile gradient, top-left to bottom-right
LEAVES = ("#D7F0CF", "#9ED58A", "#F2C95C")  # the three leaves: fresh, leaf, sun
HUB = "#FFFFFF"

# Leaf outline in leaf-local units (u along the leaf, v across it), tile = 1 x 1, centre (0.5, 0.5).
_BASE, _TIP = (0.065, 0.0), (0.445, 0.0)
_UPPER = ((0.12, 0.215), (0.36, 0.20))  # controls from base to tip (the full side of the leaf)
_LOWER = ((0.34, -0.02), (0.16, -0.075))  # controls from tip back to base (the slim side): the pinwheel twist
_VEIN_END = 0.36
_START_DEG = 90.0  # first leaf points up


def _pt(u: float, v: float, deg: float, size: float) -> tuple[float, float]:
    a = math.radians(deg)
    x = 0.5 + u * math.cos(a) - v * math.sin(a)
    y = 0.5 - (u * math.sin(a) + v * math.cos(a))
    return x * size, y * size


@dataclass(frozen=True)
class Leaf:
    colour: str
    start: Point
    segments: list[tuple[Point, Point, Point]]  # cubic Bezier segments: control 1, control 2, end
    vein: tuple[Point, Point]


def leaf_paths(size: float) -> list[Leaf]:
    """For each leaf: its colour, the outline (start + cubic segments) and the vein, in pixels."""
    out: list[Leaf] = []
    for i, colour in enumerate(LEAVES):
        deg = _START_DEG - i * 120.0  # clockwise, like a clock moving through the day

        def p(u: float, v: float, deg: float = deg) -> tuple[float, float]:
            return _pt(u, v, deg, size)

        segs = [(p(*_UPPER[0]), p(*_UPPER[1]), p(*_TIP)), (p(*_LOWER[0]), p(*_LOWER[1]), p(*_BASE))]
        out.append(Leaf(colour, p(*_BASE), segs, (p(_BASE[0] + 0.05, 0.02), p(_VEIN_END, 0.06))))
    return out


def logo_svg(size: int = 64, tile: bool = True, title: str = "ShiftFlow") -> str:
    """The mark as a self-contained SVG string (used inline by the web edition and for the favicon)."""
    s = float(size)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" '
             f'role="img" aria-label="{title}">']
    if tile:
        parts.append('<defs><linearGradient id="sfTile" x1="0" y1="0" x2="1" y2="1">'
                     f'<stop offset="0" stop-color="{TILE[0]}"/><stop offset="1" stop-color="{TILE[1]}"/></linearGradient></defs>')
        parts.append(f'<rect x="{s*0.02:.2f}" y="{s*0.02:.2f}" width="{s*0.96:.2f}" height="{s*0.96:.2f}" rx="{s*0.26:.2f}" fill="url(#sfTile)"/>')
    for leaf in leaf_paths(s):
        d = f"M{leaf.start[0]:.2f} {leaf.start[1]:.2f}" + "".join(
            f"C{a[0]:.2f} {a[1]:.2f} {b[0]:.2f} {b[1]:.2f} {c[0]:.2f} {c[1]:.2f}" for a, b, c in leaf.segments) + "Z"
        parts.append(f'<path d="{d}" fill="{leaf.colour}"/>')
        (x1, y1), (x2, y2) = leaf.vein
        parts.append(f'<path d="M{x1:.2f} {y1:.2f}L{x2:.2f} {y2:.2f}" stroke="{TILE[0]}" stroke-opacity=".35" '
                     f'stroke-width="{max(0.7, s*0.016):.2f}" stroke-linecap="round"/>')
    parts.append(f'<circle cx="{s/2:.2f}" cy="{s/2:.2f}" r="{s*0.048:.2f}" fill="{HUB}"/>')
    parts.append("</svg>")
    return "".join(parts)


def leaf_icon_svg(size: int = 22, colour: str = FERN) -> str:
    """A single leaf of the mark, fitted to its own box, used as a list bullet."""
    first = leaf_paths(100.0)[0]
    pts = [first.start] + [pt for seg in first.segments for pt in seg]
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    side = max(x1 - x0, y1 - y0) * 1.1
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    d = f"M{first.start[0]:.1f} {first.start[1]:.1f}" + "".join(
        f"C{a[0]:.1f} {a[1]:.1f} {b[0]:.1f} {b[1]:.1f} {c[0]:.1f} {c[1]:.1f}" for a, b, c in first.segments) + "Z"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
            f'viewBox="{cx - side / 2:.1f} {cy - side / 2:.1f} {side:.1f} {side:.1f}" aria-hidden="true">'
            f'<g transform="rotate(35 {cx:.1f} {cy:.1f})"><path d="{d}" fill="{colour}"/></g></svg>')


def favicon_data_uri() -> str:
    from urllib.parse import quote
    return "data:image/svg+xml," + quote(logo_svg(64))
