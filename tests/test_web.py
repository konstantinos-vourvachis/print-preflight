import io

import pytest

from preflight.samples import SAMPLES
from preflight.web import create_app


@pytest.fixture
def client(sample_dir, no_api_key):
    app = create_app(samples_dir=sample_dir)
    app.config["TESTING"] = True
    return app.test_client()


def test_homepage_has_try_a_sample_and_demo_labels(client):
    html = client.get("/").get_data(as_text=True)
    assert "Try a sample" in html
    assert html.count("DEMO REQUIREMENTS") >= 1
    for name in SAMPLES:
        assert f"/sample/{name}" in html
    assert "148 × 210 mm" in html and "3 mm" in html and "300 ppi" in html
    assert "Reword findings with AI" not in html          # hidden when there is no API key


def test_sample_report_shows_measured_expected_fix_and_page(client):
    html = client.get("/sample/flyer_lowres_logo").get_data(as_text=True)
    assert "Needs review" not in html.split("<h2>Page 1")[0]  # verdict banner is a plain Fail
    assert "100.0 ppi" in html and "at least 300 ppi effective" in html
    assert "600 × 300 px" in html and "Page 1" in html
    assert "built-in templates" in html


def test_passing_sample_reports_pass(client):
    html = client.get("/sample/flyer_pass").get_data(as_text=True)
    assert 'class="verdict pass"' in html


def test_unknown_sample_is_404(client):
    assert client.get("/sample/../../etc/passwd").status_code == 404
    assert client.get("/sample/nope").status_code == 404


def test_upload_flow(client, sample_dir):
    data = {"pdf": (io.BytesIO((sample_dir / "flyer_fake_bleed.pdf").read_bytes()), "my flyer.pdf")}
    resp = client.post("/check", data=data, content_type="multipart/form-data")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200 and "my flyer.pdf" in html
    assert 'class="verdict fail"' in html and "Artwork extends 3 mm into the bleed" in html


def test_bad_uploads_get_a_friendly_error(client):
    resp = client.post("/check", data={"pdf": (io.BytesIO(b"nope"), "x.pdf")}, content_type="multipart/form-data")
    assert resp.status_code == 400 and "could not be opened as a PDF" in resp.get_data(as_text=True)
    assert client.post("/check", data={}).status_code == 400


def test_json_api(client, sample_dir):
    resp = client.post("/api/check", data={"pdf": (io.BytesIO((sample_dir / "flyer_pass.pdf").read_bytes()), "a.pdf")},
                       content_type="multipart/form-data")
    body = resp.get_json()
    assert body["verdict"] == "pass" and body["profile"]["demo_requirements"] is True
    assert all({"page", "measured", "expected", "fix", "status"} <= set(f) for f in body["findings"])
