#!/usr/bin/env python3
"""
Genera dos grupos en la lista M3U a partir de la guía (EPG) declarada en su cabecera (x-tvg-url):
  - LIVE NOW     : fútbol y NBA que se están jugando ahora
  - COMING SOON  : fútbol y NBA que empiezan en los próximos 7 días

Uso:   python live_now.py lista_base.m3u lista.m3u
Solo usa la librería estándar de Python 3.8+.
"""
import datetime as dt
import gzip
import io
import os
import re
import sys
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET

ENTRADA = sys.argv[1] if len(sys.argv) > 1 else "lista_base.m3u"
SALIDA = sys.argv[2] if len(sys.argv) > 2 else "lista.m3u"
GRUPO_AHORA = "LIVE NOW"
GRUPO_PROX = "COMING SOON"
DIAS_PROX = int(os.environ.get("DIAS_PROX", "7"))      # cuántos días hacia adelante
MAX_PROX = int(os.environ.get("MAX_PROX", "90"))       # máximo de eventos en COMING SOON
MAX_DIA = int(os.environ.get("MAX_DIA", "14"))         # máximo por día, para que se vea toda la semana
ZONA = dt.timezone(dt.timedelta(hours=int(os.environ.get("TZ_OFFSET", "-5"))))  # Bogotá = -5
AHORA = dt.datetime.now(dt.timezone.utc)
LIMITE = AHORA + dt.timedelta(days=DIAS_PROX)
DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]

# --- qué cuenta como partido ---------------------------------------------------
CAT_FUTBOL = {"soccer", "football", "fútbol", "futbol"}
CAT_BASKET = {"basketball", "baloncesto", "basquetbol"}
GENERICAS = {"", "deportes", "deporte", "sports", "sport"}
EXCLUIR = re.compile(
    r"resumen|highlights|compact|en 60|paso a paso|inside the nba|the association|sportscenter|noticiero|"
    r"previa|post ?partido|an[aá]lisis|debate|picante|magazine|documental|replay|repetici[oó]n|"
    r"weekly|full court|playback|shot clock|gol, gol|acci[oó]n de la nba|americano|american football|\bnfl\b|ncaa|jugando claro|programa|show|mesa|club|historia|especial|hoy|zona|radio|rueda",
    re.I,
)
PARTIDO = re.compile(r"\bvs\.?\b|\bv\.?\b|jornada|fecha|semifinal|final|cuartos|octavos|partido|encuentro|en vivo|live|^f[uú]tbol\b|^nba\b", re.I)
FUT_PAL = re.compile(r"f[uú]tbol|liga|copa|premier|champions|libertadores|sudamericana|eliminatorias|bundesliga|serie a|laliga|mls|concacaf|mundial|conmebol", re.I)
CRUCE = re.compile(r"([A-ZÁÉÍÓÚÑ][\w.'’ -]{1,24}?)\s+(?:vs\.?|v|contra)\s+([A-ZÁÉÍÓÚÑ][\w.'’ -]{1,24}?)(?=[.,;:(\n]|$)")


def norm(t):
    t = unicodedata.normalize("NFKD", t or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"\b(hd|sd|fhd|latinoamerica|centroamerica|international|usa|mx|co)\b", " ", t)
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def deporte(titulo, desc, cats):
    cats = {c.lower().strip() for c in cats}
    texto = f"{titulo} {desc}"
    if EXCLUIR.search(titulo):
        return None
    sin_cat_clara = not (cats - GENERICAS)
    if (cats & CAT_FUTBOL or (sin_cat_clara and FUT_PAL.search(titulo))) and PARTIDO.search(texto):
        return "⚽"
    if (cats & CAT_BASKET or sin_cat_clara) and re.search(r"\bnba\b", texto, re.I) and re.search(r"\bvs\.?\b|\s@\s|\bat\b|\bcontra\b", texto, re.I):
        return "🏀"
    return None


def fecha(s):
    s = s.strip()
    fmt = "%Y%m%d%H%M%S %z" if " " in s else "%Y%m%d%H%M%S"
    d = dt.datetime.strptime(s, fmt)
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def descargar(url):
    local = url.rsplit("/", 1)[-1]
    if local == "guia_colombia.xml" and os.path.exists(local):  # la que genera el flujo
        return io.BytesIO(open(local, "rb").read())
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=180) as r:
        datos = r.read()
    if datos[:2] == b"\x1f\x8b":
        datos = gzip.decompress(datos)
    return io.BytesIO(datos)


def limpiar(t):
    t = re.sub(r"[\u2600-\u27BF\U0001F300-\U0001FAFF\uFE0F]", "", t)   # emojis sueltos de la guía
    t = re.sub(r"\[[^\]]*\]", "", t)                                      # etiquetas tipo [Serie A]
    return re.sub(r"\s+", " ", t).strip()


def titulo_bonito(titulo, desc):
    """Si el título es genérico ('Fútbol Eredivisie') y la descripción trae el cruce, lo añade."""
    m = CRUCE.search(desc or "")
    if m and not re.search(r"\bvs\.?\b", titulo, re.I):
        return f"{titulo}: {m.group(1).strip()} vs {m.group(2).strip()}"
    return titulo


# --- leer la lista -------------------------------------------------------------
lineas = open(ENTRADA, encoding="utf-8").read().splitlines()
cabecera = lineas[0]
epg_urls = re.findall(r'https?://[^",\s]+', (re.search(r'x-tvg-url="([^"]*)"', cabecera) or [None, ""])[1])
canales = []
for i, ln in enumerate(lineas):
    if ln.startswith("#EXTINF") and i + 1 < len(lineas):
        head, _, nombre = ln.rpartition(",")
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', head))
        canales.append(dict(nombre=nombre.strip(), tvgid=a.get("tvg-id", ""), logo=a.get("tvg-logo", ""), url=lineas[i + 1].strip(), orden=len(canales)))

# --- recorrer las guías --------------------------------------------------------
en_vivo = {}   # url -> (emoji, canal, titulo, hasta)
proximos = {}  # (titulo normalizado, inicio) -> dict(emoji, canales[], titulo, inicio)
for url in epg_urls:
    try:
        xml = descargar(url)
    except Exception as e:  # noqa: BLE001
        print(f"! sin guía {url}: {e}")
        continue
    nombres, mapa = {}, None
    for ev, el in ET.iterparse(xml, events=("end",)):
        if el.tag == "channel":
            dn = el.find("display-name")
            nombres[el.get("id")] = norm(dn.text if dn is not None else "")
            el.clear()
        elif el.tag == "programme":
            if mapa is None:
                mapa, por_nombre = {}, {}
                for cid, n in nombres.items():
                    por_nombre.setdefault(n, []).append(cid)
                for c in canales:
                    if c["tvgid"] in nombres:
                        mapa.setdefault(c["tvgid"], []).append(c)
                    else:
                        for cid in por_nombre.get(norm(c["nombre"]), []):
                            mapa.setdefault(cid, []).append(c)
            cid = el.get("channel")
            if cid in mapa:
                try:
                    ini, fin = fecha(el.get("start")), fecha(el.get("stop"))
                except Exception:  # noqa: BLE001
                    ini = fin = None
                if ini and fin > AHORA and ini <= LIMITE:
                    t, d = el.find("title"), el.find("desc")
                    titulo = limpiar(re.sub(r"\s*\[(NEW|LIVE)\]\s*", " ", (t.text if t is not None else "") or ""))
                    desc = (d.text if d is not None else "") or ""
                    emoji = deporte(titulo, desc, [c.text or "" for c in el.findall("category")])
                    if emoji:
                        bonito = titulo_bonito(titulo, desc)
                        if ini <= AHORA:
                            for c in mapa[cid]:
                                en_vivo.setdefault(c["url"], (emoji, c, bonito, fin.astimezone(ZONA)))
                        else:
                            clave = (norm(bonito), ini)
                            e = proximos.setdefault(clave, dict(emoji=emoji, canales=[], titulo=bonito, inicio=ini))
                            for c in mapa[cid]:
                                if all(c["url"] != x["url"] for x in e["canales"]):
                                    e["canales"].append(c)
            el.clear()
    print(f"ok {url}")

# --- armar los grupos ------------------------------------------------------------
def entrada(c, grupo, texto):
    attrs = f'tvg-id="{c["tvgid"]}" tvg-name="{c["nombre"]}" tvg-logo="{c["logo"]}" group-title="{grupo}"'
    return [f"#EXTINF:-1 {attrs},{texto}", c["url"]]


ahora_l = []
for emoji, c, titulo, hasta in sorted(en_vivo.values(), key=lambda x: (x[0], x[1]["nombre"])):
    ahora_l += entrada(c, GRUPO_AHORA, f'{emoji} {c["nombre"]} · {titulo} (hasta {hasta:%H:%M})')

prox_l = []
ya_vivos = {c["url"] for _, c, _, _ in en_vivo.values()}
eventos, por_dia = [], {}
for e in sorted(proximos.values(), key=lambda e: e["inicio"]):
    dia = e["inicio"].astimezone(ZONA).date()
    if por_dia.get(dia, 0) < MAX_DIA and len(eventos) < MAX_PROX:
        por_dia[dia] = por_dia.get(dia, 0) + 1
        eventos.append(e)
for e in eventos:
    e["canales"].sort(key=lambda c: c["orden"])
    c = e["canales"][0]
    loc = e["inicio"].astimezone(ZONA)
    otros = f' (+{len(e["canales"]) - 1} canal)' if len(e["canales"]) == 2 else (f' (+{len(e["canales"]) - 1} canales)' if len(e["canales"]) > 2 else "")
    prox_l += entrada(c, GRUPO_PROX, f'{e["emoji"]} {DIAS[loc.weekday()]} {loc:%d/%m %H:%M} · {c["nombre"]}{otros} · {e["titulo"]}')

# quita grupos viejos y pone los nuevos justo después de la cabecera
resto, i = [], 1
while i < len(lineas):
    if lineas[i].startswith("#EXTINF") and re.search(r'group-title="(LIVE NOW|COMING SOON)"', lineas[i]):
        i += 2
        continue
    resto.append(lineas[i])
    i += 1
open(SALIDA, "w", encoding="utf-8").write("\n".join([cabecera] + ahora_l + prox_l + resto) + "\n")
print(f"LIVE NOW: {len(ahora_l)//2} en vivo | COMING SOON: {len(prox_l)//2} próximos ({AHORA:%Y-%m-%d %H:%M} UTC)")
