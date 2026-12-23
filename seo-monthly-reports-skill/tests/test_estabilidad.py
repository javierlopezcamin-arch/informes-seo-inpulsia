"""Tests de fallos de red, extracciones a la vez y archivos que no se pueden romper."""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import check_tracking as ct  # noqa: E402
import extract_pagespeed as psi  # noqa: E402
import extract_rankmath as rm  # noqa: E402
import extract_wp_content as wpc  # noqa: E402
import generate_propuestas as gp  # noqa: E402
import utils  # noqa: E402
from tareas import Tareas  # noqa: E402


class Resp:
    def __init__(self, code, data=(), pages=2):
        self.status_code, self._data, self.headers = code, list(data), {"X-WP-TotalPages": str(pages)}

    def json(self):
        return self._data


def posts(n):
    return [{"title": {"rendered": f"P{i}"}, "link": f"https://x/{i}", "date": "2026-01-01"} for i in range(n)]


class TestTareas(unittest.TestCase):
    def test_el_registro_sale_en_el_orden_en_que_se_recoge(self):
        real, out = sys.stdout, io.StringIO()
        try:
            sys.stdout = out
            t = Tareas()
            t.lanzar("lenta", lambda: (time.sleep(0.1), print("lenta"))[0])
            t.lanzar("rapida", print, "rapida")
            print("inicio")
            t.recoger("lenta")
            t.recoger("rapida")
            t.recoger("rapida")   # recogerla otra vez no repite su registro
        finally:
            sys.stdout = real
        self.assertEqual(out.getvalue(), "inicio\nlenta\nrapida\n")

    def test_el_error_sale_al_recoger(self):
        with contextlib.redirect_stdout(io.StringIO()):
            t = Tareas()
            t.lanzar("mal", lambda: 1 / 0)
            self.assertRaises(ZeroDivisionError, t.recoger, "mal")


class TestWeb(unittest.TestCase):
    def read(self, *responses):
        with mock.patch.object(wpc.requests, "get", side_effect=responses), mock.patch.object(wpc.time, "sleep"), \
                mock.patch.object(wpc, "cache_read", return_value=None), \
                mock.patch.object(wpc, "cache_write") as cw, contextlib.redirect_stdout(io.StringIO()) as out:
            return wpc.extract_wp_content("https://x/"), cw.called, out.getvalue()

    def test_lista_incompleta_avisa_y_no_se_guarda(self):
        d, saved, out = self.read(Resp(200, posts(100)), Resp(503), Resp(503), Resp(200, posts(3), 1))
        self.assertEqual((len(d["posts"]), saved), (100, False))
        self.assertIn("⚠️", out)

    def test_un_fallo_suelto_se_reintenta(self):
        d, saved, _ = self.read(Resp(200, posts(100)), Resp(503), Resp(200, posts(33)), Resp(200, posts(3), 1))
        self.assertEqual((len(d["posts"]), saved), (133, True))

    def test_sin_leer_la_web_no_se_afirma_que_falte_nada(self):
        t = {"pages": {"https://x/": {"error": "HTTP 503"}}, "phone_links": 0}
        self.assertFalse(ct.was_read(t))
        self.assertEqual(gp._tracking_lines(t, []), [f"- {gp.NOT_READ}"])
        text = gp._conversion_section({"conversion_state": "sin_datos"}, t, [], {"conv_bidding": []})
        self.assertNotIn("Instalar la etiqueta", text)
        self.assertNotIn("Consent Mode", text)


class TestPageSpeed(unittest.TestCase):
    def fetch(self, *effects):
        with mock.patch.object(psi.urllib.request, "urlopen", side_effect=effects) as u, mock.patch.object(psi.time, "sleep"):
            try:
                return psi._fetch("https://x/", ("seo",), time.monotonic() + 60), u.call_count
            except psi.PageSpeedError as e:
                return e.code, u.call_count

    def error(self, code, msg):
        return urllib.error.HTTPError("u", code, "", {}, io.BytesIO(json.dumps({"error": {"message": msg}}).encode()))

    def test_reintenta_si_google_no_abre_la_web(self):
        ok = mock.MagicMock()
        ok.__enter__.return_value.read.return_value = b'{"lighthouseResult": {"categories": {}}}'
        self.assertEqual(self.fetch(self.error(400, "Lighthouse returned error: NO_FCP."), ok), ({"categories": {}}, 2))

    def test_no_insiste_con_una_clave_mala(self):
        self.assertEqual(self.fetch(self.error(400, "API key not valid.")), (400, 1))


class TestArchivos(unittest.TestCase):
    def test_rankmath_no_pierde_los_meses_si_el_archivo_esta_roto(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(rm, "_BASE", d), contextlib.redirect_stdout(io.StringIO()):
            with open(os.path.join(d, "x.json"), "w") as f:
                f.write('{"2026-10": {"site_score": 61}, "2026-1')
            self.assertEqual(rm.load_history("X"), {})
            rm._save_history("X", {"2026-12": {}})
            with open(os.path.join(d, "x.json.roto")) as f:
                self.assertIn("61", f.read())

    def test_puntuaciones_se_piden_una_vez(self):
        rm._SCORES.clear()
        with mock.patch.object(rm, "_run", return_value=[{"keyword": "a", "score": 90, "post_id": 1}]) as run:
            hilos = [threading.Thread(target=rm._scores, args=("X", "good")) for _ in range(4)]
            [h.start() for h in hilos]
            [h.join() for h in hilos]
        self.assertEqual(run.call_count, 1)

    def test_cache_a_la_vez_y_sin_permisos(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(utils, "_CACHE_DIR", d):
            hilos = [threading.Thread(target=utils.cache_write, args=("k", {"n": [i] * 5000})) for i in range(8)]
            [h.start() for h in hilos]
            [h.join() for h in hilos]
            self.assertEqual(len(utils.cache_read("k")["n"]), 5000)
            self.assertEqual(len(os.listdir(d)), 1)
            with mock.patch.object(utils.os, "replace", side_effect=OSError), contextlib.redirect_stdout(io.StringIO()):
                utils.cache_write("k", {})   # no lanza
            self.assertEqual(len(os.listdir(d)), 1)

    def test_limpieza_solo_borra_respuestas_caducadas(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(utils, "_CACHE_DIR", d):
            for k, v in (("vieja", {"a": 1}), ("nueva", {"a": 1}), ("wp_status_X", {"ok": True, "n": 3})):
                utils.cache_write(k, v)
            for f in ("logo-x.png", "ui_prefs.json"):
                with open(os.path.join(d, f), "w") as fh:
                    fh.write("{}")
            old = time.time() - 100 * 86400
            for f in os.listdir(d):
                if f != os.path.basename(utils._cache_path("nueva")):
                    os.utime(os.path.join(d, f), (old, old))
            self.assertEqual(utils.clean_cache(), 1)
            self.assertIsNone(utils.cache_read("vieja"))
            self.assertEqual(len(os.listdir(d)), 4)


if __name__ == "__main__":
    unittest.main()
