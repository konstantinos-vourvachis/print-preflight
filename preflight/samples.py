"""Deterministic sample flyers with known, hand-chosen measurements.

All pages are A5 + 3 mm bleed = 154 × 216 mm, trim line 3 mm inside the page edge.
Image placements are chosen so the effective resolutions are exact:

    hero image   1500 × 1125 px placed at 4 × 3 in   -> 375 ppi
    logo (good)   750 ×  375 px placed at 2 × 1 in   -> 375 ppi
    logo (bad)    200 ×  100 px placed at 2 × 1 in   -> 100 ppi
    logo (fixed)  900 ×  450 px placed at 2 × 1 in   -> 450 ppi
"""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageDraw

from .profile import PT_PER_MM

PAGE_W, PAGE_H = 154 * PT_PER_MM, 216 * PT_PER_MM
BLEED = 3 * PT_PER_MM
PAGE = pymupdf.Rect(0, 0, PAGE_W, PAGE_H)
TRIM = pymupdf.Rect(BLEED, BLEED, PAGE_W - BLEED, PAGE_H - BLEED)

SAMPLES = {
    "flyer_pass": ("Passing flyer",
                   "A5, 3 mm of real bleed artwork, every image above 300 ppi."),
    "flyer_lowres_logo": ("Low-resolution logo",
                          "Same layout, but the logo is a 200 × 100 px file enlarged to 2 × 1 in (100 ppi)."),
    "flyer_lowres_logo_fixed": ("Low-resolution logo, corrected",
                                "The same flyer with the logo supplied at 900 × 450 px (450 ppi)."),
    "flyer_fake_bleed": ("Bleed box declared, no bleed artwork",
                         "The file declares a 3 mm BleedBox, but the artwork stops at the trim line."),
    "flyer_no_trimbox": ("No TrimBox",
                         "Looks right, but the file never says where the trim line is, so it needs review."),
}


def _logo_png(px_w: int, px_h: int) -> bytes:
    """Draw the logo at high resolution, then downsample, so low-res is a realistic copy."""
    big = Image.new("RGB", (900, 450), (255, 255, 255))
    d = ImageDraw.Draw(big)
    d.ellipse((30, 30, 420, 420), fill=(176, 58, 46))
    d.ellipse((90, 90, 360, 360), fill=(255, 244, 214))
    d.rectangle((470, 120, 870, 170), fill=(60, 40, 30))
    d.rectangle((470, 215, 780, 255), fill=(60, 40, 30))
    d.rectangle((470, 300, 700, 330), fill=(176, 58, 46))
    img = big if (px_w, px_h) == (900, 450) else big.resize((px_w, px_h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _hero_png(px_w: int = 1500, px_h: int = 1125) -> bytes:
    """A smooth, deterministic 'photo' (diagonal gradient with soft rings)."""
    y, x = np.mgrid[0:px_h, 0:px_w].astype(np.float32)
    t = (x / px_w + y / px_h) / 2
    rings = 0.5 + 0.5 * np.sin(np.hypot(x - px_w * 0.65, y - px_h * 0.4) / 40)
    r = 230 - 90 * t + 15 * rings
    g = 160 - 60 * t + 25 * rings
    b = 90 + 40 * t + 20 * rings
    arr = np.clip(np.stack([r, g, b], axis=-1), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr, "RGB").save(buf, "PNG")
    return buf.getvalue()


def build_flyer(path: str | Path, *, headline: str = "Grand Opening", logo_px=(750, 375),
                bleed_artwork: bool = True, trimbox: bool = True, bleedbox: bool = True) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    bg = PAGE if bleed_artwork else TRIM
    page.draw_rect(bg, color=None, fill=(0.98, 0.90, 0.70))                       # cream background
    top_band = pymupdf.Rect(bg.x0, bg.y0, bg.x1, bg.y0 + 120)
    page.draw_rect(top_band, color=None, fill=(0.69, 0.23, 0.18))                  # red header band

    cx = PAGE_W / 2
    page.insert_textbox(pymupdf.Rect(TRIM.x0 + 30, 40, TRIM.x1 - 30, 100), headline,
                        fontname="hebo", fontsize=34, color=(1, 1, 1), align=1)
    page.insert_image(pymupdf.Rect(cx - 144, 150, cx + 144, 150 + 216), stream=_hero_png())   # 4 × 3 in
    page.insert_image(pymupdf.Rect(cx - 72, 395, cx + 72, 395 + 72), stream=_logo_png(*logo_px))  # 2 × 1 in
    page.insert_textbox(pymupdf.Rect(TRIM.x0 + 30, 485, TRIM.x1 - 30, 560),
                        "Saturday 14 June · 9am\n12 Maple Street · free coffee for the first 50 guests",
                        fontname="helv", fontsize=14, color=(0.24, 0.16, 0.12), align=1)

    pid = page.xref
    if trimbox:
        _set_box(doc, pid, "TrimBox", TRIM)
    if bleedbox:
        _set_box(doc, pid, "BleedBox", PAGE)
    path = Path(path)
    doc.save(path, deflate=True, garbage=3, no_new_id=True)
    doc.close()
    return path


def _set_box(doc: pymupdf.Document, xref: int, key: str, rect: pymupdf.Rect) -> None:
    """Write a box in PDF (bottom-left origin) coordinates; page space is top-left origin."""
    x0, x1 = rect.x0, rect.x1
    y0, y1 = PAGE_H - rect.y1, PAGE_H - rect.y0
    doc.xref_set_key(xref, key, f"[{x0:.4f} {y0:.4f} {x1:.4f} {y1:.4f}]")


def generate_all(directory: str | Path) -> dict[str, Path]:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    return {
        "flyer_pass": build_flyer(d / "flyer_pass.pdf", headline="Grand Opening"),
        "flyer_lowres_logo": build_flyer(d / "flyer_lowres_logo.pdf", headline="Summer Sale", logo_px=(200, 100)),
        "flyer_lowres_logo_fixed": build_flyer(d / "flyer_lowres_logo_fixed.pdf", headline="Summer Sale", logo_px=(900, 450)),
        "flyer_fake_bleed": build_flyer(d / "flyer_fake_bleed.pdf", headline="Open Late", bleed_artwork=False),
        "flyer_no_trimbox": build_flyer(d / "flyer_no_trimbox.pdf", headline="Open Late", trimbox=False, bleedbox=False),
    }


def ensure_samples(directory: str | Path) -> Path:
    d = Path(directory)
    if not all((d / f"{name}.pdf").exists() for name in SAMPLES):
        generate_all(d)
    return d


if __name__ == "__main__":
    out = Path(__file__).resolve().parent.parent / "samples"
    for name, p in generate_all(out).items():
        print(f"wrote {p.relative_to(out.parent)} ({p.stat().st_size:,} bytes)")
