import io

import pymupdf
import pytest
from PIL import Image

from preflight.profile import PT_PER_MM
from preflight.samples import generate_all


@pytest.fixture(scope="session")
def sample_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("samples")
    generate_all(d)
    return d


@pytest.fixture
def no_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def png(w, h, color=(120, 80, 60)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def mm(x):
    return x * PT_PER_MM


def a5_bleed_pdf(*, art=None, images=(), trim_in_page=3.0):
    """A 154×216 mm page with a TrimBox 3 mm in. `art` is a Rect (page coords) filled with colour."""
    W, H = mm(154), mm(216)
    doc = pymupdf.open()
    page = doc.new_page(width=W, height=H)
    if art is not None:
        page.draw_rect(art, color=None, fill=(0.2, 0.4, 0.8))
    for rect, (pw, ph) in images:
        page.insert_image(rect, stream=png(pw, ph), keep_proportion=False)
    t = mm(trim_in_page)
    doc.xref_set_key(page.xref, "TrimBox", f"[{t} {t} {W - t} {H - t}]")
    data = doc.tobytes()
    doc.close()
    return data
