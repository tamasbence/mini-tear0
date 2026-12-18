"""Tiny server-side SVG charts (no frontend build, no plotting library)."""

from __future__ import annotations

from html import escape

import numpy as np

BLOCK_COLOUR = "#2a6fdb"
REFERENCE_COLOUR = "#222"


def histogram(values, reference=None, *, title: str = "", x_labels: tuple[str, str] | None = None,
              width: int = 360, height: int = 160) -> str:
    """Bars for this block, a step line for the reference mean."""
    values = _clean(values)
    ref = _clean(reference) if reference is not None else None
    n = len(values)
    top = max(values.max(initial=0), ref.max(initial=0) if ref is not None else 0) or 1.0
    pad_l, pad_b, pad_t = 6, 16, 18
    plot_w, plot_h = width - 2 * pad_l, height - pad_b - pad_t
    bw = plot_w / max(n, 1)
    y = lambda v: pad_t + plot_h * (1 - v / top)  # noqa: E731
    parts = [_open(width, height, title)]
    for i, v in enumerate(values):
        parts.append(f'<rect x="{pad_l + i * bw + 0.5:.1f}" y="{y(v):.1f}" width="{max(bw - 1, 0.5):.1f}" '
                     f'height="{pad_t + plot_h - y(v):.1f}" fill="{BLOCK_COLOUR}" opacity="0.75"/>')
    if ref is not None and len(ref) == n:
        pts = []
        for i, v in enumerate(ref):
            pts += [f"{pad_l + i * bw:.1f},{y(v):.1f}", f"{pad_l + (i + 1) * bw:.1f},{y(v):.1f}"]
        parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{REFERENCE_COLOUR}" stroke-width="1.5"/>')
    if x_labels:
        parts.append(f'<text x="{pad_l}" y="{height - 3}" font-size="10">{escape(x_labels[0])}</text>')
        parts.append(f'<text x="{width - pad_l}" y="{height - 3}" font-size="10" text-anchor="end">'
                     f'{escape(x_labels[1])}</text>')
    return "".join(parts) + "</svg>"


def heatmap(values, shape: tuple[int, int], *, title: str = "", diverging: bool = False,
            width: int = 360, height: int = 200) -> str:
    """eta (rows) x phi (columns) map. `diverging`: values are ratios around 1 (red deficit, blue excess)."""
    grid = _clean(values).reshape(shape)
    rows, cols = shape
    pad_t = 18
    cw, ch = width / cols, (height - pad_t) / rows
    top = grid.max() or 1.0
    parts = [_open(width, height, title)]
    for r in range(rows):
        for c in range(cols):
            v = grid[r, c]
            parts.append(f'<rect x="{c * cw:.1f}" y="{pad_t + (rows - 1 - r) * ch:.1f}" width="{cw:.1f}" '
                         f'height="{ch:.1f}" fill="{_ratio_colour(v) if diverging else _seq_colour(v / top)}">'
                         f'<title>eta bin {r}, phi bin {c}: {v:.3g}</title></rect>')
    return "".join(parts) + "</svg>"


def line_chart(series: dict[str, list[float]], *, title: str = "", y_label: str = "",
               width: int = 560, height: int = 180) -> str:
    colours = ["#2a6fdb", "#d9480f", "#2b8a3e", "#862e9c"]
    pad_l, pad_b, pad_t = 40, 14, 18
    plot_w, plot_h = width - pad_l - 8, height - pad_b - pad_t
    top = max((max(s, default=0) for s in series.values()), default=0) or 1.0
    parts = [_open(width, height, title),
             f'<text x="2" y="{pad_t + 10}" font-size="10">{top:.3g}</text>',
             f'<text x="2" y="{pad_t + plot_h}" font-size="10">0</text>',
             f'<text x="{pad_l}" y="{height - 2}" font-size="10">{escape(y_label)}</text>']
    for k, (name, ys) in enumerate(series.items()):
        if not ys:
            continue
        step = plot_w / max(len(ys) - 1, 1)
        pts = " ".join(f"{pad_l + i * step:.1f},{pad_t + plot_h * (1 - v / top):.1f}" for i, v in enumerate(ys))
        colour = colours[k % len(colours)]
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{colour}" stroke-width="1.5"/>')
        parts.append(f'<text x="{width - 8}" y="{pad_t + 12 * (k + 1)}" font-size="10" text-anchor="end" '
                     f'fill="{colour}">{escape(name)}</text>')
    return "".join(parts) + "</svg>"


def _open(width: int, height: int, title: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" class="chart"><text x="4" y="12" font-size="11" '
            f'font-weight="bold">{escape(title)}</text>')


def _clean(values) -> np.ndarray:
    arr = np.array([np.nan if v is None else v for v in values], dtype=float)
    return np.nan_to_num(arr, nan=0.0)


def _seq_colour(t: float) -> str:
    t = float(np.clip(t, 0, 1))
    return f"rgb({int(245 - 200 * t)},{int(248 - 150 * t)},{int(255 - 60 * t)})"


def _ratio_colour(ratio: float) -> str:
    d = float(np.clip(ratio - 1.0, -1, 1))
    if d < 0:
        return f"rgb(255,{int(255 + 200 * d)},{int(255 + 200 * d)})"
    return f"rgb({int(255 - 200 * d)},{int(255 - 200 * d)},255)"
