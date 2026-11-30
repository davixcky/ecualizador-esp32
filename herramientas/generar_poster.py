#!/usr/bin/env python3
"""Genera el póster A2 del proyecto E.5 (docs/poster-e5.pdf + poster-e5.png).

Póster académico conforme a la rúbrica de la asignatura: título, problema,
objetivos (general y específicos), metodología, palabras clave, solución
(esquema + descripción), impactos y franja de imágenes reales. Compone con
pymupdf los renders vigentes del modelo CAD, un recorte del esquema maestro
vectorial y la cadena de señal dibujada con primitivas. Tipografía
institucional Red Hat Display y acento Auburn #A3161A según
img/marca/README.md. Los textos se condensan de docs/fase1/ y
docs/informe-fase2.md, con la terminología del montaje vigente E.5
(controles rotativos, pantalla ESP32-3248S035 por ESP-NOW, LM324 a 5 V).
La franja de imágenes reales usa las fotografías del prototipo montado
(docs/fotos/, fotogramas de video del teléfono); los renders del CAD se
rotulan siempre como renders.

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
IMG_TFT = HW3D / "tft-render-vertical.png"

FOTOS = ROOT / "docs" / "fotos"
FOTO_FRENTE = FOTOS / "prototipo-frente-espectro.jpg"
FOTO_INTERIOR = FOTOS / "prototipo-interior-tarjetas.jpg"
FOTO_BANCO = FOTOS / "prototipo-banco-completo.jpg"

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

BODY_WORDS = []    # texto corrido (prosa de secciones): <= 250 palabras
LABEL_WORDS = []   # rótulos de diagrama, pies de imagen y palabras clave


def _words(text):
    # Separadores tipográficos (· – →) no cuentan como palabras.
    return [t for t in text.split() if any(c.isalnum() for c in t)]


def body(text):
    BODY_WORDS.extend(_words(text))
    return text


def label(text):
    LABEL_WORDS.extend(_words(text))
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


def section_title(p, x, y, s, x_end, size=14):
    """Título de sección en versalitas rojas con filete hasta x_end."""
    w = text(p, x, y, s, font="rhb", size=size, color=RED)
    p.draw_line((x + w + 12, y - size * 0.32), (x_end, y - size * 0.32),
                color=(0.85, 0.85, 0.85), width=1)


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

    # ------------------------------------------------- 1 · cabecera (TÍTULO)
    p.draw_rect(fitz.Rect(0, 0, W, 10), color=None, fill=RED)
    y = 62
    chip_w = tw("PROYECTO E.5", "rhb", 13) + 24
    p.draw_rect(fitz.Rect(M, y - 17, M + chip_w, y + 7), color=None,
                fill=RED, radius=0.28)
    text(p, M + 12, y, "PROYECTO E.5", font="rhb", size=13, color=WHITE)
    # logo CUC vectorial, arriba a la derecha, sobre blanco
    lw, lh_ = 300, 300 * logo[0].rect.height / logo[0].rect.width
    p.show_pdf_page(fitz.Rect(W - M - lw, 36, W - M, 36 + lh_), logo, 0)

    text(p, M, y + 56, "Ecualizador de audio de tres bandas", font="rhb",
         size=44, color=INK)
    text(p, M, y + 108, "con analizador de espectro", font="rhb", size=44,
         color=INK)
    text(p, M, y + 148, "Leo Rojas · David Orozco · Manuel Castilla",
         font="rhm", size=16, color=INK)
    text(p, W - M, y + 148, "Electrónica II · Universidad de la Costa",
         font="rhm", size=16, color=GRAY, align="r")

    # ------------------------- 2 · carril izquierdo + héroe (render cerrado)
    rail_x0, rail_x1 = M, M + 398
    hero_r = fitz.Rect(rail_x1 + 28, 248, W, 762)
    p.draw_rect(hero_r, color=None, fill=DARK)
    hero = crop_to(IMG_CERRADO, hero_r.width / hero_r.height,
                   tmp / "hero.png", bias=0.56)
    p.insert_image(hero_r, filename=str(hero))
    text(p, hero_r.x1 - 18, hero_r.y1 - 16,
         label("Producto cerrado · render del modelo CAD E.5"),
         font="rhm", size=10, color=(0.78, 0.80, 0.84), align="r")

    ry = 262
    # --- PROBLEMA
    section_title(p, rail_x0, ry, "EL PROBLEMA", rail_x1)
    textbox(p, fitz.Rect(rail_x0, ry + 10, rail_x1, ry + 92),
            body("En audio de alta fidelidad hace falta ajustar graves, "
                 "medios y agudos y comprobar la energía de cada banda. Los "
                 "equipos comerciales son cerrados o costosos; un ecualizador "
                 "digital agrega latencia y uno analógico sin visualización "
                 "es difícil de verificar."),
            font="rhr", size=11, color=INK, lh=1.3)

    # --- OBJETIVOS
    ry += 112
    section_title(p, rail_x0, ry, "OBJETIVOS", rail_x1)
    text(p, rail_x0, ry + 18, "GENERAL", font="rhb", size=10, color=GRAY)
    textbox(p, fitz.Rect(rail_x0, ry + 26, rail_x1, ry + 86),
            body("Desarrollar un ecualizador de audio de tres bandas que "
                 "ajuste graves, medios y agudos, reproduzca la señal "
                 "procesada y visualice sus niveles y espectro mediante un "
                 "ESP32."),
            font="rhr", size=11, color=INK, lh=1.3)
    text(p, rail_x0, ry + 96, "ESPECÍFICOS", font="rhb", size=10, color=GRAY)
    textbox(p, fitz.Rect(rail_x0, ry + 104, rail_x1, ry + 206),
            body("·  Diseñar los filtros activos y las etapas de ajuste y "
                 "suma.\n"
                 "·  Integrar salida, amplificador y controles rotativos en "
                 "tarjetas perforadas con gabinete propio.\n"
                 "·  Programar la adquisición y visualización con el ESP32 y "
                 "evaluar con simulación y mediciones."),
            font="rhr", size=11, color=INK, lh=1.3)

    # --- METODOLOGÍA
    ry += 228
    section_title(p, rail_x0, ry, "METODOLOGÍA", rail_x1)
    textbox(p, fitz.Rect(rail_x0, ry + 10, rail_x1, ry + 140),
            body("1.  Cálculo y simulación SPICE de la cadena (25 casos).\n"
                 "2.  Esquema KiCad con ERC y DRC sin errores.\n"
                 "3.  Protoboard, cuatro tarjetas perforadas y gabinete "
                 "impreso en 3D.\n"
                 "4.  Firmware con FFT y pantalla por ESP-NOW; validación "
                 "con barridos de frecuencia."),
            font="rhr", size=11, color=INK, lh=1.34)

    # ------------------- 3 · SOLUCIÓN: descripción + esquema + cadena de señal
    so_y0 = 802
    section_title(p, M, so_y0, "SOLUCIÓN", W - M, size=15)
    clip_mm = (14, 104, 106, 148)
    clip_w = 320
    clip_h = clip_w * (clip_mm[3] - clip_mm[1]) / (clip_mm[2] - clip_mm[0])
    clip_r = fitz.Rect(W - M - clip_w, so_y0 + 14, W - M, so_y0 + 14 + clip_h)
    p.show_pdf_page(clip_r, maestro, 0,
                    clip=fitz.Rect(clip_mm[0] * msx, clip_mm[1] * msy,
                                   clip_mm[2] * msx, clip_mm[3] * msy))
    p.draw_rect(clip_r, color=(0.8, 0.8, 0.8), width=0.8)
    text(p, clip_r.x0 + clip_r.width / 2, clip_r.y1 + 16,
         label("Sallen-Key de graves · recorte del esquema maestro"),
         font="rhi", size=10, color=GRAY, align="c")

    textbox(p, fitz.Rect(M, so_y0 + 14, clip_r.x0 - 30, so_y0 + 80),
            body("La señal se centra en VREF 1,65 V y se separa en tres "
                 "filtros Sallen-Key (LM324 a 5 V); cada banda se "
                 "ajusta con un control rotativo y se suma hacia el PAM8403. "
                 "El ESP32 lee los detectores de pico, calcula la FFT y "
                 "envía los niveles por ESP-NOW a la pantalla táctil."),
            font="rhr", size=11.5, color=INK, lh=1.32)

    # cadena de señal dibujada con primitivas
    ny0 = so_y0 + 88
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
        label(s)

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
        label(" ".join(lines))

    # ------------------------------------------- 4 · IMPACTOS DEL PROYECTO
    ip_y0 = 1088
    section_title(p, M, ip_y0, "IMPACTOS DEL PROYECTO", W - M, size=15)
    impactos = [
        ("ECONÓMICO", "Materiales más baratos que un ecualizador con "
                      "analizador comercial."),
        ("TECNOLÓGICO", "Integra diseño analógico, sistemas embebidos y "
                        "visualización."),
        ("AMBIENTAL", "Bajo consumo; componentes reutilizados y sobrantes a "
                      "recolección RAEE."),
        ("SOCIAL", "Bajo costo para estudiantes, técnicos y estudios de "
                   "sonido."),
    ]
    cw = (W - 2 * M - 3 * gap) / 4
    card_h = 92
    x = M
    for title, txt in impactos:
        r = fitz.Rect(x, ip_y0 + 14, x + cw, ip_y0 + 14 + card_h)
        p.draw_rect(r, color=(0.84, 0.84, 0.84), fill=(0.985, 0.98, 0.978),
                    width=0.8, radius=0.06)
        p.draw_rect(fitz.Rect(r.x0, r.y0, r.x1, r.y0 + 4), color=None, fill=RED)
        text(p, r.x0 + 14, r.y0 + 28, title, font="rhb", size=12.5, color=INK)
        textbox(p, fitz.Rect(r.x0 + 14, r.y0 + 38, r.x1 - 12, r.y1 - 6),
                body(txt), font="rhr", size=10.5, color=GRAY, lh=1.25)
        x += cw + gap

    # ------------------------------------------------- 5 · PALABRAS CLAVES
    kw_y = ip_y0 + 14 + card_h + 40
    kw_lab_w = text(p, M, kw_y, "PALABRAS CLAVES", font="rhb", size=14,
                    color=RED)
    kx = M + kw_lab_w + 24
    for kw in ("Ecualizador activo", "Filtros Sallen-Key", "ESP32", "FFT",
               "ESP-NOW", "Prototipado 3D"):
        cwid = tw(kw, "rhm", 11.5) + 26
        r = fitz.Rect(kx, kw_y - 17, kx + cwid, kw_y + 8)
        p.draw_rect(r, color=RED, width=1.1, radius=0.5)
        text(p, kx + 13, kw_y, label(kw), font="rhm", size=11.5, color=INK)
        kx += cwid + 12
    assert kx - 12 <= W - M, "Las palabras clave exceden el ancho útil"

    # ------------- 6 · fotografías reales del prototipo + renders del CAD
    bands_ty = kw_y + 46
    band_y0, band_y1 = bands_ty + 12, bands_ty + 12 + 278
    left_x1 = M + 700
    right_x0 = left_x1 + 22
    section_title(p, M, bands_ty, "IMÁGENES REALES DEL PROTOTIPO", left_x1,
                  size=13)
    section_title(p, right_x0, bands_ty, "RENDERS DEL MODELO CAD",
                  W - M, size=13)

    pad, gut, cap_h = 16, 14, 24
    inner_h = (band_y1 - band_y0) - 2 * pad - cap_h

    # franja oscura de fotografías (fotogramas de video del prototipo real)
    p.draw_rect(fitz.Rect(M, band_y0, left_x1, band_y1), color=None, fill=DARK)
    banco_w = 140
    foto_w = (left_x1 - M - 2 * pad - banco_w - 2 * gut) / 2
    fcells = [
        (foto_w, FOTO_FRENTE, "Frente encendido · vista ESPECTRO", 0.36),
        (foto_w, FOTO_INTERIOR, "Interior: tarjetas perforadas y ESP32", 0.12),
        (banco_w, FOTO_BANCO, "Banco de pruebas", 0.45),
    ]
    x = M + pad
    for i, (cw_, img, cap, bias) in enumerate(fcells):
        r = fitz.Rect(x, band_y0 + pad, x + cw_, band_y0 + pad + inner_h)
        src = crop_to(img, cw_ / inner_h, tmp / ("foto%d.png" % i), bias=bias)
        p.insert_image(r, filename=str(src))
        p.draw_rect(r, color=(0.32, 0.35, 0.40), width=0.8)
        text(p, r.x0 + cw_ / 2, r.y1 + 17, label(cap), font="rhm", size=10,
             color=(0.78, 0.80, 0.84), align="c")
        x += cw_ + gut

    # franja compacta de renders (siempre rotulados como renders)
    p.draw_rect(fitz.Rect(right_x0, band_y0, W - M, band_y1), color=None,
                fill=DARK)
    tft_w = inner_h * 480 / 720
    abierto_w = (W - M - right_x0) - 2 * pad - tft_w - gut
    rcells = [
        (abierto_w, IMG_ABIERTO, "Interior (render)", 0.5),
        (tft_w, IMG_TFT, "Vista BANDAS", 0.5),
    ]
    x = right_x0 + pad
    for i, (cw_, img, cap, bias) in enumerate(rcells):
        r = fitz.Rect(x, band_y0 + pad, x + cw_, band_y0 + pad + inner_h)
        src = crop_to(img, cw_ / inner_h, tmp / ("rend%d.png" % i), bias=bias)
        p.insert_image(r, filename=str(src))
        p.draw_rect(r, color=(0.32, 0.35, 0.40), width=0.8)
        text(p, r.x0 + cw_ / 2, r.y1 + 17, label(cap), font="rhm", size=10,
             color=(0.78, 0.80, 0.84), align="c")
        x += cw_ + gut

    # ---------------------------------------------------- 7 · pie de honestidad
    hon_y = band_y1 + 24
    assert hon_y + 36 < H - 40, "El pie de honestidad invade el pie de página"
    textbox(p, fitz.Rect(M, hon_y, W - M, hon_y + 36),
            body("Fotografías del prototipo en funcionamiento; los renders "
                 "CAD se rotulan como tales. Valores numéricos "
                 "provenientes de simulaciones."),
            font="rhi", size=11, color=GRAY, align=1, lh=1.25)

    foot_r = fitz.Rect(0, H - 40, W, H)
    p.draw_rect(foot_r, color=None, fill=INK)
    text(p, M, H - 15, "github.com/davixcky/ecualizador-esp32", font="rhb",
         size=12.5, color=WHITE)
    text(p, W - M, H - 15, "E.5 · tarjetas perforadas · 2026", font="rhm",
         size=11, color=(0.72, 0.72, 0.74), align="r")

    # -------------------------------------------------------- verificaciones
    assert len(doc) == 1, "El póster debe ser una sola página"
    nbody = len(BODY_WORDS)
    nlabel = len(LABEL_WORDS)
    assert nbody <= 250, "Texto corrido excede 250 palabras: %d" % nbody
    assert nlabel <= 120, "Rótulos y pies exceden 120 palabras: %d" % nlabel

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
    for req in ("EL PROBLEMA", "OBJETIVOS", "METODOLOGÍA", "PALABRAS CLAVES",
                "SOLUCIÓN", "IMPACTOS DEL PROYECTO",
                "IMÁGENES REALES DEL PROTOTIPO"):
        assert req in pg.get_text(), "Falta la sección %r" % req
    zoom = 2000.0 / H
    pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(OUT_PNG)

    print(OUT_PDF)
    print(OUT_PNG)
    print("palabras de texto corrido: %d / 250" % nbody)
    print("palabras de rótulos y pies: %d / 120" % nlabel)
    for a in (IMG_CERRADO, IMG_ABIERTO, IMG_TFT, FOTO_FRENTE, FOTO_INTERIOR,
              FOTO_BANCO, MAESTRO, LOGO):
        mt = datetime.datetime.fromtimestamp(os.path.getmtime(a))
        print("  %s  %s" % (mt.strftime("%Y-%m-%d %H:%M"), a.relative_to(ROOT)))


if __name__ == "__main__":
    main()
