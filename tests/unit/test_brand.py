"""The shared brand mark: valid SVG, three leaves, one palette for the desktop app and the web edition."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from shiftsync import brand

SVG = "{http://www.w3.org/2000/svg}"


def test_logo_svg_is_well_formed_with_three_leaves():
    root = ET.fromstring(brand.logo_svg(64))
    fills = [p.get("fill") for p in root.iter(f"{SVG}path") if p.get("fill")]
    assert fills == list(brand.LEAVES)
    assert root.find(f"{SVG}rect") is not None and root.find(f"{SVG}circle") is not None


def test_leaves_are_rotated_copies_of_one_leaf():
    leaves = brand.leaf_paths(100.0)
    assert len(leaves) == 3
    cx = cy = 50.0
    radii = [round(((lf.segments[0][2][0] - cx) ** 2 + (lf.segments[0][2][1] - cy) ** 2) ** 0.5, 6) for lf in leaves]
    assert len(set(radii)) == 1  # every tip is the same distance from the centre


def test_leaf_bullet_and_favicon():
    ET.fromstring(brand.leaf_icon_svg(22))
    uri = brand.favicon_data_uri()
    assert uri.startswith("data:image/svg+xml,") and "%3Csvg" in uri
