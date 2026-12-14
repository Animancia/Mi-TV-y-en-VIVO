#!/usr/bin/env python3
"""Rellena huecos de la guía nueva con programas de la guía anterior.
Uso: python merge_guia.py guia_prev.xml guia_colombia.xml
(La guía nueva empieza a las 00:00 de Bogotá; sin esto, las noches de cada día quedan vacías.)"""
import datetime as dt
import sys
import xml.etree.ElementTree as ET

prev_p, new_p = sys.argv[1], sys.argv[2]
ahora = dt.datetime.now(dt.timezone.utc)


def f(s):
    s = s.strip()
    d = dt.datetime.strptime(s, "%Y%m%d%H%M%S %z" if " " in s else "%Y%m%d%H%M%S")
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


prev, new = ET.parse(prev_p).getroot(), ET.parse(new_p).getroot()
primero = {}
for p in new.findall("programme"):
    c = p.get("channel")
    s = f(p.get("start"))
    primero[c] = min(primero.get(c, s), s)
agregados = 0
for p in prev.findall("programme"):
    c = p.get("channel")
    if c in primero and f(p.get("start")) < primero[c] and f(p.get("stop")) > ahora - dt.timedelta(hours=12):
        new.append(p)
        agregados += 1
ET.ElementTree(new).write(new_p, encoding="utf-8", xml_declaration=True)
print(f"merge_guia: {agregados} programas recuperados de la guía anterior")
