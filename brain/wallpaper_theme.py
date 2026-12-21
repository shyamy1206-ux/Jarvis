"""Dynamic wallpaper-matched multi-color Liquid Glass palette extractor (local Windows only).

Safely skipped on Linux/macOS/Render cloud (returns the refined pearl-opal iridescent stack
without reading or leaking any host file paths).
"""

from __future__ import annotations

import base64
import colorsys
import io
import sys
from pathlib import Path
from typing import Any

# Refined pearl-opal iridescent stack (zero hardcoded blue/cyan/navy)
PEARL_OPAL_STACK: dict[str, str] = {
    "source": "pearl_opal",
    "primary": "#E6DDD4",       # Warm silver-champagne pearl
    "secondary": "#D9C4C8",     # Whisper blush-pearl
    "tertiary": "#F5EFE6",      # Luminous ivory-gold sheen
    "rim_warm": "#FFF9F0",      # Top-left warm pearl rim
    "rim_cool": "#CFC8D8",      # Bottom-right mist-lavender dispersion
    "deep_base": "#17151A",     # Muted plum-graphite base (never flat black/navy)
    "glass_tint": "rgba(24, 21, 28, 0.22)",
    "text_primary": "#FAF7F4",
    "text_muted": "#C4BCC4",
    "state_online": "#9BE2B6",
    "state_thinking": "#E8CFA4",
    "state_warn": "#E5989B",
}


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


def _hsl_to_hex(h: float, s: float, l: float) -> str:
    h = h % 1.0
    s = max(0.0, min(1.0, s))
    l = max(0.0, min(1.0, l))
    r, g, b = colorsys.hls_to_rgb(h, l, s)
    return _rgb_to_hex(round(r * 255), round(g * 255), round(b * 255))


def _hex_to_hsl(hex_color: str) -> tuple[float, float, float]:
    c = hex_color.lstrip("#")
    r = int(c[0:2], 16) / 255.0
    g = int(c[2:4], 16) / 255.0
    b = int(c[4:6], 16) / 255.0
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    return h, s, l


def _hue_dist_deg(h1: float, h2: float) -> float:
    d = abs((h1 - h2) % 1.0)
    return min(d, 1.0 - d) * 360.0


def build_harmonic_stack(
    primary_hsl: tuple[float, float, float],
    secondary_hsl: tuple[float, float, float] | None = None,
    tertiary_hsl: tuple[float, float, float] | None = None,
    source: str = "wallpaper",
) -> dict[str, str]:
    """Build a tasteful 5-role multi-color Liquid Glass stack enforcing hue diversity."""
    ph, ps, pl = primary_hsl
    # Keep saturation and lightness refined (luxury multi-tone, never garish neon)
    ps = max(0.28, min(0.76, ps))
    pl = max(0.52, min(0.74, pl))

    # Smart Diversity Rule: guarantee distinct Secondary (~42°-130° shifted) & Tertiary
    if secondary_hsl is None or _hue_dist_deg(ph, secondary_hsl[0]) < 32.0 or secondary_hsl[1] < 0.14:
        sh, ss, sl = (ph + 0.16) % 1.0, max(0.26, min(0.66, ps * 0.9)), max(0.50, min(0.72, pl - 0.04))
    else:
        sh, ss, sl = secondary_hsl[0], max(0.26, min(0.70, secondary_hsl[1])), max(0.50, min(0.74, secondary_hsl[2]))

    if (
        tertiary_hsl is None
        or _hue_dist_deg(ph, tertiary_hsl[0]) < 28.0
        or _hue_dist_deg(sh, tertiary_hsl[0]) < 28.0
        or tertiary_hsl[1] < 0.12
    ):
        th, ts, tl = (ph + 0.36) % 1.0, max(0.24, min(0.60, ps * 0.78)), 0.78
    else:
        th, ts, tl = tertiary_hsl[0], max(0.24, min(0.62, tertiary_hsl[1])), max(0.68, min(0.84, tertiary_hsl[2]))

    # Deep atmospheric complementary base (muted dark tint, never pure #000 or navy)
    dh = (ph + 0.5) % 1.0 if ps > 0.2 else ph
    deep_base = _hsl_to_hex(dh, min(0.24, ps * 0.38), 0.085)
    dr, dg, db = colorsys.hls_to_rgb(dh, 0.09, min(0.22, ps * 0.35))

    return {
        "source": source,
        "primary": _hsl_to_hex(ph, ps, pl),
        "secondary": _hsl_to_hex(sh, ss, sl),
        "tertiary": _hsl_to_hex(th, ts, tl),
        "rim_warm": _hsl_to_hex((th + 0.04) % 1.0, 0.28, 0.93),
        "rim_cool": _hsl_to_hex((sh - 0.05) % 1.0, 0.30, 0.80),
        "deep_base": deep_base,
        "glass_tint": f"rgba({int(dr * 255)}, {int(dg * 255)}, {int(db * 255)}, 0.24)",
        "text_primary": "#FAF7F5",
        "text_muted": _hsl_to_hex(sh, 0.16, 0.76),
        "state_online": _hsl_to_hex(0.39, 0.52, 0.68),
        "state_thinking": _hsl_to_hex(th, min(0.55, ts), 0.76),
        "state_warn": _hsl_to_hex(0.98, 0.58, 0.72),
    }


def _read_windows_wallpaper_path() -> Path | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as key:
            val, _ = winreg.QueryValueEx(key, "WallPaper")
            if val:
                p = Path(str(val))
                if p.is_file():
                    return p
    except Exception:  # noqa: BLE001
        return None
    return None


def _read_windows_dwm_accent() -> tuple[float, float, float] | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            val, _ = winreg.QueryValueEx(key, "ColorizationColor")
            argb = int(val) & 0xFFFFFFFF
            r = ((argb >> 16) & 0xFF) / 255.0
            g = ((argb >> 8) & 0xFF) / 255.0
            b = (argb & 0xFF) / 255.0
            h, l, s = colorsys.rgb_to_hls(r, g, b)
            return h, s, l
    except Exception:  # noqa: BLE001
        return None


def _extract_palette_and_preview(wallpaper_path: Path, include_preview: bool = True) -> dict[str, Any]:
    from PIL import Image, ImageFilter

    with Image.open(str(wallpaper_path)) as raw:
        img = raw.convert("RGB")
        # Bucket hues into 24 bins (15° each) so we pick genuinely distinct hue clusters
        sample = img.resize((96, 54), Image.Resampling.BILINEAR)
        bins: dict[int, list[tuple[float, float, float]]] = {}
        for r, g, b in sample.getdata():
            h, l, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
            if l < 0.08 or l > 0.92 or s < 0.12:
                continue
            b_idx = int(h * 24) % 24
            bins.setdefault(b_idx, []).append((h, s, l))

        ranked = sorted(bins.items(), key=lambda kv: len(kv[1]), reverse=True)
        picked: list[tuple[float, float, float]] = []
        for _, pixels in ranked:
            avg_h = sum(p[0] for p in pixels) / len(pixels)
            avg_s = sum(p[1] for p in pixels) / len(pixels)
            avg_l = sum(p[2] for p in pixels) / len(pixels)
            if all(_hue_dist_deg(avg_h, prev[0]) >= 34.0 for prev in picked):
                picked.append((avg_h, avg_s, avg_l))
            if len(picked) >= 3:
                break

        if not picked:
            stack = dict(PEARL_OPAL_STACK)
        else:
            stack = build_harmonic_stack(
                picked[0],
                picked[1] if len(picked) > 1 else None,
                picked[2] if len(picked) > 2 else None,
                source="windows_wallpaper",
            )

        if include_preview:
            preview = img.resize((320, 180), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=10))
            buf = io.BytesIO()
            preview.save(buf, format="JPEG", quality=68)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            stack["preview_data_url"] = f"data:image/jpeg;base64,{b64}"
        return stack


def get_wallpaper_theme(*, include_preview: bool = True) -> dict[str, Any]:
    """Return the dynamic wallpaper-matched color stack (never exposes filesystem paths)."""
    if sys.platform != "win32":
        return dict(PEARL_OPAL_STACK)

    wp = _read_windows_wallpaper_path()
    if wp is not None:
        try:
            return _extract_palette_and_preview(wp, include_preview=include_preview)
        except Exception:  # noqa: BLE001
            pass

    accent = _read_windows_dwm_accent()
    if accent is not None:
        return build_harmonic_stack(accent, source="windows_dwm_accent")

    return dict(PEARL_OPAL_STACK)
