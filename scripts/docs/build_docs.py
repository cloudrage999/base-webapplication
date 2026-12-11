#!/usr/bin/env python3
"""Regenerates docs/en and docs/fa (DOCX + PDF) from scripts/docs/content.py.
Needs: python-docx, LibreOffice (soffice, with its python-uno), and a Persian font (Vazirmatn) for the Persian PDF.
Usage:  python3 scripts/docs/build_docs.py [--version "2026-11 UI refresh and security"]"""
import os, re, subprocess, sys, datetime, shutil
sys.path.insert(0, os.path.dirname(__file__))
from content import CH
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
VERSION = sys.argv[sys.argv.index('--version') + 1] if '--version' in sys.argv else '2026-11 UI refresh and security'
DATE = datetime.date.today().isoformat()
L = {
 'en': dict(rtl=False, font='Calibri', mono='Consolas', title='Market Simulator — Complete Guide', sub='Installation, operation, user guide and developer guide', toc='Contents', ver='Version', date='Date', lang='Language: English', page='Page', name='Application_Complete_Guide_EN', dir='en'),
 'fa': dict(rtl=True, font='Vazirmatn', mono='DejaVu Sans Mono', title='شبیه‌ساز بازار — راهنمای کامل', sub='نصب، بهره‌برداری، راهنمای کاربر و راهنمای توسعه‌دهنده', toc='فهرست مطالب', ver='نسخه', date='تاریخ', lang='زبان: فارسی', page='صفحه', name='Application_Complete_Guide_FA', dir='fa'),
}
NAVY = RGBColor(0x1E, 0x2A, 0x5A)

def set_font(run, name, size=None, bold=None, rtl=False, color=None):
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn('w:rFonts'))
    if rf is None: rf = OxmlElement('w:rFonts'); rpr.append(rf)
    for a in ('w:ascii', 'w:hAnsi', 'w:cs', 'w:eastAsia'): rf.set(qn(a), name)
    if size: run.font.size = Pt(size); 
    if size and rtl:
        szcs = OxmlElement('w:szCs'); szcs.set(qn('w:val'), str(int(size * 2))); rpr.append(szcs)
    if bold is not None:
        run.font.bold = bold
        if rtl: b = OxmlElement('w:bCs'); rpr.append(b) if bold else None
    if rtl:
        r = OxmlElement('w:rtl'); rpr.append(r)
    if color is not None: run.font.color.rgb = color

def para_rtl(p, rtl):
    ppr = p._p.get_or_add_pPr()
    if rtl:
        b = OxmlElement('w:bidi'); ppr.append(b)
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if False else None
    return p

INLINE = re.compile(r'(`[^`]+`)')
def add_runs(p, text, cfg, size=10.5, bold=False, color=None):
    """Text with `inline code` segments; Latin technical words inside Persian text keep their own direction via the bidi algorithm."""
    for part in INLINE.split(text):
        if not part: continue
        if part.startswith('`') and part.endswith('`'):
            r = p.add_run(part[1:-1]); set_font(r, cfg['mono'] if not cfg['rtl'] else 'DejaVu Sans Mono', size - 0.5, False, False)
            r.font.color.rgb = RGBColor(0x9F, 0x12, 0x39)
            # code is always LTR text
        else:
            r = p.add_run(part); set_font(r, cfg['font'], size, bold, cfg['rtl'], color)

def shade(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr(); sh = OxmlElement('w:shd')
    sh.set(qn('w:val'), 'clear'); sh.set(qn('w:color'), 'auto'); sh.set(qn('w:fill'), hexcolor); tcPr.append(sh)

def add_field(p, instr, cfg, placeholder=''):
    r = p.add_run(); f1 = OxmlElement('w:fldChar'); f1.set(qn('w:fldCharType'), 'begin'); r._r.append(f1)
    r2 = p.add_run(); it = OxmlElement('w:instrText'); it.set(qn('xml:space'), 'preserve'); it.text = instr; r2._r.append(it)
    r3 = p.add_run(); f2 = OxmlElement('w:fldChar'); f2.set(qn('w:fldCharType'), 'separate'); r3._r.append(f2)
    r4 = p.add_run(placeholder); set_font(r4, cfg['font'], 10, False, cfg['rtl'])
    r5 = p.add_run(); f3 = OxmlElement('w:fldChar'); f3.set(qn('w:fldCharType'), 'end'); r5._r.append(f3)

def style_setup(doc, cfg):
    st = doc.styles['Normal']; st.font.name = cfg['font']; st.font.size = Pt(10.5)
    rpr = st.element.get_or_add_rPr(); rf = rpr.find(qn('w:rFonts'))
    if rf is None: rf = OxmlElement('w:rFonts'); rpr.append(rf)
    for a in ('w:ascii', 'w:hAnsi', 'w:cs', 'w:eastAsia'): rf.set(qn(a), cfg['font'])
    for name, size in (('Heading 1', 20), ('Heading 2', 14)):
        h = doc.styles[name]; h.font.name = cfg['font']; h.font.size = Pt(size); h.font.bold = True; h.font.color.rgb = NAVY
        hr = h.element.get_or_add_rPr(); hrf = hr.find(qn('w:rFonts'))
        if hrf is None: hrf = OxmlElement('w:rFonts'); hr.append(hrf)
        for a in ('w:ascii', 'w:hAnsi', 'w:cs', 'w:eastAsia'): hrf.set(qn(a), cfg['font'])
        for attr in ('w:asciiTheme', 'w:hAnsiTheme', 'w:eastAsiaTheme', 'w:cstheme'):
            if hrf.get(qn(attr)) is not None: del hrf.attrib[qn(attr)]
        if cfg['rtl']:
            ppr = h.element.get_or_add_pPr(); ppr.append(OxmlElement('w:bidi'))
    if cfg['rtl']:
        ppr = st.element.get_or_add_pPr(); ppr.append(OxmlElement('w:bidi'))

def build_all(lang):
    cfg = L[lang]; rtl = cfg['rtl']
    doc = Document(); style_setup(doc, cfg)
    sec = doc.sections[0]; sec.page_width = Cm(21); sec.page_height = Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.2); sec.top_margin = Cm(2.2); sec.bottom_margin = Cm(2.2)
    if rtl: sec._sectPr.append(OxmlElement('w:bidi'))
    def para(text='', size=10.5, bold=False, color=None, align=None):
        p = doc.add_paragraph()
        if text: add_runs(p, text, cfg, size, bold, color)
        if rtl: para_rtl(p, True)
        if align == 'c': p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        return p
    for _ in range(5): doc.add_paragraph()
    para(cfg['title'], 30, True, NAVY, 'c'); para(cfg['sub'], 14, False, RGBColor(0x55, 0x60, 0x80), 'c')
    for _ in range(4): doc.add_paragraph()
    for line in (f"{cfg['ver']}: {VERSION}", f"{cfg['date']}: {DATE}", cfg['lang']): para(line, 12, False, None, 'c')
    doc.add_page_break()
    para(cfg['toc'], 20, True, NAVY)
    p = para(); add_field(p, 'TOC \\o "1-2" \\h \\z \\u', cfg, '…')
    doc.add_page_break()
    hp = sec.header.paragraphs[0]; hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_runs(hp, f"{cfg['title']}  ·  {VERSION}", cfg, 9, False, RGBColor(0x77, 0x77, 0x88))
    if rtl: para_rtl(hp, True)
    fp = sec.footer.paragraphs[0]; fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if rtl: para_rtl(fp, True)
    add_runs(fp, cfg['page'] + ' ', cfg, 9); add_field(fp, 'PAGE', cfg, '1')
    n1 = n2 = 0
    for kind, d in CH:
        t = d[lang] if kind != 'table' else None
        if kind == 'h1':
            n1 += 1; n2 = 0
            if n1 > 1: doc.add_page_break()
            p = doc.add_heading(level=1)
            add_runs(p, f'{n1}. {t}', cfg, 20, True, NAVY)
            if rtl: para_rtl(p, True)
        elif kind == 'h2':
            n2 += 1
            tt = re.sub(r'^(?:[0-9۰-۹]+[.٫][0-9۰-۹]+|[A-Z]\.|الف\.|ب\.|ج\.)\s+', '', t)
            p = doc.add_heading(level=2); add_runs(p, f'{n1}.{n2} {tt}', cfg, 14, True, NAVY)
            if rtl: para_rtl(p, True)
        elif kind == 'p':
            p = para(t); p.paragraph_format.space_after = Pt(6)
        elif kind == 'ul':
            for item in t:
                p = doc.add_paragraph(style='List Bullet'); add_runs(p, item, cfg)
                if rtl: para_rtl(p, True)
        elif kind == 'note':
            tb = doc.add_table(rows=1, cols=1); c = tb.rows[0].cells[0]; shade(c, 'FFF4D6')
            if rtl: tb._tbl.tblPr.append(OxmlElement('w:bidiVisual'))
            add_runs(c.paragraphs[0], '⚠ ' + t, cfg, 10)
            if rtl: para_rtl(c.paragraphs[0], True)
            doc.add_paragraph()
        elif kind == 'code':
            tb = doc.add_table(rows=1, cols=1); c = tb.rows[0].cells[0]; shade(c, 'F1F3F8')
            for i, ln in enumerate(d['en'].split('\n')):
                pp = c.paragraphs[0] if i == 0 else c.add_paragraph()
                pp.paragraph_format.space_after = Pt(0); pp.alignment = WD_ALIGN_PARAGRAPH.LEFT
                r = pp.add_run(ln); set_font(r, 'DejaVu Sans Mono' if rtl else 'Consolas', 9, False, False)
            doc.add_paragraph()
        elif kind == 'table':
            head = d['head'][lang]; rows = [r[lang] for r in d['rows']]
            tb = doc.add_table(rows=1 + len(rows), cols=len(head)); tb.style = 'Table Grid'
            if rtl: tb._tbl.tblPr.append(OxmlElement('w:bidiVisual'))
            for j, h in enumerate(head):
                c = tb.rows[0].cells[j]; shade(c, '1E2A5A'); c.paragraphs[0].text = ''
                add_runs(c.paragraphs[0], h, cfg, 9.5, True, RGBColor(255, 255, 255))
                if rtl: para_rtl(c.paragraphs[0], True)
            for i, row in enumerate(rows, 1):
                for j, v in enumerate(row):
                    c = tb.rows[i].cells[j]; c.paragraphs[0].text = ''
                    if i % 2 == 0: shade(c, 'F4F6FB')
                    add_runs(c.paragraphs[0], v, cfg, 9.5)
                    if rtl: para_rtl(c.paragraphs[0], True)
            doc.add_paragraph()
    return doc

def finish(lang):
    cfg = L[lang]; out = os.path.join(ROOT, 'docs', cfg['dir']); os.makedirs(out, exist_ok=True)
    path = os.path.join(out, cfg['name'] + '.docx')
    build_all(lang).save(path)
    # LibreOffice: refresh the table of contents, store the DOCX again and export the PDF (same file, so both agree)
    helper = os.path.join(os.path.dirname(__file__), 'lo_update.py')
    subprocess.run(['python3', helper, path, path.replace('.docx', '.pdf')], check=True, timeout=300)
    return path

if __name__ == '__main__':
    for lg in ('en', 'fa'): print('built', finish(lg))
