#!/usr/bin/env python3
"""
Extractor de PageSpeed Insights — API gratuita (con API key opcional para mayor cuota).
"""

import json
import os
import threading
import time
import urllib.error
import urllib.request
import urllib.parse
from datetime import datetime
from utils import cache_read, cache_write

API = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


MAX_WAIT = 90   # segundos en total desde que se lanza; hay webs que Google no termina nunca de analizar
# Dos peticiones: si Rendimiento se atasca, SEO y Accesibilidad salen igualmente.
GROUPS = (("performance",), ("seo", "accessibility"))
METRICS = {"fcp": "first-contentful-paint", "lcp": "largest-contentful-paint",
           "cls": "cumulative-layout-shift", "tbt": "total-blocking-time"}


class PageSpeedError(RuntimeError):
    def __init__(self, code: int, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail


def _http_error(e: urllib.error.HTTPError) -> PageSpeedError:
    try:
        detail = json.loads(e.read())["error"]["message"]
    except Exception:
        detail = ""
    e.close()
    return PageSpeedError(e.code, detail)


def _fetch(url: str, categories: tuple, deadline: float) -> dict:
    """Respuesta de Lighthouse para esas categorías. Reintenta errores de Google solo si queda tiempo."""
    params = [("url", url), ("strategy", "mobile")] + [("category", c) for c in categories]
    api_key = os.getenv("GOOGLE_PAGESPEED_API_KEY", "").strip()
    if api_key:
        params.append(("key", api_key))
    req_url = f"{API}?{urllib.parse.urlencode(params)}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req_url, timeout=max(1, deadline - time.monotonic())) as resp:
                return json.loads(resp.read()).get("lighthouseResult", {})
        except urllib.error.HTTPError as http:
            e = _http_error(http)
            wait = 10 * (attempt + 1) if e.code == 429 else 5
            # «Lighthouse returned error»: Google no consiguió abrir la web esa vez; suele salir a la segunda
            again = e.code >= 500 or "Lighthouse returned error" in e.detail
            retry = attempt < 2 if e.code == 429 else (again and attempt < 1)
            if not retry or time.monotonic() + wait >= deadline:
                raise e from None
            time.sleep(wait)
    return {}


def start_pagespeed(url: str, max_wait: float = MAX_WAIT) -> dict:
    """Lanza el análisis en segundo plano; se recoge con finish_pagespeed()."""
    if url.startswith("sc-domain:"):   # propiedad de dominio de Search Console: PageSpeed necesita una URL
        url = "https://" + url[len("sc-domain:"):].strip("/")
    cache_key = f"pagespeed_{url.replace('/', '_').replace(':', '')}_{datetime.now().strftime('%Y_%m')}"
    job = {"url": url, "cache_key": cache_key, "deadline": time.monotonic() + max_wait,
           "parts": {}, "errors": {}, "threads": []}
    # Un resultado incompleto se reutiliza solo 24 h, para no esperar de nuevo al regenerar el informe
    job["cached"] = cache_read(cache_key) or cache_read(cache_key + "_parcial", ttl_hours=24)
    if job["cached"]:
        return job

    def _run(categories):
        try:
            job["parts"][categories] = _fetch(url, categories, job["deadline"])
        except Exception as e:
            job["errors"][categories] = e

    for categories in GROUPS:
        t = threading.Thread(target=_run, args=(categories,), daemon=True)   # daemon: no retiene el proceso
        t.start()
        job["threads"].append(t)
    return job


def wait_pagespeed(job: dict | None) -> None:
    """Espera a que Google termine de medir. Para no cargar la web del cliente mientras tanto y empeorar su nota."""
    for t in (job or {}).get("threads", ()):
        t.join(max(0, job["deadline"] - time.monotonic()))


def finish_pagespeed(job: dict) -> dict:
    """Espera como mucho hasta el límite. Las notas que Google no da quedan en None; {} si no hay ninguna."""
    if job["cached"]:
        print("  ✅ PageSpeed: datos en caché")
        return job["cached"]
    left = job["deadline"] - time.monotonic()
    if left > 0 and any(t.is_alive() for t in job["threads"]):
        print(f"  🔍 PageSpeed: esperando a Google para {job['url']} (máximo {left:.0f} s)...")
    for t in job["threads"]:
        t.join(max(0, job["deadline"] - time.monotonic()))

    cats, audits = {}, {}
    for categories in GROUPS:
        part = job["parts"].get(categories)
        if part is None:
            e = job["errors"].get(categories)
            code = getattr(e, "code", None)
            timed_out = e is None or "timed out" in str(e).lower()
            why = "Google no ha conseguido abrir la web" if "Lighthouse returned error" in str(e) else f"error HTTP {code}" if code else "Google no ha terminado a tiempo" if timed_out else str(e)
            print(f"  ⚠️  PageSpeed ({' y '.join(categories)}): {why}; el informe sigue sin ese dato")
            if code == 429 and not os.getenv("GOOGLE_PAGESPEED_API_KEY", "").strip():
                print("  💡 Consejo: añade GOOGLE_PAGESPEED_API_KEY en .env para mayor cuota (gratis en console.cloud.google.com)")
            continue
        cats.update(part.get("categories", {}))
        if "performance" in categories:
            audits = part.get("audits", {})

    result = {}
    for c in ("performance", "seo", "accessibility"):
        score = cats.get(c, {}).get("score")
        result[c] = None if score is None else round(score * 100)
    scores = [result[c] for c in ("performance", "seo", "accessibility")]
    if all(v is None for v in scores):
        return {}
    for k, audit in METRICS.items():
        result[k] = audits.get(audit, {}).get("displayValue", "—")

    cache_write(job["cache_key"] + ("_parcial" if None in scores else ""), result)
    print("  ✅ PageSpeed: " + ", ".join(
        f"{n}={'sin dato' if v is None else v}" for n, v in zip(("Performance", "SEO", "Accessibility"), scores)))
    return result


# ── CrUX: velocidad real de los usuarios (Chrome UX Report, gratis con la misma clave) ──
CRUX_API = "https://chromeuxreport.googleapis.com/v1/records:queryHistoryRecord"
# Umbrales «bueno» de Google para p75
CRUX_GOOD = {"largest_contentful_paint": 2500, "interaction_to_next_paint": 200, "cumulative_layout_shift": 0.1}


def extract_crux(url: str) -> dict:
    """p75 en móvil de LCP, INP y CLS: hace ~6 meses y ahora. {} si no hay clave, la API no
    está activada o la web tiene poco tráfico de Chrome (CrUX no publica datos)."""
    api_key = os.getenv("GOOGLE_PAGESPEED_API_KEY", "").strip()
    if not api_key:
        return {}
    origin = "://".join(urllib.parse.urlparse(url.replace("sc-domain:", "https://"))[:2])
    cache_key = f"crux_{origin.replace('/', '_').replace(':', '')}_{datetime.now().strftime('%Y_%m')}"
    cached = cache_read(cache_key)
    if cached is not None:
        return cached
    scheme, host = origin.split("://", 1)
    alt = f"{scheme}://{host[4:]}" if host.startswith("www.") else f"{scheme}://www.{host}"
    rec = None
    for o in (origin, alt):
        body = json.dumps({"origin": o, "formFactor": "PHONE", "metrics": list(CRUX_GOOD)}).encode()
        req = urllib.request.Request(f"{CRUX_API}?key={api_key}", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                rec = json.loads(resp.read()).get("record", {})
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:   # sin datos para este origen: se prueba la otra variante
                continue
            print(f"  ⚠️  CrUX: error HTTP {e.code} (¿API «Chrome UX Report» activada en Google Cloud?)")
            return {}
        except Exception as e:
            print(f"  ⚠️  CrUX: {e}")
            return {}
    if rec is None:   # ninguna variante tiene datos: se guarda para no repetir la consulta este mes
        cache_write(cache_key, {})
        return {}

    def _num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    periods = rec.get("collectionPeriods", [])
    out = {"metrics": {}}
    for m, good in CRUX_GOOD.items():
        p75 = [_num(v) for v in rec.get("metrics", {}).get(m, {}).get("percentilesTimeseries", {}).get("p75s", [])]
        vals = [v for v in p75 if v is not None]
        if len(vals) < 2:
            continue
        before = next((v for v in p75[-26:] if v is not None), vals[0])   # ~6 meses (periodos semanales)
        out["metrics"][m] = {"before": before, "now": vals[-1], "good": vals[-1] <= good}
    if periods:
        last = periods[-1].get("lastDate", {})
        out["last_date"] = f"{last.get('day', 1):02d}/{last.get('month', 1):02d}/{last.get('year', '')}"
    out = out if out["metrics"] else {}
    cache_write(cache_key, out)
    return out
