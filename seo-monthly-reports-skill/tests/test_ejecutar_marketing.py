#!/usr/bin/env python3
"""Marketing: controles sobre lo que propone Claude, solo lectura en Ads y pedidos hechos a mano intactos. Sin red."""
import copy
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_BASE, "scripts"))
import ejecutar_marketing as em  # noqa: E402
import propuestas_panel as pp  # noqa: E402

ADS = {"terminos": {"taxi barato": {"clics": 3, "coste": 4.5, "conv": 0.0}, "transfer palma": {"clics": 5, "coste": 6.0, "conv": 2.0},
                    "empleo taxi": {"clics": 1, "coste": 1.0, "conv": 0.0}, "curso marca x": {"clics": 1, "coste": 1.0, "conv": 0.0}},
       "keywords": ["transfer privado"], "negativas": [("empleo", "PHRASE")], "estado_conv": "ok", "moneda": "€", "acciones": [], "conv_por_accion": [],
       "mes": [{"name": "Búsqueda A", "type": "SEARCH", "conversions": 5.0}, {"name": "Búsqueda B", "type": "SEARCH", "conversions": 0.0}],
       "cuota": [{"campaign": "Búsqueda A", "lost_budget": 30.0}], "campanas": [],
       "grupos": [{"campana": "Búsqueda A", "nombre": "G", "landing": "https://x.es/", "titulares": ["Viejo"], "descripciones": [], "calidad": "GOOD",
                   "keywords": ["transfer privado"], "coste": 9.0, "clics": 9, "conv": 2.0}]}
OK = {"resumen": ["Gastó 11,50 € este mes.", "Dos.", "Tres."], "prioridades": [{"accion": "Hacer", "dato": "11,50 €", "impacto": "alto", "donde": "Web"}],
      "negativas": [{"termino": "barato", "concordancia": "frase", "motivo": "m", "confianza": "clara"}], "presupuesto": [], "keywords": [],
      "pedidos": [{"que": "Cambiar título", "donde": "https://x.es/a/", "dato": "11,50 €", "criterio": "c"}], "comprobar": ["c"], "avisos": []}
TIT = [f"Titular número {chr(97 + i)}" for i in range(15)]
RSA = {"anuncios": [{"grupo": 1, "enfoque": "e", "titulares": TIT, "descripciones": ["Uno", "Dos", "Tres", "Cuatro"]}]}
USO = {"segundos": 1, "tokens": 1}


class Controles(unittest.TestCase):
    def analizar(self, **cambios):
        return em.revisar_analisis({**copy.deepcopy(OK), **cambios}, ADS, {11.5}, "marca", "https://x.es", "https://x.es/a")

    def test_negativas(self):
        n = lambda t, c="frase": {"termino": t, "concordancia": c, "motivo": "m", "confianza": "clara"}
        fallos, ok = self.analizar(negativas=[n("transfer"), n("privado"), n("marca"), n("inventada"), n("empleo"), n("barato"), n("BARATO"), n("taxi barato", "exacta")])
        self.assertEqual([x["termino"] for x in ok["negativas"]], ["barato", "taxi barato"])   # «empleo» ya existe
        self.assertEqual((ok["negativas"][0]["clics"], ok["negativas"][0]["coste"]), (3, 4.5))
        txt = "\n".join(fallos)
        for x in ("han convertido: transfer palma", "keywords activas o la marca: transfer privado", "«marca»", "«inventada»"):
            self.assertIn(x, txt)
        self.assertEqual(len(fallos), 4)
        self.assertFalse(em.bloquea("taxi barato", "frase", "barato taxi"))
        self.assertFalse(em.bloquea("barat", "frase", "taxi barato"))

    def test_presupuesto(self):
        p = lambda c, a="subir": {"campana": c, "accion": a, "dato": "", "condicion": "en 30 días"}
        fallos, ok = self.analizar(presupuesto=[p("Búsqueda A"), p("Búsqueda B"), p("Búsqueda B", "mantener"), p("Otra")])
        self.assertEqual([(x["campana"], x["accion"]) for x in ok["presupuesto"]], [("Búsqueda A", "subir"), ("Búsqueda B", "mantener")])
        self.assertEqual(len(fallos), 2)

    def test_cifras_y_urls(self):
        self.assertEqual(em._num("1.234,56 € y 13.6% de 14.446"), {1234.56, 13.6, 14446.0, 14.446})
        fallos, ok = self.analizar(resumen=["Gastó 99,00 €."], pedidos=[{"que": "q", "donde": "https://otra.com/", "dato": "", "criterio": ""}])
        self.assertEqual((ok["resumen"], ok["pedidos"], len(fallos)), ([], [], 2))
        self.assertEqual(self.analizar()[0], [])

    def test_anuncios(self):
        g = {"texto": "Presupuesto gratuito. Más de 16 años.", "titulares": ["Odoo Partner"], "descripciones": []}
        malos = ["T" * 31, "¡Llama ya!", "Más de 20 años", "Líderes en Odoo", "Llama 612 345 678", TIT[0]]
        fallos, ok = em.revisar_anuncio({"grupo": 1, "titulares": TIT[:11] + malos + ["Free quote", "Partner de Odoo", "Más de 16 años", "T" * 30],
                                         "descripciones": ["D" * 90, "D" * 91, "a", "b", "c"]}, g)
        self.assertEqual(ok["titulares"], TIT[:11] + ["Free quote", "Partner de Odoo", "Más de 16 años", "T" * 30])
        self.assertEqual([len(x) for x in ok["descripciones"]], [90, 1, 1, 1])
        self.assertEqual(len(fallos), 7)


class Flujo(unittest.TestCase):
    def correr(self, d, rehacer=False, rsa=RSA):
        def ask(prompt, schema, system, web=False, timeout=0):
            self.pedidas += 1
            self.assertFalse(web)
            r = rsa if schema is em.ANUNCIOS_SCHEMA else OK
            if isinstance(r, Exception):
                raise r
            return copy.deepcopy(r), dict(USO)
        with mock.patch.object(pp, "DATOS", os.path.join(d, "datos")), mock.patch.object(pp, "get_output_dir", lambda: d), \
                mock.patch.object(em, "get_output_dir", lambda: d), mock.patch.object(em, "leer_ads", lambda *a: copy.deepcopy(ADS)), \
                mock.patch.object(em, "leer_landing", lambda u: ("Texto", u)), mock.patch.object(em, "ask", ask), mock.patch("builtins.print"):
            return em.ejecutar("X", 12, 2026, rehacer), pp.estado("X", 12, 2026, "marketing"), pp.desfasado("X", 12, 2026)

    def setUp(self):
        self.pedidas = 0
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        os.makedirs(os.path.join(self.d, "internos"))
        self.p = lambda n: os.path.join(self.d, "internos", f"{n}_X_12_2026.md")
        with open(self.p("PROPUESTAS_MARKETING"), "w") as f:
            f.write("Web: https://x.es\n\nGasto 11,50 € https://x.es/a/")

    def leer(self, n):
        with open(self.p(n)) as f:
            return f.read()

    def test_completo_y_no_repite(self):
        rc, s, viejo = self.correr(self.d)
        self.assertEqual((rc, s["estado"], viejo, self.pedidas), (0, "hecho", False, 2))
        self.assertIn('"barato"', self.leer("RESULTADO_MARKETING"))
        self.assertIn("**#1 · Cambiar título**", self.leer("PEDIDOS_WEB"))
        self.correr(self.d)
        self.assertEqual(self.pedidas, 2)   # ya hecho: no gasta
        with open(self.p("PROPUESTAS_MARKETING"), "a") as f:
            f.write(" más")
        self.assertTrue(self.correr(self.d)[2])
        self.correr(self.d, rehacer=True)
        self.assertEqual(self.pedidas, 4)

    def test_pedidos_a_mano_intactos(self):
        with open(self.p("PEDIDOS_WEB"), "w") as f:
            f.write("a mano")
        self.correr(self.d)
        self.assertEqual(self.leer("PEDIDOS_WEB"), "a mano")
        self.assertIn("no se han tocado", self.leer("RESULTADO_MARKETING"))

    def test_sin_anuncios_se_puede_reintentar(self):
        rc, s, _ = self.correr(self.d, rsa=RuntimeError("límite"))
        self.assertEqual((rc, s["estado"]), (1, ""))
        self.assertIn("No se han podido escribir los anuncios", self.leer("RESULTADO_MARKETING"))
        self.assertEqual(self.correr(self.d)[0], 0)

    def test_solo_lectura(self):
        with open(em.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertIsNone(re.search(r"mutate|MutateOperation|Operation\(|\.(create|update|remove)\(", src.replace("hashlib", "")))
        self.assertIsNone(re.search(r"web=True", src))


if __name__ == "__main__":
    unittest.main()
