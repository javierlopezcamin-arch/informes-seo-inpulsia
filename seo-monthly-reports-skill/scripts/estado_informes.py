#!/usr/bin/env python3
"""
estado_informes.py — En qué punto está el informe de cada cliente cada mes.

Pendiente → Generado (solo, al haber un PPTX de ese mes) → Revisado → Enviado (a mano, en el panel).
Lo marcado a mano se guarda en datos/estado_informes.json: {"2026-12": {"INPULSIA": {"estado", "ts"}}}
"""
import json
import os
import threading
import time

from utils import MESES, write_json

ESTADOS = ["pendiente", "generado", "revisado", "enviado"]
PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "datos", "estado_informes.json")
_lock = threading.Lock()   # dos pestañas del panel viven en el mismo proceso


def _key(month: int, year: int) -> str:
    return f"{year}-{month:02d}"


def _load() -> dict:
    try:
        with open(PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except ValueError:   # dañado: se aparta en vez de pisarlo con uno vacío
        os.replace(PATH, PATH + ".dañado")
        return {}


def report_path(client: str, month: int, year: int, out_dir: str) -> str:
    return os.path.join(os.path.expanduser(out_dir), f"INFORME_SEO_{client.upper()}_{MESES[month].upper()}_{year}.pptx")


def estado(client: str, month: int, year: int, out_dir: str, data: dict | None = None) -> str:
    mark = (_load() if data is None else data).get(_key(month, year), {}).get(client) or {}
    marked = mark.get("estado") if mark.get("estado") in ESTADOS else None
    try:
        made = os.path.getmtime(report_path(client, month, year, out_dir))
    except OSError:
        made = 0
    if marked == "enviado":
        return marked
    # Un informe más nuevo que la marca está sin revisar
    if made and (not marked or made > mark.get("ts", 0)):
        return "generado"
    return marked or "pendiente"


def estados(clients: list, month: int, year: int, out_dir: str) -> dict:
    data = _load()
    return {c: estado(c, month, year, out_dir, data) for c in clients}


def marcar(client: str, month: int, year: int, nuevo: str) -> None:
    if nuevo not in ESTADOS:
        raise ValueError(nuevo)
    with _lock:
        data = _load()
        data.setdefault(_key(month, year), {})[client] = {"estado": nuevo, "ts": time.time()}
        write_json(PATH, data, ensure_ascii=False, indent=1)


def informe_generado(client: str, month: int, year: int) -> None:
    """Tras generarlo desde el panel: sigue «generado» aunque luego se mueva el archivo de carpeta."""
    if (_load().get(_key(month, year), {}).get(client) or {}).get("estado") != "enviado":
        marcar(client, month, year, "generado")
