"""Converts paper/paper.html to an editable Word file. Usage: python paper/build_docx.py figure.png out.docx"""
import copy, re, sys
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from lxml import html

FIG, OUT = sys.argv[1:3]
root = html.parse("paper/paper.html", parser=html.HTMLParser(encoding="utf-8")).getroot().find("body")
D = Document(); s = D.sections[0]
s.page_width, s.page_height = Inches(8.5), Inches(11)
s.left_margin = s.right_margin = s.top_margin = s.bottom_margin = Inches(1)
def font(st, size, bold=None, before=0, after=6, keep=False):
    st = D.styles[st]; st.font.name = "Times New Roman"; st.font.size = Pt(size); st.font.color.rgb = RGBColor(0, 0, 0)
    rf = st.element.get_or_add_rPr().get_or_add_rFonts()
    for a in list(rf.attrib):
        if "Theme" in a: del rf.attrib[a]
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"): rf.set(qn(a), "Times New Roman")
    if bold is not None: st.font.bold = bold
    st.font.italic = False if st.name != "Normal" else None
    f = st.paragraph_format; f.space_before, f.space_after, f.keep_with_next = Pt(before), Pt(after), keep
font("Normal", 11); D.styles["Normal"].paragraph_format.line_spacing = 1.1
font("Title", 18, True, 0, 10); font("Heading 1", 13, True, 14, 5, True); font("Heading 2", 11, True, 10, 3, True)
font("Caption", 9.5, False, 8, 4, True); font("List Bullet", 11, after=3); font("List Number", 11, after=3)
b = D.styles["Title"].element.pPr.find(qn("w:pBdr"))
if b is not None: D.styles["Title"].element.pPr.remove(b)

def runs(p, el, bold=False, ital=False, size=None):
    def add(t, b, i):
        t = re.sub(r"\s+", " ", t or "")
        if t:
            r = p.add_run(t); r.bold = b or None; r.italic = i or None
            if size: r.font.size = Pt(size)
    add(el.text, bold, ital)
    for c in el:
        if c.tag == "br": p.add_run().add_break()
        else: runs(p, c, bold or c.tag == "b", ital or c.tag == "i", size)
        add(c.tail, bold, ital)
    return p
def para(el, style="Normal", align=None, size=None, to=D):
    p = runs(to.add_paragraph(style=style), el, size=size)
    if align is not None: p.alignment = align
    return p
def restart(ps):
    num = D.part.numbering_part.element
    base = D.styles["List Number"].element.pPr.numPr.numId.val
    absid = next(n for n in num.findall(qn("w:num")) if n.numId == base).abstractNumId.val
    n = num.add_num(absid); n.add_lvlOverride(0).add_startOverride(1)
    for p in ps:
        pr = p._p.get_or_add_pPr().get_or_add_numPr(); pr.get_or_add_ilvl().val = 0; pr.get_or_add_numId().val = n.numId
def edge(cell, **e):
    b = OxmlElement("w:tcBorders")
    for k in ("top", "bottom"):
        if k in e:
            x = OxmlElement(f"w:{k}"); x.set(qn("w:val"), "single"); x.set(qn("w:sz"), str(e[k])); x.set(qn("w:color"), "000000"); b.append(x)
    cell._tc.get_or_add_tcPr().append(b)
def table(el):
    R = el.xpath(".//tr"); n = len(R[0]); size = 8.5 if n >= 6 else 9.5
    L = [max(len(r[i].text_content()) for r in R) + 3.5 for i in range(n)]
    W = [6.5 * x / sum(L) for x in L]
    t = D.add_table(len(R), n); t.alignment = WD_TABLE_ALIGNMENT.CENTER; t.autofit = False
    for i, r in enumerate(R):
        trp = t.rows[i]._tr.get_or_add_trPr(); trp.append(OxmlElement("w:cantSplit"))
        if i == 0: trp.append(OxmlElement("w:tblHeader"))
        for j, c in enumerate(r):
            cell = t.cell(i, j); cell.width = Inches(W[j]); p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(1.5); p.paragraph_format.space_before = Pt(1.5); p.paragraph_format.line_spacing = 1
            p.paragraph_format.keep_with_next = i < len(R) - 1
            p.alignment = AL.LEFT if c.get("class") == "l" else AL.RIGHT
            runs(p, c, bold=i == 0, size=size)
            if i == 0 and len(c.text_content()) < 13:
                for r in p.runs: r.text = r.text.replace(" ", "\u00a0")
            e = {}
            if i == 0: e = dict(top=10, bottom=5)
            if i == len(R) - 1: e = dict(bottom=10)
            if e: edge(cell, **e)
    for j, w in enumerate(W): t.columns[j].width = Inches(w)
    D.add_paragraph().paragraph_format.space_after = Pt(2)

def walk(el):
    k = el.get("class")
    if el.tag == "h1": para(el, "Title", AL.CENTER)
    elif el.tag == "h2": para(el, "Heading 1")
    elif el.tag == "h3": para(el, "Heading 2")
    elif el.tag == "p": para(el, align=AL.CENTER if k == "by" else AL.JUSTIFY)
    elif el.tag == "blockquote":
        p = para(el, size=10.5); p.paragraph_format.left_indent = p.paragraph_format.right_indent = Inches(.35)
    elif el.tag in ("ul", "ol"):
        ps = [para(li, "List Bullet" if el.tag == "ul" else "List Number") for li in el]
        if el.tag == "ol": restart(ps)
    elif el.tag == "figure":
        cap = el.find("figcaption")
        if el.find("table") is not None: para(cap, "Caption"); table(el.find("table"))
        else:
            p = D.add_paragraph(); p.paragraph_format.keep_with_next = True; p.add_run().add_picture(FIG, width=Inches(6.5))
            D.inline_shapes[-1]._inline.docPr.set("descr", cap.text_content()); para(cap, "Caption").paragraph_format.keep_with_next = False
    elif k == "abs":
        for c in el:
            p = para(c, "Heading 1" if c.tag == "h2" else "Normal", AL.CENTER if c.tag == "h2" else AL.JUSTIFY, 11 if c.tag == "h2" else 10)
            p.paragraph_format.left_indent = p.paragraph_format.right_indent = Inches(.4)
    elif k == "refs":
        for c in el:
            p = para(c, size=10); p.paragraph_format.left_indent = Inches(.25); p.paragraph_format.first_line_indent = Inches(-.25)
    elif k == "two":
        t = D.add_table(1, 2)
        for cell, col in zip(t.rows[0].cells, el):
            for i, c in enumerate(col):
                p = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
                runs(p, c, bold=c.tag == "h4", size=9.5)
    else: raise ValueError((el.tag, k))
for el in root: walk(el)
f = s.footer.paragraphs[0]; f.alignment = AL.CENTER
for kind, txt in (("begin", None), (None, "PAGE"), ("end", None)):
    r = f.add_run()
    if kind: x = OxmlElement("w:fldChar"); x.set(qn("w:fldCharType"), kind)
    else: x = OxmlElement("w:instrText"); x.text = txt
    r._r.append(x)
D.core_properties.author = "Aditya Agarwal"; D.core_properties.title = "Same Symptoms, Different Warning"; D.core_properties.comments = ""
D.save(OUT)
