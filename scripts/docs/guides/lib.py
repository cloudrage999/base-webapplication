# -*- coding: utf-8 -*-
"""Helpers for the five stand-alone guides and the combined book. Every block carries English and Persian text."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from content import CH, B, T

def h1(en, fa): return B('h1', en, fa)
def h2(en, fa): return B('h2', en, fa)
def p(en, fa): return B('p', en, fa)
def ul(en, fa): return B('ul', en, fa)
def note(en, fa): return B('note', en, fa)
def code(s): return B('code', s)
def tbl(he, hf, rows): return T(he, hf, rows)          # rows: (en_cells, fa_cells)
def img(name, en, fa): return ('img', {'name': name, 'en': en, 'fa': fa})
def ch(a, b): return CH[a:b]
def row(en, fa): return (en, fa)
