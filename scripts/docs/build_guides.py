#!/usr/bin/env python3
"""Builds the five stand-alone guides and the combined book, in English and Persian (12 DOCX + PDF), into docs/<lang>/.
Content: scripts/docs/guides/g_*.py (every block holds both languages). Screenshots: $DOC_SHOTS/<lang>/<name>.jpg (default docs/screenshots).
Usage: python3 scripts/docs/build_guides.py [--version V] [--no-pdf] [--only install,manual,...]"""
import os, re, sys, subprocess, datetime
sys.path.insert(0, os.path.dirname(__file__))
import build_docs as bd
from build_docs import (set_font, para_rtl, add_runs, shade, add_field, style_setup, NAVY, ROOT)
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from guides import g_install, g_manual, g_dev, g_security, g_backup

ARGV = sys.argv
VERSION = ARGV[ARGV.index('--version') + 1] if '--version' in ARGV else '2026-12 Multi-factor sign-in, test kit and Persian coverage'
DATE = datetime.date.today().isoformat()
ONLY = ARGV[ARGV.index('--only') + 1].split(',') if '--only' in ARGV else None
NOPDF = '--no-pdf' in ARGV
Z = '‌'
VERSION_FA = 'دسامبر ۲۰۲۶ \u2014 ورود چندمرحله‌ای، کیت آزمون و پوشش فارسی' if VERSION == '2026-12 Multi-factor sign-in, test kit and Persian coverage' else VERSION
DATE_FA = '\u200e' + DATE.translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')) + '\u200e'
BRAND = {'en': 'Market Simulator', 'fa': f'شبیه‌ساز بازار'.replace('‌', Z)}
DOCS = [  # key, file stem, module, en title, fa title, en subtitle, fa subtitle
 ('install', '1_Installation_and_Deployment_Guide', g_install, 'Installation and Deployment Guide', 'راهنمای نصب و استقرار روی سرور',
  'Install, update and roll back on a server', 'نصب، به‌روزرسانی و بازگشت روی سرور'),
 ('manual', '2_User_Manual_and_Operation_Guide', g_manual, 'User Manual and Operation Guide', 'راهنمای کاربر و بهره‌برداری',
  'Every tab and feature, with screenshots', 'همهٔ تب‌ها و قابلیت‌ها همراه با تصویر'),
 ('dev', '3_Developer_Guide', g_dev, 'Developer Guide', 'راهنمای توسعه‌دهنده',
  'Build, deploy, technology stack and the reasons behind it', 'ساخت، استقرار، پشتهٔ فناوری و دلایل انتخاب آن'),
 ('security', '4_Security_Guide', g_security, 'Security Guide', 'راهنمای امنیت',
  'For the security team assessing the application', 'برای تیم امنیت که برنامه را ارزیابی می‌کند'),
 ('backup', '5_Backup_and_Disaster_Recovery_Guide', g_backup, 'Backup and Disaster Recovery Guide', 'راهنمای پشتیبان‌گیری و بازیابی فاجعه',
  'What is protected, how, and how to recover in every scenario', 'چه چیزی محافظت می‌شود، چگونه، و بازیابی در هر سناریو'),
]
LBL = {'en': dict(rtl=False, font='Calibri', toc='Contents', ver='Version', date='Date', lang='Language: English', page='Page', part='Part', fig='Figure'),
       'fa': dict(rtl=True, font='Vazirmatn', toc='فهرست مطالب', ver='نسخه', date='تاریخ', lang='زبان: فارسی', page='صفحه', part='بخش', fig='تصویر')}
H3 = 'Heading 3'
MISSING = set()


def digits(n, lang):
    s = str(n)
    return s.translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')) if lang == 'fa' else s


def render(doc, cfg, lang, blocks, lvl, number_prefix=None, first_break=True):
    """lvl = Word heading level used for h1 blocks (1 for stand-alone guides, 2 inside the combined book)."""
    rtl = cfg['rtl']; fontsz = {1: 20, 2: 14, 3: 12}
    def para(text='', size=10.5, bold=False, color=None):
        p = doc.add_paragraph()
        if text: add_runs(p, text, cfg, size, bold, color)
        if rtl: para_rtl(p, True)
        return p
    n1 = n2 = 0; seen_first = not first_break
    for kind, d in blocks:
        t = d.get(lang) if isinstance(d, dict) and kind not in ('table', 'code') else None
        if kind == 'h1':
            n1 += 1; n2 = 0
            if seen_first: doc.add_page_break()
            seen_first = True
            num = f'{number_prefix}.{n1}' if number_prefix else f'{n1}'
            p = doc.add_heading(level=lvl); add_runs(p, f'{digits(num, lang) if lang == "fa" else num}. {t}', cfg, fontsz[lvl], True, NAVY)
            if rtl: para_rtl(p, True)
        elif kind == 'h2':
            n2 += 1
            tt = re.sub(r'^(?:[0-9۰-۹]+[.٫][0-9۰-۹]+|[A-Z]\.|الف\.|ب\.|ج\.)\s+', '', t)
            num = (f'{number_prefix}.' if number_prefix else '') + f'{n1}.{n2}'
            p = doc.add_heading(level=lvl + 1); add_runs(p, f'{digits(num, lang) if lang == "fa" else num} {tt}', cfg, fontsz[lvl + 1], True, NAVY)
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
        elif kind == 'img':
            path = os.path.join(os.environ.get('DOC_SHOTS') or os.path.join(ROOT, 'docs', 'screenshots'), lang, d['name'] + '.jpg')
            if not os.path.exists(path):
                MISSING.add(f'{lang}/{d["name"]}'); continue
            p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER; p.paragraph_format.keep_with_next = True
            p.add_run().add_picture(path, width=Cm(16.2))
            cp = para(d[lang], 9, False, RGBColor(0x55, 0x60, 0x80)); cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for r in cp.runs: r.font.italic = True
            cp.paragraph_format.space_after = Pt(10)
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


def new_doc(lang, title, sub):
    cfg = dict(bd.L[lang]); cfg.update(LBL[lang]); rtl = cfg['rtl']
    doc = Document(); style_setup(doc, cfg)
    h3 = doc.styles[H3]; h3.font.name = cfg['font']; h3.font.size = Pt(12); h3.font.bold = True; h3.font.color.rgb = NAVY
    sec = doc.sections[0]; sec.page_width = Cm(21); sec.page_height = Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.2); sec.top_margin = Cm(2.2); sec.bottom_margin = Cm(2.2)
    if rtl: sec._sectPr.append(OxmlElement('w:bidi'))
    def para(text='', size=10.5, bold=False, color=None, center=False):
        p = doc.add_paragraph()
        if text: add_runs(p, text, cfg, size, bold, color)
        if rtl: para_rtl(p, True)
        if center: p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        return p
    for _ in range(5): doc.add_paragraph()
    para(BRAND[lang], 16, True, RGBColor(0x55, 0x60, 0x80), True)
    para(title, 30, True, NAVY, True); para(sub, 14, False, RGBColor(0x55, 0x60, 0x80), True)
    for _ in range(4): doc.add_paragraph()
    for line in (f"{cfg['ver']}: {VERSION_FA if rtl else VERSION}", f"{cfg['date']}: {DATE_FA if rtl else DATE}", cfg['lang']): para(line, 12, False, None, True)
    doc.add_page_break()
    para(cfg['toc'], 20, True, NAVY)
    p = para(); add_field(p, 'TOC \\o "1-2" \\h \\z \\u', cfg, '…')
    doc.add_page_break()
    hp = sec.header.paragraphs[0]; hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_runs(hp, f"{BRAND[lang]} · {title} · {VERSION_FA if rtl else VERSION}", cfg, 9, False, RGBColor(0x77, 0x77, 0x88))
    if rtl: para_rtl(hp, True)
    fp = sec.footer.paragraphs[0]; fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if rtl: para_rtl(fp, True)
    add_runs(fp, cfg['page'] + ' ', cfg, 9); add_field(fp, 'PAGE', cfg, '1')
    return doc, cfg


def finish(doc, path, pdf=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    doc.save(path)
    helper = os.path.join(os.path.dirname(__file__), 'lo_update.py')
    subprocess.run(['python3', helper, path, path.replace('.docx', '.pdf')], check=True, timeout=900)
    if not pdf: os.remove(path.replace('.docx', '.pdf'))
    return path


def build_one(key, lang):
    stem, mod, ten, tfa, sen, sfa = [(d[1], d[2], d[3], d[4], d[5], d[6]) for d in DOCS if d[0] == key][0]
    title, sub = (ten, sen) if lang == 'en' else (tfa, sfa)
    doc, cfg = new_doc(lang, title, sub)
    render(doc, cfg, lang, mod.blocks(), 1, None, first_break=False)
    return finish(doc, os.path.join(ROOT, 'docs', lang, f'{stem}_{lang.upper()}.docx'), not NOPDF)


def build_complete(lang):
    title, sub = ('Complete Guide', 'Installation, user manual, developer, security and backup guides in one book') if lang == 'en' else \
                 ('راهنمای کامل', 'راهنمای نصب، کاربر، توسعه‌دهنده، امنیت و پشتیبان‌گیری در یک کتاب')
    doc, cfg = new_doc(lang, title, sub)
    for i, d in enumerate(DOCS, 1):
        if i > 1: doc.add_page_break()
        pt = d[3] if lang == 'en' else d[4]
        p = doc.add_heading(level=1); add_runs(p, f"{cfg['part']} {digits(i, lang)} — {pt}", cfg, 22, True, NAVY)
        if cfg['rtl']: para_rtl(p, True)
        sp = doc.add_paragraph(); add_runs(sp, d[5] if lang == 'en' else d[6], cfg, 11, False, RGBColor(0x55, 0x60, 0x80))
        if cfg['rtl']: para_rtl(sp, True)
        render(doc, cfg, lang, d[2].blocks(), 2, str(i), first_break=True)
    return finish(doc, os.path.join(ROOT, 'docs', lang, f'6_Complete_Guide_{lang.upper()}.docx'), not NOPDF)


if __name__ == '__main__':
    keys = ONLY or [d[0] for d in DOCS] + ['complete']
    for lang in ('en', 'fa'):
        for k in keys:
            print('built', build_complete(lang) if k == 'complete' else build_one(k, lang), flush=True)
    if MISSING: print('MISSING screenshots:', sorted(MISSING))
