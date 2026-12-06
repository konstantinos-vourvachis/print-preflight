import json

from preflight.explain import explain, template_text, validate_rewrite
from preflight.inspector import FAIL, PASS, inspect_pdf


def logo_report(sample_dir):
    return inspect_pdf((sample_dir / "flyer_lowres_logo.pdf").read_bytes())


def test_no_api_key_uses_built_in_templates(sample_dir, no_api_key):
    r = logo_report(sample_dir)
    ex = explain(r.findings, use_llm=True)           # asked for AI, none available
    assert ex.source == "built-in templates"
    assert any("no ANTHROPIC_API_KEY" in n for n in ex.notes)
    assert ex.texts == {f.id: template_text(f) for f in r.findings}


def test_template_text_carries_the_measurement_and_the_fix(sample_dir):
    f = next(f for f in logo_report(sample_dir).findings if f.status == FAIL)
    t = template_text(f)
    assert "100.0 ppi" in t and "300" in t and "600 × 300 px" in t and "Page 1" in t


def test_good_llm_rewrite_is_accepted_but_findings_are_untouched(sample_dir):
    r = logo_report(sample_dir)
    before = [(f.id, f.status, f.measured, f.expected, f.fix) for f in r.findings]
    bad = next(f for f in r.findings if f.status == FAIL)

    def llm(system, user):
        assert {x["id"] for x in json.loads(user)} == {f.id for f in r.findings}
        return json.dumps({bad.id: "Your logo is too blurry to print well: it is 100.0 ppi and the printer needs 300 ppi."})

    ex = explain(r.findings, use_llm=True, call_llm=llm)
    assert ex.texts[bad.id].startswith("Your logo is too blurry")
    assert [(f.id, f.status, f.measured, f.expected, f.fix) for f in r.findings] == before


def test_rewrite_that_changes_a_number_is_rejected(sample_dir):
    r = logo_report(sample_dir)
    bad = next(f for f in r.findings if f.status == FAIL)
    ex = explain(r.findings, use_llm=True,
                 call_llm=lambda s, u: json.dumps({bad.id: "Your logo is 150 ppi, close to the 300 ppi target."}))
    assert ex.texts[bad.id] == template_text(bad)
    assert "100.0 ppi" in ex.texts[bad.id]
    assert any("introduced numbers" in n and bad.id in n for n in ex.notes)


def test_rewrite_that_flips_the_verdict_is_rejected(sample_dir):
    r = logo_report(sample_dir)
    bad = next(f for f in r.findings if f.status == FAIL)
    assert validate_rewrite(bad, "The logo passes and looks fine at 100.0 ppi.") is not None
    good = next(f for f in r.findings if f.status == PASS)
    assert validate_rewrite(good, "This fails and must fix.") is not None


def test_llm_errors_and_garbage_fall_back_to_templates(sample_dir):
    r = logo_report(sample_dir)
    expected = {f.id: template_text(f) for f in r.findings}

    def boom(s, u):
        raise TimeoutError("network down")

    assert explain(r.findings, use_llm=True, call_llm=boom).texts == expected
    assert explain(r.findings, use_llm=True, call_llm=lambda s, u: "not json at all").texts == expected


def test_markdown_fenced_json_is_parsed(sample_dir):
    r = logo_report(sample_dir)
    bad = next(f for f in r.findings if f.status == FAIL)
    raw = "```json\n" + json.dumps({bad.id: "Logo is too small: 100.0 ppi vs 300 ppi needed."}) + "\n```"
    assert explain(r.findings, use_llm=True, call_llm=lambda s, u: raw).texts[bad.id].startswith("Logo is too small")
