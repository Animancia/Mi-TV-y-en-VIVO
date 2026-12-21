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
import json
import urllib.parse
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
    r"noticias|equipo f|generaci[oó]n f|\bf1[02]\b|kickoff|presi[oó]n alta|weekly|full court|playback|shot clock|gol, gol|acci[oó]n de la nba|"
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


OTROS_DEPORTES = [   # (emoji, patrón); se revisan antes que el fútbol para que "fútbol americano" sea 🏈
    ("🏈", r"\bnfl\b|f[uú]tbol americano|american football|\bncaa\b"),
    ("🎾", r"tenis|tennis|\batp\b|\bwta\b|grand slam|roland garros|wimbledon|us open|australian open|road to australia|copa davis"),
    ("🥊", r"box(eo|ing)\b|knock ?out|\bufc\b|\bmma\b|\bpfl\b|combate|pelea|lucha libre|\bwwe\b|\baew\b"),
    ("🏎️", r"f[oó]rmula ?1|\bf1\b|motogp|nascar|indycar|rally|\bwrc\b|automovilismo|supercross|karting"),
    ("⛳", r"\bgolf\b|pga tour|dp world|\bliv\b"),
    ("⚾", r"\bmlb\b|b[eé]isbol|baseball"),
    ("🏒", r"\bnhl\b|hockey"),
    ("🏉", r"rugby"),
    ("🏐", r"v[oó]ley|volleyball"),
    ("🚴", r"ciclismo|tour de france|giro d'italia|vuelta a espa"),
]
SOLO_FUTBOL_NBA = os.environ.get("SOLO_FUTBOL_NBA", "0") == "1"   # "1" = como antes: solo fútbol y NBA


def deporte(titulo, desc, cats):
    cats = {c.lower().strip() for c in cats}
    texto = f"{titulo} {desc}"
    if EXCLUIR.search(titulo):
        return None
    if not SOLO_FUTBOL_NBA:
        t200 = f"{titulo} {(desc or '')[:200]}"
        for emoji, pat in OTROS_DEPORTES:
            if re.search(pat, t200, re.I):
                return emoji
    sin_cat = not (cats - GENERICAS)
    if (cats & CAT_FUTBOL or ((sin_cat or re.search(r"\bvs\.?\b", titulo, re.I)) and FUT_PAL.search(titulo + " " + (desc or "")[:200]))) and PARTIDO.search(texto):
        return "⚽"
    if (cats & CAT_BASKET or sin_cat) and re.search(r"\bnba\b", texto, re.I) and re.search(r"\bvs\.?\b|\s@\s|\bat\b|\bcontra\b", texto, re.I):
        return "🏀"
    return None


def _t(el, tag):
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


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
por_nombre_co = {}   # igual, pero solo con las guías de Colombia (epgshare01 CO1)
for gi, (url_g, _, ids) in enumerate(guias):
    if "CO1" in url_g or "AR1" in url_g:
        for cid, nombres in ids.items():
            for n in nombres:
                por_nombre_co.setdefault(n, []).append((gi, cid))

# --- resolver el ID de guía de cada canal -------------------------------------------
for c in canales:
    for gi, (_, _, ids) in enumerate(guias):
        if c["tvgid"] and c["tvgid"] in ids:
            c["guia"] = gi
            break
    if c["guia"] is None and c["nombre"] not in SIN_AUTO and "(respaldo)" not in c["nombre"] and c["grupo"] not in (GRUPO_AHORA, GRUPO_PROX):
        tabla = por_nombre_co if c["nombre"].upper().startswith("ESPN") else por_nombre   # los ESPN solo con la guía de Colombia
        for clave in (norm(c["nombre"]), norm(c["tvgname"])):
            hit = tabla.get(clave)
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

# --- primera aparición de cada evento (para las guías sin marcas, como epgshare01) -------------------------
ESTADO_VISTOS = "eventos_vistos.json"


def clave_evento(titulo, desc):
    n = lambda s: re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower())).strip()
    return hashlib.sha1((n(titulo) + "|" + n(desc)[:160]).encode("utf-8")).hexdigest()[:12]


def cargar_primeras():
    primeras = {}
    try:
        for k, v in json.load(open(ESTADO_VISTOS, encoding="utf-8")).items():
            primeras[k] = dt.datetime.fromisoformat(v)
    except Exception:  # noqa: BLE001
        pass
    for gi, (url_g, buf_g, ids_g) in enumerate(guias):
        if "epg_ripper" not in url_g:
            continue
        mios = {c["tvgid"] for c in canales if c["guia"] == gi}
        buf_g.seek(0)
        for ev, el in ET.iterparse(buf_g, events=("end",)):
            if el.tag == "programme":
                if el.get("channel") in mios:
                    try:
                        ini = fecha(el.get("start"))
                        t_, d_ = el.find("title"), el.find("desc")
                        k = clave_evento(t_.text if t_ is not None else "", d_.text if d_ is not None else "")
                        if k not in primeras or ini < primeras[k]:
                            primeras[k] = ini
                    except Exception:  # noqa: BLE001
                        pass
                el.clear()
            elif el.tag == "channel":
                el.clear()
        buf_g.seek(0)
    limite = AHORA - dt.timedelta(days=10)
    try:
        json.dump({k: v.isoformat() for k, v in primeras.items() if v > limite}, open(ESTADO_VISTOS, "w", encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    return primeras


PRIMERAS = cargar_primeras()

en_vivo, proximos, dudosos = {}, {}, {}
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
    primero = {}   # (canal, título, descripción) -> primera emisión en la guía (solo guías sin marcas de repetición)
    if "epg_ripper" in url:
        buf.seek(0)
        for ev, el in ET.iterparse(buf, events=("end",)):
            if el.tag == "programme":
                cid = el.get("channel")
                if cid in mapa:
                    try:
                        ini0 = fecha(el.get("start"))
                    except Exception:  # noqa: BLE001
                        ini0 = None
                    if ini0:
                        k = (cid, _t(el, "title"), _t(el, "desc")[:100])
                        if k not in primero or ini0 < primero[k]:
                            primero[k] = ini0
                el.clear()
            elif el.tag == "channel":
                el.clear()
        buf.seek(0)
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
                    if re.match(r"\s*revive\b|\s*mira los momentos", desc, re.I):      # mi.tv: resúmenes / repeticiones
                        repetido = True
                    elif re.match(r"\s*(vive|sigue)\b", desc, re.I) and not repetido:   # mi.tv: partido en directo
                        marca_vivo = True
                    # guías de epgshare01 (Colombia): no traen marcas; se asume directo salvo que el texto diga repetición/resumen
                    if "epg_ripper" in url and primero.get((cid, _t(el, "title"), desc[:100]), ini) < ini:
                        repetido = True          # ya se emitió antes en la misma guía: esta es la repetición
                    if "epg_ripper" in url and not marca_vivo and not repetido:
                        primera = PRIMERAS.get(clave_evento(titulo_crudo, desc))
                        if re.search(r"repetici[oó]n|re-?emisi[oó]n|resumen|mejores momentos|highlights|compacto|replay|lo mejor de", f"{titulo} {desc[:160]}", re.I):
                            repetido = True
                        elif primera is not None and primera < ini - dt.timedelta(minutes=30):
                            repetido = True      # ya se emitió antes: esta pasada es una repetición
                        else:
                            marca_vivo = True
                    en_directo = marca_vivo or (nuevo and not repetido)
                    emoji = deporte(titulo, desc, [x.text or "" for x in el.findall("category")])
                    if emoji and not (en_directo or not SOLO_DIRECTO) and ini <= AHORA and not repetido:
                        for c in mapa[cid]:   # al aire, sin marca de directo ni de repetición: solo se usa si LIVE NOW queda vacío
                            dudosos.setdefault(c["url"], (emoji, c, titulo_bonito(titulo, desc), fin.astimezone(ZONA), ini, fin, desc))
                    if emoji and (en_directo or not SOLO_DIRECTO):
                        bonito = titulo_bonito(titulo, desc)
                        if ini <= AHORA:
                            for c in mapa[cid]:
                                en_vivo.setdefault(c["url"], (emoji, c, bonito, fin.astimezone(ZONA), ini, fin, desc))
                        else:
                            e = proximos.setdefault((norm(bonito), ini), dict(emoji=emoji, canales=[], titulo=bonito, inicio=ini, fin=fin, desc=desc))
                            for c in mapa[cid]:
                                if all(c["url"] != x["url"] for x in e["canales"]):
                                    e["canales"].append(c)
            el.clear()



# --- posters de eventos (horizontal por defecto, vertical con POSTER_FORMATO=v) ------------------
REPO = os.environ.get("GITHUB_REPOSITORY", "Animancia/Mi-TV-y-en-VIVO")
RAMA = os.environ.get("GITHUB_REF_NAME", "main")
POSTER_FORMATO = os.environ.get("POSTER_FORMATO", "off").lower()      # arte del programa: v = vertical 2:3 (recomendado) · h = 16:9 · off = sin pósters propios
POSTER_COMO_LOGO = os.environ.get("POSTER_COMO_LOGO", "0") == "1"   # prueba: usar un póster 16:9 como logo de las entradas de evento
CARPETA_POSTERS = "posters"
CACHE_ESCUDOS = "escudos_cache.json"
POSTERS_USADOS, _IMG = set(), {}
MAX_POSTERS_NUEVOS = int(os.environ.get("MAX_POSTERS_NUEVOS", "60"))
MAX_BUSQUEDAS_ESCUDOS = int(os.environ.get("MAX_BUSQUEDAS_ESCUDOS", "20"))
_nuevos = _busquedas = 0
FUENTES = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
           "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]
COLORES = {"⚽": ((10, 92, 58), (4, 18, 14), "FÚTBOL", "Soccer"), "🏀": ((196, 82, 12), (30, 12, 6), "NBA", "Basketball")}
GENERICAS_EQ = {"real", "atletico", "atlético", "club", "sporting", "deportivo", "athletic", "inter", "ac", "fc", "cf", "cd", "sc", "as", "us", "ssc", "afc", "rc", "ud", "ca", "olympique", "borussia", "vfl", "vfb", "tsg", "fsv", "sv", "1."}
try:
    ESCUDOS = json.load(open(CACHE_ESCUDOS, encoding="utf-8"))
except Exception:  # noqa: BLE001
    ESCUDOS = {}


def _fuente(tam):
    for f in FUENTES:
        if os.path.exists(f):
            return ImageFont.truetype(f, tam)
    return ImageFont.load_default()


def _bajar(url, timeout=8):
    if url in _IMG:
        return _IMG[url]
    img = None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        img = Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=timeout).read())).convert("RGBA")
    except Exception:  # noqa: BLE001
        pass
    _IMG[url] = img
    return img


def siglas(nombre):
    """PSG, HUL, MAD... tres letras del equipo."""
    pal = [p for p in re.split(r"[\s\-]+", re.sub(r"[^\w\s\-]", "", nombre)) if p]
    pal_ok = [p for p in pal if p.lower() not in GENERICAS_EQ] or pal
    if len(pal_ok) >= 3:
        return "".join(p[0] for p in pal_ok[:3]).upper()
    base = pal_ok[0] if len(pal_ok) == 1 else pal_ok[-1] if pal and pal[0].lower() in GENERICAS_EQ else pal_ok[0]
    return unicodedata.normalize("NFKD", base)[:3].upper().encode("ascii", "ignore").decode() or base[:3].upper()


def buscar_escudo(nombre, deporte_api):
    """URL del escudo (TheSportsDB) o '' si no se encuentra. Se guarda en escudos_cache.json."""
    global _busquedas
    clave = norm(nombre) + "|" + deporte_api
    if clave in ESCUDOS:
        return ESCUDOS[clave]
    if _busquedas >= MAX_BUSQUEDAS_ESCUDOS:
        return ""
    _busquedas += 1
    url = ""
    try:
        q = urllib.parse.quote(nombre)
        req = urllib.request.Request(f"https://www.thesportsdb.com/api/v1/json/3/searchteams.php?t={q}", headers={"User-Agent": "Mozilla/5.0"})
        datos = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
        for eq in (datos.get("teams") or []):
            if (eq.get("strSport") or "") == deporte_api and (eq.get("strBadge") or eq.get("strTeamBadge")):
                url = eq.get("strBadge") or eq.get("strTeamBadge")
                break
    except Exception:  # noqa: BLE001
        return ""        # error de red: no se guarda, se reintenta después
    ESCUDOS[clave] = url
    return url


def _escudo_img(nombre, deporte_api, tam):
    url = buscar_escudo(nombre, deporte_api)
    img = _bajar(url) if url else None
    lienzo = Image.new("RGBA", (tam, tam), (0, 0, 0, 0))
    d = ImageDraw.Draw(lienzo)
    if img is not None:
        im = img.copy(); im.thumbnail((tam - 24, tam - 24))
        d.ellipse([0, 0, tam - 1, tam - 1], fill=(255, 255, 255, 235))
        lienzo.paste(im, ((tam - im.width) // 2, (tam - im.height) // 2), im)
    else:
        h = int(hashlib.sha1(nombre.encode("utf-8")).hexdigest()[:6], 16)
        col = (60 + h % 120, 60 + (h >> 8) % 120, 60 + (h >> 16) % 120, 255)
        d.ellipse([0, 0, tam - 1, tam - 1], fill=col, outline=(255, 255, 255, 230), width=max(4, tam // 40))
        s = siglas(nombre); f = _fuente(int(tam * 0.36))
        w = d.textlength(s, font=f)
        d.text(((tam - w) / 2, tam * 0.30), s, font=f, fill="white")
    return lienzo


def _lineas(d, texto, fuente, ancho, maxl):
    lineas, actual = [], ""
    for p in texto.split():
        prueba = (actual + " " + p).strip()
        if d.textlength(prueba, font=fuente) <= ancho:
            actual = prueba
        else:
            if actual:
                lineas.append(actual)
            actual = p
    if actual:
        lineas.append(actual)
    if len(lineas) > maxl:
        lineas = lineas[:maxl]; lineas[-1] = lineas[-1].rstrip(".,") + "…"
    return lineas


def poster_evento(emoji, competicion, equipos, titulo, canal, logo_url, etiqueta, modo, clave, formato=None):
    """posters/<hash>.jpg: 800x450 (h) o 600x900 (v). modo: 'vivo' | 'prox'. Devuelve la URL pública o ''."""
    global _nuevos
    if Image is None or POSTER_FORMATO == "off":
        return ""
    try:
        formato = formato or POSTER_FORMATO
        horizontal = formato != "v"
        nombre = hashlib.sha1((formato + clave).encode("utf-8")).hexdigest()[:14] + ".jpg"
        ruta = os.path.join(CARPETA_POSTERS, nombre)
        url = f"https://raw.githubusercontent.com/{REPO}/{RAMA}/{CARPETA_POSTERS}/{nombre}"
        POSTERS_USADOS.add(nombre)
        if os.path.exists(ruta):
            return url
        if _nuevos >= MAX_POSTERS_NUEVOS:
            POSTERS_USADOS.discard(nombre)
            return ""
        os.makedirs(CARPETA_POSTERS, exist_ok=True)
        W, H = (800, 450) if horizontal else (600, 900)
        arriba, abajo, dep_txt, dep_api = COLORES.get(emoji, COLORES["⚽"])
        img = Image.new("RGB", (W, H)); px = ImageDraw.Draw(img)
        for y in range(H):
            k = y / (H - 1)
            px.line([(0, y), (W, y)], fill=tuple(int(arriba[i] * (1 - k) + abajo[i] * k) for i in range(3)))
        d = ImageDraw.Draw(img, "RGBA")
        d.ellipse([W - 360, -160, W + 160, 300], fill=(255, 255, 255, 14))
        f_c = _fuente(28 if horizontal else 30)
        for i, ln in enumerate(_lineas(d, (competicion or dep_txt).upper(), f_c, W - 80, 1 if horizontal else 2)):
            d.text((36, 28 + i * 36), ln, font=f_c, fill=(255, 255, 255, 215))
        banda = 84 if horizontal else 150
        if equipos:
            local, visita = equipos
            if horizontal:
                tam, y0 = 190, 78
                pos = ((local, 110), (visita, W - 110 - tam))
            else:
                tam, y0 = 200, 90
                pos = ((local, (W - tam) // 2, 90), (visita, (W - tam) // 2, 452))
            for p in pos:
                nom = p[0]
                x, y = (p[1], y0) if horizontal else (p[1], p[2])
                e = _escudo_img(nom, dep_api, tam)
                img.paste(e, (x, y), e)
                f_n = _fuente(28 if horizontal else 32)
                for i, ln in enumerate(_lineas(d, nom, f_n, (330 if horizontal else W - 70), 2)):
                    cx = x + tam / 2
                    d.text((cx - d.textlength(ln, font=f_n) / 2, y + tam + 8 + i * (34 if horizontal else 38)), ln, font=f_n, fill="white")
            f_vs = _fuente(46)
            vx, vy = (W // 2, y0 + tam // 2 - 10) if horizontal else (W // 2, 414)
            d.rounded_rectangle([vx - 60, vy - 34, vx + 60, vy + 34], radius=34, fill=(0, 0, 0, 120))
            d.text((vx - d.textlength("VS", font=f_vs) / 2, vy - 30), "VS", font=f_vs, fill="white")
        else:
            f_t = _fuente(54 if horizontal else 56)
            lns = _lineas(d, titulo, f_t, W - 90, 4 if horizontal else 6)
            alto = len(lns) * (66 if horizontal else 72)
            y0 = (H - banda - alto) // 2 + 10
            for i, ln in enumerate(lns):
                d.text(((W - d.textlength(ln, font=f_t)) / 2, y0 + i * (66 if horizontal else 72)), ln, font=f_t, fill="white")
        d.rectangle([0, H - banda, W, H], fill=(0, 0, 0, 165))
        txt = ("● EN VIVO" if modo == "vivo" else etiqueta).upper()
        col = (214, 40, 40, 255) if modo == "vivo" else (28, 100, 200, 255)
        f_e = _fuente(28)
        w = d.textlength(txt, font=f_e)
        d.rounded_rectangle([30, H - banda + 16, 30 + w + 32, H - banda + 16 + 50], radius=12, fill=col)
        d.text((46, H - banda + 22), txt, font=f_e, fill="white")
        lg = _bajar(logo_url) if logo_url else None
        x_txt = 30 + w + 32 + 22
        if horizontal:
            d.text((x_txt, H - banda + 22), canal, font=_fuente(30), fill="white")
        else:
            d.text((30, H - 56), canal, font=_fuente(32), fill="white")
        if lg is not None:
            lg = lg.copy(); lg.thumbnail((110, 56))
            caja = Image.new("RGBA", (lg.width + 18, 64), (255, 255, 255, 235))
            caja.paste(lg, (9, (64 - lg.height) // 2), lg)
            img.paste(caja, (W - 28 - caja.width, H - banda + 10 if horizontal else H - 96), caja)
        img.save(ruta, "JPEG", quality=84, optimize=True)
        _nuevos += 1
        return url
    except Exception as e:  # noqa: BLE001
        print("! poster:", e)
        return ""


def datos_evento(titulo, desc):
    """(competición, (local, visita) o None) a partir del título y la descripción."""
    m = CRUCE.search(titulo) or CRUCE.search(desc or "")
    if not m:
        return "", None
    eq = (m.group(1).strip(), m.group(2).strip())
    comp = re.sub(r"^F[uú]tbol\s*", "", limpiar(titulo.split(eq[0])[0])).strip(" :-·")
    if not comp:
        mm = re.search(r"edici[oó]n de (?:la |el )?([^,.]+)", desc or "")
        comp = mm.group(1).strip() if mm else ""
    return comp, eq


def evt_id(c, titulo, ini):
    return "evt-" + hashlib.sha1(f"{c['url']}|{titulo}|{ini:%Y%m%d%H%M}".encode("utf-8")).hexdigest()[:10]


# --- eventos elegidos para los dos grupos ------------------------------------------
vivos = sorted(en_vivo.values(), key=lambda x: (x[0], x[1]["nombre"]))
por_confirmar = False
if not vivos and dudosos:
    vivos, por_confirmar = sorted(dudosos.values(), key=lambda x: (x[0], x[1]["nombre"])), True
eventos, por_dia = [], {}
for e in sorted(proximos.values(), key=lambda e: e["inicio"]):
    dia = e["inicio"].astimezone(ZONA).date()
    if por_dia.get(dia, 0) < MAX_DIA and len(eventos) < MAX_PROX:
        por_dia[dia] = por_dia.get(dia, 0) + 1
        eventos.append(e)
        e["canales"].sort(key=lambda c: c["orden"])

# --- guía propia: solo los canales de tu lista + una ficha por cada evento ---------------------
from xml.sax.saxutils import escape as _esc


def _xt(d):
    return d.astimezone(dt.timezone.utc).strftime("%Y%m%d%H%M%S +0000")


LOGO_EVENTO = {}   # evt-id -> póster 16:9 usado como logo (solo con POSTER_COMO_LOGO=1)


def generar_guia_total():
    ids_lista = {}
    for c in canales:
        if c["guia"] is not None and c["grupo"] not in (GRUPO_AHORA, GRUPO_PROX):
            ids_lista.setdefault(c["tvgid"], c)
    if not ids_lista:
        return False
    canal_guia, programas = {}, {}
    for gi, (url, buf, ids) in enumerate(guias):
        quiero = {cid for cid in ids_lista if cid in ids and cid not in canal_guia}
        if not quiero:
            continue
        for cid in quiero:
            canal_guia[cid] = gi
        buf.seek(0)
        for ev, el in ET.iterparse(buf, events=("end",)):
            if el.tag == "programme":
                cid = el.get("channel")
                if cid in quiero:
                    try:
                        ini, fin = fecha(el.get("start")), fecha(el.get("stop"))
                    except Exception:  # noqa: BLE001
                        ini = fin = None
                    if ini and fin > AHORA - dt.timedelta(hours=12) and ini < AHORA + dt.timedelta(days=8):
                        ic = el.find("icon")
                        programas.setdefault(cid, []).append(dict(
                            start=el.get("start"), stop=el.get("stop"), ini=ini,
                            titulo=_t(el, "title"), desc=_t(el, "desc"), cats=[x.text or "" for x in el.findall("category")],
                            icono=ic.get("src") if ic is not None else "",
                            nuevo=el.find("new") is not None or el.find("premiere") is not None,
                            repetido=el.find("previously-shown") is not None, vivo=el.find("live") is not None))
                el.clear()
            elif el.tag == "channel":
                el.clear()
        buf.seek(0)
    if not programas:
        return False
    x = ['<?xml version="1.0" encoding="UTF-8"?>', '<tv generator-info-name="Mi-TV-y-en-VIVO">']
    for cid, c in ids_lista.items():
        if cid in canal_guia:
            ic = f'<icon src="{_esc(c["logo"])}"/>' if c["logo"] else ""
            x.append(f'<channel id="{_esc(cid)}"><display-name>{_esc(c["nombre"])}</display-name>{ic}</channel>')
    for cid, progs in programas.items():
        for pr in sorted(progs, key=lambda p: p["ini"]):
            partes = [f'<programme start="{pr["start"]}" stop="{pr["stop"]}" channel="{_esc(cid)}">',
                      f'<title lang="es">{_esc(pr["titulo"])}</title>']
            if pr["desc"]:
                partes.append(f'<desc lang="es">{_esc(pr["desc"])}</desc>')
            for ct in pr["cats"]:
                partes.append(f'<category lang="es">{_esc(ct)}</category>')
            if pr["icono"]:
                partes.append(f'<icon src="{_esc(pr["icono"])}"/>')
            if pr["nuevo"]:
                partes.append("<new/>")
            if pr["repetido"]:
                partes.append("<previously-shown/>")
            if pr["vivo"]:
                partes.append("<live/>")
            partes.append("</programme>")
            x.append("".join(partes))
    # una ficha (canal sintético) por cada evento de LIVE NOW y COMING SOON, con su póster
    n_post = 0
    def ficha(eid, c, emoji, titulo, desc, ini, fin, modo):
        nonlocal n_post
        comp, equipos = datos_evento(titulo, desc)
        loc = ini.astimezone(ZONA)
        etiqueta = f"{DIAS[loc.weekday()]} {loc:%d/%m} · {loc:%H:%M}"
        p = poster_evento(emoji, comp, equipos, titulo, c["nombre"], c["logo"], etiqueta, modo, f"{eid}|{titulo}")
        n_post += 1 if p else 0
        if POSTER_COMO_LOGO:
            pl = poster_evento(emoji, comp, equipos, titulo, c["nombre"], c["logo"], etiqueta, modo, f"{eid}|{titulo}|logo", "h")
            if pl:
                LOGO_EVENTO[eid] = pl
        ic = f'<icon src="{_esc(p)}"/>' if p else ""
        x.append(f'<channel id="{eid}"><display-name>{_esc(emoji + " " + c["nombre"] + " · " + titulo)}</display-name><icon src="{_esc(c["logo"])}"/></channel>')
        if modo == "vivo":
            x.append(f'<programme start="{_xt(ini)}" stop="{_xt(fin)}" channel="{eid}"><title lang="es">{_esc(titulo)}</title>'
                     f'<desc lang="es">{_esc(desc)}</desc>{ic}<live/></programme>')
        else:   # cuenta atrás: la ficha dura hasta que empiece el evento
            ahora_ = AHORA.replace(second=0, microsecond=0) - dt.timedelta(minutes=5)
            x.append(f'<programme start="{_xt(ahora_)}" stop="{_xt(ini)}" channel="{eid}"><title lang="es">Empieza {DIAS[loc.weekday()]} {loc:%H:%M} · {_esc(titulo)}</title>'
                     f'<desc lang="es">{_esc(desc)}</desc>{ic}</programme>')
            x.append(f'<programme start="{_xt(ini)}" stop="{_xt(fin)}" channel="{eid}"><title lang="es">{_esc(titulo)}</title>'
                     f'<desc lang="es">{_esc(desc)}</desc>{ic}</programme>')
    for emoji, c, titulo, hasta, ini, fin, desc in vivos:
        ficha(evt_id(c, titulo, ini), c, emoji, titulo, desc, ini, fin, "vivo")
    for e in eventos:
        ficha(evt_id(e["canales"][0], e["titulo"], e["inicio"]), e["canales"][0], e["emoji"], e["titulo"], e["desc"], e["inicio"], e["fin"], "prox")
    x.append("</tv>")
    with gzip.open("guia_total.xml.gz", "wt", encoding="utf-8") as f:
        f.write("\n".join(x) + "\n")
    print(f"guia_total.xml.gz: {len(canal_guia)} canales, {sum(len(v) for v in programas.values())} programas, {len(vivos) + len(eventos)} fichas de evento ({n_post} con póster)")
    return True


try:
    GUIA_OK = generar_guia_total()
except Exception as e:  # noqa: BLE001
    print("! no se pudo generar la guía propia:", e)
    GUIA_OK = False
if _busquedas or _nuevos:
    json.dump(ESCUDOS, open(CACHE_ESCUDOS, "w", encoding="utf-8"), ensure_ascii=False, indent=0)

# --- armar los grupos --------------------------------------------------------------------
def entrada(c, grupo, texto, tvgid=None):
    attrs = f'tvg-id="{tvgid if (tvgid and GUIA_OK) else c["tvgid"]}" tvg-name="{c["nombre"]}" tvg-logo="{LOGO_EVENTO.get(tvgid) or c["logo"]}" group-title="{grupo}"'
    return [f"#EXTINF:-1 {attrs},{texto}", c["url"]]


ahora_l = []
for emoji, c, titulo, hasta, ini, fin, desc in vivos:
    marca = " (por confirmar)" if por_confirmar else ""
    ahora_l += entrada(c, GRUPO_AHORA, f'{emoji} {c["nombre"]} · {titulo} (hasta {hasta:%H:%M}){marca}', evt_id(c, titulo, ini))
if not ahora_l:   # el grupo siempre existe, aunque no haya nada en vivo
    ahora_l = [f'#EXTINF:-1 tvg-id="" tvg-name="Sin eventos" tvg-logo="" group-title="{GRUPO_AHORA}",Sin eventos en vivo ahora', "https://invalid.invalid/sin-eventos-en-vivo"]
prox_l = []
for e in eventos:
    c = e["canales"][0]
    loc = e["inicio"].astimezone(ZONA)
    n = len(e["canales"]) - 1
    otros = "" if n == 0 else (" (+1 canal)" if n == 1 else f" (+{n} canales)")
    prox_l += entrada(c, GRUPO_PROX, f'{e["emoji"]} {DIAS[loc.weekday()]} {loc:%d/%m %H:%M} · {c["nombre"]}{otros} · {e["titulo"]}', evt_id(c, e["titulo"], e["inicio"]))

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
cabecera_salida = cabecera
if GUIA_OK:
    u = f"https://raw.githubusercontent.com/{REPO}/{RAMA}/guia_total.xml.gz"
    cabecera_salida = f'#EXTM3U x-tvg-url="{u}" url-tvg="{u}"'
open(SALIDA, "w", encoding="utf-8").write("\n".join([cabecera_salida] + ahora_l + prox_l + resto) + "\n")
if GUIA_OK and Image is not None and os.path.isdir(CARPETA_POSTERS):
    for f in os.listdir(CARPETA_POSTERS):
        if f.endswith(".jpg") and f not in POSTERS_USADOS:
            os.remove(os.path.join(CARPETA_POSTERS, f))
print(f"LIVE NOW: {len(vivos)} {'(por confirmar) ' if por_confirmar else ''}en vivo | COMING SOON: {len(eventos)} próximos ({AHORA:%Y-%m-%d %H:%M} UTC)")


# --- diagnóstico opcional: ¿qué canal de qué guía emite esto a esta hora? (BUSCAR="palabra|otra", BUSCAR_FECHA="2026-12-21 06:04" UTC)
if os.environ.get("BUSCAR"):
    try:
        centro = dt.datetime.strptime(os.environ.get("BUSCAR_FECHA", ""), "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc) if os.environ.get("BUSCAR_FECHA") else AHORA
        pat_b = re.compile(os.environ["BUSCAR"], re.I)
        lo_b, hi_b = centro - dt.timedelta(minutes=90), centro + dt.timedelta(minutes=90)
        lin_b = [f"Búsqueda '{os.environ['BUSCAR']}' alrededor de {centro:%Y-%m-%d %H:%M} UTC (±90 min)", ""]
        for url_g, buf_g, ids_g in guias:
            buf_g.seek(0)
            nombre_g = url_g.rsplit("/", 1)[-1]
            for ev, el in ET.iterparse(buf_g, events=("end",)):
                if el.tag == "programme":
                    try:
                        a_, b_ = fecha(el.get("start")), fecha(el.get("stop"))
                    except Exception:  # noqa: BLE001
                        a_ = b_ = None
                    if a_ and b_ > lo_b and a_ < hi_b:
                        tit, dsc = _t(el, "title"), _t(el, "desc")
                        if pat_b.search(tit + " " + dsc[:300]):
                            cid_ = el.get("channel")
                            nom_ = (ids_g.get(cid_) or [""])[0]
                            lin_b.append(f"{nombre_g} | {cid_} | {nom_} | {a_:%d %H:%M}-{b_:%H:%M} | {tit[:50]} | {dsc[:90]}")
                    el.clear()
                elif el.tag == "channel":
                    el.clear()
        open("busqueda_guias.txt", "w", encoding="utf-8").write("\n".join(lin_b) + "\n")
        print(f"busqueda_guias.txt: {len(lin_b) - 2} coincidencias")
    except Exception as e:  # noqa: BLE001
        print("! búsqueda:", e)
