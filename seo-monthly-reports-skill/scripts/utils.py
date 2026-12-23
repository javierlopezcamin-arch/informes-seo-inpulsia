#!/usr/bin/env python3
import os, re, json, hashlib, threading, time, unicodedata
from datetime import datetime

MESES = {
    1: 'enero', 2: 'febrero', 3: 'marzo', 4: 'abril',
    5: 'mayo', 6: 'junio', 7: 'julio', 8: 'agosto',
    9: 'septiembre', 10: 'octubre', 11: 'noviembre', 12: 'diciembre'
}

_CACHE_DIR = os.path.expanduser("~/.cache/seo-reports")
_TTL_HOURS = 24
_TTL_CLOSED_MONTH_HOURS = 24 * 30


_ENV_BACKUPS = 10


def write_env(path: str, content: str) -> None:
    """Reescribe el .env de forma segura: copia de la versión actual en
    ~/.cache/seo-reports/env_backups (se guardan las últimas 10) y escritura atómica,
    para que un fallo a mitad no deje el archivo cortado."""
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            old = f.read()
        if content.count("\n") < old.count("\n") * 0.5:
            raise ValueError("El .env nuevo perdería más de la mitad de sus líneas: no se guarda")
        if old != content:
            bdir = os.path.join(_CACHE_DIR, "env_backups")
            os.makedirs(bdir, exist_ok=True)
            bpath = os.path.join(bdir, f"env_{datetime.now():%Y%m%d_%H%M%S_%f}.bak")
            fd = os.open(bpath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(old)
            for old_b in sorted(os.listdir(bdir))[:-_ENV_BACKUPS]:
                os.remove(os.path.join(bdir, old_b))
    tmp = f"{path}.tmp"
    # Solo el usuario puede leerlo: lleva claves y contraseñas de WordPress
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


_NAME_LOWER = {"de", "del", "la", "las", "el", "los", "y", "e", "en"}


# Palabras corrientes en nombres de negocio: por sí solas no identifican a la marca
_BRAND_COMMON = set("""piscinas piscines piscina clinica clnica dental dentista psicologa psiclga psicloga psicologia
psicologo especialista asesor asesoria grupo procuradores tattoo studio estudio fotografia lotera loteria food fuego
tejidos abogados consultoria arquitectura inmobiliaria santander madrid barcelona cantabria logopeda jardines transfer
projects cars store music marketing oral web shop tienda revestimientos the and""".split())
# Apellidos que también son producto («telas paredes»): solo cuentan con el nombre completo
_BRAND_AMBIGUOUS = {"paredes"}


def _plain(s: str) -> list:
    """Palabras de un texto en minúsculas y sin tildes."""
    s = "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", s)


def is_own_brand(query: str, client: str, site: str = "") -> bool:
    """True si la búsqueda es el nombre del propio negocio («inpulsia», «impulsia», «inpulsia opiniones»).
    Prudente: un nombre hecho solo de palabras corrientes («Logopeda Santander») no cuenta como marca,
    porque también es la búsqueda que ese negocio quiere ganar."""
    from difflib import SequenceMatcher
    name, words = _plain((client or "").replace("_", " ")), _plain(query)
    own = [w for w in name if w not in _BRAND_COMMON and w not in _BRAND_AMBIGUOUS and len(w) >= 3]
    if not words or not (own or _BRAND_AMBIGUOUS & set(name)):
        return False
    host = re.sub(r"^(https?://|sc-domain:)?(www\.)?", "", (site or "").lower()).split("/")[0]
    q = "".join(words)
    for b in {"".join(name), "".join(_plain(host.rsplit(".", 1)[0]))}:
        if len(b) >= 4 and (q == b or len(b) >= 6 and b in q):
            return True
        # Erratas solo si es toda la búsqueda: «como aplicar pintura» no es «Aplimar»
        if len(b) >= 6 and len(words) <= 2 and own and SequenceMatcher(None, q, b).ratio() >= 0.85:
            return True
    if len(own) == 1:   # una sola palabra propia: basta con que aparezca
        return len(own[0]) >= 5 and own[0] in words
    return bool(own) and all(w in words for w in own)


def display_name(key: str) -> str:
    """Nombre legible de un cliente a partir de su clave interna (NOMBRE_CLIENTE del .env):
    '10DECO' → '10DECO' · 'ANA_ISABEL_BONITO_PSICLOGA' → 'Ana Isabel Bonito Psicloga'.
    Las palabras con cifras se dejan en mayúsculas; los artículos y preposiciones, en minúscula."""
    words = [w for w in key.replace("-", "_").split("_") if w]
    out = []
    for i, w in enumerate(words):
        if any(ch.isdigit() for ch in w):
            out.append(w.upper())
        elif i and w.lower() in _NAME_LOWER:
            out.append(w.lower())
        else:
            out.append(w.capitalize())
    return " ".join(out) or key


def prev_month(month: int, year: int) -> tuple[int, int]:
    """Devuelve (mes, año) del mes anterior."""
    return (12, year - 1) if month == 1 else (month - 1, year)


def month_ttl_hours(month: int, year: int) -> float:
    """TTL de caché para un mes: los meses cerrados (con margen de 3 días para que
    Google consolide datos) ya no cambian, así que se cachean mucho más tiempo.
    Nunca más que el tiempo que lleva cerrado: lo guardado antes del cierre era parcial."""
    from datetime import timedelta
    nm, ny = (1, year + 1) if month == 12 else (month + 1, year)
    closed_at = datetime(ny, nm, 1) + timedelta(days=3)
    since_close = (datetime.now() - closed_at).total_seconds() / 3600
    return min(_TTL_CLOSED_MONTH_HOURS, max(since_close, 0.01)) if since_close >= 0 else _TTL_HOURS


# ── Números en formato español: punto de miles, coma decimal ──
NBSP = " "   # entre la cifra y el % para que no se separen al partir línea


def fmt_int(v) -> str:
    """Entero con punto de miles: 1330 → '1.330'."""
    return f"{round(v or 0):,}".replace(",", ".")


def fmt_dec(v, nd: int = 1, sign: bool = False) -> str:
    """Decimal con coma y punto de miles: 1.45 → '1,45' · 12345.6 → '12.345,6'.
    sign=True añade '+' a los positivos ('+0,7')."""
    s = f"{(v or 0):{'+' if sign else ''},.{nd}f}"
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def fmt_pct(v, nd: int = 1, sign: bool = False) -> str:
    """Porcentaje: 1.45 → '1,45 %' (espacio irrompible antes del %)."""
    return f"{fmt_dec(v, nd, sign)}{NBSP}%"


def fmt_text_num(text) -> str:
    """Texto con cifras en formato inglés de una API ('4.7 s', '1,230 ms') → '4,7 s', '1.230 ms'."""
    return str(text).replace(",", "\x00").replace(".", ",").replace("\x00", ".")


_NUM_EN_THOUSANDS = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?(?![\d,]|\.\d)")
_NUM_EN_DECIMAL = re.compile(r"(?<![\d.,])\d+\.\d{1,2}(?![\d.,]*\d)")
_NUM_PCT = re.compile(r"(\d)\s?%")


def fix_ai_numbers(text: str) -> str:
    """Cifras de un texto de IA en formato español aunque la IA use el inglés:
    '1,330 usuarios' → '1.330' · 'CTR 61.7%' → '61,7 %' · 'posición 9.6' → '9,6'.
    '1.330' con tres decimales se deja tal cual (ya es un millar en español)."""
    if not isinstance(text, str):
        return text
    text = _NUM_EN_THOUSANDS.sub(lambda m: fmt_text_num(m.group(0)), text)
    text = _NUM_EN_DECIMAL.sub(lambda m: m.group(0).replace(".", ","), text)
    return _NUM_PCT.sub(lambda m: f"{m.group(1)}{NBSP}%", text)


def fmt_num(v) -> str:
    """Cifra de un eje o etiqueta: entera con punto de miles, o con un decimal si lo tiene."""
    return fmt_int(v) if float(v).is_integer() else fmt_dec(v, 1)


def pct_delta(current: float, previous: float) -> str:
    """Formatea la variación vs mes anterior: '▲ +12 %' / '▼ -5 %' / '—'."""
    if not previous:
        return "—"
    diff = (current - previous) / previous * 100
    if abs(diff) < 0.5:
        return f"≈ 0{NBSP}%"
    arrow = "▲" if diff > 0 else "▼"
    return f"{arrow} {fmt_pct(diff, 0, sign=True)}"


def abs_delta(current: float, previous: float, nd: int = 1, unit: str = "") -> str:
    """Variación absoluta vs mes anterior, para tasas y posiciones: '▼ -3,2 pp' / '▲ +1,5 pos.'."""
    if not previous:
        return "—"
    diff = current - previous
    if abs(diff) < 0.5 * 10 ** -nd:
        return f"≈ 0{unit}"
    arrow = "▲" if diff > 0 else "▼"
    return f"{arrow} {fmt_dec(diff, nd, sign=True)}{unit}"


def get_output_dir() -> str:
    path = os.path.expanduser(os.getenv("OUTPUT_DIR", "~/Desktop"))
    os.makedirs(path, exist_ok=True)
    return path


def write_json(path: str, data, mode: int | None = None, **kw) -> None:
    """Escribe el JSON entero o nada: ni un corte a mitad ni dos procesos a la vez dejan el archivo roto."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode or 0o644), "w", encoding="utf-8") as f:
            json.dump(data, f, **kw)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _cache_path(key: str) -> str:
    safe = hashlib.md5(key.encode()).hexdigest()
    os.makedirs(_CACHE_DIR, exist_ok=True)
    return os.path.join(_CACHE_DIR, f"{safe}.json")


def cache_read(key: str, ttl_hours: int | None = None) -> dict | None:
    path = _cache_path(key)
    if not os.path.exists(path):
        return None
    age_h = (datetime.now().timestamp() - os.path.getmtime(path)) / 3600
    if age_h > (ttl_hours or _TTL_HOURS):
        return None
    try:
        with open(path, "r") as f:
            return json.load(f)
    except (ValueError, OSError):
        # Fichero corrupto (p. ej. proceso interrumpido a mitad de escritura)
        try:
            os.remove(path)
        except OSError:
            pass
        return None


def cache_write(key: str, data: dict) -> None:
    """Guarda en caché. Si no se puede (disco lleno, permisos), los datos ya leídos siguen valiendo."""
    try:
        write_json(_cache_path(key), data)
    except OSError as e:
        print(f"  ⚠️  Caché: no se ha podido guardar ({type(e).__name__}); el informe sigue")


_CACHE_MAX_DAYS = 75   # ninguna respuesta guardada se reutiliza más allá de 60 días


def clean_cache() -> int:
    """Borra las respuestas de APIs caducadas, que el programa ya no volvería a leer. Devuelve cuántas.
    No toca logos, copias del .env, preferencias ni el resultado de las pruebas de WordPress."""
    old, n = time.time() - _CACHE_MAX_DAYS * 86400, 0
    try:
        names = [f for f in os.listdir(_CACHE_DIR) if re.fullmatch(r"[0-9a-f]{32}\.json", f)]
    except OSError:
        return 0
    for f in names:
        path = os.path.join(_CACHE_DIR, f)
        try:
            if os.path.getmtime(path) >= old:
                continue
            with open(path) as fh:
                data = json.load(fh)
            if isinstance(data, dict) and set(data) == {"ok", "n"}:   # wp_status_<cliente>: dura un año
                continue
            os.remove(path)
            n += 1
        except (OSError, ValueError):   # otro informe la está usando o ya la ha borrado
            continue
    return n


# ── Uso de la API de Gemini (free tier: 20 req/día) ──────────
GEMINI_DAILY_LIMIT = 20
_GEMINI_USAGE = os.path.join(_CACHE_DIR, "gemini_usage.json")


def gemini_usage() -> int:
    """Llamadas a Gemini realizadas hoy (resetea al cambiar de día)."""
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        with open(_GEMINI_USAGE, "r") as f:
            data = json.load(f)
        return data.get("count", 0) if data.get("date") == today else 0
    except Exception:
        return 0


def _gemini_write(count: int):
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        write_json(_GEMINI_USAGE, {"date": today, "count": count})
    except OSError:
        pass


def _gemini_locked(new_count) -> int:
    """Cambia el contador con bloqueo de archivo: en una tanda en paralelo varios informes suman a la vez."""
    import fcntl
    os.makedirs(_CACHE_DIR, exist_ok=True)
    with open(_GEMINI_USAGE + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        count = new_count(gemini_usage())
        _gemini_write(count)
    return count


def gemini_bump() -> int:
    """Suma una llamada al contador diario y devuelve el total de hoy."""
    return _gemini_locked(lambda n: n + 1)


def gemini_mark_exhausted():
    """Marca la cuota como agotada hoy (al recibir un 429 de Google)."""
    _gemini_locked(lambda n: max(n, GEMINI_DAILY_LIMIT))
