#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборка пакета договоров: DOCX + PDF (текстовый) + PDF (скан с картинками)."""
import io
import math
import os
import random
import re
import sys

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.enums import TA_JUSTIFY, TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle, Paragraph,
                                Spacer)
from reportlab.lib import colors
from reportlab.pdfgen import canvas as rl_canvas

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output")

FONT_DIR = "/System/Library/Fonts/Supplemental"
F_TNR = os.path.join(FONT_DIR, "Times New Roman.ttf")
F_TNR_B = os.path.join(FONT_DIR, "Times New Roman Bold.ttf")
F_TNR_I = os.path.join(FONT_DIR, "Times New Roman Italic.ttf")
F_TNR_BI = os.path.join(FONT_DIR, "Times New Roman Bold Italic.ttf")
F_HAND = os.path.join(FONT_DIR, "Bradley Hand Bold.ttf")

# ----------------------------------------------------------------------------- parser
def parse_md(path):
    blocks = []
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue
        if line.startswith("## "):
            blocks.append(("h2", line[3:].strip()))
            i += 1
        elif line.startswith("# "):
            blocks.append(("h1", line[2:].strip()))
            i += 1
        elif line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                raw = lines[i].strip().strip("|")
                cells = [c.strip() for c in raw.split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            blocks.append(("table", rows))
        else:
            blocks.append(("p", line.strip()))
            i += 1
    return blocks


def strip_inline(text):
    text = text.replace("~~", "")
    text = re.sub(r"\[\[h:(.+?)\]\]", r"\1", text)
    return text


def bold_runs(text):
    parts = re.split(r"\*\*(.+?)\*\*", text)
    out = []
    for idx, chunk in enumerate(parts):
        if chunk:
            out.append((chunk, idx % 2 == 1))
    return out


def doc_meta(path):
    """Мета для колонтитула: (номер, дата) — вытаскиваем из текста."""
    txt = open(path, encoding="utf-8").read()
    m = re.search(r"№\s*([^\n]{1,40})", txt)
    number = ("№ " + m.group(1).strip()) if m else ""
    d = re.search(r"«(.{1,20}?)»\s+(\d{4})", txt)
    date = ""
    if d:
        date = "«%s» %s" % (d.group(1), d.group(2))
    return number, date


# ----------------------------------------------------------------------------- DOCX
def build_docx(blocks, out_path, title):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin, sec.right_margin = Cm(3.0), Cm(1.5)
    sec.top_margin, sec.bottom_margin = Cm(2.0), Cm(2.0)

    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(11)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    st.paragraph_format.space_after = Pt(4)
    st.paragraph_format.line_spacing = 1.08

    # нумерация страниц в нижнем колонтитуле
    footer_p = sec.footer.paragraphs[0]
    footer_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = footer_p.add_run()
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    run._r.addnext(fld)

    for kind, value in blocks:
        if kind == "h1":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(10)
            r = p.add_run(strip_inline(value))
            r.bold = True
            r.font.size = Pt(13)
        elif kind == "h2":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(4)
            r = p.add_run(strip_inline(value))
            r.bold = True
            r.font.size = Pt(11)
        elif kind == "p":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.first_line_indent = Cm(1.25)
            for chunk, is_bold in bold_runs(value):
                r = p.add_run(chunk)
                r.bold = is_bold
        elif kind == "table":
            table = doc.add_table(rows=0, cols=len(value[0]))
            table.style = "Table Grid"
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            for ridx, row in enumerate(value):
                cells = table.add_row().cells
                for cidx, cell_text in enumerate(row[: len(value[0])]):
                    cells[cidx].text = ""
                    para = cells[cidx].paragraphs[0]
                    para.paragraph_format.space_after = Pt(1)
                    para.paragraph_format.first_line_indent = Cm(0)
                    r = para.add_run(strip_inline(cell_text))
                    r.font.size = Pt(8.5)
                    r.bold = ridx == 0
            doc.add_paragraph()
    doc.save(out_path)


# ----------------------------------------------------------------------------- PDF text
pdfmetrics.registerFont(TTFont("TNR", F_TNR))
pdfmetrics.registerFont(TTFont("TNR-B", F_TNR_B))
pdfmetrics.registerFont(TTFont("TNR-I", F_TNR_I))
pdfmetrics.registerFont(TTFont("TNR-BI", F_TNR_BI))
pdfmetrics.registerFontFamily("TNR", normal="TNR", bold="TNR-B",
                              italic="TNR-I", boldItalic="TNR-BI")

S_H1 = ParagraphStyle("h1", fontName="TNR-B", fontSize=13, leading=17,
                      alignment=TA_CENTER, spaceAfter=10)
S_H2 = ParagraphStyle("h2", fontName="TNR-B", fontSize=11, leading=15,
                      spaceBefore=9, spaceAfter=4)
S_P = ParagraphStyle("p", fontName="TNR", fontSize=11, leading=15,
                     alignment=TA_JUSTIFY, firstLineIndent=30, spaceAfter=4)
S_CELL = ParagraphStyle("cell", fontName="TNR", fontSize=7.5, leading=9)


def esc(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def to_para(text, style):
    body = ""
    for chunk, is_bold in bold_runs(strip_inline(text)):
        body += "<b>%s</b>" % esc(chunk) if is_bold else esc(chunk)
    return Paragraph(body, style)


class NumberedCanvas(rl_canvas.Canvas):
    def __init__(self, *a, **kw):
        rl_canvas.Canvas.__init__(self, *a, **kw)
        self._saved = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self.setFont("TNR", 8)
            self.drawCentredString(A4[0] / 2, 1.2 * cm, "стр. %d из %d" % (self._pageNumber, total))
            rl_canvas.Canvas.showPage(self)
        rl_canvas.Canvas.save(self)


def meta_from_blocks(blocks):
    num, date = "", ""
    for kind, value in blocks[:8]:
        if kind == "h1" and not num:
            m = re.search(r"№\s*(\S+)", value)
            num = m.group(1) if m else ""
        if kind == "p" and not date:
            m = re.search(r"«(.{1,20}?)»\s+(\d{4})", value)
            if m:
                date = "%s.%s" % (m.group(1), m.group(2))
    return num, date


def build_pdf(blocks, out_path, title, human_title=""):
    if not human_title:
        num, date = meta_from_blocks(blocks)
        human_title = ("Договор поставки № " + num) if num else "Договор поставки"
        if date:
            human_title += " от " + date
    doc = SimpleDocTemplate(out_path, pagesize=A4,
                          leftMargin=3.0 * cm, rightMargin=1.5 * cm,
                          topMargin=2.0 * cm, bottomMargin=2.0 * cm,
                          title=title)

    def header(canv, d):
        canv.setFont("TNR", 8)
        canv.setFillGray(0.45)
        canv.drawString(3.0 * cm, A4[1] - 1.3 * cm, "ООО «Вектор-Снаб» · проверка договоров")
        canv.drawRightString(A4[0] - 1.5 * cm, A4[1] - 1.3 * cm, human_title or "")
        canv.setFillGray(0)

    doc.build(_pdf_story(blocks), onFirstPage=header, onLaterPages=header,
              canvasmaker=NumberedCanvas)


def _pdf_story(blocks):
    story = []
    for kind, value in blocks:
        if kind == "h1":
            story.append(Paragraph(esc(strip_inline(value)), S_H1))
        elif kind == "h2":
            story.append(Paragraph(esc(strip_inline(value)), S_H2))
        elif kind == "p":
            story.append(to_para(value, S_P))
        elif kind == "table":
            ncol = len(value[0])
            data = [[Paragraph(esc(strip_inline(c)), S_CELL) for c in row[:ncol]] for row in value]
            width = A4[0] - 4.5 * cm
            if ncol == 2 and len(value) <= 6:
                colw = [width / 2] * 2
            else:
                colw = [width / ncol] * ncol
            t = Table(data, colWidths=colw, repeatRows=1)
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#999999")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0f0f0")),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]))
            story.append(Spacer(1, 6))
            story.append(t)
            story.append(Spacer(1, 8))
    return story


# ----------------------------------------------------------------------------- PDF "скан"
CM = 150 / 2.54
PW, PH = int(21 * CM), int(29.7 * CM)          # A4 @150 dpi
ML, MR, MT, MB = int(3.0 * CM), int(1.5 * CM), int(2.0 * CM), int(1.8 * CM)


def fnt(size, bold=False, italic=False):
    path = F_TNR_BI if (bold and italic) else F_TNR_B if bold else F_TNR_I if italic else F_TNR
    return ImageFont.truetype(path, size)


def wrap(words, f, draw, maxw):
    lines, cur = [], []
    for w in words:
        trial = " ".join(cur + [w])
        if draw.textlength(trial, font=f) <= maxw or not cur:
            cur.append(w)
        else:
            lines.append(cur)
            cur = [w]
    if cur:
        lines.append(cur)
    return lines


def page_background(rng):
    img = Image.new("RGB", (PW, PH), (250, 248, 241))
    d = ImageDraw.Draw(img)
    # неровность освещения сканера: тёмный правый край + серый обрез
    for x in range(PW - 90, PW):
        k = int(16 * (x - (PW - 90)) / 90)
        d.line([(x, 0), (x, PH)], fill=(250 - k, 248 - k, 241 - k))
    d.rectangle([0, 0, PW, PH], outline=(236, 233, 227), width=5)
    for _ in range(16000):
        x, y = rng.randint(0, PW - 1), rng.randint(0, PH - 1)
        v = rng.randint(-11, 7)
        px = img.getpixel((x, y))
        img.putpixel((x, y), tuple(max(0, min(255, c + v)) for c in px))
    # вертикальные полосы лампы сканера
    for _ in range(14):
        x = rng.randint(0, PW)
        d.line([(x, 0), (x, PH)], fill=(244, 242, 235))
    return img


def draw_stamp(img, cx, cy, r=112, angle=-11):
    layer = Image.new("RGBA", (2 * r + 40, 2 * r + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    ink = (62, 42, 132, 145)
    c = r + 20
    d.ellipse([20, 20, 20 + 2 * r, 20 + 2 * r], outline=ink, width=6)
    d.ellipse([36, 36, 36 + 2 * r - 32, 36 + 2 * r - 32], outline=ink, width=2)
    f1 = fnt(17, bold=True)
    f2 = fnt(13)
    d.text((c, c - 30), "ООО «ТЕХНОСКЛАД»", font=f1, fill=ink, anchor="mm")
    d.text((c, c - 6), "г. Мытищи, МО", font=f2, fill=ink, anchor="mm")
    d.text((c, c + 16), "ИНН 5029123456", font=f2, fill=ink, anchor="mm")
    d.line([c - 62, c + 34, c + 62, c + 34], fill=ink, width=2)
    layer = layer.rotate(angle, resample=Image.BICUBIC, expand=False)
    img.paste(layer, (cx - r - 20, cy - r - 20), layer)


def draw_signature(img, x, y, scale=1.0, seed=7):
    rng = random.Random(seed)
    layer = Image.new("RGBA", (420, 160), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    ink = (18, 28, 110, 230)
    pts = []
    n = 46
    for i in range(n):
        t = i / (n - 1)
        px = 20 + t * 250 * scale
        py = 90 - 26 * math.sin(t * 9.5 + 0.6) - 10 * math.sin(t * 3.1) + rng.uniform(-1.6, 1.6)
        pts.append((px, py))
    d.line(pts, fill=ink, width=3, joint="curve")
    # росчерк
    d.line([(250 * scale, 96), (330 * scale, 60), (312 * scale, 108), (375 * scale, 72)],
           fill=ink, width=3, joint="curve")
    d.arc([30, 40, 90, 140], 250, 300, fill=ink, width=2)
    layer = layer.rotate(4, resample=Image.BICUBIC, expand=False)
    img.paste(layer, (int(x), int(y)), layer)


def render_scan(blocks, out_path, seed=2026):
    rng = random.Random(seed)
    pages, img, draw = [], page_background(rng), None
    state = {"stamp_at": None, "page_idx": 0}
    draw = ImageDraw.Draw(img)
    y = MT
    right = PW - MR
    body_f, body_fb = fnt(26), fnt(26, bold=True)

    def newpage():
        nonlocal pages, img, draw, y
        pages.append(img)
        img = page_background(rng)
        draw = ImageDraw.Draw(img)
        y = MT

    def need(h):
        if y + h > PH - MB:
            newpage()

    # штамп "копия верна" на первой странице
    for kind, value in blocks:
        if kind == "h1":
            need(60)
            f = fnt(32, bold=True) if value.isupper() or True else body_fb
            for line in wrap(value.split(), f, draw, right - ML):
                txt = " ".join(line)
                draw.text((PW / 2, y), txt, font=f, fill=(20, 20, 20), anchor="ma")
                y += 40
            y += 18
        elif kind == "h2":
            need(60)
            y += 8
            for line in wrap(value.split(), body_fb, draw, right - ML):
                draw.text((ML, y), " ".join(line), font=body_fb, fill=(18, 18, 18))
                y += 32
            y += 6
        elif kind == "p":
            # разбиваем на "сегменты" для рукописных правок
            text = value
            segments = []  # (text, style)
            pos = 0
            for m in re.finditer(r"~~(.+?)~~|\[\[h:(.+?)\]\]", text):
                if m.start() > pos:
                    segments.append((text[pos:m.start()], "plain"))
                if m.group(1):
                    segments.append((m.group(1), "strike"))
                else:
                    segments.append((m.group(2), "hand"))
                pos = m.end()
            if pos < len(text):
                segments.append((text[pos:], "plain"))
            if not segments:
                segments = [(text, "plain")]
            # словарь: слово -> стиль
            words = []
            for seg_text, st in segments:
                for w in seg_text.split():
                    words.append((w, st))
            f = body_f
            lines = wrap([w for w, _ in words], f, draw, right - ML - 34)
            for li, line in enumerate(lines):
                need(34)
                idx = 0
                # сопоставляем словам стили по порядку
                offset = sum(len(l) for l in lines[:li])
                line_types = [words[offset + k][1] for k in range(len(line))]
                x = ML + (34 if li == 0 else 10)
                total = draw.textlength(" ".join(line), font=f)
                avail = right - ML - (34 if li == 0 else 10)
                gap_extra = 0
                if li < len(lines) - 1 and total < avail:
                    gap_extra = (avail - total) / max(1, len(line) - 1)
                for wi, word in enumerate(line):
                    st = line_types[wi]
                    if st == "hand":
                        hf = fnt(34)
                        try:
                            wlen = draw.textlength(word, font=hf)
                        except Exception:
                            hf = fnt(30, italic=True)
                            wlen = draw.textlength(word, font=hf)
                        draw.text((x, y - 6), word, font=hf, fill=(14, 24, 120))
                        x += wlen + 10 + gap_extra
                    else:
                        draw.text((x, y), word, font=f, fill=(22, 22, 22))
                        wl = draw.textlength(word, font=f)
                        if st == "strike":
                            draw.line([(x, y + 13), (x + wl, y + 13)], fill=(90, 90, 90), width=2)
                        x += wl + 10 + gap_extra
                y += 34
            y += 8
        elif kind == "table":
            ncol = len(value[0])
            width = right - ML
            if ncol == 2 and len(value) <= 6:
                colw = [width / 2] * 2
            else:
                weights = {5: [5, 22, 12, 7, 8, 9, 11], 6: [5, 26, 10, 10, 12, 14]}
                w = weights.get(ncol, [1] * ncol)
                s = sum(w)
                colw = [width * v / s for v in w]
            cellf = fnt(20)
            rows = []
            for row in value:
                cells = []
                for ci, ctext in enumerate(row[:ncol]):
                    cells.append(wrap(strip_inline(ctext).split(), cellf, draw, colw[ci] - 8))
                rows.append(cells)
            for ri, cells in enumerate(rows):
                h = max(len(c) for c in cells) * 24 + 10
                need(h)
                x = ML
                for ci, lines in enumerate(cells):
                    if any("М.П." in " ".join(l) for l in lines) and ci == 0:
                        state["stamp_at"] = (x, y, colw[ci], h)
                        state["page_idx"] = len(pages)
                    draw.rectangle([x, y, x + colw[ci], y + h], outline=(70, 70, 70), width=1)
                    ty = y + 5
                    for ln in lines:
                        draw.text((x + 4, ty), " ".join(ln), font=cellf, fill=(25, 25, 25))
                        ty += 24
                    x += colw[ci]
                y += h
            y += 14

    pages.append(img)

    # пост-обработка: поворот, размытие, шум, штампы
    out_pages = []
    for pi, page in enumerate(pages):
        ang = rng.uniform(-0.5, 0.5)
        page = page.rotate(ang, resample=Image.BICUBIC, fillcolor=(250, 248, 241))
        if pi == 0:
            fs = fnt(21, bold=True)
            layer = Image.new("RGBA", (240, 54), (0, 0, 0, 0))
            ld = ImageDraw.Draw(layer)
            ld.rectangle([2, 2, 237, 51], outline=(168, 32, 32, 210), width=3)
            ld.text((118, 26), "КОПИЯ ВЕРНА", font=fs, fill=(168, 32, 32, 215), anchor="mm")
            layer = layer.rotate(-6, resample=Image.BICUBIC, expand=True)
            page = page.convert("RGBA")
            page.paste(layer, (PW - MR - 260, MT - 34), layer)
            page = page.convert("RGB")
        if state["stamp_at"] and state["page_idx"] == pi:
            x0, y0, w0, h0 = state["stamp_at"]
            page = page.convert("RGBA")
            draw_stamp(page, int(x0 + w0 * 0.60), int(y0 + h0 * 0.56), r=138)
            draw_signature(page, int(x0 + w0 * 0.02), int(y0 - 50), scale=0.95)
            page = page.convert("RGB")
        # мелкая "пыль" сканера
        d = ImageDraw.Draw(page)
        for _ in range(500):
            x, y2 = rng.randint(0, PW - 1), rng.randint(0, PH - 1)
            if rng.random() < 0.5:
                d.point((x, y2), fill=(200, 195, 185))
        page = page.filter(ImageFilter.GaussianBlur(1.1))
        # выцветание бумаги (тёплый оттенок) и JPEG-артефакты сканера
        r_, g_, b_ = page.split()
        page = Image.merge("RGB", (r_.point(lambda v: int(v * 0.955 + 9)),
                                   g_.point(lambda v: int(v * 0.950 + 9)),
                                   b_.point(lambda v: int(v * 0.915 + 10))))
        buf = io.BytesIO()
        page.save(buf, "JPEG", quality=58)
        buf.seek(0)
        page = Image.open(buf).convert("RGB")
        out_pages.append(page)

    out_pages[0].save(out_path, "PDF", resolution=150.0, save_all=True,
                      append_images=out_pages[1:])
    return len(out_pages)


# ----------------------------------------------------------------------------- клон
def clone_template(src, dst, repl):
    txt = open(src, encoding="utf-8").read()
    for a, b in repl:
        if a not in txt:
            raise SystemExit("не найдено для замены: %r" % a)
        txt = txt.replace(a, b)
    open(dst, "w", encoding="utf-8").write(txt)


def main():
    os.makedirs(OUT, exist_ok=True)
    made = []

    # 0. эталонный шаблон
    tpl = os.path.join(ROOT, "contracts/00_ideal_template/Договор_поставки_ТЕМПЛЕЙТ_v3_ТехноЛайн.md")
    blocks = parse_md(tpl)
    base = "Договор_поставки_ВС-2026-0142_ТЕМПЛЕЙТ_ТехноЛайн"
    build_docx(blocks, os.path.join(OUT, base + ".docx"), base)
    build_pdf(blocks, os.path.join(OUT, base + ".pdf"), base)
    made += [base + ".docx", base + ".pdf"]

    # 0b. эталонный шаблон "пустой" (для заполнения) — см. отдельный файл
    # 03. корректный аналог (в пределах политики)
    v1_src = os.path.join(ROOT, "build/_valid_variant_src.md")
    clone_template(tpl, v1_src, [
        ("№ ВС-2026/0142", "№ ВС-2026/0151"),
        ("«10» февраля 2026 г.", "«17» марта 2026 г."),
        ("от 10.02.2026", "от 17.03.2026"),
        ("«ТехноЛайн»", "«СнабРесурс»"),
        ("ОГРН 1115029001234, ИНН 5024119876, КПП 502401001", "ОГРН 1137746000987, ИНН 7714567890, КПП 771401001"),
        ("Лебедева Игоря Николаевича", "Романова Дмитрия Павловича"),
        ("143402, Московская обл., г. Красногорск, ул. Промышленная, д. 7, пом. 12",
         "127015, г. Москва, ул. Новодмитровская, д. 2, корп. 1, оф. 611"),
        ("ИНН 5024119876 / КПП 502401001", "ИНН 7714567890 / КПП 771401001"),
        ("ОГРН 1115029001234", "ОГРН 1137746000987"),
        ("supply@technoline.ru", "sales@snabresurs.ru"),
        ("/ И.Н. Лебедев /", "/ Д.П. Романов /"),
        ("в течение 30 (тридцати) календарных дней", "в течение 45 (сорока пяти) календарных дней"),
        ("не позднее 15 (пятнадцати) рабочих дней", "не позднее 25 (двадцати пяти) рабочих дней"),
        ("0,1 % (ноль целых одна десятая процента)", "0,15 % (ноль целых пятнадцать сотых процента)"),
        ("ограничена 10 % (десятью процентами)", "ограничена 12 % (двенадцатью процентами)"),
        ("0,02 % (ноль целых две сотых процента)", "0,03 % (ноль целых три сотых процента)"),
        ("в течение 10 (десяти) рабочих дней с даты поставки.", "в течение 12 (двенадцати) рабочих дней с даты поставки."),
        ("Гарантийный срок на Товар составляет 12 (двенадцать) месяцев",
         "Гарантийный срок на Товар составляет 18 (восемнадцать) месяцев"),
        ("Гарантийный срок: 12 месяцев", "Гарантийный срок: 18 месяцев"),
        ("отсрочка 30 календарных дней", "отсрочка 45 календарных дней"),
        ("4 850,00", "4 800,00"),
        ("1 940 000,00", "1 920 000,00"),
        ("4 245 500 (четыре миллиона двести сорок пять тысяч пятьсот)",
         "4 225 500 (четыре миллиона двести двадцать пять тысяч пятьсот)"),
        ("4 245 500,00", "4 225 500,00"),
    ])
    blocks = parse_md(v1_src)
    base = "Договор_поставки_ВС-2026-0151_СнабРесурс_КОРРЕКТНЫЙ"
    build_docx(blocks, os.path.join(OUT, base + ".docx"), base)
    build_pdf(blocks, os.path.join(OUT, base + ".pdf"), base)
    made += [base + ".docx", base + ".pdf"]

    # 01 Альфа-Трейд
    p = os.path.join(ROOT, "contracts/01_alfa_trade/Договор_поставки_АТ-114_2026_Альфа-Трейд.md")
    blocks = parse_md(p)
    base = "Договор_поставки_АТ-114_2026_Альфа-Трейд"
    build_docx(blocks, os.path.join(OUT, base + ".docx"), base)
    build_pdf(blocks, os.path.join(OUT, base + ".pdf"), base)
    made += [base + ".docx", base + ".pdf"]

    # 02 СибПромСнаб
    p = os.path.join(ROOT, "contracts/02_sibpromsnab/Договор_поставки_СПС-2026-77_СибПромСнаб.md")
    blocks = parse_md(p)
    base = "Договор_поставки_СПС-2026-77_СибПромСнаб"
    build_docx(blocks, os.path.join(OUT, base + ".docx"), base)
    build_pdf(blocks, os.path.join(OUT, base + ".pdf"), base)
    made += [base + ".docx", base + ".pdf"]

    # 03 Глобал Импорт
    p = os.path.join(ROOT, "contracts/03_global_import/Договор_поставки_Глобал_Импорт_б-н.md")
    blocks = parse_md(p)
    base = "Договор_поставки_Глобал_Импорт_б-н"
    build_docx(blocks, os.path.join(OUT, base + ".docx"), base)
    build_pdf(blocks, os.path.join(OUT, base + ".pdf"), base)
    made += [base + ".docx", base + ".pdf"]

    # 04 ТехноСклад — скан
    p = os.path.join(ROOT, "contracts/04_technosklad_scanned/Договор_поставки_6-26-С_ТехноСклад.md")
    blocks = parse_md(p)
    base = "Договор_поставки_6-26-С_ТехноСклад_СКАН"
    n = render_scan(blocks, os.path.join(OUT, base + ".pdf"))
    made.append("%s.pdf (%d стр., только изображения)" % (base, n))

    # политика
    pol = os.path.join(ROOT, "policy/Политика_закупок_ПЗ-2026.md")
    blocks = parse_md(pol)
    base = "Политика_закупок_ПЗ-2026"
    build_docx(blocks, os.path.join(OUT, base + ".docx"), base)
    build_pdf(blocks, os.path.join(OUT, base + ".pdf"), base)
    made += [base + ".docx", base + ".pdf"]

    print("\n".join(made))


if __name__ == "__main__":
    main()
