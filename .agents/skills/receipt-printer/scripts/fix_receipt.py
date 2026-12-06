#!/usr/bin/env python3
"""
Fix Kaufland digital receipts for printing on standard printers (e.g. Toshiba).

Kaufland receipts are ~134mm wide x variable height (portrait), which confuses
many printer drivers — they come out oversized or in landscape.

This script re-fits the receipt onto A4 portrait with margins so it prints
correctly at a readable size, always on exactly 1 page.

Optionally strips the light-blue "You earned N points" banner at the top.

Usage:
    python3 fix_receipt.py <input.pdf> [output.pdf] [--strip-points]

If output is omitted, writes <input>_a4.pdf next to the input.
"""

import re
import sys
from pathlib import Path

import pymupdf

# A4 portrait in points (1 pt = 1/72 inch)
A4_WIDTH = 595.0
A4_HEIGHT = 842.0

# Margins in points (~15 mm)
MARGIN = 42.0

# Kaufland's light-blue banner background (#e5f5fb), matched with tolerance
BANNER_FILL = (0xE5 / 255, 0xF5 / 255, 0xFB / 255)
COLOR_TOL = 0.02

POINTS_TEXT_RE = re.compile(r"earned\s+\d+\s+points", re.IGNORECASE)


def strip_points_banner(doc: pymupdf.Document) -> bool:
    """Deterministically remove the light-blue points banner from page 0.

    Detection is by fill color (not fixed coordinates), so it works across
    receipts of any length. Returns True if the banner was found and removed.
    """
    page = doc[0]
    band = None
    for d in page.get_drawings():
        f = d.get("fill")
        if f and all(abs(f[i] - BANNER_FILL[i]) < COLOR_TOL for i in range(3)):
            band = d["rect"]
            break
    if band is None:
        return False

    # Sanity check: the banner should contain the points text
    has_text = any(
        POINTS_TEXT_RE.search(s["text"])
        for b in page.get_text("dict")["blocks"]
        for l in b.get("lines", [])
        for s in l["spans"]
        if band.y0 <= s["bbox"][1] <= band.y1
    )
    if not has_text:
        return False

    # Redact the whole band: removes bg rect, icon, and text inside it
    region = pymupdf.Rect(0, 0, page.rect.width, band.y1 + 2)
    page.add_redact_annot(region, fill=False)
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_NONE,
        graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
        text=pymupdf.PDF_REDACT_TEXT_REMOVE,
    )
    # Crop the now-empty top so the page starts at the store name
    page.set_cropbox(pymupdf.Rect(0, band.y1, page.rect.width, page.rect.height))
    return True


def fix_receipt(input_path: str, output_path: str | None = None, strip_points: bool = False) -> str:
    src = Path(input_path)
    if not src.exists():
        raise FileNotFoundError(f"Input not found: {src}")

    if output_path is None:
        output_path = str(src.with_name(f"{src.stem}_a4{src.suffix}"))

    doc = pymupdf.open(str(src))

    if strip_points and strip_points_banner(doc):
        print("Stripped light-blue points banner.")

    src_page = doc[0]
    src_rect = src_page.rect

    # Available area on A4
    avail_w = A4_WIDTH - 2 * MARGIN
    avail_h = A4_HEIGHT - 2 * MARGIN

    # Scale to fit within A4 portrait, preserving aspect ratio
    scale = min(avail_w / src_rect.width, avail_h / src_rect.height)

    new_w = src_rect.width * scale
    new_h = src_rect.height * scale

    # Center on the page
    offset_x = (A4_WIDTH - new_w) / 2
    offset_y = (A4_HEIGHT - new_h) / 2

    out = pymupdf.open()
    page = out.new_page(width=A4_WIDTH, height=A4_HEIGHT)

    # Place the original page scaled and centered
    target_rect = pymupdf.Rect(offset_x, offset_y, offset_x + new_w, offset_y + new_h)
    page.show_pdf_page(target_rect, doc, 0)

    out.save(output_path, deflate=True, garbage=3)
    out.close()
    doc.close()

    src_mm_w = src_rect.width * 25.4 / 72
    src_mm_h = src_rect.height * 25.4 / 72
    new_mm_w = new_w * 25.4 / 72
    new_mm_h = new_h * 25.4 / 72

    print(f"Input : {src_mm_w:.0f} x {src_mm_h:.0f} mm  ({src.name})")
    print(f"Output: A4 portrait, 1 page, content scaled {scale*100:.1f}% -> {new_mm_w:.0f} x {new_mm_h:.0f} mm")

    # Warn if scaling makes text too small to read (~14pt original → <7pt effective)
    if scale < 0.5:
        print(f"WARNING: scale {scale*100:.0f}% — text will be very small "
              f"(~{14*scale:.0f}pt effective). Receipt may be too long for readable single-page print.")

    print(f"Saved : {output_path}")
    return output_path


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(1)
    fix_receipt(args[0], args[1] if len(args) > 1 else None, strip_points="--strip-points" in flags)


if __name__ == "__main__":
    main()
