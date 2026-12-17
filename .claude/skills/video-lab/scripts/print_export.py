# 印刷交付：PNG → JPG(q95, 4:4:4, 300dpi)＋PDF，另出 3 mm 出血版（鏡射 36 px，PDF 設 TrimBox／BleedBox）
# usage: python3 print_export.py <src.png> <out_base>   需要 PIL、numpy、img2pdf、pypdf
import sys, io, img2pdf
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
import numpy as np
src, base = sys.argv[1], sys.argv[2]
im = Image.open(src).convert('RGB')
im.save(base + '.jpg', quality=95, subsampling=0, dpi=(300, 300))
open(base + '_印刷用.pdf', 'wb').write(img2pdf.convert(base + '.jpg'))
P = 36  # 36px @300dpi = 3.05mm
a = np.asarray(im)
b = np.pad(a, ((P, P), (P, P), (0, 0)), mode='reflect')
assert (b[P:-P, P:-P] == a).all()
Image.fromarray(b).save(base + '_出血3mm.jpg', quality=95, subsampling=0, dpi=(300, 300))
pdf = img2pdf.convert(base + '_出血3mm.jpg')
r = PdfReader(io.BytesIO(pdf)); w = PdfWriter()
pg = r.pages[0]; W, H = float(pg.mediabox.width), float(pg.mediabox.height)
d = P * 72 / 300
pg.trimbox = RectangleObject([d, d, W - d, H - d]); pg.bleedbox = RectangleObject([0, 0, W, H])
w.add_page(pg); w.write(base + '_出血3mm_印刷用.pdf')
print(base.split('/')[-1], im.size, '→ trim %.1f×%.1f cm' % (im.width / 300 * 2.54, im.height / 300 * 2.54),
      'bleed', b.shape[1], '×', b.shape[0])
