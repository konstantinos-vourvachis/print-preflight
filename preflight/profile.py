"""The one (fictional) printer profile this demo checks against.

Every number here is a DEMO requirement. They are not taken from a real printer.
"""
from __future__ import annotations

from dataclasses import dataclass

PT_PER_INCH = 72.0
MM_PER_INCH = 25.4
PT_PER_MM = PT_PER_INCH / MM_PER_INCH


@dataclass(frozen=True)
class PrinterProfile:
    name: str
    is_demo: bool
    product: str
    trim_mm: tuple[float, float]  # (width, height), portrait
    trim_tol_mm: float            # allowed deviation of the measured TrimBox
    bleed_mm: float               # artwork must reach this far past the trim line
    bleed_geometry_tol_mm: float  # slack when comparing box geometry (PDF rounding)
    bleed_art_tol_mm: float       # slack for the pixel-based artwork measurement
    min_ppi: float                # minimum effective resolution of placed raster images
    ppi_tol: float                # rounding slack so 299.96 is not reported as a fail

    def requirement_rows(self) -> list[tuple[str, str]]:
        w, h = self.trim_mm
        return [
            ("Trim size", f"A5, {w:g} × {h:g} mm (either orientation), ±{self.trim_tol_mm:g} mm"),
            ("Bleed", f"{self.bleed_mm:g} mm of artwork beyond the trim line on every side"),
            ("Image resolution", f"at least {self.min_ppi:g} ppi effective, measured at placed size"),
        ]


DEMO_PROFILE = PrinterProfile(
    name="Demo Print Co. (fictional printer)",
    is_demo=True,
    product="A5 flyer",
    trim_mm=(148.0, 210.0),
    trim_tol_mm=0.5,
    bleed_mm=3.0,
    bleed_geometry_tol_mm=0.1,
    bleed_art_tol_mm=0.25,
    min_ppi=300.0,
    ppi_tol=0.05,
)
