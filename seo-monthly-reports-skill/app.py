#!/usr/bin/env python3
import os, re, sys, subprocess, threading, time
from datetime import datetime
import streamlit as st

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
MAIN_PY  = os.path.join(BASE_DIR, "main.py")
sys.path.insert(0, os.path.join(BASE_DIR, "scripts"))
import json, html
from concurrent.futures import ThreadPoolExecutor
from utils import GEMINI_DAILY_LIMIT, gemini_usage, _CACHE_DIR, write_env, display_name
import access_check as ac
import estado_informes as ei
import propuestas_panel as pp

PREFS_PATH = os.path.join(_CACHE_DIR, "ui_prefs.json")
# Google Ads no es una sección elegible: la activa la marca de cada cliente (ADS_EN_INFORME_<CLIENTE>)
ALL_SECTIONS = ["resumen","destacados","trafico","canales","search","keywords","conversiones","pagespeed","recomendaciones","conclusiones","glosario"]
DEFAULT_SECTIONS = list(ALL_SECTIONS)
SECTION_LABELS = {"resumen":"Resumen Ejecutivo","destacados":"Lo más destacado","trafico":"Tráfico Web","canales":"Canales y Audiencia","search":"Rendimiento en Google","keywords":"Keywords y Páginas","conversiones":"Conversiones desde Google","ads":"Google Ads (opcional)","pagespeed":"SEO Técnico","recomendaciones":"Recomendaciones","conclusiones":"Conclusiones","glosario":"Glosario"}
# El ajuste de datos (boost) no se recuerda a propósito: debe partir siempre de "Datos reales".
BOOSTS = {"Datos reales": "1.0", "+10 %": "1.10", "+20 %": "1.20", "+30 %": "1.30", "+50 %": "1.50"}
PREF_DEFAULTS = {"design": "Inpulsia 2", "sections": DEFAULT_SECTIONS, "include_notes": True,
                 "notes_level": "Analítico", "upload_drive": False}


def load_prefs():
    try:
        with open(PREFS_PATH, "r") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    prefs = {k: data.get(k, v) for k, v in PREF_DEFAULTS.items()}
    prefs["sections"] = [s for s in prefs["sections"] if s in ALL_SECTIONS] or DEFAULT_SECTIONS
    # Secciones nuevas desde que se guardaron las preferencias: salen activadas
    # (las guardadas antes de existir sections_seen conocían solo estas)
    seen = data.get("sections_seen", ["resumen", "trafico", "canales", "search", "keywords", "pagespeed",
                                      "recomendaciones", "conclusiones", "glosario"])
    prefs["sections"] = [s for s in ALL_SECTIONS if s in prefs["sections"] or s not in seen]
    if prefs["design"] not in ("Inpulsia 1", "Inpulsia 2"): prefs["design"] = PREF_DEFAULTS["design"]
    if prefs["notes_level"] not in ("Analítico", "Positivo"): prefs["notes_level"] = PREF_DEFAULTS["notes_level"]
    return prefs


def save_prefs(prefs):
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        tmp = f"{PREFS_PATH}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump({**prefs, "sections_seen": ALL_SECTIONS}, f)
        os.replace(tmp, PREFS_PATH)
    except OSError:
        pass


def main_cmd(client, month, year, *extra):
    # -u: sin buffer, para que el log llegue línea a línea en vivo
    return [sys.executable, "-u", MAIN_PY, "--client", client.lower(),
            "--month", str(month), "--year", str(year), *extra]


BATCH_WORKERS = 3   # informes a la vez en una tanda (cada cliente es otra propiedad de GA4)
# Pasos de main.py que se muestran como estado de cada informe mientras se genera
_STEP_ICONS = ("🔍", "📊", "📈", "📣", "📐", "⚡", "🔎", "🎯", "🧮", "🔬", "📄", "📝", "☁️")


def _new_result():
    return {"rc": None, "filepath": None, "drive_url": None, "propuestas": {}, "warns": [], "drops": [], "lines": [], "step": ""}


def _parse_line(line, res):
    """Recoge de una línea de main.py la ruta del informe, el enlace de Drive, los avisos y el paso actual."""
    res["lines"].append(line.rstrip())
    if "PPTX:" in line:
        res["filepath"] = line.split("PPTX:", 1)[1].strip()
    m = re.search(r"PROPUESTAS (WEB|MARKETING):\s*(.+)", line)
    if m:
        res["propuestas"][m.group(1).lower()] = m.group(2).strip()
    # Avisos de main.py (⚠️ parcial, ❌ error): se muestran en el resultado, no solo en el registro
    w = line.strip()
    if w.startswith(("⚠️", "❌")) and w not in res["warns"]:
        res["warns"].append(w)
    if w.startswith("📉"):   # caídas del mes: aviso interno
        res["drops"].append(w.lstrip("📉 "))
    if line.startswith(_STEP_ICONS):  # los pasos van sin sangría; los resultados («  📄 PPTX:») con ella
        res["step"] = w.lstrip("".join(_STEP_ICONS) + " \ufe0f").rstrip(". ")
    m = re.search(r"(https://drive\.google\.com/\S+)", line)
    if m and "Propuestas" not in line:
        res["drive_url"] = m.group(1)


def _popen(cmd, env=None):
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=BASE_DIR, env=env)


def run_report(cmd, log_box, tail=16, env=None):
    """Ejecuta main.py mostrando su salida en vivo. Devuelve el resultado (ver _new_result)."""
    res = _new_result()
    proc = _popen(cmd, env)
    for line in proc.stdout:
        _parse_line(line, res)
        log_box.code("\n".join(res["lines"][-tail:]), language=None)
    proc.wait()
    res["rc"] = proc.returncode
    return res


def _read_report(proc, res):
    for line in proc.stdout:
        _parse_line(line, res)
    proc.wait()
    res["rc"] = proc.returncode


def run_parallel(jobs, on_tick):
    """Ejecuta varios main.py a la vez (como mucho BATCH_WORKERS). jobs: [(cliente, cmd, env)].
    on_tick(resultados, en_marcha) se llama cada medio segundo para pintar el progreso.
    Los hilos solo leen la salida; la página se actualiza desde el hilo principal."""
    queue, running = list(jobs), {}
    res = {c: _new_result() for c, _, _ in jobs}
    while queue or running:
        while queue and len(running) < BATCH_WORKERS:
            c, cmd, env = queue.pop(0)
            t = threading.Thread(target=_read_report, args=(_popen(cmd, env), res[c]), daemon=True)
            t.start()
            running[c] = t
        for c in [c for c, t in running.items() if not t.is_alive()]:
            running.pop(c)
        on_tick(res, set(running))
        time.sleep(0.5)
    return res


MESES = {1:"Enero",2:"Febrero",3:"Marzo",4:"Abril",5:"Mayo",6:"Junio",
         7:"Julio",8:"Agosto",9:"Septiembre",10:"Octubre",11:"Noviembre",12:"Diciembre"}

CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Syne:wght@600;700;800&family=DM+Sans:wght@400;500;600&display=swap');
:root{--bg:#171A2E;--bg2:#21263F;--bg3:#2B3150;--line:rgba(255,255,255,0.06);--line2:rgba(255,255,255,0.12);--orange:#C6FF2A;--orange2:#D4FF5C;--text:#F0F4FF;--muted:#8A94B0;--green:#00E5A0;--shadow:0 16px 40px -12px rgba(0,0,0,.55);}
html,body,[data-testid="stAppViewContainer"]{background:var(--bg)!important;color:var(--text)!important;font-family:'DM Sans',sans-serif!important;}
[data-testid="stAppViewContainer"]>section>div{max-width:1080px!important;margin:0 auto!important;padding-top:1.25rem!important;}
*::selection{background:rgba(198,255,42,.25);}
::-webkit-scrollbar{width:9px;height:9px;}::-webkit-scrollbar-thumb{background:var(--bg3);border-radius:8px;}

/* Cabecera: logo, credenciales y Config en una sola fila */
.st-key-cabecera{border-bottom:1px solid var(--line);padding-bottom:12px;flex-wrap:nowrap!important;}
.st-key-cabecera>div:first-child{flex:1 1 auto!important;min-width:0;}
.st-key-cabecera [data-testid="stMarkdownContainer"]{margin-bottom:0!important;}
.st-key-cabecera [data-testid="stButton"] button{min-height:32px!important;padding:3px 14px!important;white-space:nowrap;}
.hdr{display:flex;align-items:center;gap:10px 18px;flex-wrap:wrap;}
.hdr img{height:25px;filter:brightness(0) invert(1);}
.hdr-st{display:flex;gap:6px;flex-wrap:wrap;}

/* Title + stats */
.toprow{display:flex;align-items:center;gap:18px;margin-bottom:6px;}
.toprow-title{font-family:'Syne',sans-serif;font-size:23px;font-weight:800;line-height:1.15;letter-spacing:-.5px;margin:0;white-space:nowrap;}
.toprow-title span{color:var(--orange);}
.stats{display:flex;gap:10px;flex:1;}
.stat{flex:1;background:var(--bg2);border:1px solid var(--line);border-radius:14px;padding:11px 8px;text-align:center;transition:border-color .2s,transform .2s;}
.stat:hover{border-color:var(--line2);transform:translateY(-2px);}
.stat-n{font-family:'Syne',sans-serif;font-size:20px;font-weight:800;color:var(--orange);display:block;line-height:1.1;}
.stat-n small{font-size:12px;color:var(--muted);}
.stat-l{font-size:9px;color:var(--muted);text-transform:uppercase;letter-spacing:1.5px;}

/* Cards */
.card{background:var(--bg2);border:1px solid var(--line);border-radius:18px;padding:26px 28px;margin-bottom:18px;box-shadow:var(--shadow);}
.card-t{font-family:'Syne',sans-serif;font-size:11px;font-weight:700;letter-spacing:2.5px;text-transform:uppercase;color:var(--muted);margin:0 0 18px;display:flex;align-items:center;gap:9px;}
.card-t::before{content:"";width:18px;height:2px;background:var(--orange);border-radius:2px;}

/* Inputs */
[data-testid="stSelectbox"]>div>div,[data-testid="stTextInput"]>div>div{background:var(--bg3)!important;border:1px solid var(--line)!important;border-radius:12px!important;color:var(--text)!important;transition:border-color .18s,box-shadow .18s!important;}
[data-testid="stSelectbox"]>div>div:hover,[data-testid="stTextInput"]>div>div:hover{border-color:var(--line2)!important;}
[data-testid="stTextInput"] input:focus,[data-baseweb="select"]:focus-within{outline:none!important;}
[data-testid="stTextInput"]>div>div:focus-within{border-color:var(--orange)!important;box-shadow:0 0 0 3px rgba(198,255,42,.14)!important;}
[data-testid="stSelectbox"] label,[data-testid="stTextInput"] label,[data-testid="stRadio"] label[data-testid="stWidgetLabel"],.stRadio>label{color:var(--muted)!important;font-size:11px!important;font-weight:600!important;text-transform:uppercase!important;letter-spacing:1px!important;}
[data-testid="stTextInput"] input,[data-baseweb="select"] *{color:var(--text)!important;}
/* Dropdown popover */
[data-baseweb="popover"] [role="listbox"],[data-baseweb="menu"]{background:var(--bg3)!important;border:1px solid var(--line2)!important;border-radius:12px!important;box-shadow:var(--shadow)!important;}
[data-baseweb="popover"] [role="option"]:hover,li[role="option"]:hover{background:rgba(198,255,42,.12)!important;}
/* Desplegable del multiselect (lista virtual + «Select all») */
[data-baseweb="popover"],[data-baseweb="popover"]>div,[data-baseweb="popover"] [data-testid="stSelectboxVirtualDropdown"]{background:var(--bg3)!important;}
[data-baseweb="popover"]>div{border:1px solid var(--line2)!important;border-radius:12px!important;box-shadow:var(--shadow)!important;overflow:hidden;}
[data-baseweb="popover"] li[role="option"],[data-baseweb="popover"] li[role="option"] *,[data-baseweb="popover"] div{color:var(--text)!important;}
[data-baseweb="popover"] li[role="option"][aria-selected="true"]{background:rgba(198,255,42,.12)!important;}

/* Buttons */
[data-testid="stButton"] button,[data-testid="stDownloadButton"] button{border-radius:12px!important;font-family:'Syne',sans-serif!important;font-weight:700!important;letter-spacing:.5px!important;transition:transform .15s,box-shadow .2s,background .2s!important;}
[data-testid="stButton"] button[kind="primary"]{background:var(--orange)!important;color:#171A2E!important;border:none!important;box-shadow:0 6px 18px rgba(198,255,42,.22)!important;}
[data-testid="stButton"] button[kind="primary"]:hover{background:var(--orange2)!important;transform:translateY(-2px);box-shadow:0 12px 30px rgba(198,255,42,.4)!important;}
[data-testid="stButton"] button[kind="primary"]:active{transform:translateY(0) scale(.98);}
[data-testid="stButton"] button:not([kind="primary"]),[data-testid="stDownloadButton"] button{background:var(--bg3)!important;color:var(--text)!important;border:1px solid var(--line2)!important;}
[data-testid="stButton"] button:not([kind="primary"]):hover,[data-testid="stDownloadButton"] button:hover{border-color:var(--orange)!important;color:var(--orange)!important;transform:translateY(-1px);}
[data-testid="stButton"] button:active,[data-testid="stDownloadButton"] button:active{transform:scale(.98);}

/* Tabs */
[data-testid="stTabs"] [role="tablist"]{background:var(--bg2)!important;border:1px solid var(--line)!important;border-radius:14px!important;padding:5px!important;gap:5px!important;border-bottom:none!important;}
[data-testid="stTabs"] [role="tab"]{background:transparent!important;color:var(--muted)!important;border-radius:10px!important;font-family:'Syne',sans-serif!important;font-size:13px!important;font-weight:600!important;border:none!important;padding:9px 20px!important;transition:color .2s,background .2s!important;}
[data-testid="stTabs"] [role="tab"]:hover{color:var(--text)!important;}
[data-testid="stTabs"] [role="tab"][aria-selected="true"]{background:var(--orange)!important;color:#171A2E!important;box-shadow:0 4px 14px rgba(198,255,42,.25)!important;}
[data-testid="stTabs"] [data-baseweb="tab-highlight"],[data-testid="stTabs"] [data-baseweb="tab-border"]{display:none!important;}

/* Radio pills */
[data-testid="stRadio"] [role="radiogroup"]{gap:5px!important;}
[data-testid="stRadio"] [role="radiogroup"] label{background:var(--bg3)!important;border:1px solid var(--line)!important;border-radius:10px!important;padding:5px 12px!important;transition:all .18s!important;}
[data-testid="stRadio"] [role="radiogroup"] label:hover{border-color:var(--line2)!important;}
[data-testid="stRadio"] [role="radiogroup"] label p{color:var(--text)!important;font-size:13px!important;}
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked){background:rgba(198,255,42,.12)!important;border-color:var(--orange)!important;}
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) p{color:var(--orange)!important;font-weight:600!important;}
[data-testid="stRadio"] [role="radiogroup"] label>div:first-child{display:none!important;}

/* Segmented control (ajuste de datos): una fila, mismo estilo que las píldoras */
[data-testid="stButtonGroup"] label[data-testid="stWidgetLabel"] p{color:var(--muted)!important;font-size:11px!important;font-weight:600!important;text-transform:uppercase!important;letter-spacing:1px!important;}
[data-testid="stButtonGroup"] button{background:var(--bg3)!important;border:1px solid var(--line)!important;color:var(--text)!important;transition:all .18s!important;}
[data-testid="stButtonGroup"] button:hover{border-color:var(--line2)!important;}
[data-testid="stButtonGroup"] button p{color:var(--text)!important;font-size:13px!important;white-space:nowrap!important;}
[data-testid="stButtonGroup"] button[kind$="Active"]{background:rgba(198,255,42,.12)!important;border-color:var(--orange)!important;}
[data-testid="stButtonGroup"] button[kind$="Active"] p{color:var(--orange)!important;font-weight:600!important;}

/* Multiselect tags compact — chips de marca: lima translúcido, texto lima, borde fino */
[data-testid="stMultiSelect"] span[data-baseweb="tag"]{font-size:11px!important;padding:2px 6px!important;height:auto!important;background:rgba(198,255,42,.1)!important;border:1px solid rgba(198,255,42,.32)!important;border-radius:8px!important;}
[data-testid="stMultiSelect"] span[data-baseweb="tag"] span{color:var(--orange)!important;font-weight:600!important;}
[data-testid="stMultiSelect"] span[data-baseweb="tag"] svg{fill:var(--orange)!important;opacity:.65;}
[data-testid="stMultiSelect"] span[data-baseweb="tag"]:hover svg{opacity:1;}
[data-testid="stMultiSelect"] [data-baseweb="select"] input{font-size:12px!important;}
/* Multiselect oscuro, como los desplegables */
[data-testid="stMultiSelect"] [data-baseweb="select"]>div{background:var(--bg3)!important;border:1px solid var(--line2)!important;border-radius:12px!important;transition:border-color .18s,box-shadow .18s!important;}
[data-testid="stMultiSelect"] [data-baseweb="select"]>div:hover{border-color:rgba(255,255,255,.2)!important;}
[data-testid="stMultiSelect"] [data-baseweb="select"]>div:focus-within{border-color:var(--orange)!important;box-shadow:0 0 0 3px rgba(198,255,42,.14)!important;}
[data-testid="stMultiSelect"] [data-baseweb="select"] svg{fill:var(--muted)!important;}
[data-testid="stMultiSelect"] input::placeholder{color:var(--muted)!important;}

/* Checkbox */
[data-testid="stCheckbox"] label,
[data-testid="stCheckbox"] label *,
[data-testid="stCheckbox"] label p,
[data-testid="stCheckbox"] label div{color:var(--text)!important;opacity:1!important;font-size:13px!important;}
/* Casilla marcada en lima con el tic navy (Streamlit la pinta en su rojo por defecto) */
[data-testid="stCheckbox"] label:has(input:checked)>span:first-child{background-color:var(--orange)!important;border-color:var(--orange)!important;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath d='M4 8.5l2.5 2.5L12 5.5' fill='none' stroke='%23171A2E' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E")!important;background-size:100% 100%!important;background-repeat:no-repeat!important;}
[data-testid="stCheckbox"] label:not(:has(input:checked))>span:first-child{background-color:var(--bg3)!important;border-color:var(--line2)!important;}

/* File uploader */
[data-testid="stFileUploaderDropzone"],[data-testid="stFileUploader"] section{background:var(--bg3)!important;border:1.5px dashed var(--line2)!important;border-radius:14px!important;transition:border-color .2s!important;}
[data-testid="stFileUploaderDropzone"]:hover{border-color:var(--orange)!important;}
[data-testid="stFileUploader"] *{color:var(--text)!important;}
[data-testid="stFileUploader"] small{color:var(--muted)!important;}

/* Alerts */
[data-testid="stAlert"]{border-radius:14px!important;border:1px solid var(--line2)!important;background:var(--bg2)!important;}

/* Status / expander */
[data-testid="stExpander"]{background:var(--bg2)!important;border:1px solid var(--line)!important;border-radius:14px!important;}
[data-testid="stExpander"] summary{color:var(--text)!important;}

/* Progress */
[data-testid="stProgress"] [data-testid="stProgressBarTrack"]{background:var(--bg3)!important;}
[data-testid="stProgress"] [data-testid="stProgressBarTrack"]>div{background:var(--orange)!important;}

/* Tarjetas (st.container con key) */
.st-key-paso1,.st-key-posts_wp,.st-key-marketing_card{background:var(--bg2);border:1px solid var(--line);border-radius:18px;padding:20px 24px 22px;margin-bottom:4px;box-shadow:var(--shadow);}
.st-key-paso1 .card-t,.st-key-posts_wp .card-t,.st-key-marketing_card .card-t{margin:0 0 4px;color:var(--text);}
[data-testid="stMultiSelect"] label[data-testid="stWidgetLabel"] p{color:var(--muted)!important;font-size:11px!important;font-weight:600!important;text-transform:uppercase!important;letter-spacing:1px!important;}
.summary{font-size:13px;color:var(--muted);text-align:center;padding:10px 14px;margin:6px 0 2px;border:1px dashed var(--line2);border-radius:12px;}
.summary b{color:var(--text);font-weight:600;}
.summary .warn{color:#FF9A76;font-weight:600;}

/* Result banner */
.result{background:linear-gradient(135deg,rgba(0,229,160,.1),rgba(0,229,160,.02));border:1px solid rgba(0,229,160,.28);border-radius:18px;padding:22px 26px;margin:22px 0 6px;display:flex;align-items:center;gap:14px;box-shadow:var(--shadow);}
.result::before{content:"";flex:none;width:10px;height:10px;border-radius:50%;background:var(--green);box-shadow:0 0 14px var(--green);}
.result-tx{flex:1;}
.result-t{font-family:'Syne',sans-serif;font-size:15px;font-weight:700;color:var(--green);margin:0 0 3px;}
.result-s{font-size:13px;color:var(--muted);margin:0;}

/* Client list rows */
.cli{display:flex;align-items:center;justify-content:space-between;padding:6px 2px;border-bottom:1px solid var(--line);font-size:13px;}
.cli-id{display:flex;flex-direction:column;line-height:1.25;}
.cli-site{font-size:11px;color:var(--muted);}
.cli:last-child{border-bottom:none;}
.cli-n{font-weight:500;color:var(--text);}
.tag{font-size:10px;font-weight:700;letter-spacing:.5px;background:rgba(0,229,160,.12);color:var(--green);border:1px solid rgba(0,229,160,.25);padding:3px 10px;border-radius:30px;}
.cli{flex-wrap:wrap;gap:6px 12px;}
.cli-meta{display:flex;align-items:center;gap:6px;}
.pill{font-size:10px;font-weight:700;letter-spacing:.5px;padding:3px 9px;border-radius:30px;border:1px solid;}
.pill.ok{background:rgba(0,229,160,.12);color:var(--green);border-color:rgba(0,229,160,.25);}
.pill.bad{background:rgba(255,107,107,.12);color:#FF8F8F;border-color:rgba(255,107,107,.3);}
.pill.unk{background:var(--bg3);color:var(--muted);border-color:var(--line2);}
.cli-age{font-size:10px;color:var(--muted);margin-left:4px;}
.cli-err{flex-basis:100%;font-size:11px;color:#FF8F8F;line-height:1.4;}
.stat-n.bad{color:#FF8F8F;}.stat-n.mut{color:var(--muted);}
/* Botones de cada fila de cliente: más bajos; borrar como icono gris que se enciende en coral */
[class*="st-key-chk_"] [data-testid="stButton"] button,[class*="st-key-edit_"] [data-testid="stButton"] button{min-height:30px!important;padding:2px 10px!important;}
[class*="st-key-chk_"] button p,[class*="st-key-edit_"] button p{font-size:12px!important;}
[class*="st-key-adsrow_"]{display:flex;align-items:center;min-height:30px;margin:0!important;}
[class*="st-key-adsrow_"] label{margin:0!important;align-items:center!important;white-space:nowrap;}
[class*="st-key-adsrow_"] p{font-size:12px!important;margin:0!important;line-height:1.2!important;}
[class*="st-key-del_"] [data-testid="stButton"] button[kind="tertiary"]{background:transparent!important;border:none!important;box-shadow:none!important;min-height:30px!important;padding:2px 6px!important;opacity:.45;filter:grayscale(1);transition:opacity .15s!important;}
[class*="st-key-del_"] [data-testid="stButton"] button[kind="tertiary"]:hover{opacity:1;filter:none;transform:none!important;}
[data-testid="stTextInput"] input::placeholder{color:var(--muted)!important;opacity:1!important;}
[data-testid="stExpander"] summary{font-family:'Syne',sans-serif;font-weight:700;font-size:13px;}

hr{border-color:var(--line)!important;margin:26px 0!important;}
.footer{text-align:center;font-size:10px;color:var(--muted);padding:24px 0 10px;letter-spacing:2px;text-transform:uppercase;}
[data-testid="stCode"]{background:#0E1020!important;border:1px solid var(--line)!important;border-radius:12px!important;}
[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] *{color:var(--muted)!important;}
#MainMenu,footer,header{visibility:hidden;}
[data-testid="stToolbar"]{display:none;}
[data-testid="stMainBlockContainer"]{padding-top:1.4rem!important;padding-bottom:2rem!important;}

/* Estado del mes */
.st-key-estlista{gap:0!important;}
[class*="st-key-estfila_"]{border-bottom:1px solid var(--line);padding:6px 2px;}
[class*="st-key-estfila_pendiente"] button[kind$="Active"]{background:rgba(255,255,255,.07)!important;border-color:var(--line2)!important;}
[class*="st-key-estfila_pendiente"] button[kind$="Active"] p{color:var(--muted)!important;}
[class*="st-key-estfila_revisado"] button[kind$="Active"]{background:rgba(120,170,255,.14)!important;border-color:#78AAFF!important;}
[class*="st-key-estfila_revisado"] button[kind$="Active"] p{color:#9DC1FF!important;}
[class*="st-key-estfila_enviado"] button[kind$="Active"]{background:rgba(0,229,160,.12)!important;border-color:var(--green)!important;}
[class*="st-key-estfila_enviado"] button[kind$="Active"] p{color:var(--green)!important;}
.st-key-masopc [data-testid="stExpander"] summary{padding:12px 18px!important;}

/* Móvil */
@media (max-width:640px){
.toprow{flex-direction:column;align-items:stretch;gap:12px;}
.toprow-title{white-space:normal;font-size:21px;}
.stats{gap:6px;}.stat{padding:9px 4px;border-radius:11px;}.stat-n{font-size:17px;}.stat-l{font-size:8px;letter-spacing:.6px;}
.st-key-paso1{padding:16px 14px 18px;}
.st-key-paso1 [data-testid="stColumn"]{min-width:calc(50% - .5rem)!important;flex:1 1 calc(50% - .5rem)!important;}
.st-key-paso1 [data-testid="stHorizontalBlock"]{gap:.5rem!important;}
[data-testid="stTabs"] [role="tab"]{padding:8px 11px!important;font-size:12px!important;}
}
</style>"""

def pick_folder():
    """Abre el selector de carpetas nativo de macOS (Finder) y devuelve la ruta elegida."""
    script = 'POSIX path of (choose folder with prompt "Elige la carpeta de salida")'
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=180)
        path = r.stdout.strip().rstrip("/")
        return path or None
    except Exception:
        return None


@st.cache_data(ttl=600, show_spinner=False)
def credentials_status(ads_cid):
    """Estado de lo que necesita una tanda, para verlo antes de lanzarla.
    Se cachea 10 min: Drive y Ads hacen una llamada de red. Devuelve [(etiqueta, estado, detalle)]."""
    ac.load_env()
    out = []
    sa = ac._creds_path()
    out.append(("Google", "ok" if sa and os.path.exists(sa) else "bad",
                "" if sa and os.path.exists(sa) else "No se encuentra la clave de la cuenta de servicio (GA4 y Search Console)"))
    try:
        from upload_drive import is_connected
        drive_ok = is_connected()
    except Exception as e:
        drive_ok = False
    out.append(("Drive", "ok" if drive_ok else "unk", "" if drive_ok else "Drive sin conectar o token caducado: reconéctalo en ⚙ Config"))
    if ads_cid:
        import extract_google_ads as eg
        r = eg.check_access(ads_cid)
        out.append(("Google Ads", "ok" if r["ok"] else "bad", "" if r["ok"] else r.get("error", "error")))
    return out


def gemini_usage_today():
    return gemini_usage(), GEMINI_DAILY_LIMIT


def load_clients():
    clients = []
    if not os.path.exists(ENV_PATH): return clients
    with open(ENV_PATH,"r",encoding="utf-8") as f:
        for line in f:
            m = re.match(r"\s*GA4_PROPERTY_ID_([A-Z0-9_]+)\s*=\s*(\S+)", line)
            if m and m.group(2): clients.append(m.group(1))
    return sorted(set(clients))

def load_client_sites():
    """{CLIENTE: web} a partir de SEARCH_CONSOLE_URL_<CLIENTE>, sin https://, sc-domain: ni barra final."""
    sites = {}
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*SEARCH_CONSOLE_URL_([A-Z0-9_]+)\s*=\s*(\S+)", line)
                if m:
                    sites[m.group(1)] = re.sub(r"^(sc-domain:|https?://)(www\.)?", "", m.group(2)).rstrip("/")
    return sites

def get_output_dir():
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH,"r",encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*OUTPUT_DIR\s*=\s*(\S.*)", line)
                if m: return m.group(1).strip()
    return "~/Desktop"

def set_output_dir(path):
    path = path.strip()
    with open(ENV_PATH,"r",encoding="utf-8") as f:
        content = f.read()
    if re.search(r"(?m)^\s*OUTPUT_DIR\s*=.*$", content):
        content = re.sub(r"(?m)^\s*OUTPUT_DIR\s*=.*$", f"OUTPUT_DIR={path}", content)
    else:
        content += f"\nOUTPUT_DIR={path}\n"
    write_env(ENV_PATH, content)

def get_api_key():
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH,"r",encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*ANTHROPIC_API_KEY\s*=\s*(\S.*)", line)
                if m: return m.group(1).strip()
    return ""

def set_api_key(key):
    key = key.strip()
    with open(ENV_PATH,"r",encoding="utf-8") as f:
        content = f.read()
    if re.search(r"(?m)^\s*ANTHROPIC_API_KEY\s*=.*$", content):
        content = re.sub(r"(?m)^\s*ANTHROPIC_API_KEY\s*=.*$", f"ANTHROPIC_API_KEY={key}", content)
    else:
        content += f"\nANTHROPIC_API_KEY={key}\n"
    write_env(ENV_PATH, content)

def get_ia_enabled():
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH,"r",encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*IA_ENABLED\s*=\s*(\S+)", line)
                if m: return m.group(1).strip().lower() != "false"
    return True

def set_ia_enabled(val: bool):
    v = "true" if val else "false"
    with open(ENV_PATH,"r",encoding="utf-8") as f:
        content = f.read()
    if re.search(r"(?m)^\s*IA_ENABLED\s*=.*$", content):
        content = re.sub(r"(?m)^\s*IA_ENABLED\s*=.*$", f"IA_ENABLED={v}", content)
    else:
        content += f"\nIA_ENABLED={v}\n"
    write_env(ENV_PATH, content)

def get_gemini_key():
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH,"r",encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*GOOGLE_GEMINI_API_KEY\s*=\s*(\S.*)", line)
                if m: return m.group(1).strip()
    return ""

def set_gemini_key(key):
    key = key.strip()
    with open(ENV_PATH,"r",encoding="utf-8") as f:
        content = f.read()
    if re.search(r"(?m)^\s*GOOGLE_GEMINI_API_KEY\s*=.*$", content):
        content = re.sub(r"(?m)^\s*GOOGLE_GEMINI_API_KEY\s*=.*$", f"GOOGLE_GEMINI_API_KEY={key}", content)
    else:
        content += f"\nGOOGLE_GEMINI_API_KEY={key}\n"
    write_env(ENV_PATH, content)

def get_logo_url(name):
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH,"r",encoding="utf-8") as f:
            for line in f:
                m = re.match(rf"\s*LOGO_URL_{name}\s*=\s*(\S.*)", line)
                if m: return m.group(1).strip()
    return ""

def add_client_to_env(name, ga4_id, sc_url, logo_url=""):
    block = f"\n# --- Cliente: {name} ---\nGA4_PROPERTY_ID_{name}={ga4_id}\nSEARCH_CONSOLE_URL_{name}={sc_url}\n"
    if logo_url:
        block += f"LOGO_URL_{name}={logo_url}\n"
    with open(ENV_PATH,"r",encoding="utf-8") as f: content = f.read()
    write_env(ENV_PATH, content + block)

def get_ads_id(name):
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            m = re.match(rf"\s*GOOGLE_ADS_CUSTOMER_ID_{name}\s*=\s*(\S+)", line)
            if m: return m.group(1)
    return ""

def fmt_customer_id(cid):
    d = re.sub(r"\D", "", cid or "")
    return f"{d[:3]}-{d[3:6]}-{d[6:]}" if len(d) == 10 else (cid or "")

def set_ads_id(name, ads_id):
    """Fija (o borra si va vacío) el Customer ID de Google Ads del cliente."""
    ads_id = re.sub(r"\D", "", ads_id or "")
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        content = f.read()
    pat = rf"(?m)^\s*GOOGLE_ADS_CUSTOMER_ID_{name}\s*=.*\n?"
    if re.search(pat, content):
        content = re.sub(pat, f"GOOGLE_ADS_CUSTOMER_ID_{name}={ads_id}\n" if ads_id else "", content)
    elif ads_id:
        content = re.sub(rf"(SEARCH_CONSOLE_URL_{name}\s*=\s*\S+)", rf"\1\nGOOGLE_ADS_CUSTOMER_ID_{name}={ads_id}", content, count=1)
    write_env(ENV_PATH, content)

def _get_flag(name, var):
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            m = re.match(rf"\s*{var}_{name}\s*=\s*(\S+)", line)
            if m: return m.group(1).strip().lower() in ("true", "1", "si", "sí")
    return False

def _set_flag(name, var, on):
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        content = f.read()
    content = re.sub(rf"(?m)^\s*{var}_{name}\s*=.*\n?", "", content)
    if on:
        anchor = rf"((?:ADS_EN_INFORME|GOOGLE_ADS_CUSTOMER_ID|SEARCH_CONSOLE_URL)_{name}\s*=\s*\S+)"
        m = list(re.finditer(anchor, content))
        if m:
            content = content[:m[-1].end()] + f"\n{var}_{name}=true" + content[m[-1].end():]
    write_env(ENV_PATH, content)

def get_ads_flag(name):
    return _get_flag(name, "ADS_EN_INFORME")

def set_ads_flag(name, on):
    """Marca (o desmarca) el cliente para incluir Google Ads + archivo de marketing."""
    _set_flag(name, "ADS_EN_INFORME", on)

def get_env_value(name, var):
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            m = re.match(rf"\s*{var}_{name}\s*=\s*(.*)$", line)
            if m: return m.group(1).strip()
    return ""

def set_env_value(name, var, value):
    """Fija (o borra si va vacío) VAR_<CLIENTE> justo después de su URL de Search Console."""
    value = (value or "").strip()
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        content = f.read()
    pat = rf"(?m)^\s*{var}_{name}\s*=.*\n?"
    if re.search(pat, content):
        content = re.sub(pat, (f"{var}_{name}={value}\n" if value else ""), content)
    elif value:
        m = re.search(rf"SEARCH_CONSOLE_URL_{name}\s*=\s*\S+", content)
        if m:
            content = content[:m.end()] + f"\n{var}_{name}={value}" + content[m.end():]
    write_env(ENV_PATH, content)

def test_wordpress(name):
    """Comprueba la conexión con Rank Math y devuelve (ok, mensaje). Guarda el resultado para la etiqueta WP."""
    import importlib, urllib.error, extract_rankmath as rm
    from utils import cache_write
    keys = {f"WP_USER_{name}": get_env_value(name, "WP_USER"),
            f"WP_APP_PASSWORD_{name}": get_env_value(name, "WP_APP_PASSWORD"),
            f"WP_URL_{name}": get_env_value(name, "WP_URL"),
            f"SEARCH_CONSOLE_URL_{name}": get_client_data(name)[1]}
    saved = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    importlib.reload(rm)
    ok, n, msg = False, 0, ""
    try:
        rm._run(name, "rank-math/get-seo-scores", {"number_of_posts": 1}, timeout=20)
        kws = rm.focus_keywords(name)
        ok, n = bool(kws), len(kws)
        msg = (f"Conectado: {n} palabras clave de Rank Math (p. ej. {', '.join(kws[:3])})." if kws else
               "Conectado, pero ninguna página tiene palabra clave principal en Rank Math.")
    except urllib.error.HTTPError as e:
        msg = {401: "usuario o contraseña de aplicación incorrectos (la contraseña normal no sirve).",
               403: "el usuario no tiene permisos suficientes (hace falta un administrador o editor).",
               404: "la web no tiene activo el acceso a las funciones de Rank Math (MCP / Abilities de WordPress)."
               }.get(e.code, f"error HTTP {e.code}.")
        msg = "No se pudo conectar: " + msg
    except Exception as e:
        msg = f"No se pudo conectar: {type(e).__name__}: {str(e)[:120]}"
    finally:
        # El panel lanza los informes como subprocesos: sin restaurar, heredarían estos valores
        # aunque luego se cambien o borren en el .env
        for k, v in saved.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
    cache_write(f"wp_status_{name}", {"ok": ok, "n": n})
    return ok, msg

def wp_pill(name):
    """Etiqueta WP: verde si la última prueba conectó con Rank Math, roja si falló, gris si no se ha probado."""
    if not (get_env_value(name, "WP_USER") and get_env_value(name, "WP_APP_PASSWORD")):
        return ""
    from utils import cache_read
    st_ = cache_read(f"wp_status_{name}", 24 * 365)
    cls = "unk" if not st_ else ("ok" if st_.get("ok") else "bad")
    tip = ("WordPress guardado, sin probar" if not st_ else
           f"Rank Math conectado: {st_.get('n', 0)} palabras clave" if st_.get("ok") else "WordPress: no conecta")
    return f'<span class="pill {cls}" title="{html.escape(tip)}">WP</span>'

def can_create_posts(name):
    """Hay credenciales de WordPress y la última prueba de conexión no falló."""
    if not (get_env_value(name, "WP_USER") and get_env_value(name, "WP_APP_PASSWORD")):
        return False
    from utils import cache_read
    return (cache_read(f"wp_status_{name}", 24 * 365) or {}).get("ok", True)

def count_caps(name):
    d = os.path.join(BASE_DIR, "capturas", name)
    if not os.path.isdir(d): return 0
    return sum(1 for e in os.listdir(d) if e.lower().endswith((".png", ".jpg", ".jpeg")))

def client_words(name):
    """Word de posts ya creados para el cliente, más recientes primero."""
    d = os.path.join(get_output_dir(), "para_cliente", name)
    if not os.path.isdir(d): return []
    fs = [os.path.join(d, e) for e in os.listdir(d) if e.lower().endswith(".docx")]
    return sorted(fs, key=os.path.getmtime, reverse=True)

def get_client_data(name):
    ga4_id, sc_url = "", ""
    with open(ENV_PATH,"r",encoding="utf-8") as f:
        for line in f:
            m1 = re.match(rf"\s*GA4_PROPERTY_ID_{name}\s*=\s*(\S+)", line)
            m2 = re.match(rf"\s*SEARCH_CONSOLE_URL_{name}\s*=\s*(\S+)", line)
            if m1: ga4_id = m1.group(1)
            if m2: sc_url = m2.group(1)
    return ga4_id, sc_url

def delete_client(name):
    """Quita solo las líneas de este cliente (nombre exacto: borrar ANA no toca ANA_ISABEL)."""
    own = re.compile(rf"\s*(GA4_PROPERTY_ID|SEARCH_CONSOLE_URL|LOGO_URL|GOOGLE_ADS_CUSTOMER_ID|ADS_EN_INFORME|"
                     rf"WEB_EN_INFORME|KEYWORDS_OBJETIVO|WP_MCP|WP_USER|WP_APP_PASSWORD|WP_URL)_{name}\s*="
                     rf"|\s*#\s*---\s*Cliente:\s*{name}\s*---")
    with open(ENV_PATH,"r",encoding="utf-8") as f:
        lines = f.readlines()
    write_env(ENV_PATH, "".join(l for l in lines if not own.match(l)))

def update_client(old_name, new_ga4, new_sc, new_logo=""):
    with open(ENV_PATH,"r",encoding="utf-8") as f:
        content = f.read()
    content = re.sub(rf"(GA4_PROPERTY_ID_{old_name}\s*=\s*)\S+", r"\g<1>" + new_ga4, content)
    content = re.sub(rf"(SEARCH_CONSOLE_URL_{old_name}\s*=\s*)\S+", r"\g<1>" + new_sc, content)
    if new_logo:
        if re.search(rf"(?m)^\s*LOGO_URL_{old_name}\s*=.*$", content):
            content = re.sub(rf"(?m)^\s*LOGO_URL_{old_name}\s*=.*$", f"LOGO_URL_{old_name}={new_logo}", content)
        else:
            content = re.sub(rf"(SEARCH_CONSOLE_URL_{old_name}\s*=\s*\S+)",
                             r"\1" + f"\nLOGO_URL_{old_name}={new_logo}", content)
    write_env(ENV_PATH, content)

st.set_page_config(page_title="SEO Reports - Inpulsia", page_icon="https://inpulsia.es/wp-content/uploads/2025/12/favicon-inpulsia.png", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)
now = datetime.now()
prev_month = now.month-1 if now.month>1 else 12
prev_year  = now.year if now.month>1 else now.year-1
clients = load_clients()

status_all = ac.load_status()
_states = [ac.state_of(status_all.get(c)) for c in clients]
n_ok, n_bad, n_unk = _states.count("ok"), _states.count("error"), _states.count("unknown")
_ia_used, _ia_limit = gemini_usage_today()
_ia_left = max(0, _ia_limit - _ia_used)
_ia_cls = "bad" if _ia_left == 0 else ""
# Estado de credenciales: se prueba Ads con el primer cliente marcado (o con Customer ID)
_ads_ids = [get_ads_id(c) for c in sorted(clients, key=lambda c: not get_ads_flag(c))]
_cred = credentials_status(next((x for x in _ads_ids if x), ""))
with st.container(key="cabecera", horizontal=True, vertical_alignment="center"):
    st.markdown('<div class="hdr"><img src="https://inpulsia.es/wp-content/uploads/2025/12/inpulsia-logo-2.png" alt="Inpulsia"><div class="hdr-st">'
                + "".join(f'<span class="pill {st_}" title="{html.escape(d)}">{"✓" if st_ == "ok" else "!"} {lbl}</span>' for lbl, st_, d in _cred)
                + '</div></div>', unsafe_allow_html=True)
    if st.button("⚙ Config", key="toggle_config", width="content"):
        st.session_state["show_config"] = not st.session_state.get("show_config", False)
for _lbl, _st, _d in _cred:
    if _st == "bad":
        st.caption(f"⚠️ {_lbl}: {_d}")

st.markdown(f'''<div class="toprow"><p class="toprow-title">Informes SEO · <span>{MESES[prev_month]} {prev_year}</span></p><div class="stats">
<div class="stat"><span class="stat-n">{n_ok}<small>/{len(clients)}</small></span><span class="stat-l">Con acceso</span></div>
<div class="stat"><span class="stat-n {'bad' if n_bad else 'mut'}">{n_bad}</span><span class="stat-l">Con error</span></div>
<div class="stat"><span class="stat-n {'mut' if n_unk == 0 else ''}">{n_unk}</span><span class="stat-l">Sin verificar</span></div>
<div class="stat"><span class="stat-n {_ia_cls}">{_ia_left}<small>/{_ia_limit}</small></span><span class="stat-l">Gemini hoy</span></div>
</div></div>''', unsafe_allow_html=True)

if st.session_state.get("show_config"):
    st.markdown('<div class="card"><p class="card-t">Configuración</p>', unsafe_allow_html=True)
    st.markdown("**Carpeta de salida**")
    _dc1, _dc2, _dc3 = st.columns([3, 1, 1])
    with _dc1:
        _out_dir = st.text_input("Carpeta", value=get_output_dir(), label_visibility="collapsed")
    with _dc2:
        if st.button("Examinar", key="cfg_pick_dir", use_container_width=True):
            _picked = pick_folder()
            if _picked:
                set_output_dir(_picked)
                st.rerun()
            else:
                st.caption("Selección cancelada.")
    with _dc3:
        if st.button("Guardar", key="cfg_save_dir", use_container_width=True):
            set_output_dir(_out_dir)
            st.success(f"Guardado: {_out_dir}")
    st.divider()
    st.markdown("**Insights con IA**")
    _cur_ia = get_ia_enabled()
    _ia_on = st.checkbox("Usar IA en conclusiones", value=_cur_ia, key="cfg_ia_toggle")
    if _ia_on != _cur_ia:
        set_ia_enabled(_ia_on)
    if _ia_on:
        st.markdown("**Gemini (gratis)**")
        _gc1, _gc2 = st.columns([3, 1])
        with _gc1:
            _gemini_key = st.text_input("Clave Gemini", value=get_gemini_key(), type="password",
                                         placeholder="AIzaSy...", key="cfg_gemini_key", label_visibility="collapsed")
        with _gc2:
            if st.button("Guardar", key="cfg_save_gemini", use_container_width=True):
                set_gemini_key(_gemini_key)
                st.rerun()
        if get_gemini_key():
            st.caption(f"Gemini: {get_gemini_key()[:12]}…  ·  Motor principal (gratis)")
            _used, _limit = gemini_usage_today()
            _left = _limit - _used
            if _left <= 0:
                if get_api_key():
                    st.info("Sin cuota de Gemini hoy: los informes usarán Claude Haiku como respaldo.")
                else:
                    st.error("⛔ Sin cuota de Gemini hoy (429). Las notas IA, conclusiones y resumen saldrán como texto genérico hasta el reinicio diario.")
            elif _left <= 3:
                st.warning(f"Gemini hoy: {_used}/{_limit} usadas · quedan {_left}")
            else:
                st.caption(f"Gemini hoy: {_used}/{_limit} usadas · quedan {_left}")
        else:
            st.caption("Obtén una clave gratis en aistudio.google.com → API Keys")
        st.markdown("**Claude Haiku (respaldo automático cuando Gemini se agota)**")
        _kc1, _kc2 = st.columns([3, 1])
        with _kc1:
            _api_key = st.text_input("Clave Anthropic", value=get_api_key(), type="password",
                                      placeholder="sk-ant-...", key="cfg_api_key", label_visibility="collapsed")
        with _kc2:
            if st.button("Guardar", key="cfg_save_key", use_container_width=True):
                set_api_key(_api_key)
                st.rerun()
        if get_api_key():
            st.caption(f"Claude: {get_api_key()[:12]}…  ·  Fallback si Gemini falla")
    else:
        st.caption("IA desactivada — se usarán conclusiones genéricas.")
    st.divider()
    st.markdown("**Google Drive**")
    try:
        from upload_drive import is_connected as _drive_connected, authorize as _drive_authorize
        _conn = _drive_connected()
    except Exception as _e:
        _drive_connected = _drive_authorize = None
        _conn = False
        st.caption(f"Drive no disponible: {_e}")
    if _drive_authorize is not None:
        if _conn:
            st.caption("✅ Conectado · los informes se subirán a tu Drive")
            if st.button("Reconectar Drive", key="cfg_drive_reconnect"):
                with st.spinner("Abriendo navegador para autorizar…"):
                    ok = _drive_authorize()
                credentials_status.clear()
                st.success("Drive reconectado.") if ok else st.error("No se pudo autorizar.")
                st.rerun()
        else:
            st.caption("No conectado. Autoriza una vez para subir informes a tu Drive.")
            if st.button("Conectar Drive", type="primary", key="cfg_drive_connect"):
                with st.spinner("Abriendo navegador para autorizar…"):
                    ok = _drive_authorize()
                credentials_status.clear()
                st.success("Drive conectado.") if ok else st.error("Falta credenciales/credentials.json o se canceló.")
                st.rerun()
    st.markdown('</div>', unsafe_allow_html=True)

# ── Preferencias recordadas entre sesiones ──
_prefs = load_prefs()
for _k, _v in _prefs.items():
    st.session_state.setdefault(_k, _v)

tab1, tab3, tab2 = st.tabs(["Generar informe", "Estado del mes", "Clientes"], key="tabs", on_change="rerun")


def status_icon(c):
    return {"ok": "✅", "error": "❌", "unknown": "⚪"}[ac.state_of(status_all.get(c))]


def preflight(sel, month, year):
    """Revisa acceso y datos de cada cliente antes de generar. Devuelve {cliente: [(nivel, texto)]}."""
    ac.load_env()
    issues = {}
    prog = st.progress(0.0, text="Comprobando datos...")
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {c: pool.submit(ac.sanity_check, c, month, year) for c in sel}
        for i, (c, f) in enumerate(futs.items(), 1):
            prog.progress(i / len(futs), text=f"Comprobando datos · {c} ({i}/{len(futs)})")
            try:
                issues[c] = f.result()
            except Exception as e:
                issues[c] = [("error", str(e)[:120])]
    prog.empty()
    return issues


def show_warns(warns):
    """Avisos del informe (secciones que salieron incompletas) en un desplegable."""
    if warns:
        with st.expander(f"⚠️ {len(warns)} aviso(s): revisa antes de enviar", expanded=False):
            st.markdown("\n".join(f"- {html.escape(w.lstrip('⚠️❌ ').strip())}" for w in warns))


def show_drops(drops):
    """Caídas del mes, siempre a la vista: el informe del cliente no las menciona."""
    if drops:
        st.warning("**Caídas del mes · solo para ti, no salen en el informe**\n\n"
                   + "\n".join(f"- {d}" for d in drops), icon="📉")


def launch_proposals(done, params):
    """Con los informes ya guardados, lanza aparte los posts y Marketing. Un fallo aquí no toca el informe."""
    for tipo, sel in (("web", params.get("web_posts", ())), ("marketing", params.get("marketing", ()))):
        for c, r in done:
            if c in sel and r["rc"] == 0 and r["propuestas"].get(tipo):
                try:
                    pp.lanzar(c, params["month"], params["year"], tipo)
                except Exception as e:
                    r["warns"].append(f"⚠️ {PROPOSALS[tipo]['titulo']}: no se ha podido lanzar ({type(e).__name__}); usa su botón, más abajo.")


def _posts_detail(c, month, year, s):
    for p in s["posts"]:
        wp = p.get("wp")
        if not wp:
            continue
        st.markdown(f"[{html.escape(p['post']['titulo'])}]({wp['edit']})")
        todo = wp.get("falta", []) + [f"Revisar: {a}" for a in p["post"].get("avisos", [])]
        if todo:
            with st.expander(f"Antes de publicar ({len(todo)})", expanded=False):
                st.markdown("\n".join(f"- {html.escape(t)}" for t in todo))


def _marketing_detail(c, month, year, s):
    path = s["datos"].get("resultado", "")
    if s["estado"] == "en_marcha" or not path or not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        text = f.read()
    d = s["datos"]["analisis"]
    with st.expander(f"{len(d['prioridades'])} prioridades · {len(d['negativas'])} negativas · {len(s['datos']['anuncios'])} anuncios · "
                     f"{len(d['pedidos'])} pedido{'' if len(d['pedidos']) == 1 else 's'} a web", expanded=False):
        st.markdown(re.sub(r"(?m)^##", "####", text.split("\n", 1)[-1]))   # títulos más pequeños que en el archivo
    st.download_button("Descargar", text.encode("utf-8"), file_name=os.path.basename(path), mime="text/markdown", key=f"mk_dl_{c}")
    if pp.desfasado(c, month, year):
        st.caption("El informe se ha vuelto a generar después de hacer Marketing.")
        if st.button("Rehacer con los datos nuevos", key=f"mk_redo_{c}"):
            ac.load_env()
            pp.lanzar(c, month, year, "marketing", "--rehacer")
            st.rerun()


# Trabajos opcionales tras el informe: cada uno en su tarjeta y con su propio proceso
PROPOSALS = {
    "web": {"titulo": "Posts en WordPress", "key": "posts_wp", "ok": can_create_posts, "detalle": _posts_detail,
            "boton": "Crear posts en borrador", "hecho": "borradores creados", "nada": "sin crear",
            "texto": "Opcional. Claude redacta los posts del archivo de propuestas y se guardan en borrador; publicar es cosa tuya."},
    "marketing": {"titulo": "Marketing", "key": "marketing_card", "ok": lambda c: bool(get_ads_flag(c) and get_ads_id(c)), "detalle": _marketing_detail,
                  "boton": "Hacer Marketing", "hecho": "propuestas listas", "nada": "sin hacer",
                  "texto": "Opcional. Prioridades, palabras negativas, anuncios y pedidos a Diseño web. En Google Ads no se cambia nada: lo aplicas tú."},
}


def _proposal_rows(tipo, sel, month, year, polling):
    cfg, running = PROPOSALS[tipo], False
    for c in sel:
        s = pp.estado(c, month, year, tipo)
        running |= s["estado"] == "en_marcha"
        c1, c2 = st.columns([3, 1.4], vertical_alignment="center")
        icon = {"hecho": "✅", "error": "❌", "en_marcha": "⏳"}.get(s["estado"], "·")
        text = {"hecho": cfg["hecho"], "error": "no se ha completado", "en_marcha": s["paso"]}.get(s["estado"], cfg["nada"])
        c1.markdown(f"{icon} **{display_name(c)}** · {html.escape(text)}")
        if s["estado"] in ("", "error"):
            if c2.button("Reintentar" if s["estado"] else cfg["boton"], key=f"{tipo}_run_{c}", use_container_width=True):
                ac.load_env()
                pp.lanzar(c, month, year, tipo)
                st.rerun()
        if s["estado"] == "error":
            for a in s["avisos"][-3:]:
                st.caption(f"⚠️ {html.escape(a)}")
        cfg["detalle"](c, month, year, s)
    if polling and not running:
        st.rerun()   # ha terminado: se repinta sin refresco automático


def show_proposals(tipo, sel, month, year):
    """Tarjeta opcional: solo si el cliente tiene acceso y hay archivo de propuestas de ese mes."""
    cfg = PROPOSALS[tipo]
    sel = [c for c in sel if cfg["ok"](c) and (pp.propuesta(c, month, year, tipo) or pp.estado(c, month, year, tipo)["estado"])]
    if not sel:
        return
    polling = any(pp.estado(c, month, year, tipo)["estado"] == "en_marcha" for c in sel)
    with st.container(key=cfg["key"]):
        st.markdown(f'<p class="card-t">{cfg["titulo"]} · {MESES[month]} {year}</p>', unsafe_allow_html=True)
        st.caption(cfg["texto"])
        st.fragment(_proposal_rows, run_every=3 if polling else None)(tipo, sel, month, year, polling)


def mark_done(results, month, year):
    """Apunta los informes hechos en «Estado del mes». Si no se puede escribir, el informe vale igual."""
    try:
        for c, r in results:
            if r["rc"] == 0:
                ei.informe_generado(c, month, year)
    except OSError as e:
        st.caption(f"⚠️ No se ha podido apuntar el estado del mes: {e}")


def execute_batch(sel, params, keep=None):
    """Genera los informes de `sel`. keep: resultados de una tanda anterior que se conservan
    (al reintentar los fallidos, los que ya salieron bien siguen en la lista)."""
    month, year, opts, budget = params["month"], params["year"], params["opts"], params["ai_budget"]
    n = len(sel)
    ac.load_env()   # los informes heredan este entorno: que sea el .env de ahora
    st.session_state.pop("last_report", None)
    st.session_state.pop("last_batch", None)

    def env_for(i):
        extra = {}
        # Sin cuota de Gemini: no se hace la llamada, pero sí se reutiliza una respuesta guardada
        if budget is not None and i >= budget:
            extra["IA_SIN_LLAMADAS"] = "true"
        if sel[i] in params.get("web_posts", ()):   # sin Ads marcado, el archivo WEB hay que pedirlo
            extra[f"WEB_EN_INFORME_{sel[i]}"] = "true"
        return dict(os.environ, **extra) if extra else None

    if n == 1 and not keep:
        c = sel[0]
        with st.status(f"Procesando {display_name(c)} - {MESES[month]} {year}...", expanded=True) as status:
            r = run_report(main_cmd(c, month, year, *opts), st.empty(), env=env_for(0))
            if r["rc"] == 0:
                status.update(label="Informe generado", state="complete")
                mark_done([(c, r)], month, year)
                st.session_state["last_report"] = {"client": display_name(c), "month": MESES[month], "year": year,
                                                   "filepath": r["filepath"], "drive_url": r["drive_url"],
                                                   "propuestas": r["propuestas"], "warns": r["warns"], "drops": r["drops"]}
                launch_proposals([(c, r)], params)
                return
            status.update(label="Error al generar", state="error")
        st.session_state["last_batch"] = {"results": [(c, r)], "params": params}
        return

    prog = st.progress(0.0, text=f"Generando {n} informes ({min(n, BATCH_WORKERS)} a la vez)...")
    rows = {c: st.empty() for c in sel}
    shown = {}

    def tick(res, running):
        done = sum(1 for r in res.values() if r["rc"] is not None)
        prog.progress(done / n, text=f"{done}/{n} informes · {len(running)} en marcha")
        for c, r in res.items():
            if r["rc"] is not None:
                icon, txt = ("✅", "listo") if r["rc"] == 0 else ("❌", "error")
            elif c in running:
                icon, txt = "⏳", r["step"] or "empezando"
            else:
                icon, txt = "·", "en cola"
            line = f"{icon} **{display_name(c)}** · {html.escape(txt)}"
            if shown.get(c) != line:
                rows[c].markdown(line)
                shown[c] = line

    res = run_parallel([(c, main_cmd(c, month, year, *opts), env_for(i)) for i, c in enumerate(sel)], tick)
    prog.empty()
    for ph in rows.values():
        ph.empty()
    mark_done(res.items(), month, year)
    st.session_state["last_batch"] = {"results": list(keep or []) + [(c, res[c]) for c in sel], "params": params}
    launch_proposals([(c, res[c]) for c in sel], params)


def show_batch(batch):
    """Resultado de la última tanda: estado de cada informe, avisos y «Reintentar los fallidos».
    Vive en la sesión para que sus botones sigan funcionando tras pulsarlos."""
    results, params = batch["results"], batch["params"]
    n, ok = len(results), [(c, r) for c, r in results if r["rc"] == 0]
    failed = [c for c, r in results if r["rc"] != 0]
    drive_msg = " y subidos a Drive" if params["upload_drive"] else ""
    (st.success if not failed else st.warning)(f"{len(ok)}/{n} informes generados{drive_msg}.")
    for c, r in results:
        link = f" · [Abrir en Drive]({r['drive_url']})" if r["drive_url"] else ""
        fname = f" · `{os.path.basename(r['filepath'])}`" if r["filepath"] else ""
        if r["filepath"] and os.path.exists(r["filepath"].rsplit(".", 1)[0] + ".pdf"):
            fname += " + PDF"
        icon = "❌" if r["rc"] != 0 else ("⚠️" if r["warns"] else "✅")
        st.markdown(f"{icon} **{display_name(c)}**{fname}{link}")
        if r["rc"] != 0:
            with st.expander("Registro del error", expanded=False):
                st.code("\n".join(r["lines"][-14:]) or "Sin salida", language=None)
        else:
            show_drops(r.get("drops"))
            show_warns(r["warns"])
    if failed and st.button(f"Reintentar los fallidos ({len(failed)})", type="primary",
                            use_container_width=True, key="retry_failed"):
        retry = dict(params)
        if retry["ai_budget"] is not None:  # la cuota que queda ahora, no la de la tanda original
            retry["ai_budget"] = max(0, GEMINI_DAILY_LIMIT - gemini_usage())
        execute_batch(failed, retry, keep=ok)
        st.rerun()
    _dirs = {os.path.dirname(r["filepath"]) for _, r in ok if r["filepath"]}
    props = [path for _, r in ok for path in r["propuestas"].values()]
    if len(_dirs) == 1 and st.button("Abrir carpeta de informes", use_container_width=True, key="open_batch_dir"):
        subprocess.run(["open", next(iter(_dirs))])
    if props:
        st.caption(f"📝 {len(props)} archivo(s) de propuestas internos (Web y Marketing) en `{os.path.dirname(props[0])}`")
        if st.button("Abrir carpeta de propuestas", use_container_width=True, key="open_props_dir"):
            subprocess.run(["open", os.path.dirname(props[0])])


with tab1:
    if not clients:
        st.warning("No hay clientes configurados.")
    else:
        # ── 1 · Clientes (tanda) ──
        if "sel_clients" not in st.session_state:
            st.session_state["sel_clients"] = clients[:1]
        else:  # descarta clientes borrados/renombrados desde la última selección
            st.session_state["sel_clients"] = [c for c in st.session_state["sel_clients"] if c in clients]
        with st.container(key="paso1"):
            st.markdown('<p class="card-t">Clientes y mes</p>', unsafe_allow_html=True)
            _sa1, _sa5, _sa2, _sa4, _sa3 = st.columns(5)
            with _sa1:
                if st.button("Seleccionar todos", use_container_width=True, key="sel_all"):
                    st.session_state["sel_clients"] = clients
            with _sa5:
                if st.button("Pendientes del mes", use_container_width=True, key="sel_pend",
                             help="Los que aún no tienen el informe del mes elegido abajo"):
                    _est = ei.estados(clients, st.session_state.get("gen_month", prev_month),
                                      st.session_state.get("gen_year", prev_year), get_output_dir())
                    st.session_state["sel_clients"] = [c for c in clients if _est[c] == "pendiente"]
            with _sa2:
                if st.button("Solo con acceso OK", use_container_width=True, key="sel_ok"):
                    st.session_state["sel_clients"] = [c for c in clients if ac.state_of(status_all.get(c)) == "ok"]
            with _sa4:
                if st.button("Solo con Ads", use_container_width=True, key="sel_ads"):
                    st.session_state["sel_clients"] = [c for c in clients if get_ads_flag(c)]
            with _sa3:
                if st.button("Ninguno", use_container_width=True, key="sel_none"):
                    st.session_state["sel_clients"] = []
            sel_clients = st.multiselect("Clientes", clients, key="sel_clients",
                                         format_func=lambda c: f"{status_icon(c)} {display_name(c)}", label_visibility="collapsed")
            if n_bad or n_unk:
                st.caption(f"❌ {n_bad} con error de acceso · ⚪ {n_unk} sin verificar — usa «Verificar todos» en la pestaña Clientes.")
            _marked = [c for c in sel_clients if get_ads_flag(c) and get_ads_id(c)]
            st.session_state.setdefault("gen_month", prev_month)   # sin «index»: «Preparar los pendientes» los fija
            st.session_state.setdefault("gen_year", prev_year)
            col1, col2 = st.columns(2)
            with col1:
                month = st.selectbox("Mes", list(MESES.keys()), format_func=lambda m: MESES[m], key="gen_month")
            with col2:
                years = list(range(now.year, now.year-4, -1))
                year = st.selectbox("Año", years, key="gen_year")

        # Todo lo demás, plegado: lo que se salga de lo habitual se ve en el resumen de encima del botón
        with st.container(key="masopc"), st.expander("Más opciones"):
            design_opt = st.selectbox("Diseño", ["Inpulsia 2", "Inpulsia 1"], key="design")
            design_val = {"Inpulsia 1": "inpulsia1", "Inpulsia 2": "inpulsia2"}[design_opt]
            sections_sel = st.multiselect("Secciones", ALL_SECTIONS, format_func=lambda s:SECTION_LABELS[s], key="sections")
            _nc1, _nc2, _nc3 = st.columns([1, 1, 1], vertical_alignment="center")
            with _nc1:
                include_notes = st.checkbox("Incluir notas IA", key="include_notes")
            with _nc2:
                notes_level_opt = st.selectbox("Nivel de notas", ["Analítico", "Positivo"], key="notes_level", label_visibility="collapsed")
                notes_level = {"Analítico": "analitico", "Positivo": "positivo"}[notes_level_opt]
            with _nc3:
                upload_drive = st.checkbox("Subir a Google Drive", key="upload_drive")
            new_ai = st.checkbox("Redactar de nuevo con IA", value=False, key="new_ai",
                                 help="Si este informe ya se generó con los mismos datos, se reutiliza el texto de IA "
                                      "guardado y no se gasta cuota. Marca esto para pedir una redacción nueva.")
            # Solo aparece con WordPress conectado. Desmarcada por defecto y no se recuerda entre sesiones
            _wp_sel = [c for c in sel_clients if can_create_posts(c)]
            web_posts = bool(_wp_sel) and st.checkbox(
                "Al terminar, crear los posts en borrador en WordPress", value=False, key="web_posts",
                help="Con el informe ya guardado, Claude redacta los 2 posts propuestos y los deja en borrador con su SEO. "
                     "Usa tu plan de Claude y nunca publica. Si falla, el informe no se ve afectado.")
            if web_posts and len(_wp_sel) < len(sel_clients):
                st.caption("Solo en los clientes con WordPress conectado: " + ", ".join(display_name(c) for c in _wp_sel))
            _mk_sel = [c for c in sel_clients if PROPOSALS["marketing"]["ok"](c)]
            do_marketing = bool(_mk_sel) and st.checkbox(
                "Al terminar, hacer Marketing", value=False, key="do_marketing",
                help="Con el informe ya guardado, Claude prepara las prioridades del mes, las palabras negativas, anuncios nuevos y los "
                     "pedidos a Diseño web. Google Ads es de solo lectura: lo aplicas tú. Si falla, el informe no se ve afectado.")
            if do_marketing and len(_mk_sel) < len(sel_clients):
                st.caption("Solo en los clientes con Google Ads: " + ", ".join(display_name(c) for c in _mk_sel))
            boost_opt = st.segmented_control("Ajuste de datos", list(BOOSTS), default="Datos reales",
                                             required=True, key="boost")
            boost_val = BOOSTS[boost_opt]
            if boost_val != "1.0":
                # Un ajuste activo se ve distinto de «Datos reales» para no dejarlo puesto sin querer
                st.markdown('<style>.st-key-boost button[kind$="Active"]{background:rgba(255,112,67,.14)!important;'
                            'border-color:#FF7043!important;}.st-key-boost button[kind$="Active"] p{color:#FF9A76!important;}</style>',
                            unsafe_allow_html=True)
                st.caption(f"Cifras del informe × {boost_val.replace('.', ',')} · el archivo de propuestas usa los datos reales")

            if _marked:
                st.caption(f"📣 Google Ads + archivo de propuestas en {len(_marked)} de {len(sel_clients)} cliente(s) "
                           f"({', '.join(display_name(c) for c in _marked[:5])}{'…' if len(_marked) > 5 else ''}) · +{len(_marked)} llamada(s) de Gemini, sin respaldo de pago")

        # ── cuota de IA: estimación y reparto ──
        _n_sel = len(sel_clients)
        _claude_backup = bool(get_api_key())
        ia_active = get_ia_enabled() and (bool(get_gemini_key()) or _claude_backup)
        ai_budget = None
        _over = max(0, _n_sel - _ia_left)
        if ia_active and _over:
            if _claude_backup:
                st.info(f"Gemini cubre {min(_n_sel, _ia_left)} informe(s) hoy; los {_over} restantes usarán Claude Haiku como respaldo (unos céntimos en total).")
            else:
                st.warning(f"⛔ Quedan {_ia_left} llamadas de Gemini hoy y esta tanda necesita {_n_sel} (1 por informe). "
                           f"{_over} informe(s) saldrían con texto genérico.")
                if st.checkbox("Generar sin IA los que superen la cuota", value=True, key="skip_ai_over_quota"):
                    ai_budget = _ia_left
        if _n_sel:
            # Resumen de la tanda en una línea, justo encima del botón
            _calls = _n_sel + len(_marked)
            if not ia_active:
                _ia_txt = "sin IA"
            elif _claude_backup and _over:
                _ia_txt = f"IA: {min(_n_sel, _ia_left)} con Gemini + {_over} con Claude"
            elif ai_budget is not None:
                _ia_txt = f"IA en {min(_n_sel, _ia_left)} de {_n_sel} (quedan {_ia_left})"
            else:
                _ia_txt = f"{_calls} llamada{'s' if _calls != 1 else ''} de IA (quedan {_ia_left})"
            _parts = [f"{_n_sel} informe{'s' if _n_sel != 1 else ''}", f"<b>{MESES[month]} {year}</b>", design_opt, _ia_txt]
            if _marked:
                _parts.append(f"{len(_marked)} con Ads")
            if boost_val != "1.0":
                _parts.append(f'<span class="warn">ajuste {boost_opt}</span>')
            if len(sections_sel) < len(ALL_SECTIONS):
                _parts.append(f"{len(sections_sel)} de {len(ALL_SECTIONS)} secciones")
            if not include_notes:
                _parts.append("sin notas")
            if new_ai:
                _parts.append("texto nuevo")
            if upload_drive:
                _parts.append("a Drive")
            _parts += [t for on, t in ((web_posts, "+ posts en borrador"), (do_marketing, "+ Marketing")) if on]
            st.markdown(f'<div class="summary">{" · ".join(_parts)}</div>', unsafe_allow_html=True)

        _cur_prefs = {k: st.session_state.get(k, v) for k, v in PREF_DEFAULTS.items()}
        if _cur_prefs != _prefs:
            save_prefs(_cur_prefs)

        _btn_label = "Generar informe" if _n_sel == 1 else f"Generar {_n_sel} informes" if _n_sel > 1 else "Selecciona al menos un cliente"
        _gen = st.button(_btn_label, type="primary", use_container_width=True, disabled=_n_sel == 0)
        _opts = ["--boost", boost_val, "--sections", ",".join(sections_sel), "--design", design_val, "--notes-level", notes_level]
        if not include_notes:
            _opts.append("--no-notes")
        if upload_drive:
            _opts.append("--upload-drive")
        if new_ai:
            _opts.append("--new-ai")
        params = {"month": month, "year": year, "opts": _opts, "ai_budget": ai_budget, "upload_drive": upload_drive,
                  "web_posts": _wp_sel if web_posts else [], "marketing": _mk_sel if do_marketing else []}

        if _gen:
            st.session_state.pop("pending", None)
            issues = preflight(sel_clients, month, year)
            flagged = {c: v for c, v in issues.items() if any(l in ("warn", "error") for l, _ in v)}
            if flagged:
                st.session_state["pending"] = {"clients": list(sel_clients), "issues": flagged, "params": params}
            else:
                for t in sorted({t for v in issues.values() for l, t in v if l == "info"}):
                    st.info(t)
                execute_batch(sel_clients, params)

        pending = st.session_state.get("pending")
        pend_box = st.empty()
        if pending:
            fl = pending["issues"]
            keep = [c for c in pending["clients"] if c not in fl]
            with pend_box.container():
                st.warning(f"{len(fl)} de {len(pending['clients'])} cliente(s) con datos sospechosos o sin acceso. Revisa antes de generar:")
                for c, v in fl.items():
                    lines = "".join(f"<div class='cli-err'>{'❌' if l == 'error' else '⚠️'} {html.escape(t)}</div>" for l, t in v if l != "info")
                    st.markdown(f"<div class='cli'><span class='cli-n'>{c}</span>{lines}</div>", unsafe_allow_html=True)
                _pb1, _pb2, _pb3 = st.columns(3)
                with _pb1:
                    go_all = st.button("Generar todos igualmente", use_container_width=True, key="pend_all")
                with _pb2:
                    go_ok = st.button(f"Omitir los marcados ({len(keep)})", use_container_width=True, key="pend_skip", disabled=not keep)
                with _pb3:
                    cancel = st.button("Cancelar", use_container_width=True, key="pend_cancel")
            if go_all or go_ok or cancel:
                st.session_state.pop("pending", None)
                pend_box.empty()
                if not cancel:
                    execute_batch(pending["clients"] if go_all else keep, pending["params"])

    batch = st.session_state.get("last_batch")
    if batch:
        show_batch(batch)

    report = st.session_state.get("last_report")
    if report:
        fname = os.path.basename(report["filepath"]) if report["filepath"] else ""
        drive_html = f' · <a href="{report["drive_url"]}" target="_blank" style="color:var(--green);text-decoration:none;">Abrir en Drive</a>' if report.get("drive_url") else ""
        st.markdown(f'''<div class="result"><div class="result-tx"><p class="result-t">Informe listo · {report["client"]}</p><p class="result-s">{report["month"]} {report["year"]} · {fname}{drive_html}</p></div></div>''', unsafe_allow_html=True)
        show_drops(report.get("drops"))
        show_warns(report.get("warns"))
        if report["filepath"] and os.path.exists(report["filepath"]):
            pdf_path = report["filepath"].rsplit(".", 1)[0] + ".pdf"
            has_pdf = os.path.exists(pdf_path)
            cols = st.columns(3 if has_pdf else 2)
            with cols[0]:
                with open(report["filepath"],"rb") as f:
                    st.download_button("Descargar PPTX", f.read(), file_name=fname,
                                       mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                                       use_container_width=True)
            if has_pdf:
                with cols[1]:
                    pdf_fname = os.path.basename(pdf_path)
                    with open(pdf_path,"rb") as f:
                        st.download_button("Descargar PDF", f.read(), file_name=pdf_fname,
                                           mime="application/pdf", use_container_width=True)
            with cols[-1]:
                if st.button("Abrir carpeta",use_container_width=True): subprocess.run(["open",os.path.dirname(report["filepath"])])
        _props = {k: v for k, v in (report.get("propuestas") or {}).items() if v and os.path.exists(v)}
        for _kind, _label in (("web", "🧩 Archivo WEB (agente de Diseño web)"), ("marketing", "📈 Archivo MARKETING (agente de Marketing)")):
            if _kind in _props:
                with open(_props[_kind], "rb") as f:
                    st.download_button(_label, f.read(), file_name=os.path.basename(_props[_kind]),
                                       mime="text/markdown", use_container_width=True, key=f"dl_prop_{_kind}")
        if _props:
            st.caption("Internos: se trabajan en los proyectos de Claude de Diseño web y Marketing. No enviar al cliente.")

    if clients:
        show_proposals("web", sel_clients, month, year)
        show_proposals("marketing", sel_clients, month, year)


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _pill(label, ok):
    return f'<span class="pill {"ok" if ok else "bad"}">{label}</span>'


def _verify_flash(c, entry):
    if ac.state_of(entry) == "ok":
        return ("success", f"{c}: acceso correcto a GA4 y Search Console.")
    return ("error", f"{c} — {ac.error_text(entry)}")


EST_LABELS = {"pendiente": "Pendiente", "generado": "Generado", "revisado": "Revisado", "enviado": "Enviado"}


def _prepare_pending(sel, month, year):
    """Lleva los pendientes a «Generar informe» (en un callback: sus controles ya están pintados)."""
    st.session_state.update(sel_clients=sel, gen_month=month, gen_year=year, tabs="Generar informe")


with tab3:
    if not clients:
        st.caption("No hay clientes todavía.")
    else:
        em1, em2, em3 = st.columns([2, 1.3, 2.2], vertical_alignment="bottom")
        with em1:
            e_month = st.selectbox("Mes", list(MESES), index=prev_month - 1, format_func=lambda m: MESES[m], key="est_month")
        with em2:
            e_year = st.selectbox("Año", years, index=years.index(prev_year), key="est_year")
        _est = ei.estados(clients, e_month, e_year, get_output_dir())
        _cnt = {e: sum(1 for v in _est.values() if v == e) for e in ei.ESTADOS}
        _pend = [c for c in clients if _est[c] == "pendiente"]
        with em3:
            st.button(f"Preparar los {len(_pend)} pendientes" if len(_pend) != 1 else "Preparar el pendiente", type="primary",
                      use_container_width=True, disabled=not _pend, key="est_prepare",
                      on_click=_prepare_pending, args=(_pend, e_month, e_year),
                      help="Los deja elegidos en «Generar informe»; no genera nada todavía")
        _done = len(clients) - _cnt["pendiente"]
        st.progress(_done / len(clients), text=f"{_done} de {len(clients)} hechos · {_cnt['enviado']} enviado{'s' if _cnt['enviado'] != 1 else ''}")
        e_flt = st.segmented_control("Ver", ["todos"] + ei.ESTADOS, default="todos", required=True, key="est_flt", label_visibility="collapsed",
                                     format_func=lambda e: f"Todos {len(clients)}" if e == "todos" else f"{EST_LABELS[e]} {_cnt[e]}")
        _rows = [c for c in clients if e_flt in ("todos", _est[c])]
        if not _rows:
            st.caption("Ningún cliente en ese estado.")

        def _set_estado(c, key):
            ei.marcar(c, e_month, e_year, st.session_state[key])

        with st.container(key="estlista"):
            for c in _rows:
                _k = f"est_{e_year}_{e_month}_{c}"
                st.session_state[_k] = _est[c]   # manda el estado real: puede haber cambiado al generar
                with st.container(key=f"estfila_{_est[c]}_{c}", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                    st.markdown(f'<span class="cli-n">{html.escape(display_name(c))}</span>', unsafe_allow_html=True, width="content")
                    st.segmented_control("Estado", ei.ESTADOS, format_func=EST_LABELS.get, required=True, key=_k,
                                         on_change=_set_estado, args=(c, _k), label_visibility="collapsed", width="content")
        st.caption("«Generado» se marca solo al crear el informe. Si vuelves a generar uno revisado, vuelve a «Generado».")


with tab2:
    _flash = st.session_state.pop("flash", None)
    if _flash:
        getattr(st, _flash[0])(_flash[1])

    tb1, tb2, tb3 = st.columns([3, 2, 2], vertical_alignment="center")
    with tb1:
        q = st.text_input("Buscar", placeholder="Buscar cliente…", key="cli_q", label_visibility="collapsed")
    with tb2:
        flt = st.selectbox("Estado", ["Todos", "Con error", "Sin verificar", "Con acceso", "Con Ads marcado", "Con capturas", "Sin capturas", "Con Customer ID", "Sin Customer ID", "Error en Ads", "Con WordPress", "Sin WordPress"], key="cli_f", label_visibility="collapsed")
    with tb3:
        verify_all = st.button("Verificar todos", type="primary", use_container_width=True, key="verify_all", disabled=not clients)
    if verify_all:
        credentials_status.clear()
        prog = st.progress(0.0, text="Verificando accesos…")
        res = ac.check_and_store(clients, lambda i, n, c: prog.progress(i / n, text=f"Verificando {c} ({i}/{n})"))
        bad = [c for c in clients if ac.state_of(res[c]) == "error"]
        st.session_state["flash"] = (
            ("success", f"Verificados {len(clients)} clientes: todos con acceso.") if not bad else
            ("warning", f"Verificados {len(clients)} clientes: {len(bad)} con error de acceso ({', '.join(bad[:6])}{'…' if len(bad) > 6 else ''})."))
        st.rerun()

    with st.expander("＋ Añadir cliente"):
        _an = st.session_state.setdefault("add_n", 0)
        name_raw = st.text_input("Nombre", placeholder="MITIENDA", key=f"add_name_{_an}")
        c1, c2 = st.columns(2)
        with c1:
            ga4_id = st.text_input("GA4 Property ID", placeholder="510058187", key=f"add_ga4_{_an}")
        with c2:
            sc_url = st.text_input("URL Search Console", placeholder="https://mitienda.com/  o  sc-domain:mitienda.com", key=f"add_sc_{_an}")
        logo_url = st.text_input("Logo (opcional)", placeholder="https://mitienda.com/logo.png", key=f"add_logo_{_an}")
        ads_new = st.text_input("Google Ads Customer ID (opcional)", placeholder="123-456-7890", key=f"add_ads_{_an}")
        ads_flag_new = st.checkbox("Incluir Google Ads y archivo de propuestas en el informe", key=f"add_adsflag_{_an}")
        st.caption("Comparte GA4 y Search Console con **seo-reports@cappuccino.iam.gserviceaccount.com** — GA4: rol Lector · SC: permiso Completo")
        if st.button("Guardar cliente", type="primary", use_container_width=True, key=f"add_save_{_an}"):
            name = re.sub(r"[^A-Z0-9_]","",name_raw.upper().replace(" ","_"))
            errors=[]
            if not name: errors.append("El nombre no puede estar vacio.")
            if name in load_clients(): errors.append(f"El cliente {name} ya existe.")
            if not ga4_id.strip().isdigit(): errors.append("El GA4 Property ID debe ser solo numeros.")
            if not sc_url.strip().startswith(("http://","https://","sc-domain:")): errors.append("La URL debe empezar por https://, http:// o sc-domain:")
            if ads_new.strip() and len(re.sub(r"\D", "", ads_new)) != 10: errors.append("El Customer ID de Google Ads debe tener 10 dígitos.")
            if ads_flag_new and not ads_new.strip(): errors.append("Para incluir Google Ads hace falta el Customer ID.")
            if errors:
                for e in errors: st.error(e)
            else:
                add_client_to_env(name,ga4_id.strip(),sc_url.strip(),logo_url.strip())
                if ads_new.strip(): set_ads_id(name, ads_new)
                if ads_flag_new: set_ads_flag(name, True)
                with st.spinner("Validando acceso..."):
                    entry = ac.check_and_store([name])[name]
                if ac.state_of(entry) == "ok":
                    st.session_state["flash"] = ("success", f"{name} añadido con acceso a GA4 y Search Console.")
                else:
                    st.session_state["flash"] = ("warning", f"{name} guardado, pero sin acceso — {ac.error_text(entry)}")
                st.session_state["add_n"] = _an + 1
                st.rerun()

    if not clients:
        st.caption("No hay clientes todavía.")
    else:
        _states_by = {"Con error": "error", "Sin verificar": "unknown", "Con acceso": "ok"}

        def _match(c):
            if flt == "Todos": return True
            if flt in _states_by: return ac.state_of(status_all.get(c)) == _states_by[flt]
            if flt == "Con Ads marcado": return get_ads_flag(c)
            if flt == "Con capturas": return _caps_by[c] > 0
            if flt == "Sin capturas": return _caps_by[c] == 0
            if flt == "Con Customer ID": return bool(get_ads_id(c))
            if flt == "Sin Customer ID": return not get_ads_id(c)
            if flt == "Error en Ads": return bool(ac.ads_error_text(status_all.get(c)))
            if flt == "Con WordPress": return bool(get_env_value(c, "WP_APP_PASSWORD"))
            if flt == "Sin WordPress": return not get_env_value(c, "WP_APP_PASSWORD")
            return True
        _sites = load_client_sites()
        _caps_by = {c: count_caps(c) for c in clients}
        shown = [c for c in clients if (not q.strip() or _norm(q) in _norm(c + _sites.get(c, ""))) and _match(c)]
        _ads_by = {c: get_ads_id(c) for c in clients}
        _flag_by = {c: get_ads_flag(c) for c in clients}
        st.caption(f"Mostrando {len(shown)} de {len(clients)} · {sum(1 for c in clients if _ads_by[c])} con Google Ads · "
                   f"{sum(1 for c in clients if _flag_by[c])} con Ads en el informe · "
                   f"{sum(1 for c in clients if _caps_by[c])} con capturas. "
                   "«Ads en informe» añade Google Ads y genera los archivos de marketing y de diseño web; con capturas se genera también el de diseño web.")

        def _toggle_ads(c):
            on = st.session_state[f"adsrow_{c}"]
            set_ads_flag(c, on)
            st.session_state.pop(f"edit_adsflag_{c}", None)  # que el formulario de edición no guarde el valor anterior
            credentials_status.clear()
            st.session_state["flash"] = ("success", f"{display_name(c)}: Google Ads y propuestas "
                                         f"{'incluidos en' if on else 'quitados del'} informe.")

        for c in shown:
            entry = status_all.get(c)
            ads_id = _ads_by[c]
            if entry:
                pills = _pill("GA4", entry["ga4"]["ok"]) + _pill("SC", entry["sc"]["ok"])
            else:
                pills = '<span class="pill unk">Sin verificar</span>'
            if ads_id:
                # Con Customer ID: verde/rojo si ya se verificó el acceso a Ads, gris si aún no
                _ads_st = ("ok" if entry["ads"]["ok"] else "bad") if entry and entry.get("ads") else "unk"
                pills += f'<span class="pill {_ads_st}">ADS · {html.escape(fmt_customer_id(ads_id))}</span>'
            pills += wp_pill(c)
            _nc = _caps_by[c]
            if _nc:
                pills += f'<span class="pill ok">CAPTURAS · {_nc}</span>'
            if entry:
                pills += f'<span class="cli-age">{ac.age_label(entry)}</span>'
            err = "".join(f'<div class="cli-err">{html.escape(t)}</div>'
                          for t in (ac.error_text(entry) if ac.state_of(entry) == "error" else "", ac.ads_error_text(entry)) if t)
            rc1, rc5, rc2, rc3, rc4 = st.columns([5.0, 2.1, 1.1, 1, 0.45], vertical_alignment="center")
            with rc1:
                st.markdown(f'<div class="cli"><div class="cli-id"><span class="cli-n">{html.escape(display_name(c))}</span>'
                            f'<span class="cli-site">{html.escape(_sites.get(c, ""))}</span></div>'
                            f'<span class="cli-meta">{pills}</span>{err}</div>', unsafe_allow_html=True)
            with rc5:
                if ads_id:
                    st.checkbox("Ads en informe", value=_flag_by[c], key=f"adsrow_{c}", on_change=_toggle_ads, args=(c,))
            with rc2:
                if st.button("Verificar", key=f"chk_{c}", use_container_width=True):
                    with st.spinner(f"Verificando {c}…"):
                        st.session_state["flash"] = _verify_flash(c, ac.check_and_store([c])[c])
                    st.rerun()
            with rc3:
                if st.button("Editar", key=f"edit_{c}", use_container_width=True):
                    st.session_state["editing"] = c
                    st.session_state.pop("confirm_del", None)
            with rc4:
                if st.button("🗑", key=f"del_{c}", type="tertiary", help=f"Borrar {display_name(c)}"):
                    st.session_state["confirm_del"] = c
                    st.session_state.pop("editing", None)

            if st.session_state.get("editing") == c:
                ga4_val, sc_val = get_client_data(c)
                new_ga4  = st.text_input("GA4 Property ID", value=ga4_val, key=f"edit_ga4_{c}")
                new_sc   = st.text_input("URL Search Console", value=sc_val, key=f"edit_sc_{c}")
                new_logo = st.text_input("Logo (opcional)", value=get_logo_url(c), key=f"edit_logo_{c}", placeholder="https://cliente.com/logo.png")
                new_ads  = st.text_input("Google Ads Customer ID (opcional)", value=get_ads_id(c), key=f"edit_ads_{c}", placeholder="123-456-7890")
                new_ads_flag = st.checkbox("Incluir Google Ads y archivo de propuestas en el informe", value=get_ads_flag(c), key=f"edit_adsflag_{c}")
                st.caption("WordPress (Rank Math): palabras clave principales y puntuación SEO. "
                           "La contraseña se crea en WordPress → Usuarios → Perfil → Contraseñas de aplicación.")
                wc1, wc2 = st.columns(2)
                with wc1:
                    new_wp_user = st.text_input("Usuario de WordPress", value=get_env_value(c, "WP_USER"), key=f"edit_wpu_{c}")
                with wc2:
                    new_wp_pass = st.text_input("Contraseña de aplicación", value=get_env_value(c, "WP_APP_PASSWORD"),
                                                type="password", key=f"edit_wpp_{c}", placeholder="xxxx xxxx xxxx xxxx xxxx xxxx")
                if st.button("Probar conexión con WordPress", key=f"wptest_{c}",
                             disabled=not (get_env_value(c, "WP_USER") and get_env_value(c, "WP_APP_PASSWORD"))):
                    with st.spinner("Conectando con Rank Math…"):
                        st.session_state[f"wp_status_{c}"] = test_wordpress(c)
                    st.rerun()   # que la etiqueta WP de la lista refleje la prueba
                _wps = st.session_state.get(f"wp_status_{c}")
                if _wps:
                    (st.success if _wps[0] else st.warning)(f"WordPress: {_wps[1]}")
                elif get_env_value(c, "WP_USER") and get_env_value(c, "WP_APP_PASSWORD"):
                    st.caption("WordPress guardado. Pulsa «Probar conexión con WordPress» para comprobarlo.")
                _words = client_words(c)
                if _words:
                    st.caption("Word de posts para el cliente: " + " · ".join(os.path.basename(w) for w in _words[:6])
                               + (f" … (+{len(_words)-6})" if len(_words) > 6 else ""))
                    if st.button("Abrir carpeta de Word", key=f"openw_{c}"):
                        subprocess.run(["open", os.path.dirname(_words[0])])
                cap_dir = os.path.join(BASE_DIR, "capturas", c)
                st.caption("Capturas de paneles")
                uploads = st.file_uploader("Capturas PNG/JPG", type=["png","jpg","jpeg"], accept_multiple_files=True, key=f"caps_{c}")
                if uploads:
                    os.makedirs(cap_dir, exist_ok=True)
                    for up in uploads:
                        with open(os.path.join(cap_dir, up.name), "wb") as f:
                            f.write(up.getbuffer())
                    st.success(f"{len(uploads)} captura(s) guardada(s).")
                existing = sorted(os.listdir(cap_dir)) if os.path.isdir(cap_dir) else []
                existing = [e for e in existing if e.lower().endswith((".png",".jpg",".jpeg"))]
                if existing:
                    for img in existing:
                        ic1, ic2 = st.columns([4,1])
                        with ic1: st.markdown(f'<div class="cli"><span class="cli-n">{img}</span></div>', unsafe_allow_html=True)
                        with ic2:
                            if st.button("Quitar", key=f"rm_{c}_{img}", use_container_width=True):
                                os.remove(os.path.join(cap_dir, img))
                                st.rerun()

                def _edit_errors():
                    errs = []
                    if not new_ga4.strip().isdigit(): errs.append("GA4 Property ID debe ser numeros.")
                    if not new_sc.strip().startswith(("http://","https://","sc-domain:")): errs.append("La URL debe empezar por https://, http:// o sc-domain:")
                    if new_ads.strip() and len(re.sub(r"\D", "", new_ads)) != 10: errs.append("El Customer ID de Google Ads debe tener 10 dígitos.")
                    if new_ads_flag and not new_ads.strip(): errs.append("Para incluir Google Ads hace falta el Customer ID.")
                    return errs

                ec1, ec2, ec3 = st.columns(3)
                with ec1:
                    _do_save = st.button("Guardar cambios", type="primary", use_container_width=True, key=f"save_{c}")
                with ec2:
                    _do_validate = st.button("Verificar acceso", use_container_width=True, key=f"validate_{c}")
                with ec3:
                    if st.button("Cancelar", use_container_width=True, key=f"cancel_{c}"):
                        st.session_state.pop("editing", None)
                        st.rerun()
                if _do_save or _do_validate:
                    errors = _edit_errors()
                    if errors:
                        for e in errors: st.error(e)
                    else:
                        update_client(c, new_ga4.strip(), new_sc.strip(), new_logo.strip())
                        set_ads_id(c, new_ads)
                        set_ads_flag(c, new_ads_flag)
                        set_env_value(c, "WP_USER", new_wp_user)
                        set_env_value(c, "WP_APP_PASSWORD", new_wp_pass)
                        _wp = test_wordpress(c) if (new_wp_user.strip() and new_wp_pass.strip()) else None
                        if _wp:
                            st.session_state[f"wp_status_{c}"] = _wp
                        st.session_state.pop(f"adsrow_{c}", None)  # que la casilla de la lista refleje lo guardado
                        if _do_save:
                            ac.forget_client(c)  # los datos cambiaron: el estado anterior ya no vale
                            st.session_state.pop("editing", None)
                            st.session_state["flash"] = ("success", f"{c} actualizado. Pulsa «Verificar» para comprobar el acceso.")
                        else:
                            with st.spinner("Verificando acceso..."):
                                st.session_state["flash"] = _verify_flash(c, ac.check_and_store([c])[c])
                        if _wp:
                            _f = st.session_state.get("flash") or ("success", "")
                            st.session_state["flash"] = (_f[0] if _wp[0] else "warning",
                                                         f"{_f[1]} · Rank Math: {_wp[1]}".strip(" ·"))
                        st.rerun()

            if st.session_state.get("confirm_del") == c:
                st.warning(f"¿Borrar {display_name(c)}?")
                dc1, dc2 = st.columns(2)
                with dc1:
                    if st.button("Si, borrar", type="primary", use_container_width=True, key=f"confirm_del_{c}"):
                        delete_client(c)
                        ac.forget_client(c)
                        st.session_state.pop("confirm_del", None)
                        st.rerun()
                with dc2:
                    if st.button("Cancelar", use_container_width=True, key=f"cancel_del_{c}"):
                        st.session_state.pop("confirm_del", None)
                        st.rerun()

st.markdown('<hr><p class="footer">INPULSIA - SISTEMA DE INFORMES SEO AUTOMATIZADOS</p>', unsafe_allow_html=True)
