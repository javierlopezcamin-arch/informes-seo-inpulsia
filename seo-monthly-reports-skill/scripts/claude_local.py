#!/usr/bin/env python3
"""
Claude Code en modo consulta, con la sesión del plan de Javi (sin gastar API).

El proceso recibe un entorno mínimo: ni la clave de Anthropic del .env (se cobraría por API) ni
ninguna otra credencial. No tiene conectores, archivos ni terminal; como mucho, leer la web.
"""

import json
import os
import shutil
import subprocess
import tempfile

MODEL = os.getenv("CLAUDE_PROPUESTAS_MODELO", "").strip() or "sonnet"


class ClaudeError(RuntimeError):
    pass


def _claro(msg: str) -> str:
    """Errores habituales, en cristiano."""
    m = msg.lower()
    if any(x in m for x in ("/login", "log in", "logged in", "authenticat", "oauth", "api key", "401")):
        return "la sesión de Claude ha caducado: abre Claude Code, vuelve a entrar y reintenta"
    if any(x in m for x in ("limit reached", "usage limit", "hit your limit", "rate limit", "429")):
        return "se ha agotado el uso de tu plan de Claude por ahora; reintenta más tarde"
    return msg.strip()[:250]


def _bin() -> str:
    path = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    if not os.path.exists(path):
        raise ClaudeError("Claude Code no está instalado en este Mac")
    return path


def _env() -> dict:
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "TMPDIR") if k in os.environ}
    env["PATH"] = os.path.expanduser("~/.local/bin") + ":/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    return env


def ask(prompt: str, schema: dict, system: str, web: bool = False, timeout: int = 600) -> tuple:
    """Devuelve (datos según el esquema, {'segundos', 'tokens'})."""
    tools = "WebSearch,WebFetch" if web else ""
    cmd = [_bin(), "-p", "--model", MODEL, "--output-format", "json", "--json-schema", json.dumps(schema),
           "--system-prompt", system, "--tools", tools, "--strict-mcp-config", "--setting-sources", "",
           "--no-session-persistence"]
    if web:
        cmd += ["--allowedTools", tools]
    with tempfile.TemporaryDirectory() as cwd:
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, env=_env(), cwd=cwd)
        except subprocess.TimeoutExpired:
            raise ClaudeError(f"Claude no ha terminado en {timeout // 60} minutos")
    try:
        d = json.loads(r.stdout)
    except ValueError:
        raise ClaudeError(_claro(r.stderr or r.stdout or "sin respuesta"))
    if d.get("is_error") or not isinstance(d.get("structured_output"), dict):
        raise ClaudeError(_claro(str(d.get("result") or d.get("subtype") or "respuesta no válida")))
    u = d.get("usage") or {}
    return d["structured_output"], {"segundos": round(d.get("duration_ms", 0) / 1000),
                                    "tokens": sum(v for k, v in u.items() if k.endswith("_tokens") and isinstance(v, int))}
