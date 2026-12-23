#!/usr/bin/env python3
"""
Caídas del mes, solo para Inpulsia: salen en el panel antes de enviar el informe, nunca en el PPTX.
Siempre con los datos reales de las APIs.
"""

from datetime import datetime

from utils import MESES, fmt_dec, fmt_int, fmt_pct, prev_month

MIN_DROP = 10   # % a partir del cual una bajada merece aviso


def find_drops(ga4: dict, sc: dict, ga4_prev: dict, sc_prev: dict, insights: dict, month: int, year: int) -> list:
    """Lista de textos; vacía si nada relevante baja o si el mes aún no ha terminado."""
    now = datetime.now()
    if (year, month) >= (now.year, now.month):
        return []
    before = MESES[prev_month(month, year)[0]]
    m, mp = (ga4 or {}).get("metrics") or {}, (ga4_prev or {}).get("metrics") or {}
    s, sp = (sc or {}).get("summary") or {}, (sc_prev or {}).get("summary") or {}
    months = ((insights or {}).get("kw_tracking") or {}).get("months") or []
    k, kp = (months[-1], months[-2]) if len(months) >= 2 else ({}, {})

    out = []
    # (etiqueta, ahora, antes, mínimo del mes anterior para que el % signifique algo)
    for label, cur, prev, floor in (
            ("Usuarios", m.get("total_users"), mp.get("total_users"), 30),
            ("Sesiones", m.get("sessions"), mp.get("sessions"), 30),
            ("Clics desde Google", s.get("clicks"), sp.get("clicks"), 20),
            ("Impresiones en Google", s.get("impressions"), sp.get("impressions"), 100),
            ("Búsquedas en primera página", k.get("top10_count"), kp.get("top10_count"), 10)):
        if cur is None or not prev or prev < floor:
            continue
        ch = (cur - prev) / prev * 100
        if ch <= -MIN_DROP:
            out.append(f"{label}: {fmt_int(cur)} frente a {fmt_int(prev)} en {before} ({fmt_pct(ch, 0, sign=True)})")
    pos, pos_prev = s.get("position"), sp.get("position")
    if pos and pos_prev and pos - pos_prev >= 1:
        out.append(f"Posición media en Google: empeora de {fmt_dec(pos_prev)} a {fmt_dec(pos)}")
    decay = (insights or {}).get("decay") or {}
    pages = decay.get("pages") or []
    if pages:
        p = pages[0]
        n = "1 página pierde" if len(pages) == 1 else f"{len(pages)} páginas pierden"
        out.append(f"{n} clics ({decay.get('window', 'últimos 3 meses')}); la que más, {p['page']}: "
                   f"de {fmt_int(p['clicks_before'])} a {fmt_int(p['clicks_now'])}")
    return out
