# Print Preflight (demo)

Upload a flyer PDF, get a report that says whether it meets a printer's requirements, with the page number,
measured value, expected value and a practical fix for every finding.

> **Everything here is a demo.** The printer ("Demo Print Co.") is fictional and its requirements below are
> labelled **DEMO REQUIREMENTS** in the UI. A pass is not a promise from any real print shop.

## Demo requirements (one profile, `preflight/profile.py`)

| Requirement | Value |
|---|---|
| Trim size | A5, 148 × 210 mm (either orientation), ±0.5 mm |
| Bleed | 3 mm of artwork beyond the trim line on every side |
| Image resolution | at least 300 ppi effective, measured at the size the image is placed |

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m preflight serve        # http://127.0.0.1:5000  (click "Try a sample")
```

```bash
.venv/bin/python -m preflight check samples/flyer_lowres_logo.pdf   # same checks on the command line
.venv/bin/python -m preflight samples                               # regenerate the sample PDFs
```

`POST /api/check` (multipart field `pdf`) returns the same report as JSON.

## What is checked

| Finding | How it is measured |
|---|---|
| Trim size | `/TrimBox` converted to millimetres. No TrimBox: the page size is used only if it is exactly A5; if it is A5 + 3 mm per side the trim line is *not guessed* → **needs review**. |
| Bleed room | Distance from the trim line to the page edge on each side. |
| Declared BleedBox | What the file *claims*. Reported, but labelled as a label. |
| **Artwork in the bleed** | The page is **rendered** in thin strips (1 mm inside to 3 mm outside the trim line, 300 dpi). Wherever artwork touches the trim edge, the depth of the continuous artwork beyond it is measured. Edges nothing touches need no bleed. A BleedBox cannot make this pass. |
| Image resolution | For every placed raster image: pixel size ÷ placed size from the PDF's own transform matrix, in both directions; the worse axis is reported. Rotation/scale are handled; uneven stretching is reported. |

Anything it cannot verify is **needs review**, never pass: missing/unreadable TrimBox, rotated pages, images placed off
the page or only 1-2 px big (usually gradients), render failures, pages past the 10-page cap.

### Plain-English wording (optional LLM)

Each finding shows a plain-English sentence. With no API key the demo uses built-in templates, so everything works
offline. If `ANTHROPIC_API_KEY` is set and `pip install -r requirements-llm.txt` has been run, a checkbox on the upload
form lets an LLM reword the findings (model: `claude-haiku-5-5`, override with `PREFLIGHT_LLM_MODEL`).
The model sees only finding text, not your PDF.

The LLM cannot change a measurement or verdict because it never gets to write one: findings are frozen objects,
the report's Measured/Expected/Fix/verdict are rendered from them, and the LLM output is a separate string. Each
rewrite is also rejected (falling back to the template) if it contains any number not already in that finding, or
wording that contradicts the verdict. The wording check is coarse; the structural separation is the real guarantee.
The live Anthropic call is **not tested here** (no key in this environment); the validation and fallback paths are
tested with a fake LLM.

## Sample PDFs (`samples/`, built by `preflight/samples.py`)

All are A5 + 3 mm bleed pages (154 × 216 mm). Image sizes are chosen so the expected resolutions are exact.

| File | What it is | Actual verdict (pass / fail / review findings) |
|---|---|---|
| `flyer_pass.pdf` | Passing flyer; hero 375 ppi, logo 375 ppi | **PASS** (6 / 0 / 0) |
| `flyer_lowres_logo.pdf` | 200 × 100 px logo enlarged to 2 × 1 in | **FAIL**: logo 100.0 ppi (5 / 1 / 0) |
| `flyer_lowres_logo_fixed.pdf` | Same, logo supplied at 900 × 450 px | **PASS**: logo 450.0 ppi (6 / 0 / 0) |
| `flyer_fake_bleed.pdf` | Declares a 3 mm BleedBox but artwork stops at the trim line | **FAIL**: BleedBox finding passes, artwork depth 0.0 mm on all sides (5 / 1 / 0) |
| `flyer_no_trimbox.pdf` | No TrimBox / BleedBox | **NEEDS REVIEW** (2 / 0 / 4) |

## Tests

```bash
.venv/bin/python -m pytest -v
```

Actual result in this environment (Python 3.13, PyMuPDF 2.2, Flask 3.1.3, pytest 9.2.0):

```
33 passed in 2.76s
```

They assert against known measurements: the sample PDFs' 375 / 100 / 450 ppi, 148.0 × 210.0 mm trim, 3.0 mm room per
side, and a hand-built page whose artwork reaches exactly 1.5 mm into the bleed (measured within ±0.2 mm). Also
covered: the fake-bleed case, missing TrimBox → needs review, a page whose origin is not (0, 0), uneven stretching,
wrong page size, page cap, encrypted/non-PDF input, the LLM guard rails, and the web routes.

## Limitation

**The bleed check treats near-white as bare paper.** A pixel counts as artwork only if some RGB channel is below 250.
A pale or off-white background that stops at the trim line (no bleed) is reported as "nothing at trim edge" and
**passes**, even though the printer may leave a visible edge. This is pinned by
`test_known_limitation_near_white_artwork_is_invisible_to_the_bleed_check`. Separately, the checks cover geometry and
raster resolution only, not fonts, colour spaces, overprint or transparency, and the thresholds are made-up demo numbers.
