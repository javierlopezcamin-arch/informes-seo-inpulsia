"""Marca propia, posiciones, estado del mes y PDF. Sin red y sin tocar datos/ ni abrir Keynote.
    python3 tests/test_mejoras.py
"""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import analyze
import estado_informes as ei
import generate_pptx as gp
from utils import is_own_brand


class Marca(unittest.TestCase):
    def test_reconoce_la_marca(self):
        for q in ("inpulsia", "inpulsia santander", "impulsia"):
            self.assertTrue(is_own_brand(q, "INPULSIA", "https://inpulsia.es/"), q)

    def test_no_confunde_busquedas_normales(self):
        for q, c, s in (("agencia seo santander", "INPULSIA", "https://inpulsia.es/"),
                        ("como aplicar pintura", "APLIMAR", ""), ("telas paredes", "TEJIDOS_PAREDES", ""),
                        ("logopeda santander", "LOGOPEDA_SANTANDER", "")):
            self.assertFalse(is_own_brand(q, c, s), q)

    def _recs(self, recs):
        a = analyze.SEOAnalyzer.__new__(analyze.SEOAnalyzer)
        a.insights = {"marca": {"client": "INPULSIA", "site": "https://inpulsia.es/"}}
        return a._drop_brand_recs(recs)

    def test_recomendaciones_sin_marca(self):
        self.assertEqual(self._recs(["Mejorar 'agencia seo'.", "Explorar 'inpulsia'.", "Bajar el rebote."]),
                         ["Mejorar 'agencia seo'.", "Bajar el rebote."])

    def test_no_deja_la_diapositiva_vacia(self):
        self.assertEqual(len(self._recs(["Explorar 'inpulsia'.", "Bajar el rebote."])), 2)


class Posiciones(unittest.TestCase):
    def fix(self, text):
        a = analyze.SEOAnalyzer.__new__(analyze.SEOAnalyzer)
        a.analyze_keyword_movements = lambda: {"gained": [{"query": "agencia branding", "delta": 31.3}]}
        return a._fix_positions({"achievements": [text]})["achievements"][0]

    def test_corrige_solo_la_cifra_de_esa_keyword(self):
        out = self.fix("Crecimiento del 31,3 % en la keyword 'agencia branding'.")
        self.assertIn("31,3 posiciones", out)
        self.assertNotIn("%", out)

    def test_no_toca_porcentajes_de_verdad(self):
        t = "Los usuarios crecen un 31,3 % este mes."
        self.assertEqual(self.fix(t), t)


class Estado(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(ei, "PATH", os.path.join(self.tmp.name, "datos", "estado.json"))
        p.start()
        self.addCleanup(p.stop)

    def est(self, month=12):
        return ei.estado("ACME", month, 2026, self.tmp.name)

    def informe(self, desfase=0):
        path = ei.report_path("ACME", 12, 2026, self.tmp.name)
        open(path, "w").close()
        os.utime(path, (time.time() + desfase,) * 2)

    def test_pendiente_y_generado_solo_con_el_archivo(self):
        self.assertEqual(self.est(), "pendiente")
        self.informe()
        self.assertEqual((self.est(), self.est(11)), ("generado", "pendiente"))

    def test_regenerar_uno_revisado_pide_revisarlo_otra_vez(self):
        self.informe(-60)
        ei.marcar("ACME", 12, 2026, "revisado")
        self.assertEqual(self.est(), "revisado")
        self.informe(60)
        self.assertEqual(self.est(), "generado")

    def test_enviado_se_mantiene(self):
        ei.marcar("ACME", 12, 2026, "enviado")
        self.informe(60)
        ei.informe_generado("ACME", 12, 2026)
        self.assertEqual(self.est(), "enviado")

    def test_generado_sigue_aunque_se_mueva_el_archivo(self):
        ei.informe_generado("ACME", 12, 2026)
        self.assertEqual(self.est(), "generado")

    def test_archivo_dañado_no_rompe_ni_se_pierde(self):
        os.makedirs(os.path.dirname(ei.PATH))
        with open(ei.PATH, "w") as f:
            f.write("{roto")
        self.assertEqual(self.est(), "pendiente")
        self.assertTrue(os.path.exists(ei.PATH + ".dañado"))


class Pdf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pptx = os.path.join(self.tmp.name, "a.pptx")
        self.pdf = os.path.join(self.tmp.name, "a.pdf")
        open(self.pptx, "w").close()

    def convert(self, keynote, soffice, **patches):
        out = io.StringIO()
        with mock.patch.object(gp.os.path, "isdir", return_value=keynote), \
             mock.patch("shutil.which", return_value=soffice), \
             (mock.patch.multiple(gp, **patches) if patches else contextlib.nullcontext()), contextlib.redirect_stdout(out):
            return gp.convert_to_pdf(self.pptx), out.getvalue()

    def test_sin_programas_solo_pptx(self):
        self.assertIsNone(self.convert(False, None)[0])

    def test_prefiere_keynote_y_si_no_libreoffice(self):
        k, l = mock.Mock(), mock.Mock()
        self.assertEqual(self.convert(True, "/x/soffice", _pdf_with_keynote=k, _pdf_with_libreoffice=l)[0], self.pdf)
        self.convert(False, "/x/soffice", _pdf_with_keynote=k, _pdf_with_libreoffice=l)
        self.assertEqual((k.call_count, l.call_count), (1, 1))

    def test_un_fallo_no_rompe_ni_deja_el_pdf_viejo(self):
        for err in (RuntimeError("Keynote no responde"), subprocess.TimeoutExpired("x", 1), OSError("x")):
            open(self.pdf, "w").close()
            res, out = self.convert(True, None, _pdf_with_keynote=mock.Mock(side_effect=err))
            self.assertIsNone(res)
            self.assertFalse(os.path.exists(self.pdf))
            self.assertIn("⚠️", out)


if __name__ == "__main__":
    unittest.main()
