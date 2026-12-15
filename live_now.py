#!/usr/bin/env python3
"""
Lee la lista base y genera la lista final con:
  - LIVE NOW     : fútbol y NBA que se están jugando ahora
  - COMING SOON  : fútbol y NBA que empiezan en los próximos 7 días
  - Guía (EPG)   : a los canales sin guía les busca, por nombre, el ID correcto dentro de
                   las guías declaradas en la cabecera (x-tvg-url) y lo escribe en tvg-id.
  - reporte_guia.txt : qué canal quedó con guía y cuál no.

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
import hashlib
import textwrap

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:  # sin Pillow no hay posters; las entradas usan el logo del canal
    Image = None

ENTRADA = sys.argv[1] if len(sys.argv) > 1 else "lista_base.m3u"
SALIDA = sys.argv[2] if len(sys.argv) > 2 else "lista.m3u"
GRUPO_AHORA, GRUPO_PROX = "LIVE NOW", "COMING SOON"
DIAS_PROX = int(os.environ.get("DIAS_PROX", "7"))
MAX_PROX = int(os.environ.get("MAX_PROX", "90"))
SOLO_DIRECTO = os.environ.get("SOLO_DIRECTO", "1") == "1"   # solo eventos marcados como en vivo / estreno, sin repeticiones
MAX_DIA = int(os.environ.get("MAX_DIA", "14"))
ZONA = dt.timezone(dt.timedelta(hours=int(os.environ.get("TZ_OFFSET", "-5"))))  # Bogotá = -5
AHORA = dt.datetime.now(dt.timezone.utc)
LIMITE = AHORA + dt.timedelta(days=DIAS_PROX)
DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
# Canales cuya guía se asigna a mano en la lista (no se les busca otra por nombre)
NO_GUIA = {"ESPN", "ESPN 2", "ESPN 3", "ESPN Colombia"}  # estos solo usan su ID de guía, nunca se buscan por nombre  # guía dudosa: tampoco entran a LIVE NOW / COMING SOON
SIN_AUTO = {"ESPN", "ESPN 2", "ESPN 3", "ESPN 4", "ESPN 5", "ESPN 6", "ESPN 7", "ESPN Colombia"}

CAT_FUTBOL = {"soccer", "football", "fútbol", "futbol"}
CAT_BASKET = {"basketball", "baloncesto", "basquetbol"}
GENERICAS = {"", "deportes", "deporte", "sports", "sport"}
EXCLUIR = re.compile(
    r"resumen|highlights|compact|en 60|paso a paso|inside the nba|the association|sportscenter|noticiero|"
    r"previa|post ?partido|an[aá]lisis|debate|picante|magazine|documental|replay|repetici[oó]n|"
    r"equipo f|generaci[oó]n f|\bf1[02]\b|kickoff|presi[oó]n alta|weekly|full court|playback|shot clock|gol, gol|acci[oó]n de la nba|americano|american football|\bnfl\b|ncaa|"
    r"jugando claro|programa|show|mesa|club|historia|especial|hoy|zona|radio|rueda", re.I)
PARTIDO = re.compile(r"\bvs\.?\b|\bv\.?\b|jornada|fecha|semifinal|final|cuartos|octavos|partido|encuentro|en vivo|live|^f[uú]tbol\b|^nba\b", re.I)
FUT_PAL = re.compile(r"f[uú]tbol|liga|copa|premier|champions|libertadores|sudamericana|eliminatorias|bundesliga|serie a|laliga|mls|concacaf|mundial|conmebol", re.I)
CRUCE = re.compile(r"([A-ZÁÉÍÓÚÑ][\w.'’ -]{1,24}?)\s+(?:vs\.?|v|contra)\s+([A-ZÁÉÍÓÚÑ][\w.'’ -]{1,24}?)(?=[.,;:(\n]|$)")


def norm(t):
    t = unicodedata.normalize("NFKD", t or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"\([^)]*\)", " ", t)
    t = t.replace("&", " and ").replace("+", " plus ")
    t = re.sub(r"\bdirec ?tv sports?\b|\bdsport\b", "dsports", t)
    t = re.sub(r"\b(hd|sd|fhd|latinoamerica|centroamerica|international|usa|mx|co)\b", " ", t)
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def deporte(titulo, desc, cats):
    cats = {c.lower().strip() for c in cats}
    texto = f"{titulo} {desc}"
    if EXCLUIR.search(titulo):
        return None
    sin_cat = not (cats - GENERICAS)
    if (cats & CAT_FUTBOL or (sin_cat and FUT_PAL.search(titulo))) and PARTIDO.search(texto):
        return "⚽"
    if (cats & CAT_BASKET or sin_cat) and re.search(r"\bnba\b", texto, re.I) and re.search(r"\bvs\.?\b|\s@\s|\bat\b|\bcontra\b", texto, re.I):
        return "🏀"
    return None


def fecha(s):
    s = s.strip()
    d = dt.datetime.strptime(s, "%Y%m%d%H%M%S %z" if " " in s else "%Y%m%d%H%M%S")
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def descargar(url):
    local = url.rsplit("/", 1)[-1]
    if local == "guia_colombia.xml" and os.path.exists(local):  # la que acaba de generar el flujo
        return io.BytesIO(open(local, "rb").read())
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=180) as r:
        datos = r.read()
    if datos[:2] == b"\x1f\x8b":
        datos = gzip.decompress(datos)
    return io.BytesIO(datos)


def limpiar(t):
    t = re.sub(r"[\u2600-\u27BF\U0001F300-\U0001FAFF\uFE0F]", "", t)
    t = re.sub(r"\[[^\]]*\]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def titulo_bonito(titulo, desc):
    m = CRUCE.search(desc or "")
    if m and not re.search(r"\bvs\.?\b", titulo, re.I):
        return f"{titulo}: {m.group(1).strip()} vs {m.group(2).strip()}"
    return titulo


# --- leer la lista --------------------------------------------------------------
lineas = open(ENTRADA, encoding="utf-8").read().splitlines()
cabecera = lineas[0]
epg_urls = re.findall(r'https?://[^",\s]+', (re.search(r'x-tvg-url="([^"]*)"', cabecera) or [None, ""])[1])
canales = []
for i, ln in enumerate(lineas):
    if ln.startswith("#EXTINF") and i + 1 < len(lineas):
        head, _, nombre = ln.rpartition(",")
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', head))
        canales.append(dict(nombre=nombre.strip(), tvgname=a.get("tvg-name", ""), tvgid=a.get("tvg-id", ""), logo=a.get("tvg-logo", ""),
                            grupo=a.get("group-title", ""), url=lineas[i + 1].strip(), orden=len(canales), auto=False, guia=None))

# --- cargar guías (una sola descarga cada una) y leer sus canales ---------------
guias = []  # (url, bytes, {id: [nombres normalizados]})
for url in epg_urls:
    try:
        buf = descargar(url)
    except Exception as e:  # noqa: BLE001
        print(f"! sin guía {url}: {e}")
        continue
    ids = {}
    for ev, el in ET.iterparse(buf, events=("end",)):
        if el.tag == "channel":
            ids[el.get("id")] = [norm(d.text) for d in el.findall("display-name") if d.text]
        elif el.tag == "programme":
            break
    buf.seek(0)
    guias.append((url, buf, ids))
    print(f"ok {url} ({len(ids)} canales)")

por_nombre = {}  # nombre normalizado -> [(indice de guía, id)]
for gi, (_, _, ids) in enumerate(guias):
    for cid, nombres in ids.items():
        for n in nombres:
            por_nombre.setdefault(n, []).append((gi, cid))

# --- resolver el ID de guía de cada canal -------------------------------------------
for c in canales:
    for gi, (_, _, ids) in enumerate(guias):
        if c["tvgid"] and c["tvgid"] in ids:
            c["guia"] = gi
            break
    if c["guia"] is None and c["nombre"] not in SIN_AUTO and not c["nombre"].upper().startswith("ESPN") and c["grupo"] not in (GRUPO_AHORA, GRUPO_PROX):
        for clave in (norm(c["nombre"]), norm(c["tvgname"])):
            hit = por_nombre.get(clave)
            if hit:
                c["guia"], c["tvgid"], c["auto"] = hit[0][0], hit[0][1], True
                break

with open("reporte_guia.txt", "w", encoding="utf-8") as f:
    f.write(f"Reporte de guías ({AHORA:%Y-%m-%d %H:%M} UTC)\n\n")
    for c in canales:
        if c["grupo"] in (GRUPO_AHORA, GRUPO_PROX):
            continue
        if c["guia"] is None:
            f.write(f'SIN GUIA | {c["grupo"]} | {c["nombre"]}\n')
        else:
            f.write(f'{"AUTO" if c["auto"] else "OK  "}     | {c["grupo"]} | {c["nombre"]} -> {c["tvgid"]} ({guias[c["guia"]][0].rsplit("/", 1)[-1]})\n')
print("reporte_guia.txt:", sum(1 for c in canales if c["guia"] is None), "canales sin guía")

# --- buscar lo que está al aire y lo próximo ------------------------------------------
en_vivo, proximos = {}, {}
for gi, (url, buf, ids) in enumerate(guias):
    mapa = {}
    for c in canales:
        if c["guia"] == gi:
            mapa.setdefault(c["tvgid"], []).append(c)
        elif c["guia"] is None and c["nombre"] not in NO_GUIA and not c["nombre"].upper().startswith("ESPN"):  # sin ID: se intenta por nombre dentro de esta guía (solo para LIVE NOW / COMING SOON)
            for cid, nombres in ids.items():
                if norm(c["nombre"]) in nombres:
                    mapa.setdefault(cid, []).append(c)
    if not mapa:
        continue
    for ev, el in ET.iterparse(buf, events=("end",)):
        if el.tag == "programme":
            cid = el.get("channel")
            if cid in mapa:
                try:
                    ini, fin = fecha(el.get("start")), fecha(el.get("stop"))
                except Exception:  # noqa: BLE001
                    ini = fin = None
                if ini and fin > AHORA and ini <= LIMITE:
                    t, d = el.find("title"), el.find("desc")
                    titulo_crudo = (t.text if t is not None else "") or ""
                    titulo = limpiar(re.sub(r"\s*\[(NEW|LIVE)\]\s*", " ", titulo_crudo))
                    desc = (d.text if d is not None else "") or ""
                    # ¿es en directo? la guía marca repeticiones (previously-shown) y estrenos (new);
                    # un programa marcado como LIVE / "en vivo" cuenta siempre
                    repetido = el.find("previously-shown") is not None
                    marca_vivo = el.find("live") is not None or bool(re.search(r"\[LIVE\]|\ben vivo\b|\blive\b", titulo_crudo, re.I))
                    nuevo = el.find("new") is not None or el.find("premiere") is not None or "[NEW]" in titulo_crudo
                    en_directo = marca_vivo or (nuevo and not repetido)
                    emoji = deporte(titulo, desc, [x.text or "" for x in el.findall("category")])
                    if emoji and (en_directo or not SOLO_DIRECTO):
                        bonito = titulo_bonito(titulo, desc)
                        if ini <= AHORA:
                            for c in mapa[cid]:
                                en_vivo.setdefault(c["url"], (emoji, c, bonito, fin.astimezone(ZONA)))
                        else:
                            e = proximos.setdefault((norm(bonito), ini), dict(emoji=emoji, canales=[], titulo=bonito, inicio=ini))
                            for c in mapa[cid]:
                                if all(c["url"] != x["url"] for x in e["canales"]):
                                    e["canales"].append(c)
            el.clear()



# --- posters 16:9 para cada evento ----------------------------------------------------------
REPO = os.environ.get("GITHUB_REPOSITORY", "Animancia/Mi-TV-y-en-VIVO")
RAMA = os.environ.get("GITHUB_REF_NAME", "main")
CARPETA_POSTERS = "posters"
POSTERS_USADOS, _LOGOS = set(), {}
FUENTES = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
           "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]
COLORES = {"⚽": ((10, 92, 58), (4, 18, 14), "FÚTBOL"), "🏀": ((196, 82, 12), (30, 12, 6), "NBA")}


def _fuente(tam):
    for f in FUENTES:
        if os.path.exists(f):
            return ImageFont.truetype(f, tam)
    return ImageFont.load_default()


def _logo(url):
    if url in _LOGOS:
        return _LOGOS[url]
    img = None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        img = Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=8).read())).convert("RGBA")
    except Exception:  # noqa: BLE001
        pass
    _LOGOS[url] = img
    return img


def poster(emoji, titulo, canal, etiqueta, en_vivo, logo_url, clave):
    """Crea posters/<hash>.jpg (800x450) y devuelve su URL pública; '' si no se pudo."""
    if Image is None:
        return ""
    try:
        nombre = hashlib.sha1(clave.encode("utf-8")).hexdigest()[:14] + ".jpg"
        ruta = os.path.join(CARPETA_POSTERS, nombre)
        POSTERS_USADOS.add(nombre)
        url = f"https://raw.githubusercontent.com/{REPO}/{RAMA}/{CARPETA_POSTERS}/{nombre}"
        if os.path.exists(ruta):
            return url
        os.makedirs(CARPETA_POSTERS, exist_ok=True)
        W, H = 800, 450
        arriba, abajo, deporte_txt = COLORES.get(emoji, COLORES["⚽"])
        img = Image.new("RGB", (W, H))
        px = ImageDraw.Draw(img)
        for y in range(H):                                   # degradado vertical
            k = y / (H - 1)
            px.line([(0, y), (W, y)], fill=tuple(int(arriba[i] * (1 - k) + abajo[i] * k) for i in range(3)))
        d = ImageDraw.Draw(img, "RGBA")
        d.ellipse([W - 330, -120, W + 120, 330], fill=(255, 255, 255, 14))   # adorno suave
        # etiqueta de arriba: EN VIVO (rojo) o fecha (azul)
        f_tag = _fuente(30)
        txt = ("● EN VIVO" if en_vivo else etiqueta).upper()
        w = d.textlength(txt, font=f_tag)
        d.rounded_rectangle([36, 34, 36 + w + 40, 34 + 56], radius=14, fill=(214, 40, 40, 255) if en_vivo else (28, 100, 200, 255))
        d.text((56, 42), txt, font=f_tag, fill="white")
        f_dep = _fuente(26)
        d.text((W - 36 - d.textlength(deporte_txt, font=f_dep), 46), deporte_txt, font=f_dep, fill=(255, 255, 255, 190))
        # título (hasta 3 líneas, se achica si no cabe)
        for tam in (58, 50, 44, 38):
            f_t = _fuente(tam)
            lineas_t = []
            for parrafo in textwrap.wrap(titulo, width=max(8, int(720 / (tam * 0.58)))):
                lineas_t.append(parrafo)
            if len(lineas_t) <= 3:
                break
        lineas_t = lineas_t[:3]
        if len(textwrap.wrap(titulo, width=max(8, int(720 / (tam * 0.58))))) > 3:
            lineas_t[-1] = lineas_t[-1][:-1].rstrip() + "…"
        alto = len(lineas_t) * int(tam * 1.25)
        y0 = 120 + (230 - alto) // 2
        for n, ln in enumerate(lineas_t):
            d.text((40, y0 + n * int(tam * 1.25)), ln, font=f_t, fill="white")
        # barra inferior: canal + logo
        d.rectangle([0, H - 96, W, H], fill=(0, 0, 0, 150))
        d.text((40, H - 70), canal, font=_fuente(34), fill="white")
        lg = _logo(logo_url) if logo_url else None
        if lg is not None:
            lg.thumbnail((92, 70))
            caja = Image.new("RGBA", (lg.width + 20, 74), (255, 255, 255, 235))
            caja.paste(lg, (10, (74 - lg.height) // 2), lg)
            img.paste(caja, (W - 40 - caja.width, H - 85), caja)
        img.save(ruta, "JPEG", quality=84, optimize=True)
        return url
    except Exception as e:  # noqa: BLE001
        print("! poster:", e)
        return ""

def entrada(c, grupo, texto, logo=None):
    attrs = f'tvg-id="{c["tvgid"]}" tvg-name="{c["nombre"]}" tvg-logo="{logo or c["logo"]}" group-title="{grupo}"'
    return [f"#EXTINF:-1 {attrs},{texto}", c["url"]]


ahora_l = []
for emoji, c, titulo, hasta in sorted(en_vivo.values(), key=lambda x: (x[0], x[1]["nombre"])):
    p = poster(emoji, titulo, c["nombre"], "", True, c["logo"], f"vivo|{c['url']}|{titulo}|{hasta:%Y%m%d%H%M}")
    ahora_l += entrada(c, GRUPO_AHORA, f'{emoji} {c["nombre"]} · {titulo} (hasta {hasta:%H:%M})', p)

prox_l, eventos, por_dia = [], [], {}
for e in sorted(proximos.values(), key=lambda e: e["inicio"]):
    dia = e["inicio"].astimezone(ZONA).date()
    if por_dia.get(dia, 0) < MAX_DIA and len(eventos) < MAX_PROX:
        por_dia[dia] = por_dia.get(dia, 0) + 1
        eventos.append(e)
for e in eventos:
    e["canales"].sort(key=lambda c: c["orden"])
    c = e["canales"][0]
    loc = e["inicio"].astimezone(ZONA)
    n = len(e["canales"]) - 1
    otros = "" if n == 0 else (" (+1 canal)" if n == 1 else f" (+{n} canales)")
    p = poster(e["emoji"], e["titulo"], c["nombre"], f"{DIAS[loc.weekday()]} {loc:%d/%m} · {loc:%H:%M}", False, c["logo"], f"prox|{c['url']}|{e['titulo']}|{e['inicio']:%Y%m%d%H%M}")
    prox_l += entrada(c, GRUPO_PROX, f'{e["emoji"]} {DIAS[loc.weekday()]} {loc:%d/%m %H:%M} · {c["nombre"]}{otros} · {e["titulo"]}', p)

# --- escribir la lista final (con los tvg-id corregidos) --------------------------------
resto, i, k = [], 1, 0
while i < len(lineas):
    ln = lineas[i]
    if ln.startswith("#EXTINF"):
        c = canales[k]
        k += 1
        if re.search(r'group-title="(LIVE NOW|COMING SOON)"', ln):
            i += 2
            continue
        if c["auto"]:
            ln = re.sub(r'tvg-id="[^"]*"', f'tvg-id="{c["tvgid"]}"', ln, count=1)
    resto.append(ln)
    i += 1
open(SALIDA, "w", encoding="utf-8").write("\n".join([cabecera] + ahora_l + prox_l + resto) + "\n")
if Image is not None and os.path.isdir(CARPETA_POSTERS):
    for f in os.listdir(CARPETA_POSTERS):
        if f.endswith(".jpg") and f not in POSTERS_USADOS:
            os.remove(os.path.join(CARPETA_POSTERS, f))
print(f"LIVE NOW: {len(ahora_l)//2} en vivo | COMING SOON: {len(prox_l)//2} próximos ({AHORA:%Y-%m-%d %H:%M} UTC)")
