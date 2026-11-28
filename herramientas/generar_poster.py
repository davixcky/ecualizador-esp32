#!/usr/bin/env python3
"""Genera el póster A2 del proyecto E.5 (docs/poster-e5.pdf + poster-e5.png).

Compone con pymupdf los renders vigentes del modelo CAD, un recorte del
esquema maestro vectorial y la cadena de señal dibujada con primitivas.
Tipografía institucional Red Hat Display y acento Auburn #A3161A según
img/marca/README.md. Todos los valores provienen de los documentos del
repositorio; el pie aclara que son renders del modelo, no fotografías.

Ejecutar con el Python de FreeCAD (trae pymupdf y Pillow):
  /Applications/FreeCAD.app/Contents/Resources/bin/python herramientas/generar_poster.py
"""
import datetime
import os
import tempfile
from pathlib import Path

import pymupdf as fitz
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
HW3D = ROOT / "hardware" / "E5-perforadas" / "3d"
MAESTRO = ROOT / "hardware" / "E5-perforadas" / "proyecto" / "ecualizador-perforadas-maestro.pdf"
LOGO = ROOT / "img" / "marca" / "cuc-logo-vector.pdf"
FUENTES = ROOT / "docs" / "latex" / "fuentes"
OUT_PDF = ROOT / "docs" / "poster-e5.pdf"
OUT_PNG = ROOT / "docs" / "poster-e5.png"

IMG_CERRADO = HW3D / "ecualizador-E5-cerrado.png"
IMG_ABIERTO = HW3D / "ecualizador-E5-abierto.png"
IMG_DETALLE = HW3D / "ecualizador-E5-detalle-controles.png"
IMG_TFT = HW3D / "tft-render-vertical.png"
# El acento opcional previa-cyd/cerrado-luces-arcoiris.png se evaluó y se
# descartó para mantener limpia la retícula de tres celdas.

# A2 vertical: 420 x 594 mm.
W = 420 * 72 / 25.4   # 1190.55 pt
H = 594 * 72 / 25.4   # 1683.78 pt
M = 46                # margen lateral

RED = (0xA3 / 255, 0x16 / 255, 0x1A / 255)   # Auburn institucional
INK = (0.10, 0.11, 0.13)
GRAY = (0.35, 0.35, 0.35)
LIGHT = (0.62, 0.62, 0.62)
WHITE = (1, 1, 1)

FONT_FILES = {
    "rhr": FUENTES / "RedHatDisplay-Regular.ttf",
    "rhm": FUENTES / "RedHatDisplay-Medium.ttf",
    "rhb": FUENTES / "RedHatDisplay-Bold.ttf",
    "rhi": FUENTES / "RedHatDisplay-Italic.ttf",
}
FONTS = {k: fitz.Font(fontfile=str(v)) for k, v in FONT_FILES.items()}

BODY_WORDS = []   # presupuesto de texto corrido: <= 120 palabras


def body(text):
    # Separadores tipográficos (· – →) no cuentan como palabras.
    BODY_WORDS.extend(t for t in text.split() if any(c.isalnum() for c in t))
    return text


def check_glyphs(text):
    for ch in set(text) - {"\n"}:
        for name, font in FONTS.items():
            if not font.has_glyph(ord(ch)):
                raise SystemExit("Glifo ausente en %s: %r" % (name, ch))
    return text


def tw(text, font, size):
    return FONTS[font].text_length(text, fontsize=size)


def text(p, x, y, s, font="rhr", size=10, color=INK, align="l", width=None):
    s = check_glyphs(s)
    if align == "c":
        x -= tw(s, font, size) / 2
    elif align == "r":
        x -= tw(s, font, size)
    p.insert_text((x, y), s, fontname=font, fontsize=size, color=color)
    return tw(s, font, size)


def textbox(p, rect, s, font="rhr", size=10, color=INK, align=0, lh=1.3):
    s = check_glyphs(s)
    leftover = p.insert_textbox(rect, s, fontname=font, fontsize=size,
                                color=color, align=align, lineheight=lh)
    if leftover < 0:
        raise SystemExit("Texto desbordado (%.0f pt): %r" % (-leftover, s[:40]))
    return leftover


def crop_to(src, aspect, out, bias=0.5):
    """Recorta src al aspecto pedido (ancho/alto), centrado con sesgo vertical."""
    im = Image.open(src).convert("RGB")
    w, h = im.size
    if w / h > aspect:          # demasiado ancho: recortar lados
        nw = int(round(h * aspect))
        x0 = (w - nw) // 2
        im = im.crop((x0, 0, x0 + nw, h))
    else:                       # demasiado alto: recortar arriba/abajo
        nh = int(round(w / aspect))
        y0 = int(round((h - nh) * bias))
        im = im.crop((0, y0, w, y0 + nh))
    im.save(out)
    return out


def arrow(p, x0, y, x1, color=RED, wline=1.6, head=7.0):
    p.draw_line((x0, y), (x1 - head, y), color=color, width=wline)
    p.draw_polyline([(x1 - head, y - head * 0.6), (x1, y),
                     (x1 - head, y + head * 0.6)], color=None, fill=color,
                    closePath=True)


def chain_node(p, rect, lines, fill=WHITE, border=INK, tcolor=INK,
               bold_first=True, size=10.5):
    p.draw_rect(rect, color=border, fill=fill, width=1.1, radius=0.08)
    total = len(lines)
    lh = size * 1.32
    y0 = (rect.y0 + rect.y1) / 2 - lh * (total - 1) / 2 + size * 0.35
    for i, line in enumerate(lines):
        f = "rhb" if (bold_first and i == 0) else "rhm"
        text(p, (rect.x0 + rect.x1) / 2, y0 + i * lh, line, font=f,
             size=size if i == 0 else size - 1.2, color=tcolor, align="c")


def main():
    # Color de las franjas oscuras: muestreado del fondo de los renders.
    band_px = Image.open(IMG_CERRADO).convert("RGB").getpixel((12, 12))
    DARK = tuple(c / 255 for c in band_px)

    tmp = Path(tempfile.mkdtemp(prefix="poster-e5-"))
    doc = fitz.open()
    p = doc.new_page(width=W, height=H)
    for name, path in FONT_FILES.items():
        p.insert_font(fontname=name, fontfile=str(path))

    logo = fitz.open(LOGO)
    maestro = fitz.open(MAESTRO)
    msx = maestro[0].rect.width / 594.0
    msy = maestro[0].rect.height / 420.0

    # ----------------------------------------------------------- 1 · cabecera
    p.draw_rect(fitz.Rect(0, 0, W, 10), color=None, fill=RED)
    y = 64
    # chip E.5
    chip_w = tw("PROYECTO E.5", "rhb", 13) + 24
    p.draw_rect(fitz.Rect(M, y - 17, M + chip_w, y + 7), color=None,
                fill=RED, radius=0.28)
    text(p, M + 12, y, "PROYECTO E.5", font="rhb", size=13, color=WHITE)
    # logo CUC vectorial, arriba a la derecha, sobre blanco
    lw, lh_ = 316, 316 * logo[0].rect.height / logo[0].rect.width
    p.show_pdf_page(fitz.Rect(W - M - lw, 40, W - M, 40 + lh_), logo, 0)

    y += 56
    text(p, M, y, "Ecualizador de audio de tres bandas", font="rhb",
         size=45, color=INK)
    y += 54
    text(p, M, y, "con analizador de espectro", font="rhb", size=45, color=INK)
    y += 40
    text(p, M, y, "Leo Rojas · David Orozco · Manuel Castilla", font="rhm",
         size=16.5, color=INK)
    text(p, W - M, y, "Electrónica II · Universidad de la Costa", font="rhm",
         size=16.5, color=GRAY, align="r")

    # --------------------------------------------------------------- 2 · hero
    hero_r = fitz.Rect(0, 236, W, 872)
    p.draw_rect(hero_r, color=None, fill=DARK)
    hero = crop_to(IMG_CERRADO, hero_r.width / hero_r.height,
                   tmp / "hero.png", bias=0.56)
    p.insert_image(hero_r, filename=str(hero))
    text(p, W - M, hero_r.y1 - 20,
         body("Producto cerrado · render del modelo CAD E.5"),
         font="rhm", size=10.5, color=(0.78, 0.80, 0.84), align="r")

    # ----------------------------------------------- 3 · cadena de señal
    cs_y0 = 912
    text(p, M, cs_y0, "CADENA DE SEÑAL", font="rhb", size=15, color=RED)
    p.draw_line((M + tw("CADENA DE SEÑAL", "rhb", 15) + 14, cs_y0 - 5),
                (W - M, cs_y0 - 5), color=(0.85, 0.85, 0.85), width=1)

    # recorte del esquema maestro (filtro Sallen-Key de graves), a la derecha
    clip_mm = (14, 104, 106, 148)
    clip_w = 320
    clip_h = clip_w * (clip_mm[3] - clip_mm[1]) / (clip_mm[2] - clip_mm[0])
    clip_r = fitz.Rect(W - M - clip_w, cs_y0 + 18, W - M, cs_y0 + 18 + clip_h)
    p.show_pdf_page(clip_r, maestro, 0,
                    clip=fitz.Rect(clip_mm[0] * msx, clip_mm[1] * msy,
                                   clip_mm[2] * msx, clip_mm[3] * msy))
    p.draw_rect(clip_r, color=(0.8, 0.8, 0.8), width=0.8)
    text(p, clip_r.x0 + clip_r.width / 2, clip_r.y1 + 16,
         body("Sallen-Key de graves · recorte del esquema maestro"),
         font="rhi", size=10, color=GRAY, align="c")

    # diagrama dibujado con primitivas
    ny0 = cs_y0 + 30
    nh = 64
    nodes = [
        (98, ["ENTRADA", "línea 3,5 mm"]),
        (112, ["PREAMP", "G = 3,2"]),
        (222, ["FILTROS SALLEN-KEY", "GRAVES fc 232 Hz",
               "MEDIOS 409 Hz – 2,3 kHz", "AGUDOS fc 4,1 kHz"]),
        (100, ["SUMADOR"]),
        (116, ["SALIDA", "PAM8403"]),
    ]
    gap = 22
    x = M
    centers = []
    for i, (wn, lines) in enumerate(nodes):
        hh = nh + 18 if len(lines) > 2 else nh
        r = fitz.Rect(x, ny0 + (nh + 18 - hh) / 2 + 9, x + wn,
                      ny0 + (nh + 18 - hh) / 2 + 9 + hh)
        fill = (0.975, 0.96, 0.955) if i == 2 else WHITE
        chain_node(p, r, lines, fill=fill)
        centers.append(r)
        if i < len(nodes) - 1:
            arrow(p, x + wn + 2, ny0 + (nh + 18) / 2 + 9, x + wn + gap - 2)
        x += wn + gap
    for s in ("ENTRADA", "PREAMP", "FILTROS SALLEN-KEY", "GRAVES fc 232 Hz",
              "MEDIOS 409 Hz – 2,3 kHz", "AGUDOS fc 4,1 kHz", "SUMADOR",
              "SALIDA", "PAM8403", "línea 3,5 mm", "G = 3,2"):
        body(s)

    # rama de medición: filtros -> detectores -> ADC -> FFT
    fx = centers[2].x0 + centers[2].width / 2
    by = ny0 + 118
    p.draw_line((fx, centers[2].y1), (fx, by + 16), color=RED, width=1.6)
    bx = fx + 24
    bnodes = [(152, ["DETECTORES DE PICO"]), (110, ["ADC ESP32"]), (70, ["FFT"])]
    arrow(p, fx, by + 16, bx - 2)
    for i, (wn, lines) in enumerate(bnodes):
        r = fitz.Rect(bx, by, bx + wn, by + 32)
        chain_node(p, r, lines, size=9.5)
        if i < len(bnodes) - 1:
            arrow(p, bx + wn + 2, by + 16, bx + wn + gap - 2)
        bx += wn + gap
        body(" ".join(lines))

    # ------------------------------------------------- 4 · franja de renders
    im_y0, im_y1 = 1116, 1452
    p.draw_rect(fitz.Rect(0, im_y0, W, im_y1), color=None, fill=DARK)
    pad, gut, cap_h = 24, 16, 24
    inner_h = (im_y1 - im_y0) - 2 * pad - cap_h
    tft_w = inner_h * 480 / 720
    wide_w = (W - 2 * M - tft_w - 2 * gut) / 2
    cells = [
        (wide_w, IMG_ABIERTO, "Interior: cuatro tarjetas perforadas y arneses", 0.5),
        (wide_w, IMG_DETALLE, "Controles y pantalla táctil 3,5\"", 0.45),
        (tft_w, IMG_TFT, "Vista BANDAS", 0.5),
    ]
    x = M
    for i, (cw, img, cap, bias) in enumerate(cells):
        r = fitz.Rect(x, im_y0 + pad, x + cw, im_y0 + pad + inner_h)
        src = crop_to(img, cw / inner_h, tmp / ("cell%d.png" % i), bias=bias)
        p.insert_image(r, filename=str(src))
        p.draw_rect(r, color=(0.32, 0.35, 0.40), width=0.8)
        text(p, r.x0 + cw / 2, r.y1 + 17, body(cap), font="rhm", size=10.5,
             color=(0.78, 0.80, 0.84), align="c")
        x += cw + gut

    # ------------------------------------------------------ 5 · hitos (cards)
    cd_y0 = 1492
    card_h = 96
    cards = [
        ("4 tarjetas perforadas", ["LM324 a 5 V · VREF 1,65 V"]),
        ("ESP32 DevKit V1 30P", ["ESP32-3248S035 de 3,5\" por ESP-NOW:",
                                 "BANDAS · ESPECTRO · LUCES"]),
        ("12 píxeles NeoPixel", ["tres barras con difusor"]),
        ("Gabinete 278 × 192 × 64 mm", ["cierre magnético",
                                        "y encastres"]),
    ]
    cw = (W - 2 * M - 3 * gut) / 4
    x = M
    for title, lines in cards:
        r = fitz.Rect(x, cd_y0, x + cw, cd_y0 + card_h)
        p.draw_rect(r, color=(0.84, 0.84, 0.84), fill=(0.985, 0.98, 0.978),
                    width=0.8, radius=0.06)
        p.draw_rect(fitz.Rect(r.x0, r.y0, r.x1, r.y0 + 4), color=None, fill=RED)
        textbox(p, fitz.Rect(r.x0 + 14, r.y0 + 16, r.x1 - 10, r.y0 + 48),
                body(title), font="rhb", size=13.5, color=INK, lh=1.12)
        textbox(p, fitz.Rect(r.x0 + 14, r.y0 + 44, r.x1 - 10, r.y1 - 6),
                body("\n".join(lines)), font="rhr", size=10.5, color=GRAY,
                lh=1.25)
        x += cw + gut

    # ---------------------------------------------------- 6 · pie de honestidad
    hon_y = cd_y0 + card_h + 26
    assert hon_y + 24 < H - 40, "El pie de honestidad invade el pie de página"
    textbox(p, fitz.Rect(M, hon_y - 14, W - M, hon_y + 24),
            body("Renders del modelo CAD y audio del modelo SPICE; enlace "
                 "ESP-NOW propuesto. No es una grabación del prototipo ni "
                 "sustituye pruebas eléctricas o mecánicas."),
            font="rhi", size=11, color=GRAY, align=1, lh=1.25)

    foot_r = fitz.Rect(0, H - 40, W, H)
    p.draw_rect(foot_r, color=None, fill=INK)
    text(p, M, H - 15, "github.com/davixcky/ecualizador-esp32", font="rhb",
         size=12.5, color=WHITE)
    text(p, W - M, H - 15, "E.5 · tarjetas perforadas · 2026", font="rhm",
         size=11, color=(0.72, 0.72, 0.74), align="r")

    # -------------------------------------------------------- verificaciones
    assert len(doc) == 1, "El póster debe ser una sola página"
    nwords = len(BODY_WORDS)
    assert nwords <= 120, "Texto corrido excede 120 palabras: %d" % nwords

    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    doc.set_metadata({
        "title": "E.5 · Ecualizador de audio de tres bandas con analizador de espectro",
        "author": "Leo Rojas, David Orozco, Manuel Castilla",
        "subject": "Póster del proyecto · Electrónica II · Universidad de la Costa",
    })
    doc.save(OUT_PDF, garbage=4, deflate=True)

    check = fitz.open(OUT_PDF)
    pg = check[0]
    assert "?" not in pg.get_text(), "Glifo perdido en el PDF final"
    zoom = 2000.0 / H
    pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(OUT_PNG)

    print(OUT_PDF)
    print(OUT_PNG)
    print("palabras de texto corrido: %d / 120" % nwords)
    for a in (IMG_CERRADO, IMG_ABIERTO, IMG_DETALLE, IMG_TFT, MAESTRO, LOGO):
        mt = datetime.datetime.fromtimestamp(os.path.getmtime(a))
        print("  %s  %s" % (mt.strftime("%Y-%m-%d %H:%M"), a.relative_to(ROOT)))


if __name__ == "__main__":
    main()
