"""Draw the presentation version of the system diagram (16:9, large text).

Writes docs/system_diagram_slide.svg and, with a local Chrome or Edge,
docs/system_diagram_slide.png (3840 x 2160). The detailed diagram for the
README is docs/system_diagram.mmd.

usage: python docs/make_slide_diagram.py
"""
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

DOCS = Path(__file__).resolve().parent
sys.path.insert(0, str(DOCS))
from render_diagram import find_browser  # noqa: E402

W, H = 1920, 1080
FONT = "Segoe UI, Arial, Helvetica, sans-serif"

# colours
INK, INK2 = "#1d2733", "#4a5666"
EXT_FILL, EXT_LINE = "#fff4cc", "#c99a06"        # outside the FPGA
BLK_FILL, BLK_LINE = "#e3eefb", "#2f6fb5"        # FPGA logic
FIR_FILL, FIR_LINE = "#fbd9d5", "#c0392b"        # the filter
FPGA_FILL, FPGA_LINE = "#f5f6f8", "#8a94a3"
WIRE = "#2b3440"
CHIP = "#2b3440"

out = []


def text_block(cx, top, lines, bold_first=True, size=21, gap=1.28, color=INK):
    """Centred lines of text starting at `top` (baseline of the first line ~ top + size)."""
    y = top + size
    for i, ln in enumerate(lines):
        s = size + 3 if (i == 0 and bold_first) else size - 2
        w = "700" if (i == 0 and bold_first) else "400"
        c = color if i == 0 else INK2
        out.append(f'<text x="{cx}" y="{y:.0f}" text-anchor="middle" font-size="{s}" '
                   f'font-weight="{w}" fill="{c}">{escape(ln)}</text>')
        y += s * gap + (4 if i == 0 else 0)


def box(x, y, w, h, lines, fill, line, sw=2.5, r=14):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" '
               f'stroke="{line}" stroke-width="{sw}"/>')
    n = len(lines)
    est = 24 * 1.28 + 4 + (n - 1) * 19 * 1.28
    text_block(x + w / 2, y + (h - est) / 2 - 4, lines)


def chip(x, y, label, anchor="middle"):
    """A dark tag naming the switch that controls a block (x, y = centre)."""
    w = 13 * len(label) + 22
    if anchor == "start":
        x += w / 2
    out.append(f'<rect x="{x - w / 2:.0f}" y="{y - 17}" width="{w:.0f}" height="34" rx="17" fill="{CHIP}"/>')
    out.append(f'<text x="{x:.0f}" y="{y + 7}" text-anchor="middle" font-size="19" font-weight="700" '
               f'fill="#ffffff">{escape(label)}</text>')


def wire(points, label=None, at=0, dy=-12, dashed=False, arrow=True, width=3.2):
    d = "M " + " L ".join(f"{x},{y}" for x, y in points)
    dash = ' stroke-dasharray="10 7"' if dashed else ""
    mk = ' marker-end="url(#arr)"' if arrow else ""
    out.append(f'<path d="{d}" fill="none" stroke="{WIRE}" stroke-width="{width}"{dash}{mk}/>')
    if label:
        (x1, y1), (x2, y2) = points[at], points[at + 1]
        lx, ly = (x1 + x2) / 2, (y1 + y2) / 2 + dy
        out.append(f'<text x="{lx:.0f}" y="{ly:.0f}" text-anchor="middle" font-size="17" '
                   f'fill="{INK2}" font-style="italic">{escape(label)}</text>')


def mux(x, y, w, h, label):
    """Trapezoid multiplexer, wide side on the left."""
    s = 22
    out.append(f'<path d="M {x},{y} L {x + w},{y + s} L {x + w},{y + h - s} L {x},{y + h} Z" '
               f'fill="{BLK_FILL}" stroke="{BLK_LINE}" stroke-width="2.5"/>')
    out.append(f'<text x="{x + w / 2}" y="{y + h / 2 + 7}" text-anchor="middle" font-size="19" '
               f'font-weight="700" fill="{INK}" transform="rotate(-90 {x + w / 2} {y + h / 2})">'
               f'{escape(label)}</text>')


# ---------------------------------------------------------------- layout
out.append(f'<rect width="{W}" height="{H}" fill="#ffffff"/>')

# FPGA outline
FX, FY, FW, FH = 345, 70, 1205, 900
out.append(f'<rect x="{FX}" y="{FY}" width="{FW}" height="{FH}" rx="22" fill="{FPGA_FILL}" '
           f'stroke="{FPGA_LINE}" stroke-width="2.5"/>')
out.append(f'<text x="{FX + 28}" y="{FY + 44}" font-size="28" font-weight="700" fill="{INK}">'
           f'Nexys A7-100T FPGA</text>')
out.append(f'<text x="{FX + 28}" y="{FY + 76}" font-size="19" fill="{INK2}">'
           f'Artix-7 · one 98.3 MHz clock · 48 kHz audio, 16-bit</text>')

# inputs (left, outside)
box(30, 215, 270, 130, ["On-board mic", "PDM, 1-bit", "3.072 MHz"], EXT_FILL, EXT_LINE)
box(30, 585, 270, 170, ["Laptop audio", "tone · sweep · noise", "WAV file · laptop mic", "USB-UART"],
    EXT_FILL, EXT_LINE)

# input blocks
box(395, 205, 255, 150, ["Mic front end", "CIC decimator ÷64", "DC block · gain"], BLK_FILL, BLK_LINE)
chip(522, 375, "SW4–5 gain")
box(395, 580, 255, 180, ["Laptop receiver", "UART RX", "16,384-sample FIFO", "paced by the board"],
    BLK_FILL, BLK_LINE)

# source select
mux(715, 360, 62, 270, "Source")
chip(746, 660, "SW3")

# the filter
box(850, 380, 305, 230, ["FIR low-pass filter", "371 taps · 4 coefficient sets", "1 DSP48 multiplier",
                         "symmetric: pre-adder", "halves the multiplies"], FIR_FILL, FIR_LINE, sw=3.5)
# coefficient ROM (cylinder)
cx, cy, cw, ch = 872, 705, 260, 120
out.append(f'<path d="M {cx},{cy + 14} L {cx},{cy + ch - 14} A {cw / 2},16 0 0 0 {cx + cw},{cy + ch - 14} '
           f'L {cx + cw},{cy + 14}" fill="{FIR_FILL}" stroke="{FIR_LINE}" stroke-width="2.5"/>')
out.append(f'<ellipse cx="{cx + cw / 2}" cy="{cy + 14}" rx="{cw / 2}" ry="16" fill="{FIR_FILL}" '
           f'stroke="{FIR_LINE}" stroke-width="2.5"/>')
text_block(cx + cw / 2, cy + 40, ["Coefficient ROM", "cutoff 1 · 2 · 4 · 8 kHz"])
chip(cx + cw / 2, cy + ch + 34, "SW1–2 cutoff")

# bypass
mux(1228, 360, 62, 270, "Bypass")
chip(1259, 660, "SW0")

# outputs (inside)
box(1340, 150, 195, 150, ["Headphone out", "ΔΣ modulator", "1-bit, 3.072 MHz"], BLK_FILL, BLK_LINE)
box(1340, 420, 195, 150, ["To laptop", "UART TX", "x, y every sample"], BLK_FILL, BLK_LINE)
box(1340, 690, 195, 150, ["Level meter", "LED and display", "drivers"], BLK_FILL, BLK_LINE)

# outputs (right, outside)
box(1610, 150, 280, 150, ["Headphone jack", "analog filter", "+ amplifier"], EXT_FILL, EXT_LINE)
box(1610, 385, 280, 220, ["Laptop dashboard", "live scope · spectrum", "bit-exact check vs", "Python model",
                          "play · record WAV"], EXT_FILL, EXT_LINE)
box(1610, 690, 280, 150, ["LEDs & display", "16-LED level bar", "8-digit: source · cutoff"], EXT_FILL, EXT_LINE)

# infrastructure strip
out.append(f'<rect x="395" y="885" width="1130" height="58" rx="12" fill="#ffffff" stroke="{FPGA_LINE}" '
           f'stroke-width="1.8" stroke-dasharray="6 5"/>')
out.append(f'<text x="960" y="921" text-anchor="middle" font-size="18" fill="{INK2}">'
           f'<tspan font-weight="700" fill="{INK}">Clocking &amp; control:</tspan>  MMCM 100 → 98.3 MHz  ·  '
           f'frame timer: 2,048 clocks per sample  ·  switch debounce</text>')

# ---------------------------------------------------------------- wires
wire([(300, 280), (395, 280)])                                   # mic -> front end
wire([(300, 670), (395, 670)])                                   # laptop -> receiver
wire([(650, 280), (685, 280), (685, 420), (715, 420)])           # front end -> source
wire([(650, 670), (685, 670), (685, 570), (715, 570)])           # receiver -> source
wire([(777, 495), (850, 495)])                                   # source -> FIR
out.append(f'<text x="793" y="482" text-anchor="middle" font-size="17" fill="{INK2}" font-style="italic">x</text>')
wire([(1002, 705), (1002, 610)], arrow=True, width=2.6)          # ROM -> FIR
wire([(810, 495), (810, 335), (1200, 335), (1200, 420), (1228, 420)],
     "raw x (bypass)", at=1, dy=-12)                             # raw path
wire([(1155, 495), (1228, 495)], "filtered", dy=-12)             # FIR -> bypass
# y fans out
wire([(1290, 495), (1320, 495), (1320, 225), (1340, 225)])
wire([(1320, 495), (1340, 495)])
wire([(1320, 495), (1320, 765), (1340, 765)])
out.append(f'<text x="1305" y="482" text-anchor="middle" font-size="17" fill="{INK2}" font-style="italic">y</text>')
wire([(1535, 225), (1610, 225)])
wire([(1535, 495), (1610, 495)])
wire([(1535, 765), (1610, 765)])

# key
out.append(f'<text x="960" y="1030" text-anchor="middle" font-size="18" fill="{INK2}">'
           f'<tspan fill="{FIR_LINE}" font-weight="700">■</tspan> filter core   '
           f'<tspan fill="{BLK_LINE}" font-weight="700">■</tspan> FPGA logic   '
           f'<tspan fill="{EXT_LINE}" font-weight="700">■</tspan> outside the FPGA   ·   '
           f'<tspan font-weight="700" fill="{INK}">SWn</tspan> board switch controlling that block   ·   '
           f'both laptop links share the one USB cable</text>')

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
       f'font-family="{FONT}">'
       f'<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5.5" markerHeight="5.5" '
       f'orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="{WIRE}"/></marker></defs>'
       + "\n".join(out) + "</svg>\n")

svg_path = DOCS / "system_diagram_slide.svg"
svg_path.write_text(svg, encoding="utf-8")
print(f"wrote {svg_path}")

# PNG at 2x through a headless browser
png_path = DOCS / "system_diagram_slide.png"
with tempfile.TemporaryDirectory() as tmp:
    page = Path(tmp) / "d.html"
    page.write_text(f'<html><body style="margin:0">{svg}</body></html>', encoding="utf-8")
    cmd = [find_browser(), "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
           f"--user-data-dir={Path(tmp) / 'profile'}", f"--window-size={W},{H}",
           "--force-device-scale-factor=2", f"--screenshot={png_path}", page.as_uri()]
    subprocess.run(cmd, capture_output=True, timeout=120)
print(f"wrote {png_path}" if png_path.exists() else "PNG not written (no browser?)")
