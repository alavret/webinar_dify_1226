#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборка корпоративной базы знаний ООО «Вектор-Снаб» для сценария Dify RAG: DOCX + PDF."""
import os
import re
import sys

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(ROOT, "docs")
OUT_DIR = os.path.join(ROOT, "output")

FONT_DIR = "/System/Library/Fonts/Supplemental"
F_REG = os.path.join(FONT_DIR, "Arial.ttf")
F_BOLD = os.path.join(FONT_DIR, "Arial Bold.ttf")
F_ITAL = os.path.join(FONT_DIR, "Arial Italic.ttf")
F_BI = os.path.join(FONT_DIR, "Arial Bold Italic.ttf")

NAVY_HEX = "13203A"
TEAL_HEX = "19C18D"
SOFT_BG_HEX = "EEF3F9"
BORDER_HEX = "CBD5E1"
MUTED_HEX = "475569"

NAVY_RGB = RGBColor(0x13, 0x20, 0x3A)
MUTED_RGB = RGBColor(0x47, 0x55, 0x69)

NAVY_RL = colors.HexColor("#" + NAVY_HEX)
TEAL_RL = colors.HexColor("#" + TEAL_HEX)
SOFT_BG_RL = colors.HexColor("#" + SOFT_BG_HEX)
BORDER_RL = colors.HexColor("#" + BORDER_HEX)
MUTED_RL = colors.HexColor("#" + MUTED_HEX)
ALT_ROW_RL = colors.HexColor("#F8FAFC")


def parse_md(path):
    """Простой парсер Markdown: h1, h2, h3, bullet, numbered, table, meta, p."""
    blocks = []
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().replace("\r\n", "\n").split("\n")

    i = 0
    while i < len(lines):
        raw_line = lines[i].rstrip()
        stripped = raw_line.strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith("### "):
            blocks.append(("h3", stripped[4:].strip()))
            i += 1
        elif stripped.startswith("## "):
            blocks.append(("h2", stripped[3:].strip()))
            i += 1
        elif stripped.startswith("# "):
            blocks.append(("h1", stripped[2:].strip()))
            i += 1
        elif stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                row_raw = lines[i].strip().strip("|")
                cells = [c.strip() for c in row_raw.split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            if rows:
                blocks.append(("table", rows))
        elif stripped.startswith("- "):
            indent = len(raw_line) - len(raw_line.lstrip(" "))
            blocks.append(("bullet", (indent >= 2, stripped[2:].strip())))
            i += 1
        elif re.match(r"^\d+\.\s+", stripped):
            m = re.match(r"^(\d+\.)\s+(.*)$", stripped)
            blocks.append(("num", (m.group(1), m.group(2).strip())))
            i += 1
        elif stripped.startswith("**") and ":" in stripped and len(blocks) <= 5:
            blocks.append(("meta", stripped))
            i += 1
        else:
            blocks.append(("p", stripped))
            i += 1
    return blocks


def inline_tokens(text):
    """Разбивает строку на фрагменты (text, is_bold, is_code)."""
    pattern = re.compile(r"(\*\*[^*]+?\*\*|`[^`]+?`)")
    out = []
    pos = 0
    for m in pattern.finditer(text):
        if m.start() > pos:
            out.append((text[pos : m.start()], False, False))
        tok = m.group(0)
        if tok.startswith("**"):
            out.append((tok[2:-2], True, False))
        elif tok.startswith("`"):
            out.append((tok[1:-1], False, True))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], False, False))
    return out


def set_cell_shading(cell, hex_color):
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def set_cell_margins(cell, top=80, bottom=80, left=110, right=110):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def add_inline_runs_docx(paragraph, text, font_size=10, color=None, force_bold=False):
    for chunk, is_bold, is_code in inline_tokens(text):
        r = paragraph.add_run(chunk)
        r.font.name = "Courier New" if is_code else "Arial"
        r.font.size = Pt(font_size - 0.5 if is_code else font_size)
        r.bold = force_bold or is_bold
        if color is not None:
            r.font.color.rgb = color


def build_docx(blocks, out_path, doc_label):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin, sec.right_margin = Cm(2.0), Cm(1.8)
    sec.top_margin, sec.bottom_margin = Cm(2.0), Cm(2.0)

    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.15

    # Header
    hdr = sec.header.paragraphs[0]
    hdr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hr = hdr.add_run(f"ООО «Вектор-Снаб» · База знаний · {doc_label}")
    hr.font.name = "Arial"
    hr.font.size = Pt(8)
    hr.font.color.rgb = MUTED_RGB

    # Footer with page number
    ftr = sec.footer.paragraphs[0]
    ftr.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fr1 = ftr.add_run("Внутренний документ ООО «Вектор-Снаб» · Стр. ")
    fr1.font.name = "Arial"
    fr1.font.size = Pt(8)
    fr1.font.color.rgb = MUTED_RGB
    fr2 = ftr.add_run()
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    fr2._r.addnext(fld)

    for kind, val in blocks:
        if kind == "h1":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(8)
            add_inline_runs_docx(p, val, font_size=15, color=NAVY_RGB, force_bold=True)
        elif kind == "meta":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(2)
            add_inline_runs_docx(p, val, font_size=9, color=MUTED_RGB)
        elif kind == "h2":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(12)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.keep_with_next = True
            add_inline_runs_docx(p, val, font_size=12, color=NAVY_RGB, force_bold=True)
        elif kind == "h3":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.keep_with_next = True
            add_inline_runs_docx(p, val, font_size=10.5, color=NAVY_RGB, force_bold=True)
        elif kind == "p":
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(5)
            add_inline_runs_docx(p, val, font_size=10)
        elif kind == "bullet":
            nested, text = val
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(1.2 if nested else 0.6)
            p.paragraph_format.first_line_indent = Cm(-0.35)
            p.paragraph_format.space_after = Pt(3)
            marker = "◦  " if nested else "•  "
            r = p.add_run(marker)
            r.font.name = "Arial"
            r.font.size = Pt(10)
            r.font.color.rgb = NAVY_RGB
            add_inline_runs_docx(p, text, font_size=10)
        elif kind == "num":
            num_lbl, text = val
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.75)
            p.paragraph_format.first_line_indent = Cm(-0.5)
            p.paragraph_format.space_after = Pt(3)
            r = p.add_run(f"{num_lbl} ")
            r.font.name = "Arial"
            r.font.size = Pt(10)
            r.bold = True
            r.font.color.rgb = NAVY_RGB
            add_inline_runs_docx(p, text, font_size=10)
        elif kind == "table":
            ncols = len(val[0])
            table = doc.add_table(rows=0, cols=ncols)
            table.style = "Table Grid"
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            for ridx, row in enumerate(val):
                cells = table.add_row().cells
                for cidx in range(ncols):
                    cell_text = row[cidx] if cidx < len(row) else ""
                    cells[cidx].text = ""
                    set_cell_margins(cells[cidx])
                    para = cells[cidx].paragraphs[0]
                    para.paragraph_format.space_after = Pt(1)
                    para.paragraph_format.line_spacing = 1.05
                    if ridx == 0:
                        set_cell_shading(cells[cidx], NAVY_HEX)
                        add_inline_runs_docx(
                            para,
                            cell_text,
                            font_size=8.5,
                            color=RGBColor(0xFF, 0xFF, 0xFF),
                            force_bold=True,
                        )
                    else:
                        if ridx % 2 == 0:
                            set_cell_shading(cells[cidx], "F8FAFC")
                        add_inline_runs_docx(para, cell_text, font_size=8.5)
            sp = doc.add_paragraph()
            sp.paragraph_format.space_after = Pt(4)

    doc.save(out_path)


# Register PDF fonts
pdfmetrics.registerFont(TTFont("ArialUni", F_REG))
pdfmetrics.registerFont(TTFont("ArialUni-B", F_BOLD))
pdfmetrics.registerFont(TTFont("ArialUni-I", F_ITAL))
pdfmetrics.registerFont(TTFont("ArialUni-BI", F_BI))
pdfmetrics.registerFontFamily(
    "ArialUni",
    normal="ArialUni",
    bold="ArialUni-B",
    italic="ArialUni-I",
    boldItalic="ArialUni-BI",
)

S_H1 = ParagraphStyle(
    "h1",
    fontName="ArialUni-B",
    fontSize=14,
    leading=18,
    textColor=NAVY_RL,
    alignment=TA_LEFT,
    spaceAfter=6,
)
S_META = ParagraphStyle(
    "meta",
    fontName="ArialUni",
    fontSize=8.5,
    leading=11.5,
    textColor=MUTED_RL,
    spaceAfter=2,
)
S_H2 = ParagraphStyle(
    "h2",
    fontName="ArialUni-B",
    fontSize=11.5,
    leading=15,
    textColor=NAVY_RL,
    spaceBefore=11,
    spaceAfter=4,
    keepWithNext=True,
)
S_H3 = ParagraphStyle(
    "h3",
    fontName="ArialUni-B",
    fontSize=10,
    leading=13.5,
    textColor=NAVY_RL,
    spaceBefore=7,
    spaceAfter=3,
    keepWithNext=True,
)
S_P = ParagraphStyle(
    "p",
    fontName="ArialUni",
    fontSize=9.5,
    leading=13.5,
    textColor=colors.HexColor("#1E293B"),
    spaceAfter=4,
)
S_LI = ParagraphStyle(
    "li",
    parent=S_P,
    leftIndent=16,
    firstLineIndent=-10,
    spaceAfter=2.5,
)
S_LI_NESTED = ParagraphStyle(
    "li2",
    parent=S_P,
    leftIndent=28,
    firstLineIndent=-10,
    spaceAfter=2,
)
S_TH = ParagraphStyle(
    "th",
    fontName="ArialUni-B",
    fontSize=8,
    leading=10.5,
    textColor=colors.white,
)
S_TD = ParagraphStyle(
    "td",
    fontName="ArialUni",
    fontSize=8,
    leading=10.5,
    textColor=colors.HexColor("#1E293B"),
)


def esc(text):
    text = text.replace("₽", "руб.")
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def rl_markup(text):
    parts = []
    for chunk, is_bold, is_code in inline_tokens(text):
        safe = esc(chunk)
        if is_bold:
            parts.append(f"<b>{safe}</b>")
        elif is_code:
            parts.append(f'<font color="#0F4C81"><b>{safe}</b></font>')
        else:
            parts.append(safe)
    return "".join(parts)


class KBNumberedCanvas(rl_canvas.Canvas):
    def __init__(self, *args, doc_label="", **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []
        self._doc_label = doc_label

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(total)
            super().showPage()
        super().save()

    def _draw_chrome(self, total):
        w, h = A4
        self.saveState()
        self.setFont("ArialUni", 7.5)
        self.setFillColor(MUTED_RL)
        self.drawRightString(w - 1.8 * cm, h - 1.2 * cm, f"ООО «Вектор-Снаб» · База знаний · {self._doc_label}")
        self.setStrokeColor(TEAL_RL)
        self.setLineWidth(1.0)
        self.line(1.8 * cm, h - 1.35 * cm, w - 1.8 * cm, h - 1.35 * cm)
        self.drawCentredString(w / 2.0, 1.15 * cm, f"Внутренний документ ООО «Вектор-Снаб» · Стр. {self._pageNumber} из {total}")
        self.restoreState()


def compute_col_widths(rows, total_width):
    ncols = len(rows[0])
    max_lens = [8] * ncols
    for r in rows:
        for i in range(min(ncols, len(r))):
            max_lens[i] = max(max_lens[i], min(len(r[i]), 55))
    # Give slightly softer exponent so wide columns don't crush narrow ones
    weights = [max(4.0, l ** 0.72) for l in max_lens]
    s = sum(weights)
    return [total_width * (w / s) for w in weights]


def build_pdf(blocks, out_path, doc_label):
    avail_w = A4[0] - 3.6 * cm
    doc = SimpleDocTemplate(
        out_path,
        pagesize=A4,
        leftMargin=1.8 * cm,
        rightMargin=1.8 * cm,
        topMargin=1.9 * cm,
        bottomMargin=1.8 * cm,
        title=doc_label,
        author="ООО «Вектор-Снаб»",
    )
    story = []
    meta_done = False

    for kind, val in blocks:
        if kind == "h1":
            story.append(Paragraph(rl_markup(val), S_H1))
        elif kind == "meta":
            story.append(Paragraph(rl_markup(val), S_META))
        else:
            if not meta_done:
                story.append(Spacer(1, 4))
                story.append(HRFlowable(width="100%", thickness=1, color=TEAL_RL, spaceAfter=6))
                meta_done = True
            if kind == "h2":
                story.append(Paragraph(rl_markup(val), S_H2))
            elif kind == "h3":
                story.append(Paragraph(rl_markup(val), S_H3))
            elif kind == "p":
                story.append(Paragraph(rl_markup(val), S_P))
            elif kind == "bullet":
                nested, text = val
                marker = "◦ " if nested else "• "
                st = S_LI_NESTED if nested else S_LI
                story.append(Paragraph(marker + rl_markup(text), st))
            elif kind == "num":
                num_lbl, text = val
                story.append(Paragraph(f"<b>{esc(num_lbl)}</b> " + rl_markup(text), S_LI))
            elif kind == "table":
                ncols = len(val[0])
                col_w = compute_col_widths(val, avail_w)
                tdata = []
                for ridx, row in enumerate(val):
                    st = S_TH if ridx == 0 else S_TD
                    tdata.append(
                        [Paragraph(rl_markup(row[c] if c < len(row) else ""), st) for c in range(ncols)]
                    )
                t = Table(tdata, colWidths=col_w, repeatRows=1)
                ts = [
                    ("BACKGROUND", (0, 0), (-1, 0), NAVY_RL),
                    ("GRID", (0, 0), (-1, -1), 0.4, BORDER_RL),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ]
                for ridx in range(1, len(tdata)):
                    if ridx % 2 == 0:
                        ts.append(("BACKGROUND", (0, ridx), (-1, ridx), ALT_ROW_RL))
                t.setStyle(TableStyle(ts))
                story.append(Spacer(1, 3))
                story.append(t)
                story.append(Spacer(1, 6))

    doc.build(story, canvasmaker=lambda *a, **kw: KBNumberedCanvas(*a, doc_label=doc_label, **kw))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    md_files = []
    for root_dir, _, files in os.walk(DOCS_DIR):
        for fn in sorted(files):
            if fn.endswith(".md"):
                md_files.append(os.path.join(root_dir, fn))
    md_files.sort()

    for md_path in md_files:
        stem = os.path.splitext(os.path.basename(md_path))[0]
        blocks = parse_md(md_path)
        label = stem.replace("_", " ")
        docx_path = os.path.join(OUT_DIR, stem + ".docx")
        pdf_path = os.path.join(OUT_DIR, stem + ".pdf")
        build_docx(blocks, docx_path, label)
        build_pdf(blocks, pdf_path, label)
        print(f"OK: {stem} -> DOCX ({os.path.getsize(docx_path)} B), PDF ({os.path.getsize(pdf_path)} B)")


if __name__ == "__main__":
    main()
