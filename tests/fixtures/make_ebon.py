"""Erzeugt synthetische REWE-eBon-PDFs (Courier, schmale Seite) für die Tests.

Aufruf: python tests/fixtures/make_ebon.py tests/fixtures/rewe_2026-11-27.txt tests/fixtures/rewe_2026-11-27.pdf
Benötigt reportlab (nur zum Erzeugen, nicht für die App).
"""
import sys
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

def make(path, lines):
    w = 80 * mm
    lh = 10.5
    h = (len(lines) + 6) * lh
    c = canvas.Canvas(path, pagesize=(w, h))
    c.setFont("Courier", 8.2)
    y = h - 3 * lh
    for line in lines:
        c.drawString(4 * mm, y, line)
        y -= lh
    c.save()

if __name__ == "__main__":
    src, dst = sys.argv[1], sys.argv[2]
    make(dst, open(src, encoding="utf-8").read().splitlines())
