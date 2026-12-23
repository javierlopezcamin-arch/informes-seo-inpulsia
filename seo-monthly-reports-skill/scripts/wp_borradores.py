#!/usr/bin/env python3
"""
Crea entradas de WordPress SIEMPRE en borrador, con su configuración de Rank Math.

Las contraseñas de aplicación guardadas son de administrador, así que la seguridad está aquí:
solo se crean entradas con status «draft», y solo se actualizan borradores creados por este programa
que nadie haya editado después. No hay código para publicar, tocar otro contenido ni borrar.
"""

import html
import os
import re

import requests

import extract_rankmath as rm
import seo_posts as sp

TIMEOUT = 40


# ── Markdown → bloques de WordPress ────────────────────────────
def _inline(text: str, base: str) -> str:
    def link(m):
        url = m.group(2)
        url = base.rstrip("/") + url if url.startswith("/") else url
        return f'<a href="{url}">{m.group(1)}</a>'
    s = html.escape(text, quote=False)
    s = sp.LINK_RE.sub(link, s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return re.sub(r"(?<![*\w])\*([^*\n]+)\*(?![*\w])", r"<em>\1</em>", s)


def _anchor(text: str) -> str:
    return re.sub(r"\s+", "-", sp.norm(sp.plain(text)))


def _p(inner: str) -> str:
    return f"<!-- wp:paragraph -->\n<p>{inner}</p>\n<!-- /wp:paragraph -->"


def _list(items: list, ordered: bool = False) -> str:
    tag, attr = ("ol", ' {"ordered":true}') if ordered else ("ul", "")
    lis = "\n".join(f"<!-- wp:list-item -->\n<li>{i}</li>\n<!-- /wp:list-item -->" for i in items)
    return f'<!-- wp:list{attr} -->\n<{tag} class="wp-block-list">{lis}\n</{tag}>\n<!-- /wp:list -->'


def to_blocks(md: str, base: str, toc: bool = True) -> str:
    """Bloques nativos con índice enlazado antes del primer H2. Las imágenes se omiten (se añaden a mano)."""
    blocks = sp.parse_content(md)
    heads = [b["text"] for b in blocks if b["t"] == "h2"]
    out, toc_done = [], not (toc and len(heads) >= 4)
    for b in blocks:
        t = b["t"]
        if t == "h2" and not toc_done:
            out += [_p("<strong>Contenido</strong>"),
                    _list([f'<a href="#{_anchor(h)}">{html.escape(sp.plain(h), quote=False)}</a>' for h in heads])]
            toc_done = True
        if t == "h2":
            out.append(f'<!-- wp:heading -->\n<h2 class="wp-block-heading" id="{_anchor(b["text"])}">{_inline(b["text"], base)}</h2>\n<!-- /wp:heading -->')
        elif re.fullmatch(r"h[3-6]", t):
            out.append(f'<!-- wp:heading {{"level":{t[1]}}} -->\n<{t} class="wp-block-heading">{_inline(b["text"], base)}</{t}>\n<!-- /wp:heading -->')
        elif t == "p":
            out.append(_p(_inline(b["text"], base)))
        elif t in ("ul", "ol"):
            out.append(_list([_inline(i, base) for i in b["items"]], t == "ol"))
        elif t == "quote":
            out.append(f'<!-- wp:quote -->\n<blockquote class="wp-block-quote">{_p(_inline(b["text"], base))}</blockquote>\n<!-- /wp:quote -->')
        elif t == "table" and b["rows"]:
            row = lambda r, c: "<tr>" + "".join(f"<{c}>{_inline(x, base)}</{c}>" for x in r) + "</tr>"
            out.append('<!-- wp:table -->\n<figure class="wp-block-table"><table class="has-fixed-layout"><thead>' + row(b["rows"][0], "th")
                       + "</thead><tbody>" + "".join(row(r, "td") for r in b["rows"][1:]) + "</tbody></table></figure>\n<!-- /wp:table -->")
    return "\n\n".join(out)


def faq_items(md: str) -> list:
    """[(pregunta, respuesta)] de la sección de preguntas frecuentes, tal como se ven en el texto."""
    blocks, out, inside = sp.parse_content(md), [], False
    for i, b in enumerate(blocks):
        if b["t"] == "h2":
            inside = bool(sp.FAQ_H2.search(sp.norm(b["text"])))
        elif inside and b["t"] == "h3":
            ans = []
            for n in blocks[i + 1:]:
                if n["t"] != "p":
                    break
                ans.append(sp.plain(n["text"]))
            if ans:
                out.append((sp.plain(b["text"]).strip(), " ".join(ans).strip()))
    return out


def build_schemas(post_id: int, faq: list) -> dict:
    """Mismo formato que guarda Rank Math desde su editor."""
    out = {"new-1": {
        "@type": "Article",
        "metadata": {"title": "Article", "type": "template", "isPrimary": "1", "shortcode": f"s-{post_id}-article"},
        "headline": "%seo_title%", "description": "%seo_description%",
        "datePublished": "%date(Y-m-dTH:i:sP)%", "dateModified": "%modified(Y-m-dTH:i:sP)%",
        "author": {"@type": "Person", "name": "%name%"},
        "image": {"@type": "ImageObject", "url": "%post_thumbnail%"}}}
    if len(faq) >= 3:
        out["new-2"] = {
            "@type": "FAQPage",
            "metadata": {"title": "FAQ", "type": "template", "isPrimary": "", "shortcode": f"s-{post_id}-faq"},
            "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]}
    return out


# ── WordPress ──────────────────────────────────────────────────
class Borradores:
    def __init__(self, client: str):
        c = client.upper()
        if not rm.rankmath_configured(client):
            raise RuntimeError("este cliente no tiene WordPress conectado")
        self.client, self.base = client, rm._site_url(client)
        self._s = requests.Session()
        self._s.auth = (os.getenv(f"WP_USER_{c}").strip(), os.getenv(f"WP_APP_PASSWORD_{c}").strip())
        self._s.headers["User-Agent"] = "seo-reports"
        self._creados = set()

    def _json(self, r):
        if not r.ok:
            try:
                msg = r.json().get("message", "")
            except ValueError:
                msg = ""
            raise RuntimeError(f"WordPress respondió {r.status_code} {msg}".strip()[:200])
        return r.json()

    def _get(self, path: str, **params):
        return self._json(self._s.get(f"{self.base}/wp-json{path}", params=params, timeout=TIMEOUT))

    def _post(self, path: str, body: dict):
        # Sin redirecciones: requests convertiría el POST en GET y parecería que ha ido bien
        r = self._s.post(f"{self.base}/wp-json{path}", json=body, timeout=TIMEOUT, allow_redirects=False)
        if r.is_redirect:
            raise RuntimeError(f"la web redirige a {r.headers.get('Location', '')[:80]}; revisa WP_URL")
        return self._json(r)

    def check(self):
        """Comprueba acceso, permiso y Rank Math antes de gastar nada."""
        if not self._get("/wp/v2/users/me", context="edit").get("capabilities", {}).get("edit_posts"):
            raise RuntimeError("el usuario de WordPress no puede crear entradas")
        if "/rankmath/v1/updateMeta" not in self._get("/rankmath/v1").get("routes", {}):
            raise RuntimeError("Rank Math no está activo en esta web")

    def content(self) -> list:
        """Entradas y páginas, borradores incluidos: [{'title', 'url', 'slug', 'status'}]."""
        out = []
        for kind in ("posts", "pages"):
            for page in range(1, 6):
                r = self._s.get(f"{self.base}/wp-json/wp/v2/{kind}", timeout=TIMEOUT, params={
                    "context": "edit", "per_page": 100, "page": page, "status": "publish,draft,pending,future",
                    "_fields": "title,link,slug,status"})
                batch = self._json(r)
                out += [{"title": html.unescape(i["title"]["raw"]), "url": i["link"], "slug": i["slug"],
                         "status": i["status"]} for i in batch]
                if page >= int(r.headers.get("X-WP-TotalPages", 1)):
                    break
        return out

    def categories(self) -> dict:
        return {html.unescape(c["name"]): c["id"] for c in
                self._get("/wp/v2/categories", per_page=100, _fields="id,name,count")
                if c["count"] and sp.norm(c["name"]) not in ("uncategorized", "sin categoria")}

    def _tags(self, names: list) -> tuple:
        """Solo etiquetas que ya existen; no se crean nuevas. (ids, las que faltan)"""
        ids, missing = [], []
        for n in names:
            hit = next((t for t in self._get("/wp/v2/tags", search=n, per_page=50, _fields="id,name")
                        if sp.norm(html.unescape(t["name"])) == sp.norm(n)), None)
            ids.append(hit["id"]) if hit else missing.append(n)
        return ids, missing

    def create(self, post: dict, on_created=None) -> dict:
        """Crea el borrador y su SEO, y lo lee de vuelta. {'id', 'edit', 'preview', 'aplicado', 'falta'}"""
        slug = post["slug"].strip("/")
        if self._get("/wp/v2/posts", slug=slug, status="publish,draft,pending,future,private", _fields="id"):
            raise RuntimeError(f"ya existe una entrada con la URL /{slug}/")
        falta, body = [], {"status": "draft", "title": post["titulo"], "slug": slug, "excerpt": post.get("extracto", ""),
                           "content": to_blocks(post["contenido"], self.base)}
        cat = next((i for n, i in self.categories().items() if sp.norm(n) == sp.norm(post.get("categoria"))), None)
        if cat:
            body["categories"] = [cat]
        else:
            falta.append(f"Categoría: {post.get('categoria') or 'elegir una'}")
        body["tags"], missing = self._tags(post.get("etiquetas") or [])
        if missing:
            falta.append(f"Etiquetas nuevas (no existen en la web): {', '.join(missing)}")

        new = self._post("/wp/v2/posts", body)
        pid = new["id"]
        self._creados.add(pid)
        res = {"id": pid, "edit": f"{self.base}/wp-admin/post.php?post={pid}&action=edit",
               "preview": f"{self.base}/?p={pid}&preview=true"}
        if on_created:
            on_created(res)   # se anota ya: si falla el SEO, no se crea otra vez
        try:
            self._seo(pid, post)
        except Exception as e:
            falta.append(f"Error al escribir el SEO: {e}")
        aplicado, sin = self._verify(pid, post, body)
        falta += [f"{k}: {v}" for k, v in sin]
        return {**res, "aplicado": aplicado, "falta": falta + self.imagenes(post)}

    @staticmethod
    def imagenes(post: dict) -> list:
        return [f"Imagen destacada: {post.get('imagen_destacada_idea', '')} (alt: «{post.get('imagen_destacada_alt', '')}»)"] + [
            f"Imagen en el texto: {b['ref']} (alt: «{b['alt']}»)" for b in sp.parse_content(post["contenido"]) if b["t"] == "img"]

    def update(self, pid: int, anterior: dict, post: dict) -> dict:
        """Cambia el texto y el SEO de un borrador propio. Si está publicado o se ha editado a mano, no lo toca."""
        p = self._get(f"/wp/v2/posts/{pid}", context="edit")
        if p["status"] != "draft":
            raise RuntimeError("ya no es un borrador; no se toca")
        if (p["content"]["raw"].strip() != to_blocks(anterior["contenido"], self.base).strip()
                or html.unescape(p["title"]["raw"]) != anterior["titulo"]):
            raise RuntimeError("se ha editado en WordPress; no se sobrescribe")
        self._creados.add(pid)
        body = {"title": post["titulo"], "excerpt": post.get("extracto", ""), "content": to_blocks(post["contenido"], self.base)}
        self._post(f"/wp/v2/posts/{pid}", body)
        falta = []
        try:
            self._seo(pid, post, nuevo=False)
        except Exception as e:
            falta.append(f"Error al escribir el SEO: {e}")
        aplicado, sin = self._verify(pid, post, {"slug": p["slug"], "categories": p["categories"]})
        return {"aplicado": aplicado, "falta": falta + [f"{k}: {v}" for k, v in sin]}

    def _seo(self, pid: int, post: dict, nuevo: bool = True):
        if pid not in self._creados:
            raise RuntimeError("solo se puede tocar el SEO de los borradores creados aquí")
        kws = [post["keyword_principal"], *(post.get("keywords_secundarias") or [])]
        self._post("/rankmath/v1/updateMeta", {"objectType": "post", "objectID": pid, "meta": {
            "rank_math_title": post["titulo_seo"], "rank_math_description": post["meta_description"],
            "rank_math_focus_keyword": ",".join(k.strip().replace(",", " ") for k in kws if k.strip())}})
        schemas = build_schemas(pid, faq_items(post["contenido"]))
        if not nuevo:   # Article usa variables y no cambia; el de preguntas se sustituye para no duplicarlo
            self._post("/rankmath/v1/updateMeta", {"objectType": "post", "objectID": pid, "meta": {"rank_math_schema_FAQPage": ""}})
            schemas.pop("new-1")
        if schemas:
            self._post("/rankmath/v1/updateSchemas", {"objectType": "post", "objectID": pid, "schemas": schemas})

    def _verify(self, pid: int, post: dict, body: dict) -> tuple:
        """Nada se da por aplicado sin leerlo de vuelta. ([aplicado], [(campo, valor que falta)])"""
        p = self._get(f"/wp/v2/posts/{pid}", context="edit")
        checks = [("Borrador", p["status"] == "draft", p["status"]),
                  ("Título", html.unescape(p["title"]["raw"]) == post["titulo"], post["titulo"]),
                  ("URL", p["slug"] == body["slug"], body["slug"]),
                  ("Extracto", bool(p["excerpt"]["raw"]), post.get("extracto", ""))]
        if body.get("categories"):
            checks.append(("Categoría", p["categories"] == body["categories"], post["categoria"]))
        if body.get("tags"):
            checks.append(("Etiquetas", sorted(p["tags"]) == sorted(body["tags"]), ", ".join(post["etiquetas"])))
        try:
            m = rm._data(rm._run(self.client, "rank-math/get-post-seo-meta", {"post_id": pid}))
            same = lambda a, b: sp.norm(html.unescape(a or "")) == sp.norm(b)
            checks += [("Título SEO", same(m.get("title"), post["titulo_seo"]), post["titulo_seo"]),
                       ("Meta descripción", same(m.get("description"), post["meta_description"]), post["meta_description"]),
                       ("Palabra clave", same((m.get("focus_keyword") or "").split(",")[0], post["keyword_principal"]), post["keyword_principal"])]
            types = rm._data(rm._run(self.client, "rank-math/get-post-schema", {"post_id": pid})).get("schema_types", [])
            want = ["Article"] + (["FAQPage"] if len(faq_items(post["contenido"])) >= 3 else [])
            checks.append(("Schema " + " + ".join(want), sorted(want) == sorted(types), ", ".join(want)))
        except Exception as e:
            checks.append(("Comprobación de Rank Math", False, f"no se pudo leer ({type(e).__name__})"))
        return [n for n, ok, _ in checks if ok], [(n, v) for n, ok, v in checks if not ok]
