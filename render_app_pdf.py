#!/usr/bin/env python3
"""
Render a Kaufland transaction JSON (from kaufland-api) into the same
narrow app-style receipt PDF the Kaufland app produces (~381pt wide):

  - light-blue "You earned N points" banner (#e5f5fb)
  - Kaufland logo (the "PrintLogo" directive in receiptText)
  - monospace receipt body (receiptText lines)
  - "V0;..." fiscal line rendered as a QR code
  - "{CODE_C}NNN" line rendered as a Code128 barcode + number

Usage:
    python3 render_app_pdf.py <transaction.json> [output.pdf]
"""

import base64
import io
import json
import sys
from pathlib import Path

import pymupdf
import qrcode
from barcode import Code128
from barcode.writer import ImageWriter

PAGE_W = 381.0          # app PDF width in pt
BANNER_H = 54.0
LINE_H = 16.7           # mono line pitch
FONT_SIZE = 14.0
BODY_COLOR = (0x3C / 255, 0x3C / 255, 0x3C / 255)
BANNER_FILL = (0xE5 / 255, 0xF5 / 255, 0xFB / 255)
TEAL = (0x00 / 255, 0x70 / 255, 0x99 / 255)
MONO = "courier"        # pymupdf built-in monospace
SANS = "helv"


def qr_png(data: str) -> bytes:
    img = qrcode.make(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def code128_png(number: str) -> bytes:
    buf = io.BytesIO()
    Code128(number, writer=ImageWriter()).write(buf, options={"write_text": False, "quiet_zone": 2})
    buf.seek(0)
    return buf.getvalue()


def render(json_path: str, output_path: str | None = None) -> str:
    src = Path(json_path)
    if output_path is None:
        output_path = str(src.with_suffix("")) + "_app.pdf"

    t = json.loads(src.read_text())
    text = base64.b64decode(t["receiptText"]).decode("utf-8", "replace")
    points = t.get("bonusPoints")

    # layout pass: compute final height without drawing
    lines = text.splitlines()
    h = BANNER_H + 48.0 + 20.0
    for line in lines:
        s = line.strip()
        if s.startswith("PrintLogo"):
            continue
        if s.startswith("V0;"):
            h += 4 + 137.0 + 8
        elif "{CODE_C}" in line:
            h += 4 + 102.0 + 24
        else:
            h += LINE_H
    h += 20.0

    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=h)

    y = 0.0
    # --- banner ---
    if points:
        page.draw_rect(pymupdf.Rect(0, 0, PAGE_W, BANNER_H), color=None, fill=BANNER_FILL)
        page.draw_rect(pymupdf.Rect(15, 15, 39, 39), color=None, fill=TEAL)
        page.draw_rect(pymupdf.Rect(26.2, 21, 27.8, 33), color=None, fill=(1, 1, 1))
        page.insert_text((53, 14.7 + FONT_SIZE * 0.75), f"You earned {points} points for this purchase.",
                         fontsize=FONT_SIZE, fontname=SANS, color=BODY_COLOR)
        y = BANNER_H

    # --- logo zone (PrintLogo directive) ---
    y += 48.0
    page.insert_text((134, y - 24), "Kaufland", fontsize=17, fontname="hebo", color=BODY_COLOR)
    y += 20.0

    for raw in text.splitlines():
        line = raw.rstrip("\n")
        if line.strip().startswith("PrintLogo"):
            continue  # logo already drawn
        if line.strip().startswith("V0;"):
            # fiscal signature -> QR code, ~137pt square centered
            side = 137.0
            x = (PAGE_W - side) / 2
            page.insert_image(pymupdf.Rect(x, y + 4, x + side, y + 4 + side), stream=qr_png(line.strip()))
            y += 4 + side + 8
            continue
        if "{CODE_C}" in line:
            number = line.split("{CODE_C}", 1)[1].strip()
            # barcode image ~275x102pt at x=53, then number below in 17pt sans
            bw, bh = 275.0, 102.0
            page.insert_image(pymupdf.Rect(53, y + 4, 53 + bw, y + 4 + bh), stream=code128_png(number))
            page.insert_text((53, y + 4 + bh + 17), number, fontsize=17, fontname=SANS, color=BODY_COLOR)
            y += 4 + bh + 24
            continue
        if line.strip():
            page.insert_text((0, y + FONT_SIZE), line, fontsize=FONT_SIZE, fontname=MONO, color=BODY_COLOR)
        y += LINE_H

    doc.save(output_path, deflate=True, garbage=3)
    doc.close()
    print(f"Saved : {output_path}")
    return output_path


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    render(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)


if __name__ == "__main__":
    main()
