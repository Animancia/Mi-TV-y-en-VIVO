#!/usr/bin/env python3
"""
Genera el grupo "LIVE NOW" (fútbol y NBA que se están jugando ahora) en una lista M3U,
leyendo la guía (EPG) que la propia lista declara en su cabecera (x-tvg-url).

Uso:   python live_now.py lista_base.m3u lista.m3u
Corre cada 30 min con GitHub Actions (ver .github/workflows/live-now.yml) para que
la lista publicada siempre tenga lo que está en vivo en ese momento.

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
GRUPO = "LIVE NOW"
ZONA = dt.timezone(dt.timedelta(hours=int(os.environ.get("TZ_OFFSET", "-5"))))  # Bogotá = -5
AHORA = dt.datetime.now(dt.timezone.utc)

# --- qué cuenta como "en vivo" -------------------------------------------------
CAT_FUTBOL = {"soccer", "football", "fútbol", "futbol"}
CAT_BASKET = {"basketball", "baloncesto", "basquetbol"}
# programas que NO son partidos (resúmenes, tertulias, noticieros...)
EXCLUIR = re.compile(
    r"resumen|highlights|compact|en 60|paso a paso|inside the nba|the association|sportscenter|noticiero|"
    r"previa|post ?partido|an[aá]lisis|debate|picante|magazine|documental|replay|repetici[oó]n|"
    r"jugando claro|programa|show|mesa|club|historia|especial|hoy|zona|radio|rueda",
    re.I,
)
PARTIDO = re.compile(r"\bvs\.?\b|\bv\.?\b|jornada|fecha|semifinal|final|cuartos|octavos|partido|encuentro|en vivo|live|^f[uú]tbol\b|^nba\b", re.I)


def norm(t):
    t = unicodedata.normalize("NFKD", t or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"\b(hd|sd|fhd|latinoamerica|centroamerica|international|usa|mx|co)\b", " ", t)
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def deporte(titulo, desc, cats):
    cats = {c.lower() for c in cats}
    texto = f"{titulo} {desc}"
    if EXCLUIR.search(titulo):
        return None
    if cats & CAT_FUTBOL and PARTIDO.search(texto):
        return "⚽"
    if cats & CAT_BASKET and re.search(r"\bnba\b", texto, re.I) and PARTIDO.search(texto):
        return "🏀"
    if re.match(r"^nba\b", titulo, re.I) and PARTIDO.search(texto):
        return "🏀"
    return None


def fecha(s):
    s = s.strip()
    fmt = "%Y%m%d%H%M%S %z" if " " in s else "%Y%m%d%H%M%S"
    d = dt.datetime.strptime(s, fmt)
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def descargar(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=180) as r:
        datos = r.read()
    if datos[:2] == b"\x1f\x8b":
        datos = gzip.decompress(datos)
    return io.BytesIO(datos)


# --- leer la lista -------------------------------------------------------------
lineas = open(ENTRADA, encoding="utf-8").read().splitlines()
cabecera = lineas[0]
epg_urls = re.findall(r'https?://[^",\s]+', (re.search(r'x-tvg-url="([^"]*)"', cabecera) or [None, ""])[1])
canales = []
for i, ln in enumerate(lineas):
    if ln.startswith("#EXTINF") and i + 1 < len(lineas):
        head, _, nombre = ln.rpartition(",")
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', head))
        canales.append(dict(extinf=ln, nombre=nombre.strip(), tvgid=a.get("tvg-id", ""), logo=a.get("tvg-logo", ""), url=lineas[i + 1].strip()))

# --- buscar lo que está al aire ------------------------------------------------
en_vivo = {}  # url -> (emoji, canal, titulo, hasta)
for url in epg_urls:
    try:
        xml = descargar(url)
    except Exception as e:  # noqa: BLE001
        print(f"! sin guía {url}: {e}")
        continue
    nombres = {}      # id epg -> nombre normalizado
    mapa = None       # id epg -> [canales de la lista]
    for ev, el in ET.iterparse(xml, events=("end",)):
        if el.tag == "channel":
            dn = el.find("display-name")
            nombres[el.get("id")] = norm(dn.text if dn is not None else "")
            el.clear()
        elif el.tag == "programme":
            if mapa is None:
                mapa = {}
                por_nombre = {}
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
                if ini and ini <= AHORA < fin:
                    t = el.find("title")
                    d = el.find("desc")
                    titulo = re.sub(r"\s*\[(NEW|LIVE)\]\s*", " ", (t.text if t is not None else "") or "").strip()
                    emoji = deporte(titulo, (d.text if d is not None else "") or "", [c.text or "" for c in el.findall("category")])
                    if emoji:
                        for c in mapa[cid]:
                            en_vivo.setdefault(c["url"], (emoji, c, titulo, fin.astimezone(ZONA)))
            el.clear()
    print(f"ok {url}")

# --- escribir la lista final -----------------------------------------------------
nuevas = []
for emoji, c, titulo, hasta in sorted(en_vivo.values(), key=lambda x: (x[0], x[1]["nombre"])):
    attrs = f'tvg-id="{c["tvgid"]}" tvg-name="{c["nombre"]}" tvg-logo="{c["logo"]}" group-title="{GRUPO}"'
    nuevas.append(f'#EXTINF:-1 {attrs},{emoji} {c["nombre"]} · {titulo} (hasta {hasta:%H:%M})')
    nuevas.append(c["url"])

# quita un LIVE NOW viejo si ya existía y pone el nuevo justo después de la cabecera
resto, i = [], 1
while i < len(lineas):
    if lineas[i].startswith("#EXTINF") and f'group-title="{GRUPO}"' in lineas[i]:
        i += 2
        continue
    resto.append(lineas[i])
    i += 1
open(SALIDA, "w", encoding="utf-8").write("\n".join([cabecera] + nuevas + resto) + "\n")
print(f"LIVE NOW: {len(nuevas)//2} partidos en vivo ahora ({AHORA:%Y-%m-%d %H:%M} UTC)")
