"""Background PowerPoint (.pptx) deck generator using Gemini + python-pptx.

Runs completely headless with zero Microsoft PowerPoint GUI automation so it
works reliably even when the Windows laptop screen is locked.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Anchor output and optional template directories to the repository root (D:\jarvis\jarvis).
_REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = (_REPO_ROOT / "generated_decks").resolve()
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
TEMPLATE_PATH = (_REPO_ROOT / "templates" / "jarvis_default.pptx").resolve()

PPTX_MIME = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
)
SAFE_PPT_FILENAME_RE = re.compile(r"^[a-z0-9-]+-[a-f0-9]{8}\.pptx$")

# Minimal blue-and-white palette matching the Jarvis aesthetic.
_DARK_NAVY = RGBColor(0x0A, 0x25, 0x40)
_ACCENT_BLUE = RGBColor(0x0B, 0x57, 0xD0)
_SUBTITLE_BLUE = RGBColor(0xCB, 0xDE, 0xFF)
_BODY_GRAY = RGBColor(0x2B, 0x2F, 0x36)
_MUTED_GRAY = RGBColor(0x64, 0x74, 0x8B)
_WHITE = RGBColor(0xFF, 0xFF, 0xFF)


class SlideContent(BaseModel):
    """Single content slide structure returned by Gemini."""

    title: str = Field(description="Short slide heading, max 8 words")
    bullets: list[str] = Field(description="3 to 5 concise bullet points")
    speaker_notes: str = Field(description="1 to 2 sentence spoken note")


class PresentationPlan(BaseModel):
    """Top-level structured presentation plan returned by Gemini."""

    deck_title: str = Field(description="Clear title for the presentation")
    subtitle: str = Field(description="Short subtitle")
    slides: list[SlideContent] = Field(description="Content slides in order")


def _safe_slug(text: str) -> str:
    """Convert arbitrary user or LLM text into a safe lowercase filename slug."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    return (slug[:40].rstrip("-") or "presentation")


def _clamp_slide_count(num_slides: int) -> int:
    try:
        value = int(num_slides)
    except (TypeError, ValueError):
        value = 6
    return max(3, min(12, value))


def _resolve_output_dir(output_dir: Path | None = None) -> Path:
    target = (output_dir or OUTPUT_DIR).resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def validate_ppt_filename(filename: str, output_dir: Path | None = None) -> Path | None:
    """Strictly validate a generated deck filename and ensure it stays inside OUTPUT_DIR."""
    name = (filename or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    if not SAFE_PPT_FILENAME_RE.match(name):
        return None
    base_dir = _resolve_output_dir(output_dir)
    candidate = (base_dir / name).resolve()
    if base_dir not in candidate.parents:
        return None
    return candidate


def _generate_plan_with_gemini(
    topic: str,
    num_slides: int,
    *,
    api_key: str | None = None,
    model_id: str | None = None,
) -> PresentationPlan:
    """Request a strict JSON PresentationPlan from Gemini via google-genai."""
    resolved_model = (
        model_id
        or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        or "gemini-3.5-flash-lite"
    ).strip()
    resolved_key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    content_slides = max(2, num_slides - 1)

    client_kwargs: dict[str, Any] = {}
    if resolved_key:
        client_kwargs["api_key"] = resolved_key

    # Note: intentionally omit deprecated sampling params (temperature, top_p, top_k).
    config = types.GenerateContentConfig(
        system_instruction=(
            "You design concise PowerPoint slides. Keep each bullet under "
            "14 words, avoid markdown symbols like ** or #, and include "
            "brief natural speaker notes for every content slide."
        ),
        response_mime_type="application/json",
        response_schema=PresentationPlan,
    )

    with genai.Client(**client_kwargs) as client:
        response = client.models.generate_content(
            model=resolved_model,
            contents=(
                f"Create a clear, engaging presentation about: {topic.strip()}. "
                f"Generate exactly {content_slides} content slides "
                "(the title slide is added automatically)."
            ),
            config=config,
        )

    raw_text = (getattr(response, "text", None) or "").strip()
    if not raw_text:
        raise RuntimeError("Gemini returned an empty presentation plan.")
    return PresentationPlan.model_validate_json(raw_text)


def build_pptx_from_plan(
    plan: PresentationPlan,
    *,
    output_dir: Path | None = None,
    template_path: Path | None = None,
) -> dict[str, Any]:
    """Render a styled 16:9 .pptx file from a PresentationPlan without GUI automation."""
    chosen_template = template_path if template_path is not None else TEMPLATE_PATH
    if chosen_template and chosen_template.is_file():
        prs = Presentation(str(chosen_template))
    else:
        prs = Presentation()
        prs.slide_width = Inches(13.333)  # 16:9 widescreen
        prs.slide_height = Inches(7.5)

    blank_layout = prs.slide_layouts[6] if len(prs.slide_layouts) > 6 else prs.slide_layouts[-1]

    # Slide 1: Dark-blue title slide
    title_slide = prs.slides.add_slide(blank_layout)
    bg = title_slide.background.fill
    bg.solid()
    bg.fore_color.rgb = _DARK_NAVY

    # Subtle left accent bar on title slide
    title_accent = title_slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(2.35), Inches(0.12), Inches(2.6)
    )
    title_accent.fill.solid()
    title_accent.fill.fore_color.rgb = _ACCENT_BLUE
    title_accent.line.fill.background()

    title_box = title_slide.shapes.add_textbox(
        Inches(1.15), Inches(2.4), Inches(11.1), Inches(1.6)
    )
    title_tf = title_box.text_frame
    title_tf.word_wrap = True
    tp = title_tf.paragraphs[0]
    tp.text = plan.deck_title.strip() or "Presentation"
    tp.font.size = Pt(42)
    tp.font.bold = True
    tp.font.color.rgb = _WHITE

    sub_box = title_slide.shapes.add_textbox(
        Inches(1.15), Inches(4.1), Inches(11.0), Inches(1.1)
    )
    sub_tf = sub_box.text_frame
    sub_tf.word_wrap = True
    sp = sub_tf.paragraphs[0]
    sp.text = plan.subtitle.strip()
    sp.font.size = Pt(22)
    sp.font.color.rgb = _SUBTITLE_BLUE

    # Slides 2..N: Crisp white content slides
    total_slides = 1 + len(plan.slides)
    for idx, item in enumerate(plan.slides, start=2):
        slide = prs.slides.add_slide(blank_layout)
        slide_bg = slide.background.fill
        slide_bg.solid()
        slide_bg.fore_color.rgb = _WHITE

        # Top blue accent bar
        bar = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(13.333), Inches(0.18)
        )
        bar.fill.solid()
        bar.fill.fore_color.rgb = _ACCENT_BLUE
        bar.line.fill.background()

        # Slide heading
        head = slide.shapes.add_textbox(
            Inches(0.8), Inches(0.55), Inches(11.7), Inches(0.95)
        )
        head_tf = head.text_frame
        head_tf.word_wrap = True
        hp = head_tf.paragraphs[0]
        hp.text = item.title.strip()
        hp.font.size = Pt(30)
        hp.font.bold = True
        hp.font.color.rgb = _DARK_NAVY

        # Thin subtle divider under heading
        divider = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(1.48), Inches(2.2), Inches(0.05)
        )
        divider.fill.solid()
        divider.fill.fore_color.rgb = _ACCENT_BLUE
        divider.line.fill.background()

        # Bullet points
        body = slide.shapes.add_textbox(
            Inches(0.9), Inches(1.8), Inches(11.5), Inches(4.8)
        )
        body_tf = body.text_frame
        body_tf.word_wrap = True
        for i, bullet in enumerate(item.bullets):
            clean_bullet = (bullet or "").strip().lstrip("•-* ").strip()
            if not clean_bullet:
                continue
            p = body_tf.paragraphs[0] if i == 0 else body_tf.add_paragraph()
            p.text = f"• {clean_bullet}"
            p.font.size = Pt(22)
            p.font.color.rgb = _BODY_GRAY
            p.space_after = Pt(14)

        # Minimal slide number footer
        footer = slide.shapes.add_textbox(
            Inches(11.8), Inches(6.9), Inches(0.9), Inches(0.4)
        )
        fp = footer.text_frame.paragraphs[0]
        fp.text = f"{idx} / {total_slides}"
        fp.font.size = Pt(12)
        fp.font.color.rgb = _MUTED_GRAY

        # Speaker notes
        if item.speaker_notes and item.speaker_notes.strip():
            slide.notes_slide.notes_text_frame.text = item.speaker_notes.strip()

    file_id = uuid.uuid4().hex[:8]
    filename = f"{_safe_slug(plan.deck_title)}-{file_id}.pptx"
    base_dir = _resolve_output_dir(output_dir)
    out_path = (base_dir / filename).resolve()
    if base_dir not in out_path.parents:
        raise ValueError("Resolved output path escaped generated_decks directory.")

    prs.save(str(out_path))
    logger.info("Generated presentation %s (%d slides)", out_path, len(prs.slides))

    return {
        "file_id": file_id,
        "filename": filename,
        "title": plan.deck_title.strip() or "Presentation",
        "slide_count": len(prs.slides),
        "download_path": f"/files/ppt/{filename}",
    }


def generate_pptx_deck(
    topic: str,
    num_slides: int = 6,
    *,
    api_key: str | None = None,
    model_id: str | None = None,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Plan a presentation with Gemini and render it to a safe path inside generated_decks/."""
    clean_topic = (topic or "").strip()
    if not clean_topic:
        raise ValueError("Presentation topic must not be empty.")
    clamped = _clamp_slide_count(num_slides)
    plan = _generate_plan_with_gemini(
        clean_topic,
        clamped,
        api_key=api_key,
        model_id=model_id,
    )
    return build_pptx_from_plan(plan, output_dir=output_dir)
