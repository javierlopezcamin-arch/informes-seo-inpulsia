#!/usr/bin/env python3
"""
Generador de presentaciones PPTX — high-end design Inpulsia
"""

import os
import hashlib
import urllib.parse
import urllib.request
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.oxml.xmlchemy import OxmlElement
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.dml.color import RGBColor
from pptx.chart.data import CategoryChartData
from utils import MESES, get_output_dir, fmt_int, fmt_dec, fmt_pct, fmt_num, fmt_text_num, display_name, NBSP

try:
    import charts as gcharts
except ImportError:
    gcharts = None

# ── Paleta Inpulsia ──────────────────────────────────────────
NAVY  = RGBColor(0x1C, 0x1F, 0x37)
NAVY2 = RGBColor(0x23, 0x27, 0x3F)
LIME  = RGBColor(0xC6, 0xFF, 0x2A)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
OFFWH = RGBColor(0xF5, 0xF6, 0xFA)
DARK  = RGBColor(0x1A, 0x1C, 0x2E)
MUTED = RGBColor(0x8A, 0x94, 0xB0)
GREEN = RGBColor(0x00, 0xE5, 0xA0)
RED   = RGBColor(0xFF, 0x4D, 0x6A)
WMARK = RGBColor(0xE8, 0xEA, 0xF2)

MESES_UPPER = {k: v.upper() for k, v in MESES.items()}

_CACHE_DIR = os.path.expanduser("~/.cache/seo-reports/")
_LOGO_URL  = "https://inpulsia.es/wp-content/uploads/2025/12/inpulsia-logo-2.png"
_LOGO_PATH = os.path.join(_CACHE_DIR, "inpulsia-logo.png")


# ── Helpers ──────────────────────────────────────────────────

def _fetch(url: str, path: str):
    if os.path.exists(path) and os.path.getsize(path):
        return path
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        req = urllib.request.Request(
            url,
            headers={'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
        )
        with urllib.request.urlopen(req, timeout=20) as response:
            data = response.read()
        if not data:
            raise ValueError("vacía")
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, 'wb') as f:   # si se corta, que no quede media imagen dada por buena
            f.write(data)
        os.replace(tmp, path)
        return path
    except Exception as e:
        print(f"  ⚠️  Imagen no descargada ({url[:80]}): {type(e).__name__} — la diapositiva sale sin ella")
        return None


def _get_logo():
    return _fetch(_LOGO_URL, _LOGO_PATH)


def _svg_to_png(svg_path: str):
    """Rasteriza un SVG a PNG (PIL/python-pptx no entienden SVG).

    Usa cairosvg si está disponible; si no, cae a `qlmanage` (Quick Look,
    nativo de macOS). Recorta los bordes transparentes para conservar el
    aspect ratio real del logo.
    """
    png_path = svg_path.rsplit(".", 1)[0] + ".png"
    if os.path.exists(png_path):
        return png_path
    try:
        import cairosvg
        cairosvg.svg2png(url=svg_path, write_to=png_path, output_width=800)
    except Exception:
        try:
            import subprocess
            out_dir = os.path.dirname(png_path) or "."
            subprocess.run(
                ["qlmanage", "-t", "-s", "800", "-o", out_dir, svg_path],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
            )
            ql_out = os.path.join(out_dir, os.path.basename(svg_path) + ".png")
            if os.path.exists(ql_out):
                os.replace(ql_out, png_path)
            else:
                print(f"  ⚠️  Logo SVG no convertido ({os.path.basename(svg_path)}) — sale sin logo")
                return None
        except Exception as e:
            print(f"  ⚠️  Logo SVG no convertido ({os.path.basename(svg_path)}): {type(e).__name__} — sale sin logo")
            return None
    # recorta bordes transparentes (qlmanage rellena a un cuadrado)
    try:
        from PIL import Image
        with Image.open(png_path) as im:
            im = im.convert("RGBA")
            bbox = im.getbbox()
            if bbox:
                im.crop(bbox).save(png_path)
    except Exception:
        pass
    return png_path


def _get_client_logo(client_name: str):
    key = f"LOGO_URL_{client_name.upper().replace(' ', '_').replace('-', '_')}"
    url = os.getenv(key, "").strip()
    if not url:
        return None
    ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lstrip(".").lower() or "png"
    # La URL forma parte del nombre: al cambiar el logo en el panel se descarga el nuevo
    tag = hashlib.md5(url.encode()).hexdigest()[:6]
    path = os.path.join(_CACHE_DIR, f"logo-{client_name.lower().replace(' ', '_')}-{tag}.{ext}")
    path = _fetch(url, path)
    if not path:
        return None
    # SVG por extensión o por contenido → rasterizar a PNG
    is_svg = ext == "svg"
    if not is_svg:
        try:
            with open(path, "rb") as f:
                head = f.read(512).lstrip()
            is_svg = head[:5].lower() == b"<?xml" and b"<svg" in head.lower() \
                or head[:4].lower() == b"<svg"
        except Exception:
            is_svg = False
    if is_svg:
        return _svg_to_png(path)
    return _to_pptx_image(path)


# Formatos que python-pptx sabe insertar
_PPTX_FORMATS = {"BMP", "GIF", "JPEG", "PNG", "TIFF", "WMF"}


def _to_pptx_image(path: str):
    """WEBP, AVIF y demás formatos que python-pptx no admite → PNG (con transparencia).
    Se mira el formato real del archivo, no la extensión («logo.png.webp»). None si no se puede leer."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            if im.format in _PPTX_FORMATS:
                return path
            png_path = path.rsplit(".", 1)[0] + ".png"
            im.convert("RGBA").save(png_path)
        return png_path
    except Exception as e:
        print(f"  ⚠️  Logo del cliente: formato no compatible ({type(e).__name__}); el informe sale sin logo")
        return None


def _fit_logo(path: str, max_w: float, max_h: float) -> tuple:
    """Ancho y alto (pulgadas) del logo encajado en max_w × max_h sin deformarlo."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            ratio = im.width / im.height
    except Exception:
        ratio = 3.0
    w = min(max_w, max_h * ratio)
    return w, w / ratio


def _logo_is_light(path: str) -> bool:
    """True si el logo es claro sobre fondo transparente (se lee bien sobre navy).
    Logos oscuros o con fondo propio (JPG, PNG opaco) devuelven False."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
            im.thumbnail((200, 200))
            data = getattr(im, "get_flattened_data", im.getdata)()
            px = [p for p in data if p[3] > 128]
            if not px or len(px) > 0.95 * im.width * im.height:
                return False
            lum = [(0.2126 * r + 0.7152 * g + 0.0722 * b) / 255 for r, g, b, _ in px]
            # claro en conjunto y casi sin partes oscuras (un texto oscuro pequeño no se leería)
            return sum(lum) / len(lum) > 0.75 and sum(1 for v in lum if v < 0.45) < 0.03 * len(lum)
    except Exception:
        return False


def _positive_delta(delta: str, lower_better: bool = False) -> str:
    """El informe del cliente solo enseña las mejoras: una variación que empeora se oculta."""
    delta = delta or ""
    worse = delta.startswith("▼") if not lower_better else delta.startswith("▲")
    return "" if worse else delta


def _delta_color(delta: str, lower_better: bool = False) -> RGBColor:
    """Verde si mejora, red si empeora. En rebote y posición bajar es mejorar."""
    up, down = (RED, GREEN) if lower_better else (GREEN, RED)
    if delta.startswith("▲"):
        return up
    if delta.startswith("▼"):
        return down
    return MUTED


# ── Paginación de tablas y textos (compartida con INPULSIA 2) ─
ROW_H, ROW_H_MIN = 0.38, 0.25   # alto de fila normal y mínimo al apretar (con letra de 11 pt)
ROW_H_SHORT, SHORT_ROWS = 0.46, 4   # tablas de ≤ 4 filas: filas más altas y centradas
TABLE_FONT, TABLE_HEAD_FONT = 12, 10
NARR_SIZE = 13                  # entradilla bajo el título
MIN_TAIL_ROWS = 3               # una continuación nunca lleva solo 1-2 filas
MIN_TAIL_LINES = 3              # ni solo 1-3 líneas de texto


def _text_lines(text: str, size: float, width_in: float) -> int:
    """Líneas que ocupa un texto en una caja de width_in pulgadas (~0,53 em por carácter)."""
    per_line = max(20, int(width_in * 72 / (size * 0.53)))
    return max(1, -(-len(text) // per_line))


def _narr_bottom(text: str, y: float, width_in: float) -> float:
    """Dónde puede empezar el contenido bajo una entradilla de NARR_SIZE pt."""
    if not text:
        return y
    return y + _text_lines(text, NARR_SIZE, width_in) * NARR_SIZE * 1.2 / 72 + 0.14


def _clip(text, width_in: float, size: float) -> str:
    """Recorta con «…» lo que no cabe en una línea de una columna de tabla."""
    text = str(text)
    n = max(8, int(width_in * 72 / (size * 0.56)) - 2)
    return text if len(text) <= n else text[:n - 1] + "…"


def _table_font(row_h: float) -> int:
    """12 pt; 11 pt si las filas se han apretado por debajo de 0,30"."""
    return TABLE_FONT if row_h >= 0.3 else TABLE_FONT - 1


def _short_table(n_rows: int, top: float, bottom: float) -> tuple:
    """(y, alto de fila) de una tabla corta centrada en vertical entre top y bottom."""
    h = ROW_H_SHORT * (n_rows + 1)
    return top + max(0.0, (bottom - top - h) / 2), ROW_H_SHORT


def _rows_fit(top: float, bottom: float, row_h: float) -> int:
    """Filas de datos que caben entre top y bottom (la cabecera ocupa una)."""
    return max(1, int((bottom - top) / row_h + 1e-6) - 1)


def _paginate_rows(n: int, cap_first: int, cap_rest: int,
                   squeeze_first: int, squeeze_rest: int) -> list:
    """Reparte n filas en diapositivas → [(filas, apretada), …].
    cap_* = filas que caben con el alto normal; squeeze_* = con el alto mínimo.
    Si toda la tabla cabe en una diapositiva bajando el alto de fila, va en una.
    Si no, y la última quedaría con 1-2 filas, se meten en la anterior reduciendo el
    alto de fila; si tampoco caben, se reparten a partes iguales entre las dos."""
    if 0 < n <= squeeze_first:
        return [(n, n > cap_first)]
    sizes, left = [], n
    while left > 0:
        sizes.append(min(cap_first if not sizes else cap_rest, left))
        left -= sizes[-1]
    tight = [False] * len(sizes)
    if len(sizes) > 1 and sizes[-1] < MIN_TAIL_ROWS:
        i = len(sizes) - 2
        both = sizes[i] + sizes[-1]
        if both <= (squeeze_first if i == 0 else squeeze_rest):
            sizes[i:], tight[i:] = [both], [True]
        else:
            first = min(cap_first if i == 0 else cap_rest, -(-both // 2))
            sizes[i:] = [first, both - first]
    return list(zip(sizes, tight)) or [(0, False)]


def _paginate_text(paras: list, size: float, box_w: float, box_h: float,
                   space: float, min_size: float = 11) -> tuple:
    """Reparte párrafos en diapositivas según su alto estimado → (páginas, tamaño de letra).
    Si lo que pasa a la última cabe en ≤ 3 líneas, baja la letra (hasta min_size) para
    que quepa en una diapositiva menos; si ni así, equilibra las dos últimas."""
    def lines(p, sz):
        return _text_lines(p, sz, box_w)

    def height(p, sz):
        return lines(p, sz) * sz * 1.2 + space

    def split(sz):
        pages, cur, used = [], [], 0.0
        for p in paras:
            h = height(p, sz)
            if cur and used + h > box_h * 72:
                pages.append(cur)
                cur, used = [], 0.0
            cur.append(p)
            used += h
        return pages + [cur] if cur else pages

    pages = split(size)
    if len(pages) > 1 and sum(lines(p, size) for p in pages[-1]) <= MIN_TAIL_LINES:
        sz = size
        while sz > min_size:
            sz = max(min_size, sz - 0.5)
            fewer = split(sz)
            if len(fewer) < len(pages):
                return fewer, sz
        a, b = pages[-2][:], pages[-1][:]
        while len(a) > 1 and sum(height(p, size) for p in b) + height(a[-1], size) \
                <= sum(height(p, size) for p in a[:-1]):
            b.insert(0, a.pop())
        pages[-2:] = [a, b]
    return pages, size


def _section_watermark(slide, number: str):
    tb = slide.shapes.add_textbox(Inches(6.2), Inches(2.8), Inches(3.9), Inches(2.9))
    p = tb.text_frame.paragraphs[0]
    p.text = number
    p.font.size = Pt(130)
    p.font.bold = True
    p.font.color.rgb = WMARK
    p.alignment = PP_ALIGN.RIGHT


def _add_top_bar(slide, right_text: str = ""):
    bar = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(10), Inches(0.58))
    bar.fill.solid()
    bar.fill.fore_color.rgb = NAVY
    bar.line.fill.background()

    acc = slide.shapes.add_shape(1, Inches(0), Inches(0.58), Inches(10), Inches(0.035))
    acc.fill.solid()
    acc.fill.fore_color.rgb = LIME
    acc.line.fill.background()

    logo = _get_logo()
    if logo:
        slide.shapes.add_picture(logo, Inches(0.2), Inches(0.09), height=Inches(0.4))

    if right_text:
        tb = slide.shapes.add_textbox(Inches(4.8), Inches(0.07), Inches(5.0), Inches(0.44))
        p = tb.text_frame.paragraphs[0]
        p.text = right_text.upper()
        p.font.size = Pt(10)
        p.font.bold = True
        p.font.color.rgb = LIME
        p.alignment = PP_ALIGN.RIGHT


def _narrative(slide, text: str, y: float = 1.35) -> float:
    """Entradilla gris bajo el título. Devuelve la y donde puede empezar el contenido."""
    tb = slide.shapes.add_textbox(Inches(0.45), Inches(y), Inches(9.1), Inches(_narr_bottom(text, y, 9.1) - y))
    tb.text_frame.word_wrap = True
    p = tb.text_frame.paragraphs[0]
    p.text = text
    p.font.size = Pt(NARR_SIZE)
    p.font.color.rgb = MUTED
    return _narr_bottom(text, y, 9.1)


def _slide_title(slide, text: str):
    acc = slide.shapes.add_shape(1, Inches(0.42), Inches(0.76), Inches(0.055), Inches(0.5))
    acc.fill.solid()
    acc.fill.fore_color.rgb = LIME
    acc.line.fill.background()

    tb = slide.shapes.add_textbox(Inches(0.6), Inches(0.76), Inches(9.0), Inches(0.55))
    p = tb.text_frame.paragraphs[0]
    p.text = text
    p.font.size = Pt(20)
    p.font.bold = True
    p.font.color.rgb = DARK


# ── Diapositivas ─────────────────────────────────────────────

def add_cover_slide(prs, client_name: str, month: int, year: int, client_logo=None):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = NAVY

    # Banda lima vertical izquierda
    band = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(0.22), Inches(5.625))
    band.fill.solid()
    band.fill.fore_color.rgb = LIME
    band.line.fill.background()

    # Logo Inpulsia — centrado arriba
    logo = _get_logo()
    if logo:
        pic = slide.shapes.add_picture(logo, Inches(0), Inches(0.22), height=Inches(0.5))
        pic.left = int((prs.slide_width - pic.width) / 2)

    # "INFORME SEO"
    tb = slide.shapes.add_textbox(Inches(0.5), Inches(1.05), Inches(9.2), Inches(1.3))
    p = tb.text_frame.paragraphs[0]
    p.text = "INFORME SEO"
    p.font.size = Pt(60)
    p.font.bold = True
    p.font.color.rgb = WHITE
    p.alignment = PP_ALIGN.CENTER

    # Filete lima separador
    sep = slide.shapes.add_shape(1, Inches(3.8), Inches(2.45), Inches(2.4), Inches(0.055))
    sep.fill.solid()
    sep.fill.fore_color.rgb = LIME
    sep.line.fill.background()

    # Logo cliente centrado: directo sobre el navy si es claro; si es oscuro o tiene
    # fondo propio, en una tarjeta blanca redondeada del tamaño del logo.
    y_name = 2.7
    if client_logo:
        w, h = _fit_logo(client_logo, max_w=3.0, max_h=0.8)
        pad = 0 if _logo_is_light(client_logo) else 0.14
        if pad:
            from pptx.enum.shapes import MSO_SHAPE
            card = slide.shapes.add_shape(
                MSO_SHAPE.ROUNDED_RECTANGLE, Inches((10 - w) / 2 - pad), Inches(y_name),
                Inches(w + 2 * pad), Inches(h + 2 * pad))
            card.adjustments[0] = 0.18
            card.fill.solid()
            card.fill.fore_color.rgb = WHITE
            card.line.fill.background()
            card.shadow.inherit = False
        slide.shapes.add_picture(client_logo, Inches((10 - w) / 2), Inches(y_name + pad),
                                 width=Inches(w), height=Inches(h))
        y_name += h + 2 * pad + 0.12

    # Nombre cliente
    tb2 = slide.shapes.add_textbox(Inches(0.5), Inches(y_name), Inches(9.2), Inches(0.7))
    p2 = tb2.text_frame.paragraphs[0]
    p2.text = display_name(client_name).upper()
    p2.font.size = Pt(28)
    p2.font.bold = True
    p2.font.color.rgb = LIME
    p2.alignment = PP_ALIGN.CENTER

    # Mes / año
    tb3 = slide.shapes.add_textbox(Inches(0.5), Inches(y_name + 0.72), Inches(9.2), Inches(0.5))
    p3 = tb3.text_frame.paragraphs[0]
    p3.text = f"{MESES_UPPER.get(month, 'MES')}  {year}"
    p3.font.size = Pt(18)
    p3.font.color.rgb = MUTED
    p3.alignment = PP_ALIGN.CENTER

    # Pie NAVY2
    foot = slide.shapes.add_shape(1, Inches(0), Inches(5.05), Inches(10), Inches(0.575))
    foot.fill.solid()
    foot.fill.fore_color.rgb = NAVY2
    foot.line.fill.background()
    tb_f = slide.shapes.add_textbox(Inches(0.5), Inches(5.1), Inches(9.2), Inches(0.4))
    pf = tb_f.text_frame.paragraphs[0]
    pf.text = "INPULSIA · CONSULTORÍA SEO"
    pf.font.size = Pt(9)
    pf.font.bold = True
    pf.font.color.rgb = MUTED
    pf.alignment = PP_ALIGN.CENTER


def add_kpi_slide(prs, title: str, narrative: str, kpis: list, section: str, section_num: str):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    _section_watermark(slide, section_num)
    _slide_title(slide, title)

    # Narrativa
    narr_y = _narrative(slide, narrative)

    # KPI cards
    n = len(kpis)
    margin = 0.4
    gap = 0.16
    card_w = (10 - 2 * margin - gap * (n - 1)) / n
    card_y = max(2.1, narr_y)
    card_h = min(2.3, 4.75 - card_y)   # la nota IA va en 4.85

    for i, kpi in enumerate(kpis):
        x = margin + i * (card_w + gap)
        delta = _positive_delta(kpi.get("delta", ""), kpi.get("lower_better", False))
        dcol = _delta_color(delta, kpi.get("lower_better", False))

        # Card navy
        card = slide.shapes.add_shape(1, Inches(x), Inches(card_y), Inches(card_w), Inches(card_h))
        card.fill.solid()
        card.fill.fore_color.rgb = NAVY
        card.line.fill.background()

        # Accent top (color según delta)
        top = slide.shapes.add_shape(1, Inches(x), Inches(card_y), Inches(card_w), Inches(0.06))
        top.fill.solid()
        top.fill.fore_color.rgb = dcol
        top.line.fill.background()

        # Label
        tb_l = slide.shapes.add_textbox(Inches(x + 0.17), Inches(card_y + 0.17), Inches(card_w - 0.22), Inches(0.3))
        p_l = tb_l.text_frame.paragraphs[0]
        p_l.text = kpi["label"].upper()
        p_l.font.size = Pt(8)
        p_l.font.bold = True
        p_l.font.color.rgb = MUTED

        # Valor
        tb_v = slide.shapes.add_textbox(Inches(x + 0.14), Inches(card_y + 0.5), Inches(card_w - 0.18), Inches(0.95))
        p_v = tb_v.text_frame.paragraphs[0]
        p_v.text = str(kpi["value"])
        p_v.font.size = Pt(32)
        p_v.font.bold = True
        p_v.font.color.rgb = WHITE

        # Delta
        if delta:
            tb_d = slide.shapes.add_textbox(Inches(x + 0.14), Inches(card_y + 1.55), Inches(card_w - 0.18), Inches(0.42))
            p_d = tb_d.text_frame.paragraphs[0]
            p_d.text = f"{delta}  vs mes anterior"
            p_d.font.size = Pt(10)
            p_d.font.color.rgb = dcol


def add_text_slide(prs, title: str, content: str, section: str = "", section_num: str = ""):
    paras = [l.strip() for l in content.split('\n') if l.strip()]
    pages, size = _paginate_text(paras, 12.5, box_w=9.1, box_h=3.9, space=7)
    for i, page in enumerate(pages):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = OFFWH

        _add_top_bar(slide, right_text=section)
        if section_num:
            _section_watermark(slide, section_num)
        _slide_title(slide, title if i == 0 else f"{title} (cont.)")

        box = slide.shapes.add_textbox(Inches(0.45), Inches(1.45), Inches(9.1), Inches(3.9))
        frame = box.text_frame
        frame.word_wrap = True
        frame.clear()
        for j, para in enumerate(page):
            p = frame.paragraphs[0] if j == 0 else frame.add_paragraph()
            p.text = para
            p.font.size = Pt(size)
            p.font.color.rgb = DARK
            p.space_before = Pt(4)
            p.space_after = Pt(3)


def add_chart_slide(prs, title: str, data_dict: dict, section: str = "", section_num: str = ""):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, title)

    chart_data = CategoryChartData()
    chart_data.categories = list(data_dict.keys())
    chart_data.add_series("", tuple(data_dict.values()))

    cs = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(0.45), Inches(1.38), Inches(9.1), Inches(3.95),
        chart_data
    )
    chart = cs.chart
    chart.has_legend = False
    chart.chart_title.text_frame.clear()

    # Fondos (utilizando manipulación XML ya que python-pptx no expone format para chart/plot area)
    color_hex = "%02X%02X%02X" % (OFFWH[0], OFFWH[1], OFFWH[2])
    
    # 1. Chart area background
    spPr = OxmlElement("c:spPr")
    solidFill = OxmlElement("a:solidFill")
    srgbClr = OxmlElement("a:srgbClr")
    srgbClr.set("val", color_hex)
    solidFill.append(srgbClr)
    spPr.append(solidFill)
    
    ln = OxmlElement("a:ln")
    noFill = OxmlElement("a:noFill")
    ln.append(noFill)
    spPr.append(ln)
    
    chart.element.append(spPr)

    # 2. Plot area background
    plot_spPr = OxmlElement("c:spPr")
    plot_solidFill = OxmlElement("a:solidFill")
    plot_srgbClr = OxmlElement("a:srgbClr")
    plot_srgbClr.set("val", color_hex)
    plot_solidFill.append(plot_srgbClr)
    plot_spPr.append(plot_solidFill)
    
    plot_ln = OxmlElement("a:ln")
    plot_noFill = OxmlElement("a:noFill")
    plot_ln.append(plot_noFill)
    plot_spPr.append(plot_ln)
    
    chart._element.chart.plotArea.append(plot_spPr)

    # Barras lime
    series = chart.plots[0].series[0]
    series.format.fill.solid()
    series.format.fill.fore_color.rgb = LIME

    # Data labels
    series.data_labels.show_value = True
    series.data_labels.font.size = Pt(10)
    series.data_labels.font.bold = True
    series.data_labels.font.color.rgb = DARK
    series.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END


def add_contact_slide(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = NAVY

    # Banda lima izquierda (coherencia con portada)
    band = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(0.22), Inches(5.625))
    band.fill.solid()
    band.fill.fore_color.rgb = LIME
    band.line.fill.background()

    # Rombo decorativo esquina superior derecha
    deco = slide.shapes.add_shape(1, Inches(8.3), Inches(-0.6), Inches(2.2), Inches(2.2))
    deco.fill.solid()
    deco.fill.fore_color.rgb = RGBColor(0xC6, 0xFF, 0x2A)
    deco.line.fill.background()
    deco.rotation = 45

    # Logo Inpulsia centrado
    logo = _get_logo()
    if logo:
        pic = slide.shapes.add_picture(logo, Inches(0), Inches(0.6), height=Inches(0.72))
        pic.left = int((prs.slide_width - pic.width) / 2)

    # Separador lima
    sep = slide.shapes.add_shape(1, Inches(3.5), Inches(1.52), Inches(3.0), Inches(0.04))
    sep.fill.solid()
    sep.fill.fore_color.rgb = LIME
    sep.line.fill.background()

    # "Contáctanos"
    tb_c = slide.shapes.add_textbox(Inches(0), Inches(1.65), Inches(10), Inches(0.58))
    p_c = tb_c.text_frame.paragraphs[0]
    p_c.text = "Contáctanos"
    p_c.font.size = Pt(28)
    p_c.font.bold = True
    p_c.font.color.rgb = LIME
    p_c.alignment = PP_ALIGN.CENTER

    # Datos de contacto — texto centrado, sin iconos
    contact_lines = [
        ("hola@inpulsia.es", True),
        ("(+34) 942 135 917  ·  (+34) 609 340 441", False),
        ("", False),
        ("Avda. Eduardo García del Río, 39", False),
        ("39011 · Santander · Cantabria", False),
        ("", False),
        ("www.inpulsia.es", True),
    ]
    y = 2.42
    for text, is_accent in contact_lines:
        if not text:
            y += 0.18
            continue
        tb = slide.shapes.add_textbox(Inches(0), Inches(y), Inches(10), Inches(0.34))
        p = tb.text_frame.paragraphs[0]
        p.text = text
        p.font.size = Pt(13)
        p.font.color.rgb = LIME if is_accent else WHITE
        p.alignment = PP_ALIGN.CENTER
        y += 0.38

    # Pie
    foot = slide.shapes.add_shape(1, Inches(0), Inches(5.05), Inches(10), Inches(0.575))
    foot.fill.solid()
    foot.fill.fore_color.rgb = NAVY2
    foot.line.fill.background()
    tb_f = slide.shapes.add_textbox(Inches(0), Inches(5.1), Inches(10), Inches(0.4))
    pf = tb_f.text_frame.paragraphs[0]
    pf.text = "INPULSIA · CONSULTORÍA SEO"
    pf.font.size = Pt(9)
    pf.font.bold = True
    pf.font.color.rgb = MUTED
    pf.alignment = PP_ALIGN.CENTER


def add_channels_slide(prs, title: str, channels_data: list, narrative: str, section: str = "", section_num: str = ""):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, title)

    # Narrativa del canal
    _narrative(slide, narrative)

    # Preparar datos (top 5 ordenados de mayor a menor, reversados para orden correcto en eje Y)
    top_channels = sorted(channels_data, key=lambda x: x['sessions'], reverse=True)[:5]
    top_channels.reverse()
    
    chart_data = CategoryChartData()
    chart_data.categories = [c['channel'] for c in top_channels]
    chart_data.add_series("", tuple(c['sessions'] for c in top_channels))

    cs = slide.shapes.add_chart(
        XL_CHART_TYPE.BAR_CLUSTERED,
        Inches(0.45), Inches(2.0), Inches(9.1), Inches(3.2),
        chart_data
    )
    chart = cs.chart
    chart.has_legend = False
    chart.chart_title.text_frame.clear()

    # Fondos
    color_hex = "%02X%02X%02X" % (OFFWH[0], OFFWH[1], OFFWH[2])
    
    spPr = OxmlElement("c:spPr")
    solidFill = OxmlElement("a:solidFill")
    srgbClr = OxmlElement("a:srgbClr")
    srgbClr.set("val", color_hex)
    solidFill.append(srgbClr)
    spPr.append(solidFill)
    ln = OxmlElement("a:ln")
    noFill = OxmlElement("a:noFill")
    ln.append(noFill)
    spPr.append(ln)
    chart.element.append(spPr)

    plot_spPr = OxmlElement("c:spPr")
    plot_solidFill = OxmlElement("a:solidFill")
    plot_srgbClr = OxmlElement("a:srgbClr")
    plot_srgbClr.set("val", color_hex)
    plot_solidFill.append(plot_srgbClr)
    plot_spPr.append(plot_solidFill)
    plot_ln = OxmlElement("a:ln")
    plot_noFill = OxmlElement("a:noFill")
    plot_ln.append(plot_noFill)
    plot_spPr.append(plot_ln)
    chart._element.chart.plotArea.append(plot_spPr)

    # Barras lime
    series = chart.plots[0].series[0]
    series.format.fill.solid()
    series.format.fill.fore_color.rgb = LIME

    # Data labels
    series.data_labels.show_value = True
    series.data_labels.font.size = Pt(9.5)
    series.data_labels.font.bold = True
    series.data_labels.font.color.rgb = DARK
    series.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END


def add_devices_slide(prs, title: str, devices_data: dict, narrative: str, section: str = "", section_num: str = ""):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, title)

    # Narrativa del dispositivo
    _narrative(slide, narrative)

    # Preparar datos
    chart_data = CategoryChartData()
    chart_data.categories = list(devices_data.keys())
    chart_data.add_series("", tuple(devices_data.values()))

    # Gráfico Doughnut centrado
    cs = slide.shapes.add_chart(
        XL_CHART_TYPE.DOUGHNUT,
        Inches(2.5), Inches(2.0), Inches(5.0), Inches(3.2),
        chart_data
    )
    chart = cs.chart
    chart.has_legend = True
    chart.legend.font.size = Pt(9.5)
    chart.legend.font.color.rgb = DARK
    chart.chart_title.text_frame.clear()

    # Fondos
    color_hex = "%02X%02X%02X" % (OFFWH[0], OFFWH[1], OFFWH[2])
    
    spPr = OxmlElement("c:spPr")
    solidFill = OxmlElement("a:solidFill")
    srgbClr = OxmlElement("a:srgbClr")
    srgbClr.set("val", color_hex)
    solidFill.append(srgbClr)
    spPr.append(solidFill)
    ln = OxmlElement("a:ln")
    noFill = OxmlElement("a:noFill")
    ln.append(noFill)
    spPr.append(ln)
    chart.element.append(spPr)

    # Formatear sectores con colores premium de Inpulsia
    colors = [LIME, NAVY, MUTED, RED, GREEN]
    points = chart.plots[0].series[0].points
    for idx, pt in enumerate(points):
        pt.format.fill.solid()
        pt.format.fill.fore_color.rgb = colors[idx % len(colors)]

    # Mostrar porcentajes
    chart.plots[0].has_data_labels = True
    data_labels = chart.plots[0].data_labels
    data_labels.show_percentage = True
    data_labels.show_value = False
    data_labels.font.size = Pt(9)
    data_labels.font.bold = True
    data_labels.font.color.rgb = WHITE


def add_panel_screenshot_slides(prs, client_name: str):
    """Escanea la carpeta de capturas de pantalla e inserta diapositivas con las capturas encontradas"""
    import glob
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    client_dir = os.path.join(base, "capturas", client_name.upper().replace(" ", "_"))
    legacy_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "_archivo", "capturas")
    capturas_dir = client_dir if os.path.isdir(client_dir) else legacy_dir
    if not os.path.exists(capturas_dir):
        os.makedirs(capturas_dir, exist_ok=True)
        readme_path = os.path.join(capturas_dir, "LEEME.txt")
        if not os.path.exists(readme_path):
            with open(readme_path, "w", encoding="utf-8") as f:
                f.write(
                    "SISTEMA DE CAPTURAS DE PANTALLA\n"
                    "===============================\n\n"
                    "Coloca aquí las capturas de pantalla de los paneles oficiales para que se inserten automáticamente en el informe.\n"
                    "El script buscará cualquier imagen (PNG, JPG, JPEG) y creará una diapositiva enmarcada para cada una.\n\n"
                    "Ejemplos recomendados:\n"
                    "- analytics_panel.png\n"
                    "- search_console_panel.png\n"
                )
    
    # Buscar imágenes
    extensions = ("*.png", "*.jpg", "*.jpeg")
    images = []
    for ext in extensions:
        images.extend(glob.glob(os.path.join(capturas_dir, ext)))
        images.extend(glob.glob(os.path.join(capturas_dir, ext.upper())))
    
    if not images:
        return
        
    print(f"  📸 Encontradas {len(images)} capturas de pantalla para insertar")
    
    for img_path in sorted(images):
        filename = os.path.basename(img_path)
        if filename.lower() == "leeme.txt":
            continue
            
        name_clean = os.path.splitext(filename)[0].replace("_", " ").replace("-", " ").title()
        
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = OFFWH
        
        _add_top_bar(slide, right_text="Panel Oficial")
        _slide_title(slide, f"Panel: {name_clean}")
        
        # Imagen real respetando proporción, centrada con marco navy
        from PIL import Image as _PILImage
        try:
            with _PILImage.open(img_path) as im:
                ratio = im.width / im.height
        except Exception:
            ratio = 16 / 9
        max_w, max_h = 8.6, 3.85
        w = min(max_w, max_h * ratio)
        h = w / ratio
        x = (10 - w) / 2
        y = 1.42 + (max_h - h) / 2

        border = slide.shapes.add_shape(1, Inches(x - 0.06), Inches(y - 0.06),
                                        Inches(w + 0.12), Inches(h + 0.12))
        border.fill.solid()
        border.fill.fore_color.rgb = NAVY
        border.line.fill.background()

        slide.shapes.add_picture(img_path, Inches(x), Inches(y), width=Inches(w), height=Inches(h))


def add_index_slide(prs, sections: list):
    """Índice del informe — fondo navy, secciones numeradas"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = NAVY

    band = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(0.22), Inches(5.625))
    band.fill.solid()
    band.fill.fore_color.rgb = LIME
    band.line.fill.background()

    logo = _get_logo()
    if logo:
        slide.shapes.add_picture(logo, Inches(0.42), Inches(0.22), height=Inches(0.45))

    tb = slide.shapes.add_textbox(Inches(0.6), Inches(0.95), Inches(8.8), Inches(0.7))
    p = tb.text_frame.paragraphs[0]
    p.text = "Contenido"
    p.font.size = Pt(34)
    p.font.bold = True
    p.font.color.rgb = WHITE

    y = 1.85
    for num, name in sections:
        tb_n = slide.shapes.add_textbox(Inches(0.85), Inches(y), Inches(0.7), Inches(0.45))
        p_n = tb_n.text_frame.paragraphs[0]
        p_n.text = num
        p_n.font.size = Pt(20)
        p_n.font.bold = True
        p_n.font.color.rgb = LIME

        tb_s = slide.shapes.add_textbox(Inches(1.65), Inches(y + 0.04), Inches(7.6), Inches(0.45))
        p_s = tb_s.text_frame.paragraphs[0]
        p_s.text = name
        p_s.font.size = Pt(15)
        p_s.font.color.rgb = WHITE
        y += 0.55


def add_highlights_slide(prs, highlights: dict):
    """Lo más destacado del mes: 3 logros en tarjetas grandes y el punto a mejorar."""
    wins, improve = highlights.get('wins', []), highlights.get('improve')
    if not wins:
        return
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH
    _add_top_bar(slide, right_text="Lo más destacado")
    _slide_title(slide, "Lo Más Destacado del Mes")

    def box(x, y, w, h, color):
        shp = slide.shapes.add_shape(1, Inches(x), Inches(y), Inches(w), Inches(h))
        shp.fill.solid()
        shp.fill.fore_color.rgb = color
        shp.line.fill.background()
        return shp

    def text(x, y, w, h, value, size, color, bold=False, italic=False, align=None):
        tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tb.text_frame.word_wrap = True
        p = tb.text_frame.paragraphs[0]
        p.text = value
        p.font.size = Pt(size)
        p.font.bold = bold
        p.font.italic = italic
        p.font.color.rgb = color
        if align:
            p.alignment = align

    gap = 0.16
    card_w = (9.1 - gap * (len(wins) - 1)) / len(wins)
    y, h = (1.5, 1.85) if improve else (1.75, 2.5)
    for i, w in enumerate(wins):
        x = 0.45 + i * (card_w + gap)
        box(x, y, card_w, h, NAVY)
        box(x, y, card_w, 0.06, GREEN)
        text(x + 0.17, y + 0.2, card_w - 0.3, 0.3, f"▲  {w['label'].upper()}", 9, GREEN, bold=True)
        text(x + 0.14, y + 0.55, card_w - 0.25, 0.8, w['value'], 32 if len(w['value']) <= 7 else 24, WHITE, bold=True)
        text(x + 0.17, y + h - 0.6, card_w - 0.3, 0.5, w['detail'], 11, MUTED)

    if improve:
        yi, hi = y + h + 0.18, 1.2
        box(0.45, yi, 9.1, hi, NAVY)
        box(0.45, yi, 0.06, hi, LIME)
        text(0.7, yi + 0.12, 4.0, 0.28, "PRÓXIMA OPORTUNIDAD", 9, LIME, bold=True)
        text(0.7, yi + 0.36, 6.2, 0.36, improve['label'], 15, WHITE, bold=True)
        text(0.7, yi + 0.7, 6.4, 0.28, improve['detail'], 11, MUTED)
        if improve.get('note'):
            text(0.7, yi + 0.9, 7.6, 0.28, improve['note'], 10, OFFWH, italic=True)
        if improve.get('value'):
            text(7.0, yi + 0.22, 2.35, 0.65, improve['value'], 26, LIME, bold=True, align=PP_ALIGN.RIGHT)


def add_image_chart_slide(prs, title: str, img_path: str, narrative: str = "",
                          section: str = "", section_num: str = "", note: str = None):
    """Slide con gráfico matplotlib (PNG) a página completa"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, title)

    y_img = _narrative(slide, narrative) if narrative else 1.4

    from PIL import Image as _PILImage
    try:
        with _PILImage.open(img_path) as im:
            ratio = im.width / im.height
    except Exception:
        ratio = 2.6
    max_w, max_h = 9.1, (4.85 if note else 5.5) - y_img
    w = min(max_w, max_h * ratio)
    h = w / ratio
    x = (10 - w) / 2
    slide.shapes.add_picture(img_path, Inches(x), Inches(y_img), width=Inches(w), height=Inches(h))
    if note:
        _add_insight_box(slide, note, y=4.98)


def _blank_page(prs, title, section, section_num):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH
    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, title)
    return slide


def add_image_table_slide(prs, title, img_path, headers, rows, narrative, section, section_num, col_widths):
    """Gráfica a la izquierda y su tabla a la derecha: el mismo tema en una sola diapositiva."""
    slide = _blank_page(prs, title, section, section_num)
    top, bottom = _narrative(slide, narrative, y=1.34), 5.4
    img_w, table_w = 3.7, 5.2
    from PIL import Image as _PILImage
    with _PILImage.open(img_path) as im:
        ratio = im.width / im.height
    w = min(img_w, (bottom - top) * ratio)
    slide.shapes.add_picture(img_path, Inches(0.45 + (img_w - w) / 2), Inches(top),
                             width=Inches(w), height=Inches(w / ratio))
    row_h = min(0.36, (bottom - top) / (len(rows) + 1))
    _draw_table(slide, headers, rows, top, row_h, col_widths, 11 if row_h >= 0.3 else 10,
                x=9.55 - table_w, width=table_w)


def add_two_tables_slide(prs, title, narrative, tables, section, section_num):
    """Dos tablas cortas, una bajo otra. tables: [(rótulo, cabeceras, filas, anchos), …]"""
    slide = _blank_page(prs, title, section, section_num)
    y = _narrative(slide, narrative, y=1.34)
    n = sum(len(t[2]) + 1 for t in tables)
    row_h = min(ROW_H, (5.4 - y - 0.42 * len(tables)) / n)
    for label, headers, rows, widths in tables:
        tb = slide.shapes.add_textbox(Inches(0.36), Inches(y - 0.03), Inches(9.1), Inches(0.3))
        p = tb.text_frame.paragraphs[0]
        p.text = label.upper()
        p.font.size = Pt(10); p.font.bold = True; p.font.color.rgb = MUTED
        _draw_table(slide, headers, rows, y + 0.29, row_h, widths, _table_font(row_h))
        y += 0.42 + row_h * (len(rows) + 1)


def add_double_image_slide(prs, title: str, img_left: str, label_left: str,
                           img_right: str, label_right: str,
                           section: str = "", section_num: str = ""):
    """Slide con dos gráficos lado a lado (dispositivos + países)"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, title)

    for img, label, x in ((img_left, label_left, 0.45), (img_right, label_right, 5.15)):
        if not img:
            continue
        tb = slide.shapes.add_textbox(Inches(x), Inches(1.42), Inches(4.4), Inches(0.32))
        p = tb.text_frame.paragraphs[0]
        p.text = label.upper()
        p.font.size = Pt(10)
        p.font.bold = True
        p.font.color.rgb = MUTED
        slide.shapes.add_picture(img, Inches(x), Inches(1.8), width=Inches(4.4))



# ── Señales SEO para el cliente (tráfico desde IA y páginas a actualizar) ──
def _ai_slide_data(analysis):
    ai = (analysis.get('seo_insights') or {}).get('ai') or {}
    if not ai.get('sessions'):
        return None
    prev = ai.get('prev_sessions')
    trend = ""
    if prev and ai['sessions'] > prev:   # solo si crece
        trend = f" ({fmt_pct((ai['sessions'] - prev) / prev * 100, 0, sign=True)} frente al mes anterior)"
    narrative = (f"{fmt_int(ai['sessions'])} visitas llegaron este mes desde asistentes de IA{trend}. "
                 "Significa que estos asistentes enlazan la web en sus respuestas: un canal nuevo que conviene seguir.")
    rows = [[a['assistant'], fmt_int(a['sessions'])] for a in ai['sources'][:6]]
    return rows, narrative


def _ai_note(analysis):
    """Con 1-2 asistentes una tabla deja la diapositiva casi vacía: va como nota en la de canales."""
    data = _ai_slide_data(analysis)
    if not data or len(data[0]) > 2:
        return None
    ai = analysis['seo_insights']['ai']
    n, prev = ai['sessions'], ai.get('prev_sessions')
    names = " y ".join(r[0] for r in data[0])
    trend = f", frente a {fmt_int(prev)} el mes anterior" if prev and n > prev else ""
    return (f"{fmt_int(n)} visita{'s' if n != 1 else ''} desde asistentes de IA ({names}){trend}. "
            "Enlazan la web en sus respuestas: un canal nuevo que conviene seguir.")


def _mom_text(mom, prev_name):
    """Comparativa con el mes anterior en una frase, para acompañar a la tendencia de 6 meses."""
    parts = []
    for m in mom.get('metrics', []):
        if m.get('previous'):
            ch = (m['current'] - m['previous']) / m['previous'] * 100
            parts.append(f"{m['label'].lower()} {fmt_pct(ch, 0, sign=True)} "
                         f"({fmt_int(m['current'])} frente a {fmt_int(m['previous'])})")
    return f"Frente a {prev_name}: " + " · ".join(parts) + "." if parts else ""


def _compact_dominance(analysis):
    """(cabeceras, filas, anchos) para la tabla que va junto a la gráfica."""
    rows = [[r[0], r[1], r[3], r[4]] for r in _dominance_rows(analysis)]
    return ["Keyword", "Pos.", "Mejora", "Clics"], rows, [2.65, 0.6, 1.05, 0.6]


def _compact_targets(analysis):
    rows = [["—" if c == "aún sin posición" else c for c in r] for r in _targets_rows(analysis)]
    return ["Keyword", "Ahora", "Mejor", "Evolución", "Clics"], rows, [2.05, 0.68, 0.68, 1.0, 0.55]


def _ads_tables_fit(ads):
    """Campañas y conversiones por tipo caben juntas en una diapositiva."""
    return len(ads.get('campaigns') or []) <= 4 and len((ads.get('conversions_by_action') or [])) <= 4


def _recs_layout(recommendations, anomalies, width, size=11.5):
    """Alturas de logros y recomendaciones para una sola diapositiva, o None si no caben (3,5")."""
    if not anomalies or not recommendations:
        return None
    line = size * 1.2 / 72
    tops = [_text_lines(a, size, width) * line + 0.1 for a in anomalies[:5]]
    recs = [max(0.4, _text_lines(r, size, width - 0.35) * line + 0.12) for r in recommendations[:4]]
    return (tops, recs) if sum(tops) + sum(recs) + 0.78 <= 3.5 else None


def _dominance_rows(analysis):
    """Keyword · posición · antes · mejora (solo si sube) · clics."""
    def gain(k):
        if k.get('new'):
            return "nueva"
        return f"▲ {fmt_dec(k['gain'])} pos." if (k.get('gain') or 0) >= 1 else ""
    dom = analysis.get('dominance') or {}
    return [[k['query'], fmt_dec(k['position']),
             fmt_dec(k['before']) if k.get('before') is not None and (k.get('gain') or 0) >= 1 else "",
             gain(k), fmt_int(k['clicks'])] for k in dom.get('top', [])[:8]]


def _targets_rows(analysis):
    """Keyword · ahora · mejor posición · evolución (solo si mejora) · clics."""
    tg = analysis.get('targets') or {}
    out = []
    for r in tg.get('rows', []):
        now = fmt_dec(r['now']) if r['now'] is not None else "aún sin posición"
        best = fmt_dec(r['best']) if r['best'] is not None else "—"
        evo = f"▲ {fmt_dec(r['first'] - r['now'])} pos." if r['improved'] else ""
        out.append([r['query'], now, best, evo, fmt_int(r['clicks'])])
    return out


def _crux_rows(analysis):
    cx = analysis.get('crux') or {}
    return [[r['label'], r['now'], r['threshold'], "✓ Bueno" if r['good'] else "",
             "▲ Mejora" if r['improved'] else ""] for r in cx.get('rows', [])]


def _conv_slide_data(analysis):
    """Páginas de entrada desde Google que más conversiones (eventos clave de GA4) generan.
    Solo si la web las mide; datos reales (el ajuste de datos no se aplica)."""
    land = (analysis.get('seo_insights') or {}).get('landings') or {}
    pages, total = land.get('top_conv') or [], land.get('organic_key_events') or 0
    if not pages or total < 1:
        return None
    sess = land.get('organic_sessions') or 0
    def short(p):
        p = p or "/"
        return "Inicio (/)" if p == "/" else (p if len(p) <= 46 else p[:44] + "…")
    # Varios eventos clave por visita (p. ej. clic en teléfono y formulario) darían tasas de más del 100 %
    with_rate = sess and total <= sess and all(r['key_events'] <= r['sessions'] for r in pages)
    rate = f", un {fmt_pct(total / sess * 100)} de esas visitas" if with_rate else ""
    narrative = (f"{fmt_num(total)} conversiones (contactos, llamadas, formularios…) llegaron este mes desde la "
                 f"búsqueda en Google, en {fmt_int(sess)} visitas{rate}. "
                 f"La página que más aporta es {short(pages[0]['page'])}, con {fmt_num(pages[0]['key_events'])}.")
    headers = ["Página de entrada", "Visitas desde Google", "Conversiones"] + (["Tasa"] if with_rate else []) + ["Posición"]
    rows = [[short(r['page']), fmt_int(r['sessions']), fmt_num(r['key_events'])]
            + ([fmt_pct(r['key_events'] / r['sessions'] * 100) if r['sessions'] else "—"] if with_rate else [])
            + [fmt_dec(r['position']) if r.get('position') else "—"] for r in pages]
    widths = [3.9, 1.6, 1.3, 1.0, 1.0] if with_rate else [4.4, 1.8, 1.4, 1.1]
    return headers, rows, narrative, widths


def add_table_slide(prs, title: str, headers: list, rows: list, narrative: str = "",
                    section: str = "", section_num: str = "", col_widths: list = None,
                    note: str = None):
    """Tabla premium: cabecera navy, filas alternas, sin bordes pesados.
    Si no cabe sigue en diapositivas «(cont.)», nunca con solo 1-2 filas."""
    y_first, y_rest = (_narr_bottom(narrative, 1.34, 9.1) if narrative else 1.42), 1.42
    bottom = 4.8 if note else 5.4
    pages = _paginate_rows(len(rows), _rows_fit(y_first, bottom, ROW_H), _rows_fit(y_rest, bottom, ROW_H),
                           _rows_fit(y_first, bottom, ROW_H_MIN), _rows_fit(y_rest, bottom, ROW_H_MIN))
    idx = 0
    for page, (count, tight) in enumerate(pages):
        first = page == 0
        y_table = y_first if first else y_rest
        row_h = min(ROW_H, (bottom - y_table) / (count + 1)) if tight else ROW_H
        if len(pages) == 1 and 0 < count <= SHORT_ROWS:
            y_table, row_h = _short_table(count, y_table, bottom)
        slide = _table_page(prs, title if first else f"{title} (cont.)", headers, rows[idx:idx + count],
                            narrative if first else "", y_table, row_h, section, section_num, col_widths,
                            _table_font(row_h))
        idx += count
        if note and page == len(pages) - 1:
            _add_insight_box(slide, note)


def _table_page(prs, title, headers, rows, narrative, y_table, row_h, section, section_num, col_widths,
                font=TABLE_FONT):
    slide = _blank_page(prs, title, section, section_num)
    if narrative:
        _narrative(slide, narrative, y=1.34)
    _draw_table(slide, headers, rows, y_table, row_h, col_widths, font)
    return slide


def _draw_table(slide, headers, rows, y_table, row_h, col_widths, font, x=0.45, width=9.1):
    n_rows = len(rows) + 1
    n_cols = len(headers)
    gframe = slide.shapes.add_table(n_rows, n_cols, Inches(x), Inches(y_table),
                                    Inches(width), Inches(row_h * n_rows))
    table = gframe.table

    widths = col_widths or [1] * n_cols
    for i, cw in enumerate(widths):
        table.columns[i].width = Inches(width * cw / sum(widths))
    first_col_w = width * widths[0] / sum(widths) - 0.2
    side = Inches(0.1 if width == 9.1 else 0.06)   # tabla estrecha: menos margen lateral

    # Cabecera
    for j, h in enumerate(headers):
        cell = table.cell(0, j)
        cell.fill.solid()
        cell.fill.fore_color.rgb = NAVY
        cell.margin_left = cell.margin_right = side
        cell.margin_top = cell.margin_bottom = Inches(0.03)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = cell.text_frame.paragraphs[0]
        p.text = h.upper()
        p.font.size = Pt(min(TABLE_HEAD_FONT, font - 1))
        p.font.bold = True
        p.font.color.rgb = LIME
        if j > 0:
            p.alignment = PP_ALIGN.RIGHT

    # Filas
    for i, row in enumerate(rows, 1):
        for j, val in enumerate(row):
            cell = table.cell(i, j)
            cell.fill.solid()
            cell.fill.fore_color.rgb = WHITE if i % 2 else RGBColor(0xEE, 0xF0, 0xF6)
            cell.margin_left = cell.margin_right = side
            cell.margin_top = cell.margin_bottom = Inches(0.02)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = cell.text_frame.paragraphs[0]
            p.text = _clip(val, first_col_w, font) if j == 0 else str(val) or NBSP   # vacía, la fila crecería
            p.font.size = Pt(font)
            p.font.color.rgb = DARK
            if j > 0:
                p.alignment = PP_ALIGN.RIGHT


def add_pagespeed_slide(prs, ps_data: dict, section: str = "", section_num: str = ""):
    """Slide de SEO técnico con semáforo Performance / SEO / Accessibility."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, "SEO Técnico — PageSpeed Insights")

    _narrative(slide, "Puntuaciones técnicas del sitio web según Google PageSpeed Insights." if ps_data.get("performance", 0) is None else
               "Puntuaciones de rendimiento, SEO técnico y accesibilidad del sitio web según Google PageSpeed Insights.")

    def _score_color(score):
        if score >= 90: return GREEN
        if score >= 50: return RGBColor(0xFB, 0xBC, 0x04)
        return RED

    scores = [
        ("PERFORMANCE", ps_data.get("performance", 0)),
        ("SEO", ps_data.get("seo", 0)),
        ("ACCESIBILIDAD", ps_data.get("accessibility", 0)),
    ]
    scores = [x for x in scores if x[1] is not None]   # nota que Google no ha podido dar

    card_w = 2.7
    gap = 0.3
    start_x = (10 - len(scores) * card_w - (len(scores) - 1) * gap) / 2

    for i, (label, score) in enumerate(scores):
        x = start_x + i * (card_w + gap)
        card = slide.shapes.add_shape(1, Inches(x), Inches(2.2), Inches(card_w), Inches(1.8))
        card.fill.solid()
        card.fill.fore_color.rgb = NAVY
        card.line.fill.background()

        top = slide.shapes.add_shape(1, Inches(x), Inches(2.2), Inches(card_w), Inches(0.06))
        top.fill.solid()
        top.fill.fore_color.rgb = _score_color(score)
        top.line.fill.background()

        tb_l = slide.shapes.add_textbox(Inches(x + 0.15), Inches(2.35), Inches(card_w - 0.3), Inches(0.3))
        p_l = tb_l.text_frame.paragraphs[0]
        p_l.text = label
        p_l.font.size = Pt(9)
        p_l.font.bold = True
        p_l.font.color.rgb = MUTED

        tb_v = slide.shapes.add_textbox(Inches(x + 0.15), Inches(2.7), Inches(card_w - 0.3), Inches(0.85))
        p_v = tb_v.text_frame.paragraphs[0]
        p_v.text = str(score)
        p_v.font.size = Pt(42)
        p_v.font.bold = True
        p_v.font.color.rgb = _score_color(score)
        p_v.alignment = PP_ALIGN.CENTER

    cwv = [
        ("FCP", ps_data.get("fcp", "—")),
        ("LCP", ps_data.get("lcp", "—")),
        ("CLS", ps_data.get("cls", "—")),
        ("TBT", ps_data.get("tbt", "—")),
    ]
    if all(v == "—" for _, v in cwv):
        return
    tb_cwv = slide.shapes.add_textbox(Inches(0.45), Inches(4.3), Inches(9.1), Inches(0.5))
    tb_cwv.text_frame.word_wrap = True
    p_cwv = tb_cwv.text_frame.paragraphs[0]
    p_cwv.text = "Core Web Vitals:  " + "  ·  ".join(f"{k}: {fmt_text_num(v)}" for k, v in cwv)
    p_cwv.font.size = Pt(12)
    p_cwv.font.color.rgb = MUTED


def add_executive_slide(prs, summary: str, month: int, year: int):
    """Resumen ejecutivo — slide 2, fondo navy, 3 frases con acento lima."""
    if not summary:
        return
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = NAVY

    band = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(0.22), Inches(5.625))
    band.fill.solid()
    band.fill.fore_color.rgb = LIME
    band.line.fill.background()

    logo = _get_logo()
    if logo:
        slide.shapes.add_picture(logo, Inches(0.42), Inches(0.22), height=Inches(0.45))

    tb_t = slide.shapes.add_textbox(Inches(0.6), Inches(0.95), Inches(8.8), Inches(0.55))
    p_t = tb_t.text_frame.paragraphs[0]
    p_t.text = "Resumen Ejecutivo"
    p_t.font.size = Pt(28)
    p_t.font.bold = True
    p_t.font.color.rgb = WHITE

    tb_p = slide.shapes.add_textbox(Inches(0.6), Inches(1.55), Inches(5), Inches(0.3))
    p_p = tb_p.text_frame.paragraphs[0]
    p_p.text = f"{MESES_UPPER.get(month, 'MES')} {year}"
    p_p.font.size = Pt(12)
    p_p.font.color.rgb = MUTED

    lines = [l.strip() for l in summary.split('\n') if l.strip()]
    y = 2.2
    for line in lines[:3]:
        acc = slide.shapes.add_shape(1, Inches(0.6), Inches(y + 0.08), Inches(0.06), Inches(0.22))
        acc.fill.solid()
        acc.fill.fore_color.rgb = LIME
        acc.line.fill.background()

        tb = slide.shapes.add_textbox(Inches(0.85), Inches(y), Inches(8.5), Inches(0.5))
        tb.text_frame.word_wrap = True
        p = tb.text_frame.paragraphs[0]
        p.text = line
        p.font.size = Pt(15)
        p.font.color.rgb = OFFWH
        p.space_after = Pt(6)
        y += max(0.65, _text_lines(line, 15, 8.5) * 15 * 1.2 / 72 + 0.22)   # frases de 3 líneas no se pisan


def _add_insight_box(slide, text: str, y: float = 4.85):
    """Caja de insight IA bajo un gráfico/tabla existente."""
    box = slide.shapes.add_shape(1, Inches(0.45), Inches(y), Inches(9.1), Inches(0.42))
    box.fill.solid()
    box.fill.fore_color.rgb = RGBColor(0x1E, 0x22, 0x3A)
    box.line.fill.background()

    acc = slide.shapes.add_shape(1, Inches(0.45), Inches(y), Inches(0.05), Inches(0.42))
    acc.fill.solid()
    acc.fill.fore_color.rgb = LIME
    acc.line.fill.background()

    tb = slide.shapes.add_textbox(Inches(0.65), Inches(y + 0.06), Inches(8.8), Inches(0.3))
    tb.text_frame.word_wrap = True
    p = tb.text_frame.paragraphs[0]
    run_ia = p.add_run()
    run_ia.text = "NOTA  "
    run_ia.font.size = Pt(8)
    run_ia.font.bold = True
    run_ia.font.color.rgb = LIME
    run_t = p.add_run()
    run_t.text = text
    run_t.font.size = Pt(9.5)
    run_t.font.italic = True
    run_t.font.color.rgb = OFFWH


def add_keyword_movements_slide(prs, movements: dict, section: str = "", section_num: str = ""):
    gained = movements.get('gained', [])
    new = [dict(k, delta=0) for k in movements.get('new', [])]
    if not gained and not new:
        return
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, "Keywords que Crecen")

    _narrative(slide, f"{len(gained)} keywords subieron de posición y {len(new)} aparecen por primera vez entre las búsquedas principales.")

    def _draw_col(items, x_start, col_w, label, accent_color, arrow):
        tb_h = slide.shapes.add_textbox(Inches(x_start), Inches(1.88), Inches(col_w), Inches(0.32))
        p_h = tb_h.text_frame.paragraphs[0]
        p_h.text = label.upper()
        p_h.font.size = Pt(10)
        p_h.font.bold = True
        p_h.font.color.rgb = accent_color

        for i, kw in enumerate(items[:6]):
            y = 2.28 + i * 0.48
            card = slide.shapes.add_shape(1, Inches(x_start), Inches(y), Inches(col_w), Inches(0.42))
            card.fill.solid()
            card.fill.fore_color.rgb = NAVY
            card.line.fill.background()

            tb_q = slide.shapes.add_textbox(Inches(x_start + 0.14), Inches(y + 0.04), Inches(col_w - 1.6), Inches(0.34))
            p_q = tb_q.text_frame.paragraphs[0]
            p_q.text = kw['query']
            p_q.font.size = Pt(12)
            p_q.font.color.rgb = WHITE

            tb_d = slide.shapes.add_textbox(Inches(x_start + col_w - 1.4), Inches(y + 0.04), Inches(1.26), Inches(0.34))
            p_d = tb_d.text_frame.paragraphs[0]
            delta = abs(kw['delta'])
            p_d.text = f"pos {fmt_dec(kw['position'])}  {arrow}{fmt_dec(delta)}" if delta else f"pos {fmt_dec(kw['position'])}"
            p_d.font.size = Pt(11)
            p_d.font.bold = True
            p_d.font.color.rgb = accent_color
            p_d.alignment = PP_ALIGN.RIGHT

    _draw_col(gained, 0.45, 4.4, "Subieron", GREEN, "▲")
    _draw_col(new, 5.15, 4.4, "Nuevas", LIME, "")


def add_opportunities_slide(prs, opps_data: dict, section: str = "", section_num: str = ""):
    items = opps_data.get('opportunities', [])
    if not items:
        return
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text=section)
    if section_num:
        _section_watermark(slide, section_num)
    _slide_title(slide, "Oportunidades — Página 2 de Google")

    narr_y = _narrative(slide, opps_data.get('narrative', ''))

    headers = ["Keyword", "Posición", "Impresiones", "Gap al Top 10"]
    rows = [[it['query'], fmt_dec(it['position']), fmt_int(it['impressions']), f"{fmt_dec(it['gap'], sign=True)} pos."]
            for it in items]

    n_rows = len(rows) + 1
    n_cols = len(headers)
    y_table, row_h = max(1.92, narr_y), ROW_H
    if len(rows) <= SHORT_ROWS:
        y_table, row_h = _short_table(len(rows), y_table, 5.4)
    gframe = slide.shapes.add_table(n_rows, n_cols, Inches(0.45), Inches(y_table),
                                    Inches(9.1), Inches(min(5.4 - y_table, row_h * n_rows)))
    table = gframe.table
    widths = [4.5, 1.3, 1.8, 1.5]
    total = sum(widths)
    for i, cw in enumerate(widths):
        table.columns[i].width = Inches(9.1 * cw / total)

    for j, h in enumerate(headers):
        cell = table.cell(0, j)
        cell.fill.solid()
        cell.fill.fore_color.rgb = NAVY
        cell.margin_top = cell.margin_bottom = Inches(0.03)
        p = cell.text_frame.paragraphs[0]
        p.text = h.upper()
        p.font.size = Pt(TABLE_HEAD_FONT)
        p.font.bold = True
        p.font.color.rgb = LIME
        if j > 0:
            p.alignment = PP_ALIGN.RIGHT

    for i, row in enumerate(rows, 1):
        for j, val in enumerate(row):
            cell = table.cell(i, j)
            cell.fill.solid()
            cell.fill.fore_color.rgb = WHITE if i % 2 else RGBColor(0xEE, 0xF0, 0xF6)
            cell.margin_top = cell.margin_bottom = Inches(0.02)
            p = cell.text_frame.paragraphs[0]
            p.text = str(val)
            p.font.size = Pt(TABLE_FONT)
            p.font.color.rgb = DARK
            if j == 3:
                p.font.color.rgb = RGBColor(0xFB, 0xBC, 0x04)
                p.font.bold = True
            if j > 0:
                p.alignment = PP_ALIGN.RIGHT


# ── Orquestador ──────────────────────────────────────────────

_KEYNOTE = "/Applications/Keynote.app"
# El archivo se abre con «open» (como desde Finder): pedírselo a Keynote por AppleScript falla recién arrancado
_KEYNOTE_PDF = """on run {nombre, destino}
    tell application "Keynote"
        set ds to {}
        repeat 80 times
            try
                set ds to every document whose name starts with nombre
            end try
            if (count of ds) > 0 then exit repeat
            delay 0.5
        end repeat
        if (count of ds) is 0 then error "Keynote no ha abierto el informe"
        set d to item 1 of ds
        try
            export d to POSIX file destino as PDF
        on error m number n
            close d saving no
            error m number n
        end try
        close d saving no
    end tell
end run"""


def _pdf_with_keynote(pptx_path: str, pdf_path: str):
    """Exporta con Keynote una copia temporal con nombre único: no toca los documentos que haya abiertos y,
    si lo ha abierto él, lo cierra. De uno en uno: los informes en paralelo comparten la misma aplicación."""
    import fcntl
    import shutil
    import subprocess
    import tempfile
    import uuid
    os.makedirs(_CACHE_DIR, exist_ok=True)
    with open(os.path.join(_CACHE_DIR, "keynote.lock"), "a") as lock, tempfile.TemporaryDirectory(prefix="seopdf_") as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX)
        name = f"{os.path.splitext(os.path.basename(pptx_path))[0]}_{uuid.uuid4().hex[:6]}"
        src, out = os.path.join(tmp, name + ".pptx"), os.path.join(tmp, name + ".pdf")
        shutil.copyfile(pptx_path, src)
        was_open = subprocess.run(["pgrep", "-x", "Keynote"], capture_output=True).returncode == 0
        try:
            subprocess.run(["open", "-g", "-a", _KEYNOTE, src], check=True, capture_output=True, timeout=30)
            r = subprocess.run(["osascript", "-e", _KEYNOTE_PDF, name, out], capture_output=True, text=True, timeout=75)
        except subprocess.TimeoutExpired:
            raise RuntimeError("Keynote no responde; ábrelo y cierra el aviso que tenga en pantalla")
        finally:
            if not was_open:
                try:
                    subprocess.run(["osascript", "-e", 'tell application "Keynote" to if (count of documents) is 0 then quit'],
                                   capture_output=True, timeout=10)
                except subprocess.TimeoutExpired:
                    pass
        if r.returncode or not os.path.exists(out) or not os.path.getsize(out):
            err = (r.stderr or "").strip()
            if "-1743" in err:
                raise RuntimeError("macOS no deja usar Keynote: actívalo en Ajustes → Privacidad y seguridad → Automatización")
            raise RuntimeError(err.split("error:")[-1].strip()[:140] or "Keynote no ha creado el archivo")
        shutil.move(out, pdf_path)


def _pdf_with_libreoffice(soffice: str, pptx_path: str, pdf_path: str):
    import subprocess
    # El primer arranque de LibreOffice en frío puede superar el minuto
    r = subprocess.run([soffice, "--headless", "--convert-to", "pdf", pptx_path, "--outdir", os.path.dirname(pdf_path)],
                       capture_output=True, text=True, timeout=150)
    if not os.path.exists(pdf_path):
        err = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError(err[-1] if err else "LibreOffice no ha creado el archivo")


def convert_to_pdf(pptx_path: str) -> str | None:
    """Crea el PDF junto al PPTX con Keynote (macOS) o, si no está, con LibreOffice.
    Devuelve su ruta o None; un fallo aquí nunca estropea el informe."""
    import shutil
    import subprocess
    soffice = shutil.which("soffice")
    keynote = os.path.isdir(_KEYNOTE)
    if not (keynote or soffice):
        print("  ℹ️  PDF: sin Keynote ni LibreOffice, solo se genera el PPTX")
        return None
    pdf_path = pptx_path.rsplit(".", 1)[0] + ".pdf"
    try:
        if os.path.exists(pdf_path):   # si la conversión falla, que no pase por bueno el PDF anterior
            os.remove(pdf_path)
        if keynote:
            _pdf_with_keynote(pptx_path, pdf_path)
        else:
            _pdf_with_libreoffice(soffice, pptx_path, pdf_path)
        print(f"  ✅ PDF generado: {pdf_path}")
        return pdf_path
    except subprocess.TimeoutExpired:
        print("  ⚠️  PDF: ha tardado demasiado; el informe sale solo en PPTX")
    except Exception as e:
        print(f"  ⚠️  PDF: {e}; el informe sale solo en PPTX")
    return None


def _add_recs_slide_joint(prs, recommendations, anomalies, section, section_num, tops, recs):
    """Logros y recomendaciones en una diapositiva."""
    slide = _blank_page(prs, "Análisis y Recomendaciones", section, section_num)

    def label(text, y):
        tb = slide.shapes.add_textbox(Inches(0.36), Inches(y), Inches(9.1), Inches(0.3))
        p = tb.text_frame.paragraphs[0]
        p.text = text
        p.font.size = Pt(10); p.font.bold = True; p.font.color.rgb = MUTED

    def line(text, x, y, w, h):
        tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_top = tf.margin_bottom = Inches(0.02)
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf.paragraphs[0].text = text
        tf.paragraphs[0].font.size = Pt(12); tf.paragraphs[0].font.color.rgb = DARK

    y = 1.5
    label("LO QUE MÁS HA MEJORADO", y)
    y += 0.34
    for a, h in zip(anomalies, tops):
        dot = slide.shapes.add_shape(1, Inches(0.45), Inches(y + 0.02), Inches(0.05), Inches(h - 0.08))
        dot.fill.solid(); dot.fill.fore_color.rgb = RGBColor(0xFB, 0xBC, 0x04); dot.line.fill.background()
        line(a, 0.6, y, 8.9, h - 0.04)
        y += h
    y += 0.14
    label("RECOMENDACIONES", y)
    y += 0.34
    for i, (rec, h) in enumerate(zip(recommendations, recs), 1):
        num = slide.shapes.add_shape(1, Inches(0.45), Inches(y), Inches(0.32), Inches(0.32))
        num.fill.solid(); num.fill.fore_color.rgb = NAVY; num.line.fill.background()
        pn = num.text_frame.paragraphs[0]
        pn.alignment = PP_ALIGN.CENTER
        rn = pn.add_run(); rn.text = str(i); rn.font.size = Pt(11); rn.font.bold = True; rn.font.color.rgb = LIME
        line(rec, 0.9, y, 8.6, h - 0.08)
        y += h


def add_recommendations_slide(prs, recommendations, anomalies, section, section_num):
    layout = _recs_layout(recommendations, anomalies, 8.7, 12)
    if layout:
        _add_recs_slide_joint(prs, recommendations, anomalies, section, section_num, *layout)
        return
    if anomalies:   # textos largos: 2 diapositivas
        _add_recs_slide_anomalies(prs, anomalies, section, section_num)
    if recommendations:
        _add_recs_slide_recs(prs, recommendations, section, section_num)


def _add_recs_slide_anomalies(prs, anomalies, section, section_num):
    """Slide 1/2 — Logros y subidas del mes (hasta 5 items)."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH
    _add_top_bar(slide, right_text=section)
    _section_watermark(slide, section_num)
    _slide_title(slide, "Logros del Mes")

    y = 1.5
    tb = slide.shapes.add_textbox(Inches(0.45), Inches(y), Inches(9.1), Inches(0.3))
    p = tb.text_frame.paragraphs[0]
    p.text = "LO QUE MÁS HA MEJORADO"
    p.font.size = Pt(10); p.font.bold = True; p.font.color.rgb = MUTED
    y += 0.4
    for a in anomalies[:5]:
        dot = slide.shapes.add_shape(1, Inches(0.45), Inches(y + 0.05), Inches(0.05), Inches(0.3))
        dot.fill.solid(); dot.fill.fore_color.rgb = RGBColor(0xFB, 0xBC, 0x04); dot.line.fill.background()
        tb = slide.shapes.add_textbox(Inches(0.65), Inches(y), Inches(8.9), Inches(0.4))
        tb.text_frame.word_wrap = True
        p = tb.text_frame.paragraphs[0]
        p.text = a
        p.font.size = Pt(12.5); p.font.color.rgb = DARK
        y += max(0.5, _text_lines(a, 12.5, 8.9) * 12.5 * 1.2 / 72 + 0.18)


def _add_recs_slide_recs(prs, recommendations, section, section_num):
    """Slide 2/2 (o única) — Recomendaciones (hasta 5 items)."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH
    _add_top_bar(slide, right_text=section)
    _section_watermark(slide, section_num)
    _slide_title(slide, "Recomendaciones")

    y = 1.5
    tb = slide.shapes.add_textbox(Inches(0.45), Inches(y), Inches(9.1), Inches(0.3))
    p = tb.text_frame.paragraphs[0]
    p.text = "RECOMENDACIONES"
    p.font.size = Pt(10); p.font.bold = True; p.font.color.rgb = MUTED
    y += 0.45
    for i, rec in enumerate(recommendations[:5], 1):
        num = slide.shapes.add_shape(1, Inches(0.45), Inches(y), Inches(0.38), Inches(0.38))
        num.fill.solid(); num.fill.fore_color.rgb = NAVY; num.line.fill.background()
        pn = num.text_frame.paragraphs[0]
        pn.alignment = PP_ALIGN.CENTER
        rn = pn.add_run(); rn.text = str(i); rn.font.size = Pt(13); rn.font.bold = True; rn.font.color.rgb = LIME
        tb = slide.shapes.add_textbox(Inches(1.0), Inches(y), Inches(8.5), Inches(0.5))
        tb.text_frame.word_wrap = True
        p = tb.text_frame.paragraphs[0]
        p.text = rec
        p.font.size = Pt(13); p.font.color.rgb = DARK
        y += max(0.62, _text_lines(rec, 13, 8.5) * 13 * 1.2 / 72 + 0.2)


GLOSSARY = [
    ("Usuarios", "Personas únicas que visitan tu web en el periodo."),
    ("Sesiones", "Visitas a la web; un usuario puede generar varias."),
    ("Páginas vistas", "Número total de páginas cargadas en la web."),
    ("Tasa de rebote", "Porcentaje de visitas que se van sin interactuar."),
    ("Impresiones", "Veces que tu web apareció en los resultados de Google."),
    ("Clics", "Veces que los usuarios pulsaron tu resultado en Google."),
    ("CTR", "Porcentaje de impresiones que se convierten en clic."),
    ("Posición media", "Lugar promedio de tu web en los resultados de búsqueda."),
]


def add_glossary_slide(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = OFFWH

    _add_top_bar(slide, right_text="Glosario")
    _slide_title(slide, "Glosario de Métricas")

    _narrative(slide, "Qué significa cada métrica que aparece en este informe.")

    half = (len(GLOSSARY) + 1) // 2
    cols = [(0.45, GLOSSARY[:half]), (5.05, GLOSSARY[half:])]
    for x0, items in cols:
        y = 2.0
        for term, desc in items:
            acc = slide.shapes.add_shape(1, Inches(x0), Inches(y + 0.04), Inches(0.05), Inches(0.62))
            acc.fill.solid()
            acc.fill.fore_color.rgb = LIME
            acc.line.fill.background()

            tb_t = slide.shapes.add_textbox(Inches(x0 + 0.2), Inches(y), Inches(4.2), Inches(0.3))
            p_t = tb_t.text_frame.paragraphs[0]
            p_t.text = term
            p_t.font.size = Pt(13)
            p_t.font.bold = True
            p_t.font.color.rgb = DARK

            tb_d = slide.shapes.add_textbox(Inches(x0 + 0.2), Inches(y + 0.3), Inches(4.2), Inches(0.5))
            tb_d.text_frame.word_wrap = True
            p_d = tb_d.text_frame.paragraphs[0]
            p_d.text = desc
            p_d.font.size = Pt(11)
            p_d.font.color.rgb = MUTED
            y += 0.85


def generate_pptx(analysis: dict, client_name: str, sections: set = None, include_notes: bool = True) -> str:
    ALL = {'resumen','destacados','trafico','canales','search','keywords','conversiones','pagespeed','conclusiones'}
    sec = sections if sections else ALL
    month   = analysis['month']
    year    = analysis['year']
    traffic = analysis['traffic']
    sc      = analysis['search_console']
    kw      = analysis['keywords']

    client_logo = _get_client_logo(client_name)

    prs = Presentation()
    prs.slide_width  = Inches(10)
    prs.slide_height = Inches(5.625)

    daily_users   = analysis.get('daily_users', [])
    daily_sc      = analysis.get('daily_trends', {}).get('daily', []) or analysis.get('daily_sc', [])
    top_countries = analysis.get('top_countries', [])
    channels_d    = analysis.get('traffic_channels', {})
    devices_d     = analysis.get('devices', {})
    pagespeed     = analysis.get('pagespeed', {})
    ads           = analysis.get('ads', {})
    mom           = analysis.get('mom', {})
    kw_moves      = analysis.get('keyword_movements', {})
    opps          = analysis.get('opportunities', {})
    insights      = analysis.get('insights', {})
    exec_summary  = analysis.get('executive_summary', '')
    historical    = analysis.get('historical', [])

    # 1. PORTADA
    add_cover_slide(prs, client_name, month, year, client_logo)

    # 1b. RESUMEN EJECUTIVO
    if 'resumen' in sec:
        add_executive_slide(prs, exec_summary, month, year)

    # Señales y análisis que deciden si «Análisis y Recomendaciones» sale (índice y diapositivas)
    _recs = analysis.get('recommendations', [])
    _anom = analysis.get('anomalies', [])
    _dec = None  # las páginas que pierden clics solo van al archivo interno de propuestas
    show_recs = 'recomendaciones' in sec and bool(_recs or _anom or _dec)
    _conv = _conv_slide_data(analysis) if 'conversiones' in sec else None

    # 2. ÍNDICE DINÁMICO — la numeración de cada sección sale siempre de aquí
    idx_sections = []
    idx_n = 1
    if 'trafico' in sec:
        idx_sections.append((f"{idx_n:02d}", "Tráfico Web")); idx_n += 1
    if 'canales' in sec:
        idx_sections.append((f"{idx_n:02d}", "Canales y Audiencia")); idx_n += 1
    if 'search' in sec:
        idx_sections.append((f"{idx_n:02d}", "Rendimiento en Google")); idx_n += 1
    if 'keywords' in sec:
        idx_sections.append((f"{idx_n:02d}", "Keywords y Páginas")); idx_n += 1
    if _conv:
        idx_sections.append((f"{idx_n:02d}", "Conversiones desde Google")); idx_n += 1
    if 'ads' in sec and ads:
        idx_sections.append((f"{idx_n:02d}", "Google Ads")); idx_n += 1
    crux, rankmath = analysis.get('crux') or {}, analysis.get('rankmath') or {}
    tech = 'pagespeed' in sec and (pagespeed or crux or rankmath)
    if tech:
        idx_sections.append((f"{idx_n:02d}", "SEO Técnico")); idx_n += 1
    if show_recs:
        idx_sections.append((f"{idx_n:02d}", "Análisis y Recomendaciones")); idx_n += 1
    if 'conclusiones' in sec:
        idx_sections.append((f"{idx_n:02d}", "Conclusiones y Próximos Pasos"))
    sec_nums = {name: num for num, name in idx_sections}
    add_index_slide(prs, idx_sections)

    # 2b. LO MÁS DESTACADO DEL MES
    if 'destacados' in sec:
        add_highlights_slide(prs, analysis.get('highlights') or {})

    # TRÁFICO
    if 'trafico' in sec:
        s_num = sec_nums["Tráfico Web"]
        s_label = f"{int(s_num)}. Tráfico Web"

        mom_metrics = mom.get('metrics', [])
        prev_name = MESES.get(month - 1 if month > 1 else 12, "el mes anterior")
        img_trend = gcharts.trend_line_6m(historical) if gcharts and len(historical) >= 3 else None
        if gcharts and mom_metrics and not img_trend:   # con tendencia, la comparativa va en su entradilla
            img = gcharts.mom_change_bars(mom_metrics, prev_name)
            if img:
                add_image_chart_slide(prs, "Comparativa Mes a Mes", img,
                                      mom.get('narrative', ''), s_label, s_num)

        if img_trend:
            add_image_chart_slide(prs, "Tendencia — Últimos 6 Meses", img_trend,
                                  _mom_text(mom, prev_name) or "Evolución de usuarios e impresiones en los últimos meses.",
                                  s_label, s_num)

        add_kpi_slide(prs, "Tráfico Web", traffic['narrative'], [
            {"label": "Usuarios",       "value": fmt_int(traffic['users']),            "delta": traffic.get('d_users', '')},
            {"label": "Sesiones",       "value": fmt_int(traffic['sessions']),         "delta": traffic.get('d_sessions', '')},
            {"label": "Páginas vistas", "value": fmt_int(traffic.get('pageviews', 0)), "delta": traffic.get('d_pageviews', '')},
            {"label": "Tasa de rebote", "value": fmt_pct(traffic['bounce_rate']),      "delta": traffic.get('d_bounce', ''), "lower_better": True},
        ], s_label, s_num)
        if include_notes and insights.get('traffic'):
            _add_insight_box(prs.slides[-1], insights['traffic'])

        chart_done = False
        if gcharts and daily_users:
            img = gcharts.ga4_users_line(daily_users)
            if img:
                add_image_chart_slide(prs, "Evolución Diaria de Usuarios", img,
                                      "Usuarios únicos por día durante el mes.",
                                      s_label, s_num)
                chart_done = True
        if not chart_done:
            add_chart_slide(prs, "Evolución del Tráfico", {
                'Usuarios':       traffic['users'],
                'Sesiones':       traffic['sessions'],
                'Páginas vistas': traffic.get('pageviews', 0),
            }, s_label, s_num)

    # CANALES Y AUDIENCIA
    if 'canales' in sec:
        s_num = sec_nums["Canales y Audiencia"]
        s_label = f"{int(s_num)}. Canales y Audiencia"

        ch_list = channels_d.get('channels', [])
        ai_note = None
        if ch_list:
            img = gcharts.channels_donut(ch_list) if gcharts else None
            if img:
                ai_note = _ai_note(analysis)
                add_image_chart_slide(prs, "Canales de Adquisición", img,
                                      channels_d.get('narrative', ''), s_label, s_num, note=ai_note)
            else:
                add_channels_slide(prs, "Canales de Adquisición de Tráfico",
                                   ch_list, channels_d['narrative'], s_label, s_num)

        dev_dict = devices_d.get('devices', {})
        if gcharts and (dev_dict or top_countries):
            img_dev = gcharts.hbar(
                [{'label': k, 'value': v} for k, v in dev_dict.items()],
                'label', 'value') if dev_dict else None
            img_geo = gcharts.hbar(top_countries, 'country', 'users',
                                   color="#34A853") if top_countries else None
            if img_dev or img_geo:
                add_double_image_slide(prs, "Dispositivos y Países",
                                       img_dev, "Sesiones por dispositivo",
                                       img_geo, "Usuarios por país", s_label, s_num)
        elif dev_dict:
            add_devices_slide(prs, "Distribución por Dispositivos",
                              dev_dict, devices_d['narrative'], s_label, s_num)

        _ai = _ai_slide_data(analysis)
        if _ai and not ai_note:
            add_table_slide(prs, "Visitas desde Asistentes de IA", ["Asistente", "Visitas"], _ai[0], _ai[1],
                            s_label, s_num, col_widths=[6.5, 2.2])

    # RENDIMIENTO EN GOOGLE
    if 'search' in sec:
        s_num = sec_nums["Rendimiento en Google"]
        s_label = f"{int(s_num)}. Rendimiento en Google"

        add_kpi_slide(prs, "Google Search Console", sc['narrative'], [
            {"label": "Impresiones",   "value": fmt_int(sc['impressions']), "delta": sc.get('d_impressions', '')},
            {"label": "Clics",         "value": fmt_int(sc['clicks']),      "delta": sc.get('d_clicks', '')},
            {"label": "CTR",           "value": fmt_pct(sc['ctr'], 2),      "delta": sc.get('d_ctr', '')},
            {"label": "Posición media","value": fmt_dec(sc['position']),    "delta": sc.get('d_position', ''), "lower_better": True},
        ], s_label, s_num)
        if include_notes and insights.get('search'):
            _add_insight_box(prs.slides[-1], insights['search'])

        chart_done = False
        if gcharts and daily_sc:
            img = gcharts.gsc_performance_line(daily_sc)
            if img:
                narr = analysis.get('daily_trends', {}).get('narrative', '')
                add_image_chart_slide(prs, "Evolución en Búsqueda — Clics e Impresiones", img,
                                      narr, s_label, s_num)
                chart_done = True
        if not chart_done:
            add_chart_slide(prs, "Rendimiento en Búsqueda", {
                'Impresiones': sc['impressions'],
                'Clics':       sc['clicks'],
            }, s_label, s_num)

    # KEYWORDS Y PÁGINAS
    if 'keywords' in sec:
        s_num = sec_nums["Keywords y Páginas"]
        s_label = f"{int(s_num)}. Keywords y Páginas"

        kws = kw.get('top_keywords', [])[:9]
        if kws:
            add_table_slide(prs, "Top Keywords",
                            ["Keyword", "Posición", "Impresiones", "Clics", "CTR"],
                            [[k['query'], fmt_dec(k['position']), fmt_int(k['impressions']),
                              fmt_int(k['clicks']), fmt_pct(k.get('ctr', 0))] for k in kws],
                            kw['narrative'], s_label, s_num,
                            col_widths=[4, 1.2, 1.5, 1, 1],
                            note=insights.get('keywords') if include_notes else None)

        dom = analysis.get('dominance') or {}
        if dom:
            img = (gcharts.dominance_bars(dom['series'], compact=bool(dom.get('top')))
                   if gcharts and dom.get('growing') else None)
            if img and dom.get('top'):
                heads, rows, widths = _compact_dominance(analysis)
                add_image_table_slide(prs, "En la Primera Página de Google", img, heads, rows, dom['narrative'],
                                      s_label, s_num, widths)
            elif img:
                add_image_chart_slide(prs, "Búsquedas que Dominamos", img, dom['narrative'], s_label, s_num)
            elif dom.get('top'):
                add_table_slide(prs, "En la Primera Página de Google", ["Keyword", "Posición", "Antes", "Mejora", "Clics"],
                                _dominance_rows(analysis), dom['narrative'], s_label, s_num,
                                col_widths=[4.0, 1.1, 1.1, 1.4, 1.1])
        tg = analysis.get('targets') or {}
        if tg:
            img = gcharts.target_positions_line(tg['labels'], tg['series'], compact=True) if gcharts else None
            if img:
                heads, rows, widths = _compact_targets(analysis)
                add_image_table_slide(prs, "Keywords Objetivo", img, heads, rows, tg['narrative'], s_label, s_num, widths)
            else:
                add_table_slide(prs, "Keywords Objetivo", ["Keyword", "Ahora", "Mejor posición", "Evolución", "Clics"],
                                _targets_rows(analysis), tg['narrative'], s_label, s_num,
                                col_widths=[3.7, 1.5, 1.4, 1.3, 0.9])

        add_keyword_movements_slide(prs, kw_moves, s_label, s_num)
        add_opportunities_slide(prs, opps, s_label, s_num)

        pages_ga4 = analysis.get('pages', {}).get('top_pages_ga4', [])
        if pages_ga4:
            add_table_slide(prs, "Páginas Más Visitadas",
                            ["Página", "Visitas", "% del total"],
                            [[pg['path'], fmt_int(pg['views']),
                              fmt_pct(pg.get('percentage', 0))] for pg in pages_ga4[:9]],
                            "Páginas con más visitas durante el mes (GA4).",
                            s_label, s_num, col_widths=[6, 1.5, 1.5])

    # CONVERSIONES DESDE GOOGLE (solo si la web mide eventos clave)
    if _conv:
        s_num = sec_nums["Conversiones desde Google"]
        add_table_slide(prs, "Conversiones desde Google", _conv[0], _conv[1], _conv[2],
                        f"{int(s_num)}. Conversiones", s_num, col_widths=_conv[3])

    # GOOGLE ADS (opcional)
    if 'ads' in sec and ads:
        s_num = sec_nums["Google Ads"]
        s_label = f"{int(s_num)}. Google Ads"
        cur = ads['currency']
        show_conv = ads.get('show_conversions', False)
        last_kpi = ({"label": "Conversiones", "value": fmt_int(ads['conversions']), "delta": ads.get('d_conversions', '')}
                    if show_conv else
                    {"label": "CPC medio", "value": f"{fmt_dec(ads['avg_cpc'], 2)} {cur}", "delta": ads.get('d_cpc', '')})
        add_kpi_slide(prs, "Google Ads", ads['narrative'], [
            {"label": "Inversión",    "value": ads['cost_label'],               "delta": ""},
            {"label": "Impresiones",  "value": fmt_int(ads['impressions']),       "delta": ads.get('d_impressions', '')},
            {"label": "Clics",        "value": fmt_int(ads['clicks']),            "delta": ads.get('d_clicks', '')},
            last_kpi,
        ], s_label, s_num)
        if include_notes and ads.get('insight'):
            _add_insight_box(prs.slides[-1], ads['insight'])
        # Con una sola acción la tabla no aporta nada que no diga ya la diapositiva de Ads
        by_action = (ads.get('conversions_by_action') or []) if show_conv else []
        by_action = by_action[:8] if len(by_action) >= 2 else []
        act_cols, act_w = ["Acción de conversión", "Conversiones"], [6.5, 2.2]
        act_rows = [[a['name'], fmt_int(a['conversions'])] for a in by_action]
        joint = bool(ads.get('campaigns') and by_action and _ads_tables_fit(ads))
        if ads.get('campaigns'):
            _name = lambda c: (c['name'][:42] + '…') if len(c['name']) > 42 else c['name']
            if show_conv:
                cols = ["Campaña", "Inversión", "Clics", "Conv.", "CPA"]
                rows = [[_name(c), f"{fmt_dec(c['cost'], 2)} {cur}", fmt_int(c['clicks']), fmt_int(c['conversions']),
                         f"{fmt_dec(c['cpa'], 2)} {cur}" if c.get('cpa') else "—"] for c in ads['campaigns'][:8]]
            else:
                cols = ["Campaña", "Inversión", "Impresiones", "Clics", "CPC"]
                rows = [[_name(c), f"{fmt_dec(c['cost'], 2)} {cur}", fmt_int(c['impressions']), fmt_int(c['clicks']),
                         f"{fmt_dec(c['cpc'], 2)} {cur}"] for c in ads['campaigns'][:8]]
            camp_w = [3.7, 1.5, 1.1, 1.1, 1.3]
            if joint:
                add_two_tables_slide(prs, "Campañas y Conversiones", f"Coste por conversión del mes: {ads['cpa_label']}.",
                                     [("Campañas con mayor inversión", cols, rows, camp_w),
                                      ("Conversiones por tipo", act_cols, act_rows, act_w)], s_label, s_num)
            else:
                add_table_slide(prs, "Campañas Principales", cols, rows,
                                "Campañas con mayor inversión durante el mes.", s_label, s_num, col_widths=camp_w)
        if act_rows and not joint:
            add_table_slide(prs, "Conversiones por Tipo", act_cols, act_rows,
                            f"Coste por conversión del mes: {ads['cpa_label']}.", s_label, s_num, col_widths=act_w)

    # CAPTURAS DE PANELES
    add_panel_screenshot_slides(prs, client_name)

    # SEO TÉCNICO
    if tech:
        s_num = sec_nums["SEO Técnico"]
        s_label = f"{int(s_num)}. SEO Técnico"
        if pagespeed:
            add_pagespeed_slide(prs, pagespeed, s_label, s_num)
        if crux:
            add_table_slide(prs, "Velocidad Real de los Usuarios", ["Métrica", "Ahora", "Objetivo Google", "Estado", ""],
                            _crux_rows(analysis), crux['narrative'], s_label, s_num, col_widths=[3.9, 1.2, 1.5, 1.1, 1.1])
        if rankmath.get('kpis'):
            add_kpi_slide(prs, "Salud SEO (Rank Math)", rankmath['narrative'], rankmath['kpis'], s_label, s_num)

    # ANÁLISIS Y RECOMENDACIONES
    if show_recs:
        s_num = sec_nums["Análisis y Recomendaciones"]
        if _dec:
            add_table_slide(prs, "Páginas que Pierden Visitas", ["Página", "Clics antes", "Clics ahora", "Cambio"],
                            _dec[0], _dec[1], f"{int(s_num)}. Recomendaciones", s_num, col_widths=[4.9, 1.3, 1.3, 1.2])
        if _recs or _anom:
            add_recommendations_slide(prs, _recs, _anom, f"{int(s_num)}. Recomendaciones", s_num)

    # CONCLUSIONES
    if 'conclusiones' in sec:
        s_num = sec_nums["Conclusiones y Próximos Pasos"]
        add_text_slide(prs, "Conclusiones y Próximos Pasos", analysis['conclusions'],
                       f"{int(s_num)}. Conclusiones", s_num)

    # GLOSARIO
    if 'glosario' in sec:
        add_glossary_slide(prs)

    # CONTACTO
    add_contact_slide(prs)

    month_name = MESES_UPPER.get(month, 'MES')
    filename = f"INFORME_SEO_{client_name.upper().replace(' ', '_')}_{month_name}_{year}.pptx"
    filepath = os.path.join(get_output_dir(), filename)
    prs.save(filepath)
    return filepath
