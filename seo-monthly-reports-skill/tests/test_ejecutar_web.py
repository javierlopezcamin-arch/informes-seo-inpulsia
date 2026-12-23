#!/usr/bin/env python3
"""Ejecución de propuestas web: nunca publica, no filtra claves y no duplica. Sin red."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_BASE, "scripts"))
import claude_local as cl  # noqa: E402
import ejecutar_web as ew  # noqa: E402
import propuestas_panel as pp  # noqa: E402
import wp_borradores as wb  # noqa: E402

MD = """Entrada con [enlace](/servicios/) y **negrita** & más.

## ¿Qué es A?

Texto.

## B

| x | y |
|---|---|
| 1 | 2 |

## C

1. uno
2. dos

![alt](idea)

## Preguntas frecuentes

### ¿Uno?

Sí, [aquí](https://x.es/a?b=1&c=2).

### ¿Dos?

No.

### ¿Tres?

Quizá.

> Llámanos
"""
POST = {"titulo": "A & B", "titulo_seo": "A: guía", "meta_description": "Meta A", "slug": "a-b", "keyword_principal": "a",
        "keywords_secundarias": ["b"], "categoria": "SEO", "etiquetas": ["Una", "Nueva"], "extracto": "Ex",
        "imagen_destacada_alt": "a", "contenido": MD}


class Bloques(unittest.TestCase):
    def test_bloques(self):
        b = wb.to_blocks(MD, "https://x.es")
        for name in set(re.findall(r"<!-- wp:([\w-]+)", b)):
            self.assertEqual(len(re.findall(rf"<!-- wp:{name}[ >]", b)), b.count(f"<!-- /wp:{name} -->"), name)
        self.assertIn('<a href="https://x.es/servicios/">enlace</a> y <strong>negrita</strong> &amp; más', b)
        self.assertIn('href="#que-es-a"', b)
        self.assertIn('id="que-es-a"', b)
        self.assertNotIn("idea", b)   # las imágenes van a mano
        self.assertEqual([q for q, _ in wb.faq_items(MD)], ["¿Uno?", "¿Dos?", "¿Tres?"])

    def test_html_escapado(self):
        self.assertNotIn("<script>", wb.to_blocks("<script>alert(1)</script>", "https://x.es"))


class FakeWP(wb.Borradores):
    def __init__(self):
        self.client, self.base, self._creados, self.posts = "X", "https://x.es", set(), []

    def _get(self, path, **p):
        if "categories" in path:
            return [{"id": 7, "name": "SEO", "count": 3}]
        if "tags" in path:
            return [{"id": 9, "name": "Una"}] if p["search"] == "Una" else []
        if re.search(r"/posts/\d+", path):
            b = self.posts[0][1]
            return {"status": "draft", "title": {"raw": "A &amp; B"}, "slug": b["slug"], "excerpt": {"raw": "Ex"},
                    "categories": b["categories"], "tags": b["tags"]}
        return []

    def _post(self, path, body):
        self.posts.append((path, body))
        return {"id": 5}


class Borrador(unittest.TestCase):
    def test_siempre_borrador_y_leido_de_vuelta(self):
        wp = FakeWP()
        ab = {"rank-math/get-post-seo-meta": {"title": "A: guía", "description": "otra", "focus_keyword": "a,b"},
              "rank-math/get-post-schema": {"schema_types": ["Article", "FAQPage"]}}
        with mock.patch.object(wb.rm, "_run", lambda c, n, i: ab[n]):
            r = wp.create(POST)
        self.assertEqual([p for p, _ in wp.posts], ["/wp/v2/posts", "/rankmath/v1/updateMeta", "/rankmath/v1/updateSchemas"])
        self.assertEqual(wp.posts[0][1]["status"], "draft")
        self.assertIn("Título", r["aplicado"])
        self.assertTrue(any(f.startswith("Meta descripción") for f in r["falta"]))   # no coincide: no se da por hecho
        self.assertTrue(any("Nueva" in f for f in r["falta"]))

    def test_no_toca_lo_que_no_ha_creado(self):
        wp = FakeWP()
        with self.assertRaises(RuntimeError):
            wp._seo(123, POST)
        self.assertEqual(wp.posts, [])

    def test_actualizar_solo_borrador_propio_sin_editar(self):
        def page(**k):
            return {"status": "draft", "title": {"raw": "A &amp; B"}, "slug": "a-b", "excerpt": {"raw": "Ex"}, "categories": [7],
                    "tags": [9], "content": {"raw": wb.to_blocks(MD, "https://x.es")}, **k}
        ab = {"rank-math/get-post-seo-meta": {"title": "A: guía", "description": "Meta A", "focus_keyword": "a,b"},
              "rank-math/get-post-schema": {"schema_types": ["Article", "FAQPage"]}}
        for p, ok in ((page(), True), (page(status="publish"), False), (page(content={"raw": "editado"}), False),
                      (page(title={"raw": "Otro"}), False)):
            wp = FakeWP()
            wp._get = lambda path, p=p, **k: p
            with mock.patch.object(wb.rm, "_run", lambda c, n, i: ab[n]):
                if ok:
                    self.assertEqual(wp.update(5, POST, {**POST, "contenido": MD + "\nMás."})["falta"], [])
                    self.assertNotIn("status", wp.posts[0][1])
                    schemas = [b["schemas"] for r, b in wp.posts if r.endswith("updateSchemas")]
                    self.assertEqual([list(s) for s in schemas], [["new-2"]])   # Article no se duplica
                else:
                    with self.assertRaises(RuntimeError):
                        wp.update(5, POST, POST)
                    self.assertEqual(wp.posts, [])

    def test_sin_codigo_para_publicar_ni_borrar(self):
        src = open(wb.__file__, encoding="utf-8").read()
        self.assertEqual(src.count("self._s.post("), 1)
        for bad in ("_s.delete", "_s.put", "_s.patch", '"status": "publish"', "publish-document"):
            self.assertNotIn(bad, src)


class Claude(unittest.TestCase):
    def test_sin_claves_en_el_entorno(self):
        seen = {}

        def run(cmd, **k):
            seen.update(k, cmd=cmd)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"structured_output": {"a": 1}, "duration_ms": 1000}), "")
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk", "WP_APP_PASSWORD_X": "p"}), \
                mock.patch.object(cl.subprocess, "run", run), mock.patch.object(cl, "_bin", lambda: "claude"):
            self.assertEqual(cl.ask("x", {}, "s")[0], {"a": 1})
        self.assertFalse({"ANTHROPIC_API_KEY", "WP_APP_PASSWORD_X"} & set(seen["env"]))
        self.assertEqual(seen["cmd"][seen["cmd"].index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", seen["cmd"])


class Flujo(unittest.TestCase):
    def test_repetir_no_duplica(self):
        creados = []

        class WP(FakeWP):
            def __init__(self, c):
                super().__init__()

            def check(self):
                pass

            def content(self):
                return []

            def create(self, post, on_created=None):
                creados.append(post["titulo"])
                return {"id": 1, "edit": "e", "preview": "p", "aplicado": [], "falta": []}
        item = {"plan": {"keyword_principal": "a", "cambia_tema": False, "motivo": "m"}, "post": {**POST, "avisos": []}, "wp": None, "word": None,
                "semaforo": {"global": "VERDE", "conteo": {"verde": 1, "naranja": 0, "rojo": 0}, "pendiente": []},
                "uso": {"segundos": 1, "tokens": 1}}
        plan = {"posts": [{"titulo": "A", "keyword_principal": "a", "cambia_tema": False, "motivo": "m"}]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ew, "ruta", lambda c, m, y, e: os.path.join(d, f"x.{e}")), \
                mock.patch.object(ew, "get_output_dir", lambda: d), mock.patch.object(wb, "Borradores", WP), \
                mock.patch.object(wb.rm, "focus_keywords", lambda c: []), \
                mock.patch.object(ew, "planificar", lambda *a: (plan, {})), \
                mock.patch.object(ew, "redactar", lambda *a: json.loads(json.dumps(item))), \
                mock.patch("word_post.create_word", lambda *a: {"path": "w"}), mock.patch("builtins.print"):
            os.makedirs(os.path.join(d, "internos"))
            src = os.path.join(d, "internos", "PROPUESTAS_WEB_X_12_2026.md")
            with open(src, "w") as f:
                f.write("Web: https://x.es · x\n````text\nbrief\n````\n")
            self.assertEqual((ew.ejecutar("X", 12, 2026, True), creados), (0, []))
            self.assertEqual(ew.ejecutar("X", 12, 2026), 0)
            self.assertEqual(ew.ejecutar("X", 12, 2026), 0)
            self.assertEqual(len(creados), 1)
            self.assertFalse(any(f.startswith("ENTREGA_WEB") for f in os.listdir(os.path.join(d, "internos"))))


class Panel(unittest.TestCase):
    def test_estados(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(pp, "DATOS", d):
            log = pp.ruta("X", 12, 2026, "log")

            def escribe(txt, viejo=True):
                with open(log, "w") as f:
                    f.write(txt)
                if viejo:
                    os.utime(log, (1, 1))
                return pp.estado("X", 12, 2026)
            self.assertEqual(pp.estado("X", 12, 2026)["estado"], "")
            self.assertEqual(escribe("", viejo=False)["estado"], "en_marcha")
            cerrojo = pp.bloquear(pp.ruta("X", 12, 2026, "lock"))
            s = escribe("🔌 Comprobando WordPress...\n  ✅ ok\n✍️  Redactando los posts...\n")
            self.assertEqual((s["estado"], s["paso"]), ("en_marcha", "Redactando los posts"))
            with mock.patch.object(pp.subprocess, "Popen") as popen:
                self.assertFalse(pp.lanzar("X", 12, 2026))   # doble clic: no se lanza dos veces
                popen.assert_not_called()
            cerrojo.close()
            self.assertEqual(escribe("✍️  Redactando los posts...\n")["estado"], "error")   # proceso muerto
            s = escribe("❌ sin plan\n" + pp.FIN + "1\n")
            self.assertEqual((s["estado"], s["avisos"]), ("error", ["sin plan"]))
            self.assertEqual(escribe(pp.FIN + "0\n")["estado"], "hecho")

    def test_errores_de_claude_claros(self):
        self.assertIn("caducado", cl._claro("Invalid API key · Please run /login"))
        self.assertIn("agotado", cl._claro("You've hit your limit · resets 3pm"))


if __name__ == "__main__":
    unittest.main()
