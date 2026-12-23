#!/usr/bin/env python3
"""
Puente entre el panel y ejecutar_web.py / ejecutar_marketing.py: los lanza como procesos independientes y lee cómo van.

No dependen del panel ni del informe: siguen aunque se recargue o se cierre la página.
"""

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time

from utils import get_output_dir

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = {k: os.path.join(_BASE, "scripts", f"ejecutar_{k}.py") for k in ("web", "marketing")}
DATOS = os.path.join(_BASE, "datos", "propuestas_web")
ICONOS = ("🔌", "🧭", "✍️", "♻️", "📝", "⏳")
FIN = "— Fin: "


def ruta(client: str, month: int, year: int, ext: str, tipo: str = "web") -> str:
    pre = "" if tipo == "web" else f"{tipo}__"
    return os.path.join(DATOS, f"{pre}{client.lower()}_{year}-{month:02d}.{ext}")


def bloquear(path: str, espera: float = 0):
    """Cerrojo entre procesos (se suelta solo si el proceso muere). None si lo tiene otro."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f = open(path, "a")
    limite = time.monotonic() + espera
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if time.monotonic() >= limite:
                f.close()
                return None
            time.sleep(0.1)


def propuesta(client: str, month: int, year: int, tipo: str = "web") -> str:
    """Ruta del archivo PROPUESTAS_WEB o PROPUESTAS_MARKETING de ese mes, o '' si no se ha generado."""
    p = os.path.join(get_output_dir(), "internos", f"PROPUESTAS_{tipo.upper()}_{client.upper()}_{month:02d}_{year}.md")
    return p if os.path.exists(p) else ""


def estado(client: str, month: int, year: int, tipo: str = "web") -> dict:
    """{'estado': ''|'en_marcha'|'hecho'|'error', 'paso', 'avisos', 'posts', 'datos'}"""
    try:
        with open(ruta(client, month, year, "json", tipo), encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, ValueError):
        datos = {}
    posts = datos.get("posts", [])
    out = {"estado": "", "paso": "", "avisos": [], "posts": posts, "datos": datos}
    log = ruta(client, month, year, "log", tipo)
    if not os.path.exists(log):
        out["estado"] = "hecho" if datos.get("analisis") or (posts and all(p.get("wp") for p in posts)) else ""
        return out
    with open(log, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    out["paso"] = next((re.sub(r"^\W+", "", l).rstrip(". ") for l in reversed(lines) if l.startswith(ICONOS)), "Empezando")
    out["avisos"] = [l.strip().lstrip("⚠️❌ ") for l in lines if l.strip().startswith(("⚠️", "❌"))]
    fin = next((l[len(FIN):] for l in reversed(lines) if l.startswith(FIN)), None)
    if fin is not None:
        out["estado"] = "hecho" if fin == "0" else "error"
        return out
    libre = bloquear(ruta(client, month, year, "lock", tipo))
    if libre:
        libre.close()
    if libre is None or time.time() - os.path.getmtime(log) < 10:   # recién lanzado: aún no tiene el cerrojo
        out["estado"] = "en_marcha"
    else:
        out["estado"] = "error"
        out["avisos"].append("El proceso se interrumpió; puedes reintentarlo sin duplicar nada.")
    return out


def desfasado(client: str, month: int, year: int) -> bool:
    """El informe se ha regenerado con otros datos después de hacer Marketing."""
    sha, p = estado(client, month, year, "marketing")["datos"].get("fuente_sha"), propuesta(client, month, year, "marketing")
    if not sha or not p:
        return False
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest() != sha


def lanzar(client: str, month: int, year: int, tipo: str = "web", *extra) -> bool:
    """Lanza el trabajo en segundo plano. False si ya está en marcha."""
    if estado(client, month, year, tipo)["estado"] == "en_marcha":
        return False
    os.makedirs(DATOS, exist_ok=True)
    with open(ruta(client, month, year, "log", tipo), "w", encoding="utf-8") as log:
        subprocess.Popen([sys.executable, "-u", SCRIPTS[tipo], "--client", client, "--month", str(month), "--year", str(year), *extra],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, cwd=_BASE, start_new_session=True)
    return True


# ── Lado del programa que se lanza ──────────────────────────────
def correr(client: str, month: int, year: int, tipo: str, trabajo) -> int:
    """Ejecuta trabajo() con cerrojo por cliente y mes, y de uno en uno: varios a la vez agotarían antes el plan de Claude."""
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_BASE, ".env"))
    propio = bloquear(ruta(client, month, year, "lock", tipo), espera=2)
    if not propio:
        print("❌ Este cliente y mes ya se está ejecutando")
        return 1
    # Marketing lee lo que ha hecho Diseño web: si está en marcha, va detrás
    if tipo == "marketing" and estado(client, month, year)["estado"] == "en_marcha":
        print("⏳ En cola, esperando a los posts de este cliente...", flush=True)
        limite = time.monotonic() + 6 * 3600
        while estado(client, month, year)["estado"] == "en_marcha" and time.monotonic() < limite:
            time.sleep(2)
    cola = os.path.join(DATOS, "cola.lock")
    turno = bloquear(cola)
    if not turno:
        print("⏳ En cola, esperando a que termine otro trabajo...", flush=True)
        turno = bloquear(cola, espera=6 * 3600)
        if not turno:
            print("❌ El trabajo anterior no ha terminado; reintenta más tarde")
            return 1
    try:
        return trabajo()
    except FileNotFoundError as e:
        print(f"❌ No existe el archivo de propuestas: {e.filename}")
    except RuntimeError as e:   # incluye los errores de Claude
        print(f"❌ {e}")
    except Exception as e:
        print(f"❌ {type(e).__name__}: {e}")
    return 1


def terminar(main):
    """Deja en el registro la marca de fin que lee el panel, pase lo que pase."""
    rc = 1
    try:
        rc = main()
    finally:
        print(f"{FIN}{rc}", flush=True)
    sys.exit(rc)
