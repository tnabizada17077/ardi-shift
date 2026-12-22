"""Handover document (our Markdown) -> PDF. Needs a Unicode TTF for Azerbaijani letters (ə ş ç ğ ı)."""
import re
from pathlib import Path

from fpdf import FPDF

FONT_DIRS = [Path(__file__).parent / "fonts", Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/dejavu")]
FONT_SETS = [  # (regular, bold, italic, bold-italic)
    ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf", "DejaVuSans-BoldOblique.ttf"),
    ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
]
COLORS = {"red-background": (190, 20, 20), "orange-background": (200, 100, 0), "red": (190, 20, 20), "orange": (200, 100, 0), "gray": (120, 120, 120), "green-background": (20, 130, 50), "green": (20, 130, 50)}


class PDFError(Exception):
    pass


def _find_fonts():
    for d in FONT_DIRS:
        for fs in FONT_SETS:
            paths = [d / f for f in fs]
            if all(p.exists() for p in paths):
                return paths
    raise PDFError("PDF üçün Unicode şrift tapılmadı (DejaVu Sans və ya Arial).")


def _clean(text: str, cmap: set) -> tuple[str, tuple | None]:
    """Strip our Streamlit markup; return (plain-ish text with **bold**, color)."""
    color = None
    m = re.search(r":([a-z-]+)\[", text)
    if m and m.group(1) in COLORS:
        color = COLORS[m.group(1)]
    text = re.sub(r":[a-z-]+\[(.*)\]", r"\1", text)
    text = re.sub(r"</?small>", "", text).replace("`", "")
    text = re.sub(r"(?<!\w)_|_(?!\w)", "", text)  # italic markers
    text = "".join(ch for ch in text if ord(ch) in cmap or ch in "\n*").strip()  # drop emoji etc.
    return re.sub(r"\s{2,}", " ", text), color


def to_pdf(markdown: str) -> bytes:
    reg, bold, ital, bi = _find_fonts()
    pdf = FPDF(format="A4")
    pdf.set_margins(15, 15, 15)
    pdf.set_auto_page_break(True, 15)
    pdf.add_font("U", "", str(reg)); pdf.add_font("U", "B", str(bold))
    pdf.add_font("U", "I", str(ital)); pdf.add_font("U", "BI", str(bi))
    from fontTools.ttLib import TTFont  # installed with fpdf2

    cmap = set(TTFont(str(reg)).getBestCmap().keys())
    pdf.add_page()
    pdf.image(str(Path(__file__).parent / "brand" / "ardi.png"), w=28)
    pdf.ln(4)
    w = pdf.epw

    lines = markdown.split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        if raw.startswith("|"):  # header table: header row, separator, values row
            head = [c.strip() for c in raw.strip("|").split("|")]
            vals = [c.strip() for c in lines[i + 1].strip("|").split("|")] if i + 1 < len(lines) else []
            i += 2
            pdf.set_font("U", "", 10)
            with pdf.table(text_align="CENTER") as t:
                for row in (head, vals):
                    r = t.row()
                    for c in row:
                        r.cell(_clean(c, cmap)[0])
            pdf.ln(3)
            continue
        text, color = _clean(raw, cmap)
        if not text:
            pdf.ln(2)
            continue
        pdf.set_text_color(*(color or (0, 0, 0)))
        if raw.startswith("# "):
            pdf.set_font("U", "B", 18); pdf.multi_cell(w, 9, text.lstrip("# ").strip(), new_x="LMARGIN", new_y="NEXT"); pdf.ln(2)
        elif raw.startswith("## "):
            pdf.ln(2); pdf.set_font("U", "B", 13); pdf.multi_cell(w, 7, text.lstrip("# ").strip(), new_x="LMARGIN", new_y="NEXT")
            pdf.set_draw_color(180, 180, 180); pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + w, pdf.get_y()); pdf.ln(1)
        elif raw.strip() == "---":
            pdf.ln(3); pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + w, pdf.get_y()); pdf.ln(3)
        elif raw.lstrip().startswith("- "):
            pdf.set_font("U", "", 10); pdf.set_x(pdf.l_margin + 4)
            pdf.multi_cell(w - 4, 5, "• " + text[2:].strip(), markdown=True, new_x="LMARGIN", new_y="NEXT")
        elif color == COLORS["gray"]:
            pdf.set_font("U", "I", 8); pdf.set_x(pdf.l_margin + 4)
            pdf.multi_cell(w - 4, 4, text, new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font("U", "", 10)
            pdf.multi_cell(w, 5, text, markdown=True, new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    return bytes(pdf.output())
