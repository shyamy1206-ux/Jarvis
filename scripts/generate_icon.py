"""Generate a crisp, minimal blue-and-white JARVIS Windows app icon (.ico) via Pillow."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Iterable

DEFAULT_ICON_PATH = Path(__file__).resolve().parent.parent / "pc_agent" / "assets" / "jarvis.ico"
DEFAULT_SIZES = (16, 32, 48, 64, 128, 256)


def render_jarvis_icon(size: int = 512):
    """Render a minimal vector-style blue-and-white JARVIS badge at high resolution."""
    from PIL import Image, ImageDraw

    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    # Build a crisp vertical/diagonal blue gradient clipped to a rounded squircle
    margin = int(size * 0.06)
    corner = int(size * 0.22)
    mask = Image.new("L", (size, size), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        (margin, margin, size - margin, size - margin),
        radius=corner,
        fill=255,
    )

    grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = grad.load()
    c_top = (59, 130, 246)     # #3b82f6
    c_mid = (37, 99, 235)      # #2563eb
    c_bot = (29, 78, 216)      # #1d4ed8
    span = max(1, (size - 2 * margin) * 2)
    for y in range(margin, size - margin + 1):
        for x in range(margin, size - margin + 1):
            t = max(0.0, min(1.0, ((x - margin) + (y - margin)) / span))
            if t < 0.5:
                k = t * 2.0
                r = int(c_top[0] + (c_mid[0] - c_top[0]) * k)
                g = int(c_top[1] + (c_mid[1] - c_top[1]) * k)
                b = int(c_top[2] + (c_mid[2] - c_top[2]) * k)
            else:
                k = (t - 0.5) * 2.0
                r = int(c_mid[0] + (c_bot[0] - c_mid[0]) * k)
                g = int(c_mid[1] + (c_bot[1] - c_mid[1]) * k)
                b = int(c_mid[2] + (c_bot[2] - c_mid[2]) * k)
            if 0 <= x < size and 0 <= y < size:
                px[x, y] = (r, g, b, 255)

    canvas.paste(grad, (0, 0), mask)

    # Subtle translucent white highlight rim right along the inside edge
    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    rim_inset = margin + size * 0.008
    odraw.rounded_rectangle(
        (rim_inset, rim_inset, size - rim_inset, size - rim_inset),
        radius=int(corner * 0.96),
        outline=(255, 255, 255, 90),
        width=max(2, int(size * 0.01)),
    )

    cx = size / 2.0
    cy = size / 2.0

    # Shared ring centerline so arcs, guide ring, and nodes align identically
    r_mid = size * 0.285
    w_guide = max(2, int(size * 0.018))
    odraw.ellipse(
        (cx - r_mid - w_guide / 2, cy - r_mid - w_guide / 2, cx + r_mid + w_guide / 2, cy + r_mid + w_guide / 2),
        outline=(219, 234, 254, 110),
        width=w_guide,
    )

    # Precision segmented orbital arcs in pure white (centered on r_mid)
    w_arc = max(3, int(size * 0.05))
    arc_box = (cx - r_mid - w_arc / 2, cy - r_mid - w_arc / 2, cx + r_mid + w_arc / 2, cy + r_mid + w_arc / 2)
    for start_deg, end_deg in ((208, 332), (28, 152)):
        odraw.arc(arc_box, start=start_deg, end=end_deg, fill=(255, 255, 255, 255), width=w_arc)
        # Round end-caps strictly centered on r_mid
        cap_r = w_arc / 2.0
        for deg in (start_deg, end_deg):
            rad = math.radians(deg)
            ex = cx + r_mid * math.cos(rad)
            ey = cy + r_mid * math.sin(rad)
            odraw.ellipse((ex - cap_r, ey - cap_r, ex + cap_r, ey + cap_r), fill=(255, 255, 255, 255))

    # Crisp side nodes aligned cleanly on the horizontal centerline
    node_r = size * 0.032
    for side in (-1.0, 1.0):
        nx = cx + side * r_mid
        ny = cy
        odraw.ellipse((nx - node_r, ny - node_r, nx + node_r, ny + node_r), fill=(255, 255, 255, 255))

    # Inner pure white ring + deep blue iris + glowing white center dot
    r_inner = size * 0.168
    odraw.ellipse(
        (cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner),
        fill=(255, 255, 255, 250),
    )

    r_core = size * 0.095
    odraw.ellipse(
        (cx - r_core, cy - r_core, cx + r_core, cy + r_core),
        fill=(37, 99, 235, 255),
    )

    r_dot = size * 0.042
    odraw.ellipse(
        (cx - r_dot, cy - r_dot, cx + r_dot, cy + r_dot),
        fill=(255, 255, 255, 255),
    )

    canvas = Image.alpha_composite(canvas, overlay)
    return canvas


def generate_ico(
    output_path: str | Path = DEFAULT_ICON_PATH,
    *,
    sizes: Iterable[int] = DEFAULT_SIZES,
    preview_png: str | Path | None = None,
) -> Path:
    """Write a multi-resolution Windows .ico file using supersampled Pillow rendering."""
    from PIL import Image

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    size_list = sorted({int(s) for s in sizes if int(s) > 0}, reverse=True)
    if not size_list:
        raise ValueError("At least one positive icon size is required.")

    master = render_jarvis_icon(512)
    master.save(
        str(out),
        format="ICO",
        sizes=[(s, s) for s in sorted(size_list)],
    )

    if preview_png is not None:
        p = Path(preview_png)
        p.parent.mkdir(parents=True, exist_ok=True)
        master.resize((256, 256), Image.Resampling.LANCZOS).save(str(p), format="PNG")

    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate JARVIS Windows .ico icon")
    parser.add_argument("--out", default=str(DEFAULT_ICON_PATH), help="Output .ico path")
    parser.add_argument("--preview-png", default=None, help="Optional preview PNG path")
    args = parser.parse_args()
    out = generate_ico(args.out, preview_png=args.preview_png)
    print(f"Generated icon: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
