"""Findings are checked against measurements chosen when the sample PDFs were built."""
import re

import pymupdf
import pytest

from conftest import a5_bleed_pdf, mm, png
from preflight.inspector import FAIL, PASS, REVIEW, PreflightError, inspect_pdf


def run(sample_dir, name):
    return inspect_pdf((sample_dir / f"{name}.pdf").read_bytes(), f"{name}.pdf")


def by_check(report, check):
    return [f for f in report.findings if f.check == check]


def ppi(finding):
    return float(re.match(r"([\d.]+) ppi", finding.measured).group(1))


def test_passing_flyer_passes_everything(sample_dir):
    r = run(sample_dir, "flyer_pass")
    assert r.verdict == PASS
    assert [f.status for f in r.findings] == [PASS] * 6
    assert all(f.page == 1 for f in r.findings)
    trim, room = by_check(r, "trim_size")[0], by_check(r, "bleed_room")[0]
    assert trim.measured == "148.0 × 210.0 mm (TrimBox)"
    assert room.measured == "top 3.0, right 3.0, bottom 3.0, left 3.0 mm"
    hero, logo = by_check(r, "image_resolution")
    assert ppi(hero) == pytest.approx(375.0, abs=0.1)   # 1500 px over 4 in
    assert ppi(logo) == pytest.approx(375.0, abs=0.1)   # 750 px over 2 in


def test_lowres_logo_is_the_only_failure(sample_dir):
    r = run(sample_dir, "flyer_lowres_logo")
    assert r.verdict == FAIL
    failing = [f for f in r.findings if f.status == FAIL]
    assert len(failing) == 1
    f = failing[0]
    assert f.check == "image_resolution" and f.page == 1
    assert ppi(f) == pytest.approx(100.0, abs=0.1)       # 200 px over 2 in
    assert "200 × 100 px placed at 2.00 × 1.00 in" in f.measured
    assert "at least 300 ppi" in f.expected
    assert "600 × 300 px" in f.fix                      # 2 in × 300 ppi, 1 in × 300 ppi
    assert "16.9 × 8.5 mm" in f.fix                     # 200 px / 300 ppi = 0.667 in


def test_corrected_logo_passes(sample_dir):
    r = run(sample_dir, "flyer_lowres_logo_fixed")
    assert r.verdict == PASS
    assert ppi(by_check(r, "image_resolution")[1]) == pytest.approx(450.0, abs=0.1)


def test_declared_bleed_box_does_not_prove_bleed(sample_dir):
    r = run(sample_dir, "flyer_fake_bleed")
    box = by_check(r, "bleed_box")[0]
    art = by_check(r, "bleed_artwork")[0]
    assert box.status == PASS                           # the file *claims* 3 mm...
    assert art.status == FAIL                           # ...but the pixels say otherwise
    assert all(f"{s}: 0.0 mm" in art.measured for s in ("top", "right", "bottom", "left"))
    assert r.verdict == FAIL


def test_missing_trimbox_is_needs_review_not_pass(sample_dir):
    r = run(sample_dir, "flyer_no_trimbox")
    assert by_check(r, "trim_size")[0].status == REVIEW
    assert by_check(r, "bleed_artwork")[0].status == REVIEW
    assert r.verdict == REVIEW
    # things that *can* be verified still are
    assert all(f.status == PASS for f in by_check(r, "image_resolution"))


def test_partial_bleed_measures_actual_depth():
    # Artwork reaches 1.5 mm past the trim line (page edge is at 3 mm).
    art = pymupdf.Rect(mm(1.5), mm(1.5), mm(154 - 1.5), mm(216 - 1.5))
    r = inspect_pdf(a5_bleed_pdf(art=art))
    f = by_check(r, "bleed_artwork")[0]
    assert f.status == FAIL
    depths = [float(m) for m in re.findall(r": ([\d.]+) mm", f.measured)]
    assert len(depths) == 4 and all(1.3 <= d <= 1.7 for d in depths), f.measured


def test_white_design_with_nothing_at_the_edge_needs_no_bleed():
    inner = pymupdf.Rect(mm(30), mm(30), mm(124), mm(186))
    r = inspect_pdf(a5_bleed_pdf(art=inner))
    f = by_check(r, "bleed_artwork")[0]
    assert f.status == PASS
    assert f.measured.count("nothing at trim edge") == 4


def test_only_edges_that_touch_trim_are_checked():
    # Band across the full page width at the top only: top/left/right are touched, bottom is not.
    band = pymupdf.Rect(0, 0, mm(154), mm(40))
    f = by_check(inspect_pdf(a5_bleed_pdf(art=band)), "bleed_artwork")[0]
    assert "bottom: nothing at trim edge" in f.measured
    assert "top: 3.0 mm" in f.measured and f.status == PASS


def test_wrong_trim_size_fails():
    doc = pymupdf.open()
    doc.new_page(width=mm(210), height=mm(297))          # A4, no boxes
    r = inspect_pdf(doc.tobytes())
    f = by_check(r, "trim_size")[0]
    assert f.status == FAIL
    assert "210.0 × 297.0 mm" in f.measured
    # Wrong size and no TrimBox: the trim line is unknown, so bleed cannot be located either.
    assert by_check(r, "bleed_room")[0].status == REVIEW
    assert by_check(r, "bleed_artwork")[0].status == REVIEW
    assert r.verdict == FAIL


def test_exact_a5_without_bleed_fails_bleed_room():
    doc = pymupdf.open()
    doc.new_page(width=mm(148), height=mm(210))
    r = inspect_pdf(doc.tobytes())
    assert by_check(r, "trim_size")[0].status == PASS
    room = by_check(r, "bleed_room")[0]
    assert room.status == FAIL and room.measured == "top 0.0, right 0.0, bottom 0.0, left 0.0 mm"


def test_unevenly_stretched_image_uses_the_worse_axis():
    # 200×100 px into 100×100 pt (1.389 in): 144 ppi across, 72 ppi down.
    pdf = a5_bleed_pdf(images=[(pymupdf.Rect(100, 100, 200, 200), (200, 100))])
    f = by_check(inspect_pdf(pdf), "image_resolution")[0]
    assert f.status == FAIL
    assert ppi(f) == pytest.approx(72.0, abs=0.1)
    assert "144.0 ppi across, 72.0 ppi down" in f.measured


def test_one_pixel_gradient_image_is_flagged_for_review_not_failed():
    pdf = a5_bleed_pdf(images=[(pymupdf.Rect(50, 50, 300, 300), (1, 1))])
    assert by_check(inspect_pdf(pdf), "image_resolution")[0].status == REVIEW


def test_page_with_non_zero_origin_is_read_correctly():
    """PyMuPDF's page.trimbox is not in page space here; the inspector must still get it right."""
    W, H = mm(154), mm(216)
    doc = pymupdf.open()
    page = doc.new_page(width=W, height=H)
    for key in ("MediaBox", "CropBox"):
        doc.xref_set_key(page.xref, key, f"[100 200 {100 + W} {200 + H}]")
    t = mm(3)
    doc.xref_set_key(page.xref, "TrimBox", f"[{100 + t} {200 + t} {100 + W - t} {200 + H - t}]")
    reopened = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
    p = reopened[0]
    p.draw_rect(p.rect, color=None, fill=(0.2, 0.4, 0.8))       # full-bleed artwork in page space
    r = inspect_pdf(reopened.tobytes())
    assert by_check(r, "trim_size")[0].measured == "148.0 × 210.0 mm (TrimBox)"
    assert by_check(r, "bleed_room")[0].measured == "top 3.0, right 3.0, bottom 3.0, left 3.0 mm"
    assert by_check(r, "bleed_artwork")[0].status == PASS


def test_pages_beyond_the_cap_are_reported_not_ignored():
    doc = pymupdf.open()
    for _ in range(12):
        doc.new_page(width=mm(148), height=mm(210))
    r = inspect_pdf(doc.tobytes())
    assert r.pages_inspected == 10 and r.page_count == 12
    cov = by_check(r, "coverage")[0]
    assert cov.status == REVIEW and cov.page == 11
    assert r.verdict == FAIL  # no bleed room on those pages; coverage must not mask that


def test_rotated_page_skips_geometry_and_asks_for_review():
    doc = pymupdf.open()
    page = doc.new_page(width=mm(154), height=mm(216))
    page.set_rotation(90)
    r = inspect_pdf(doc.tobytes())
    assert r.findings[0].status == REVIEW and "Rotate 90" in r.findings[0].measured
    assert not by_check(r, "bleed_artwork")


def test_not_a_pdf_raises():
    with pytest.raises(PreflightError):
        inspect_pdf(b"definitely not a pdf")


def test_encrypted_pdf_raises():
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    with pytest.raises(PreflightError, match="password"):
        inspect_pdf(data)


def test_every_finding_has_page_measured_expected_fix(sample_dir):
    for name in ("flyer_pass", "flyer_lowres_logo", "flyer_fake_bleed", "flyer_no_trimbox"):
        for f in run(sample_dir, name).findings:
            assert isinstance(f.page, int) and f.page >= 1
            assert f.measured and f.expected and f.fix and f.status in (PASS, FAIL, REVIEW)


def test_known_limitation_near_white_artwork_is_invisible_to_the_bleed_check():
    """Documented in the README. Pixels with every RGB channel >= 250 count as bare paper, so a
    99%-grey fill that stops exactly at the trim line (no bleed at all) is reported as 'nothing at
    trim edge' and passes. If this test starts failing the limitation was fixed: update the README."""
    W, H, t = mm(154), mm(216), mm(3)
    doc = pymupdf.open()
    page = doc.new_page(width=W, height=H)
    page.draw_rect(pymupdf.Rect(t, t, W - t, H - t), color=None, fill=(0.99, 0.99, 0.99))
    doc.xref_set_key(page.xref, "TrimBox", f"[{t} {t} {W - t} {H - t}]")
    f = by_check(inspect_pdf(doc.tobytes()), "bleed_artwork")[0]
    assert f.status == PASS
    assert f.measured.count("nothing at trim edge") == 4
