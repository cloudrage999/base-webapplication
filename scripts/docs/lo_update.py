#!/usr/bin/env python3
"""Open a DOCX in headless LibreOffice, update its table of contents / fields, save it back as DOCX and export a PDF.
Usage: lo_update.py in.docx out.pdf"""
import os, subprocess, sys, time, uno
from com.sun.star.beans import PropertyValue
def pv(n, v): p = PropertyValue(); p.Name = n; p.Value = v; return p
src, pdf = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
proc = subprocess.Popen(['soffice', '--headless', '--invisible', '--norestore', '--accept=socket,host=localhost,port=2002;urp;'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    ctx = None
    for _ in range(60):
        try:
            local = uno.getComponentContext(); res = local.ServiceManager.createInstanceWithContext('com.sun.star.bridge.UnoUrlResolver', local)
            ctx = res.resolve('uno:socket,host=localhost,port=2002;urp;StarOffice.ComponentContext'); break
        except Exception: time.sleep(1)
    desktop = ctx.ServiceManager.createInstanceWithContext('com.sun.star.frame.Desktop', ctx)
    doc = desktop.loadComponentFromURL(uno.systemPathToFileUrl(src), '_blank', 0, (pv('Hidden', True),))
    idx = doc.getDocumentIndexes()
    for i in range(idx.getCount()): idx.getByIndex(i).update()
    doc.getTextFields().refresh()
    idx = doc.getDocumentIndexes()
    for i in range(idx.getCount()): idx.getByIndex(i).update()   # page numbers can shift once the index has its real length
    doc.storeToURL(uno.systemPathToFileUrl(src), (pv('FilterName', 'MS Word 2007 XML'),))
    doc.storeToURL(uno.systemPathToFileUrl(pdf), (pv('FilterName', 'writer_pdf_Export'),))
    doc.close(True)
finally:
    try: desktop.terminate()
    except Exception: pass
    time.sleep(1); proc.terminate()
