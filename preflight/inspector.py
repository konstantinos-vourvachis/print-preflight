"""Inspect a PDF against a PrinterProfile and produce findings.

Design rules:
  * Every number in a finding is measured from the file, never inferred.
  * A declared BleedBox is only a label. Whether artwork actually reaches into the
    bleed area is checked by rendering thin strips around the trim line.
  * Anything that cannot be verified is reported as "needs_review", not as a pass.
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass

import numpy as np
import pymupdf

from .profile import DEMO_PROFILE, PT_PER_INCH, PT_PER_MM, PrinterProfile

PASS, FAIL, REVIEW = "pass", "fail", "needs_review"

MAX_PAGES = 10          # pages beyond this are reported as not inspected
RENDER_DPI = 300        # resolution of the bleed strips (1 px ≈ 0.085 mm)
INK_THRESHOLD = 250     # a pixel counts as artwork if any channel is darker than this
EDGE_TOUCH_MM = 0.5     # artwork within this distance inside the trim line "touches" the edge
INSIDE_STRIP_MM = 1.0
SIDES = ("top", "right", "bottom", "left")


class PreflightError(Exception):
    """The file could not be inspected at all (not a PDF, encrypted, empty...)."""


@dataclass(frozen=True)
class Finding:
    id: str
    page: int
    check: str     # trim_size | bleed_room | bleed_box | bleed_artwork | image_resolution | coverage
    title: str
    status: str    # pass | fail | needs_review
    measured: str
    expected: str
    fix: str
    detail: str = ""


@dataclass
class Report:
    filename: str
    profile: PrinterProfile
    page_count: int
    pages_inspected: int
    findings: list[Finding]

    @property
    def verdict(self) -> str:
        statuses = {f.status for f in self.findings}
        if FAIL in statuses:
            return FAIL
        if REVIEW in statuses:
            return REVIEW
        return PASS

    def counts(self) -> dict[str, int]:
        return {s: sum(f.status == s for f in self.findings) for s in (PASS, FAIL, REVIEW)}

    def to_dict(self) -> dict:
        return {
            "filename": self.filename,
            "profile": {**asdict(self.profile), "demo_requirements": self.profile.is_demo},
            "page_count": self.page_count,
            "pages_inspected": self.pages_inspected,
            "verdict": self.verdict,
            "counts": self.counts(),
            "findings": [asdict(f) for f in self.findings],
        }


# --------------------------------------------------------------------------- helpers

def _mm(points: float) -> float:
    return points / PT_PER_MM


def _fmt(x: float) -> str:
    return f"{x:.1f}"


def _read_box(doc: pymupdf.Document, page: pymupdf.Page, key: str):
    """Return the named page box as a Rect in page (top-left origin) coordinates.

    None if the key is absent, "unreadable" if present but not a plain 4-number array.
    PyMuPDF's own page.trimbox is not in page space when the page origin is not (0, 0),
    so the raw array is converted with the page's transformation matrix instead.
    """
    kind, value = doc.xref_get_key(page.xref, key)
    if kind == "null":
        return None
    nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", value)] if kind == "array" else []
    if len(nums) != 4:
        return "unreadable"
    tm = page.transformation_matrix
    rect = pymupdf.Rect(pymupdf.Point(nums[0], nums[1]) * tm, pymupdf.Point(nums[2], nums[3]) * tm)
    return rect.normalize()


def _margins_mm(inner: pymupdf.Rect, outer: pymupdf.Rect) -> dict[str, float]:
    """Distance from the inner rect to the outer rect, per side, in mm."""
    return {
        "top": _mm(inner.y0 - outer.y0),
        "right": _mm(outer.x1 - inner.x1),
        "bottom": _mm(outer.y1 - inner.y1),
        "left": _mm(inner.x0 - outer.x0),
    }


def _margins_text(m: dict[str, float]) -> str:
    return ", ".join(f"{s} {_fmt(m[s])}" for s in SIDES) + " mm"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _size_matches(w_mm: float, h_mm: float, profile: PrinterProfile) -> bool:
    ew, eh = profile.trim_mm
    tol = profile.trim_tol_mm
    portrait = abs(w_mm - ew) <= tol and abs(h_mm - eh) <= tol
    landscape = abs(w_mm - eh) <= tol and abs(h_mm - ew) <= tol
    return portrait or landscape


# --------------------------------------------------------------------------- page checks

def _trim_findings(page, pg, trim_box, profile):
    """Returns (trim_rect_or_None, findings). trim_rect is None when it cannot be located."""
    ew, eh = profile.trim_mm
    expected = f"{_fmt(ew)} × {_fmt(eh)} mm (A5) ±{profile.trim_tol_mm:g} mm"
    bw = profile.bleed_mm
    page_w, page_h = _mm(page.rect.width), _mm(page.rect.height)
    base = dict(page=pg, check="trim_size", title="Trim size (A5)", expected=expected)

    if trim_box == "unreadable":
        return None, [Finding(
            id=f"p{pg}-trim_size", status=REVIEW,
            measured="TrimBox exists but could not be read",
            fix=f"Re-export the PDF from your design tool as a print PDF with an A5 trim ({_fmt(ew)} × {_fmt(eh)} mm) and {bw:g} mm bleed.",
            **base)]

    if trim_box is None:
        measured = f"no TrimBox; page is {_fmt(page_w)} × {_fmt(page_h)} mm"
        if _size_matches(page_w, page_h, profile):
            # Page edge is the only possible trim line, and it is the right size.
            return page.rect, [Finding(
                id=f"p{pg}-trim_size", status=PASS, measured=measured + " (page edge used as trim)",
                fix="None needed.", **base)]
        if _size_matches(page_w - 2 * bw, page_h - 2 * bw, profile):
            return None, [Finding(
                id=f"p{pg}-trim_size", status=REVIEW, measured=measured,
                fix=(f"The page is A5 plus {bw:g} mm on each side, but the file does not say where the trim line is, "
                     "so it was not assumed. Re-export with crop marks / bleed enabled so the TrimBox is written."),
                detail="Guessing a centred trim would make every later check unverified.",
                **base)]
        return None, [Finding(
            id=f"p{pg}-trim_size", status=FAIL, measured=measured,
            fix=f"Resize the design to A5 ({_fmt(ew)} × {_fmt(eh)} mm) and export with {bw:g} mm bleed.",
            **base)]

    w, h = _mm(trim_box.width), _mm(trim_box.height)
    measured = f"{_fmt(w)} × {_fmt(h)} mm (TrimBox)"
    if not trim_box.intersects(page.rect) or not (page.rect + (-0.5, -0.5, 0.5, 0.5)).contains(trim_box):
        return None, [Finding(
            id=f"p{pg}-trim_size", status=REVIEW, measured=measured + ", extends outside the page",
            fix="Re-export the PDF; the TrimBox is not inside the page area.", **base)]
    if _size_matches(w, h, profile):
        return trim_box, [Finding(id=f"p{pg}-trim_size", status=PASS, measured=measured,
                                  fix="None needed.", **base)]
    return trim_box, [Finding(
        id=f"p{pg}-trim_size", status=FAIL, measured=measured,
        fix=f"Change the document size to A5 ({_fmt(ew)} × {_fmt(eh)} mm), re-lay out the artwork, and export again with {bw:g} mm bleed.",
        **base)]


def _bleed_geometry_findings(page, pg, trim, bleed_box, profile):
    bw, tol = profile.bleed_mm, profile.bleed_geometry_tol_mm
    out: list[Finding] = []

    # 1. Is there physically room on the page beyond the trim line?
    room_base = dict(page=pg, check="bleed_room", title=f"Page area beyond trim ({bw:g} mm bleed room)",
                     expected=f"at least {_fmt(bw)} mm beyond trim on every side")
    if trim is None:
        out.append(Finding(id=f"p{pg}-bleed_room", status=REVIEW,
                           measured="trim line unknown, so the room beyond it cannot be measured",
                           fix="Fix the trim size finding first.", **room_base))
    else:
        room = _margins_mm(trim, page.rect)
        short = [s for s in SIDES if room[s] < bw - tol]
        out.append(Finding(
            id=f"p{pg}-bleed_room", status=FAIL if short else PASS,
            measured=_margins_text(room),
            fix=("None needed." if not short else
                 f"The page ends too close to the trim line ({', '.join(short)}). Export the PDF at "
                 f"{_fmt(profile.trim_mm[0] + 2 * bw)} × {_fmt(profile.trim_mm[1] + 2 * bw)} mm "
                 f"(A5 + {bw:g} mm each side) with the trim line centred."),
            **room_base))

    # 2. What does the file *declare*? A label only; artwork is verified separately.
    box_base = dict(page=pg, check="bleed_box", title="Declared BleedBox (a label, not proof)",
                    expected=f"BleedBox at least {_fmt(bw)} mm beyond trim on every side")
    if trim is None:
        out.append(Finding(id=f"p{pg}-bleed_box", status=REVIEW, measured="trim line unknown",
                           fix="Fix the trim size finding first.", **box_base))
    elif bleed_box is None or bleed_box == "unreadable":
        what = "no BleedBox declared" if bleed_box is None else "BleedBox could not be read"
        out.append(Finding(
            id=f"p{pg}-bleed_box", status=REVIEW, measured=what,
            fix="Optional but preferred: export with the 'bleed' option on so the file declares its bleed. "
                "Whether artwork really reaches the bleed is checked separately below.",
            detail="Not having a BleedBox does not by itself mean there is no bleed.", **box_base))
    else:
        declared = _margins_mm(trim, bleed_box)
        short = [s for s in SIDES if declared[s] < bw - tol]
        out.append(Finding(
            id=f"p{pg}-bleed_box", status=FAIL if short else PASS,
            measured="declared: " + _margins_text(declared),
            fix=("None needed. Note this only shows what the file claims; see the artwork check."
                 if not short else f"Set the bleed to {bw:g} mm in your design tool and export again."),
            detail="This box says nothing about whether artwork actually extends into the bleed.",
            **box_base))
    return out


def _strip_depths(page, trim, side, profile):
    """Measure, along one trim edge, how far artwork extends outward past the trim line.

    Returns (touching_positions, total_positions, depth_mm) where depth_mm is the 2nd
    percentile over the positions at which artwork touches the trim edge (None if none do).
    """
    scale = RENDER_DPI / PT_PER_INCH
    bleed_pt = profile.bleed_mm * PT_PER_MM
    inside_pt = INSIDE_STRIP_MM * PT_PER_MM
    r = trim
    clip = {
        "top": pymupdf.Rect(r.x0, r.y0 - bleed_pt, r.x1, r.y0 + inside_pt),
        "bottom": pymupdf.Rect(r.x0, r.y1 - inside_pt, r.x1, r.y1 + bleed_pt),
        "left": pymupdf.Rect(r.x0 - bleed_pt, r.y0, r.x0 + inside_pt, r.y1),
        "right": pymupdf.Rect(r.x1 - inside_pt, r.y0, r.x1 + bleed_pt, r.y1),
    }[side]
    clip.intersect(page.rect)
    if clip.is_empty:
        return 0, 0, None
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip,
                          colorspace=pymupdf.csRGB, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    ink = arr.min(axis=2) < INK_THRESHOLD  # True where there is something other than paper

    # Orient so axis 0 runs from inside the trim line to the outer bleed edge, and
    # compute each row's signed distance (px) outward from the trim line.
    if side in ("top", "bottom"):
        centres = pix.y + np.arange(pix.height) + 0.5
        trim_dev = (r.y0 if side == "top" else r.y1) * scale
        oriented = ink
        dist = (trim_dev - centres) if side == "top" else (centres - trim_dev)
        if side == "top":
            oriented, dist = ink[::-1], dist[::-1]
    else:
        centres = pix.x + np.arange(pix.width) + 0.5
        trim_dev = (r.x0 if side == "left" else r.x1) * scale
        oriented = ink.T
        dist = (trim_dev - centres) if side == "left" else (centres - trim_dev)
        if side == "left":
            oriented, dist = ink.T[::-1], dist[::-1]

    touch_rows = (dist < 0) & (dist >= -EDGE_TOUCH_MM * PT_PER_MM * scale)
    touching = oriented[touch_rows].any(axis=0) if touch_rows.any() else np.zeros(oriented.shape[1], bool)
    total = int(oriented.shape[1])
    n_touch = int(touching.sum())
    if n_touch == 0:
        return 0, total, None

    outside = np.where(dist > 0)[0]
    if outside.size == 0:
        return n_touch, total, 0.0
    run = np.cumprod(oriented[outside][:, touching], axis=0).sum(axis=0)  # leading ink rows
    outer_edge_px = np.where(run > 0, dist[outside][np.maximum(run - 1, 0)] + 0.5, 0.0)
    depths_mm = outer_edge_px / scale / PT_PER_MM
    return n_touch, total, float(np.percentile(depths_mm, 2))


def _bleed_artwork_finding(page, pg, trim, profile):
    bw, tol = profile.bleed_mm, profile.bleed_art_tol_mm
    base = dict(page=pg, check="bleed_artwork", title=f"Artwork extends {bw:g} mm into the bleed",
                expected=f"artwork reaching the trim edge continues at least {_fmt(bw)} mm beyond it")
    if trim is None:
        return Finding(id=f"p{pg}-bleed_artwork", status=REVIEW,
                       measured="trim line unknown, so bleed artwork cannot be located",
                       fix="Fix the trim size finding first.", **base)
    parts, failed, details = [], [], {}
    try:
        for side in SIDES:
            n_touch, total, depth = _strip_depths(page, trim, side, profile)
            details[side] = (n_touch, total, depth)
            if depth is None:
                parts.append(f"{side}: nothing at trim edge")
            else:
                shown = min(depth, bw)
                parts.append(f"{side}: {_fmt(shown) if depth < bw - tol else _fmt(bw)} mm")
                if depth < bw - tol:
                    failed.append(side)
    except Exception as exc:  # rendering failure: say so rather than guess
        return Finding(id=f"p{pg}-bleed_artwork", status=REVIEW,
                       measured=f"could not render the page edges ({type(exc).__name__})",
                       fix="Open the PDF in a viewer to confirm it displays correctly, or re-export it.", **base)
    if failed:
        fix = (f"Extend background colours and images on the {_join(failed)} edge{'s' if len(failed) > 1 else ''} at least {_fmt(bw)} mm "
               "past the trim line (drag them out to the bleed edge) and re-export, e.g. with Canva's "
               "'Crop marks and bleed' option. Otherwise a thin white strip can appear after trimming.")
    else:
        fix = "None needed."
    status = FAIL if failed else PASS
    detail = ("Measured by rendering strips around the trim line at "
              f"{RENDER_DPI} dpi. Sides where nothing touches the trim edge need no bleed.")
    return Finding(id=f"p{pg}-bleed_artwork", status=status, measured="; ".join(parts),
                   fix=fix, detail=detail, **base)


def _image_findings(page, doc, pg, profile):
    out: list[Finding] = []
    try:
        infos = page.get_image_info(xrefs=True)
    except Exception as exc:
        return [Finding(id=f"p{pg}-images", page=pg, check="image_resolution", title="Image resolution",
                        status=REVIEW, measured=f"could not read images ({type(exc).__name__})",
                        expected=f"every image at least {profile.min_ppi:g} ppi",
                        fix="Re-export the PDF or open it in a viewer to confirm it is intact.")]
    if not infos:
        return [Finding(id=f"p{pg}-images", page=pg, check="image_resolution", title="Image resolution",
                        status=PASS, measured="no raster images on this page",
                        expected=f"every image at least {profile.min_ppi:g} ppi", fix="None needed.",
                        detail="Vector artwork and text are resolution independent; they are not measured here.")]
    for n, info in enumerate(infos, start=1):
        bbox = pymupdf.Rect(info["bbox"])
        a, b, c, d, _, _ = info["transform"]
        w_pt, h_pt = math.hypot(a, b), math.hypot(c, d)
        px_w, px_h = int(info["width"]), int(info["height"])
        where = (f"{_fmt(_mm(bbox.x0))} mm from left, {_fmt(_mm(bbox.y0))} mm from top, "
                 f"{_fmt(_mm(w_pt))} × {_fmt(_mm(h_pt))} mm")
        base = dict(page=pg, check="image_resolution", title=f"Image {n} resolution ({where})",
                    expected=f"at least {profile.min_ppi:g} ppi effective")
        fid = f"p{pg}-image-{n}"
        if w_pt <= 0 or h_pt <= 0 or px_w <= 0 or px_h <= 0:
            out.append(Finding(id=fid, status=REVIEW, measured="placed size or pixel size is zero",
                               fix="Remove the image or re-export the PDF.", **base))
            continue
        if not bbox.intersects(page.rect):
            out.append(Finding(id=fid, status=REVIEW, measured="placed outside the page area",
                               fix="If this image is not meant to print, delete it; otherwise move it onto the page.", **base))
            continue
        if min(px_w, px_h) <= 2:
            out.append(Finding(
                id=fid, status=REVIEW, measured=f"{px_w} × {px_h} px image stretched to {_fmt(_mm(w_pt))} × {_fmt(_mm(h_pt))} mm",
                fix="Tiny images like this are usually gradients or patterns made by the design tool. "
                    "Check that area in a proof; replace it with a full-size image if it looks soft.",
                detail="Not scored automatically because a 1-2 px image is rarely a photo.", **base))
            continue
        ppi_x = px_w / (w_pt / PT_PER_INCH)
        ppi_y = px_h / (h_pt / PT_PER_INCH)
        eff = min(ppi_x, ppi_y)
        measured = f"{eff:.1f} ppi ({px_w} × {px_h} px placed at {w_pt / PT_PER_INCH:.2f} × {h_pt / PT_PER_INCH:.2f} in)"
        if abs(ppi_x - ppi_y) / max(ppi_x, ppi_y) > 0.01:
            measured += f"; stretched unevenly: {ppi_x:.1f} ppi across, {ppi_y:.1f} ppi down"
        if eff >= profile.min_ppi - profile.ppi_tol:
            out.append(Finding(id=fid, status=PASS, measured=measured, fix="None needed.", **base))
        else:
            need_w = math.ceil(w_pt / PT_PER_INCH * profile.min_ppi)
            need_h = math.ceil(h_pt / PT_PER_INCH * profile.min_ppi)
            max_w = px_w / profile.min_ppi * 25.4
            max_h = px_h / profile.min_ppi * 25.4
            fix = (f"Replace it with the original at least {need_w} × {need_h} px (a logo is best supplied as a vector file), "
                   f"or shrink it to no more than {_fmt(max_w)} × {_fmt(max_h)} mm. "
                   "Do not just upscale the small file; that adds pixels, not detail.")
            out.append(Finding(id=fid, status=FAIL, measured=measured, fix=fix, **base))
    return out


def _check_page(doc, page, pg, profile):
    findings: list[Finding] = []
    if page.rotation != 0:
        findings.append(Finding(
            id=f"p{pg}-rotation", page=pg, check="trim_size", title="Page rotation",
            status=REVIEW, measured=f"page has /Rotate {page.rotation}",
            expected="unrotated page", fix="Re-export the PDF without rotating the page. Box and bleed checks were skipped.",
            detail="Boxes on rotated pages are not interpreted by this demo."))
    else:
        trim_box = _read_box(doc, page, "TrimBox")
        bleed_box = _read_box(doc, page, "BleedBox")
        trim, trim_findings = _trim_findings(page, pg, trim_box, profile)
        findings += trim_findings
        findings += _bleed_geometry_findings(page, pg, trim, bleed_box, profile)
        findings.append(_bleed_artwork_finding(page, pg, trim, profile))
    findings += _image_findings(page, doc, pg, profile)
    return findings


# --------------------------------------------------------------------------- entry point

def inspect_pdf(data: bytes, filename: str = "upload.pdf", profile: PrinterProfile = DEMO_PROFILE) -> Report:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise PreflightError("That file could not be opened as a PDF.") from exc
    with doc:
        if doc.needs_pass or doc.is_encrypted:
            raise PreflightError("That PDF is password-protected, so it cannot be inspected.")
        if doc.page_count == 0:
            raise PreflightError("That PDF has no pages.")
        findings: list[Finding] = []
        inspected = min(doc.page_count, MAX_PAGES)
        for i in range(inspected):
            findings += _check_page(doc, doc[i], i + 1, profile)
        if doc.page_count > MAX_PAGES:
            findings.append(Finding(
                id=f"p{inspected + 1}-coverage", page=inspected + 1, check="coverage",
                title="Pages not inspected", status=REVIEW,
                measured=f"{doc.page_count} pages; only the first {inspected} were inspected",
                expected="every page inspected",
                fix="A flyer is normally 1-2 pages. Split the file or check the remaining pages another way."))
        return Report(filename=filename, profile=profile, page_count=doc.page_count,
                      pages_inspected=inspected, findings=findings)
