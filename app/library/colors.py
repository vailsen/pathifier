"""Colour helpers shared with the browser (keep in sync with ``tourShade`` in
``app/static/js/pathifier_data.js``; ``tests/test_colors.py`` compares both)."""

import math

SHADES = (0.0, -0.18, 0.16, -0.32, 0.3)


def _hash(item_id: int) -> int:
    h = item_id & 0xFFFFFFFF
    h = ((h ^ (h >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    h = ((h ^ (h >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    return h ^ (h >> 16)


def tour_shade(hex_color: str, item_id: int, spread: float = 1.0) -> str:
    """A tour's own lighter/darker shade of its type colour (the hue never changes)."""
    value = hex_color.lstrip("#")
    if len(value) != 6:
        return hex_color
    try:
        n = int(value, 16)
    except ValueError:
        return hex_color
    k = SHADES[_hash(item_id) % len(SHADES)] * spread
    r, g, b = (n >> 16) & 255, (n >> 8) & 255, n & 255
    if (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255 > 0.5:
        k = -abs(k)  # light colours only get darker: contrast on the map

    def ch(c: int) -> int:
        v = c * (1 + k) if k < 0 else c + (255 - c) * k
        return max(0, min(255, math.floor(v + 0.5)))  # like JavaScript's Math.round

    return "#" + "".join(f"{ch(c):02x}" for c in (r, g, b))
