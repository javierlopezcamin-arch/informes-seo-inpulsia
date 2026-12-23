"""Tests de caché, .env, entorno y textos del informe. Ejecutar:  python3 -m unittest discover -s tests"""
import ast
import os
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime as real_dt
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import access_check as ac  # noqa: E402
import caidas  # noqa: E402
import etiquetas as et  # noqa: E402
import extract_ga4  # noqa: E402
import extract_pagespeed as psi  # noqa: E402
import utils  # noqa: E402
from analyze import SEOAnalyzer  # noqa: E402


def app_function(name, **scope):
    """Una función de app.py sin arrancar Streamlit."""
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        node = next(n for n in ast.parse(f.read()).body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module([node], []), "app.py", "exec"), scope)
    return scope[name]


class Cache(unittest.TestCase):
    def ttl(self, now, month=11, year=2026):
        with mock.patch.object(utils, "datetime", wraps=real_dt) as d:
            d.now.return_value = now
            return utils.month_ttl_hours(month, year)

    def test_datos_parciales_no_sobreviven_al_cierre(self):
        # Guardado el 30 de noviembre, leído el 4 de diciembre a las 12:00 (cierre: día 4 a las 00:00)
        self.assertLess(self.ttl(real_dt(2026, 12, 4, 12)), 4 * 24)

    def test_mes_abierto_y_mes_antiguo(self):
        self.assertEqual(self.ttl(real_dt(2026, 11, 20)), 24)
        self.assertEqual(self.ttl(real_dt(2027, 6, 1)), 24 * 30)


class Env(unittest.TestCase):
    def test_borrar_cliente_no_toca_a_otro_con_nombre_parecido(self):
        with tempfile.TemporaryDirectory() as d:
            env = os.path.join(d, ".env")
            other = "# --- Cliente: ANA_ISABEL ---\nGA4_PROPERTY_ID_ANA_ISABEL=2\nSEARCH_CONSOLE_URL_ANA_ISABEL=https://b\n"
            rest = "OTRA=1\n" * 6
            with open(env, "w") as f:
                f.write(rest + "# --- Cliente: ANA ---\nGA4_PROPERTY_ID_ANA=1\nKEYWORDS_OBJETIVO_ANA=x\n" + other)
            with mock.patch.object(utils, "_CACHE_DIR", d):
                app_function("delete_client", re=re, ENV_PATH=env, write_env=utils.write_env)("ANA")
            with open(env) as f:
                self.assertEqual(f.read(), rest + other)
            self.assertEqual(os.stat(env).st_mode & 0o777, 0o600)

    def test_marca_borrada_del_env_sale_del_entorno(self):
        with tempfile.TemporaryDirectory() as d:
            env = os.path.join(d, ".env")
            with open(env, "w") as f:
                f.write("GA4_PROPERTY_ID_X=1\n")
            with mock.patch.object(ac, "ENV_PATH", env), \
                    mock.patch.dict(os.environ, {"ADS_EN_INFORME_X": "true", "GOOGLE_ADS_LOGIN_CUSTOMER_ID": "9"}):
                ac.load_env()
                self.assertNotIn("ADS_EN_INFORME_X", os.environ)
                self.assertEqual(os.environ["GOOGLE_ADS_LOGIN_CUSTOMER_ID"], "9")
                self.assertEqual(os.environ["GA4_PROPERTY_ID_X"], "1")


class Textos(unittest.TestCase):
    def traffic(self, now, before):
        return SEOAnalyzer({"month": 11, "metrics": {"avg_session_duration": now}}, {},
                           {"metrics": {"avg_session_duration": before}}).analyze_traffic()["narrative"]

    def test_duracion_solo_aumenta_si_aumenta(self):
        self.assertIn("aumenta", self.traffic(120, 90))
        self.assertNotIn("aumenta", self.traffic(90, 120))
        self.assertNotIn("aumenta", self.traffic(90, 0))

    def test_keyword_ya_vista_no_es_nueva(self):
        k = lambda q: {"query": q, "position": 8, "clicks": 1, "impressions": 20}
        an = SEOAnalyzer({}, {"top_keywords": [k("a"), k("vista"), k("nueva")]}, {}, {"top_keywords": [k("a")]},
                         insights={"kw_tracking": {"months": [{"pos_map": {"vista": 60}}, {}]}})
        self.assertEqual([n["query"] for n in an.analyze_keyword_movements()["new"]], ["nueva"])

    def test_porcentaje_sobre_el_total(self):
        d = extract_ga4._page_shares({"metrics": {"pageviews": 200}, "top_pages": [{"path": "/", "views": 50}]})
        self.assertEqual(d["top_pages"][0]["percentage"], 25.0)


class Caidas(unittest.TestCase):
    def drops(self, cur, prev, month=10, year=2025):
        return caidas.find_drops({"metrics": {"total_users": cur}}, {}, {"metrics": {"total_users": prev}}, {}, {}, month, year)

    def test_avisa_solo_de_bajadas_relevantes(self):
        self.assertEqual(len(self.drops(856, 1330)), 1)
        self.assertIn("856 frente a 1.330 en septiembre", self.drops(856, 1330)[0])
        self.assertEqual(self.drops(1300, 1330), [])   # -2 %
        self.assertEqual(self.drops(2, 8), [])         # muy poco volumen
        self.assertEqual(self.drops(1500, 1330), [])

    def test_mes_en_curso_no_avisa(self):
        now = real_dt.now()
        self.assertEqual(self.drops(10, 1000, now.month, now.year), [])

    def test_no_llegan_al_analisis_del_informe(self):
        with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertGreater(src.index("find_drops(real_ga4"), src.index("filepath = _gen("))


class Etiquetas(unittest.TestCase):
    def test_traduce_sin_tocar_los_datos(self):
        ga4 = {"traffic_channels": [{"channel": "Paid Search", "sessions": 5, "percentage": 100}],
               "devices": {"desktop": 3}}
        an = SEOAnalyzer(ga4, {})
        self.assertEqual(an.analyze_traffic_channels()["channels"][0]["channel"], "Anuncios en buscadores")
        self.assertEqual(an.analyze_devices()["devices"], {"ordenador": 3})
        self.assertEqual(ga4["traffic_channels"][0]["channel"], "Paid Search")   # propuestas filtra por este nombre

    def test_paises(self):
        self.assertEqual([et.country_es(c) for c in ("Spain", "United States", "Côte d’Ivoire", "Atlantis")],
                         ["España", "Estados Unidos", "Côte d’Ivoire", "Atlantis"])


class PageSpeed(unittest.TestCase):
    def _run(self, fetch, max_wait=0.3):
        saved = {}
        with mock.patch.object(psi, "_fetch", fetch), mock.patch.object(psi, "cache_read", return_value=None), \
                mock.patch.object(psi, "cache_write", saved.__setitem__), mock.patch("builtins.print"):
            t0 = time.monotonic()
            res = psi.finish_pagespeed(psi.start_pagespeed("sc-domain:x.es", max_wait))
            return res, saved, time.monotonic() - t0

    def test_rendimiento_atascado_no_bloquea(self):
        def fetch(url, cats, deadline):
            if "performance" in cats:
                time.sleep(2)
            return {"categories": {c: {"score": 0.96} for c in cats}}
        res, saved, secs = self._run(fetch)
        self.assertLess(secs, 1.5)
        self.assertEqual((res["performance"], res["seo"], res["lcp"]), (None, 96, "—"))
        self.assertTrue(all(k.endswith("_parcial") for k in saved))

    def test_completo_y_fallo_total(self):
        ok = lambda url, cats, deadline: {"categories": {c: {"score": 0.57} for c in cats}, "audits": {}}
        res, saved, _ = self._run(ok)
        self.assertEqual(res["performance"], 57)
        self.assertFalse(any(k.endswith("_parcial") for k in saved))
        res, saved, _ = self._run(mock.Mock(side_effect=OSError("sin red")))
        self.assertEqual((res, saved), ({}, {}))


if __name__ == "__main__":
    unittest.main()
