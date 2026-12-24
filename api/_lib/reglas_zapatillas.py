"""Reglas de «Zapatilla recomendada». Este es el fichero que hay que tocar
para cambiar qué zapatilla toca en cada caso.

Son funciones puras: reciben un entreno o una carrera y los umbrales de
api/zapatillas.json, y devuelven (rol, motivo). Qué zapatilla concreta tiene
ese rol, sus km y las reservas por desgaste se resuelven en zapatillas.py.

En cada función las reglas van en orden y la primera que se cumple gana.
"""
import re
from datetime import date

from .workouts import family

DIARIO = "diario"
CALIDAD = "calidad_y_largas"
TRAIL = "trail"
LLUVIA_TRAIL = "lluvia_trail"      # lluvia, y reserva de las de trail
CORTA = "carrera_corta"
MARATON = "maraton"
ROLES = (DIARIO, CALIDAD, TRAIL, LLUVIA_TRAIL, CORTA, MARATON)
ROLES_COMPETICION = (CORTA, MARATON)

# Tipos de carrera de races.tipo() que no van por asfalto
FUERA_DE_ASFALTO = ("Trail", "Cross", "Andaina")

# Tipo de sesión según la etiqueta de Garmin (BASE, THRESHOLD...) o el título.
# Mismo criterio que WTIPOS en index.html, más el ritmo maratón.
TIPOS = [
    (r"recover|recupera|regenera", "Recuperación"),
    (r"sprint|speed|velocidad", "Sprint"),
    (r"anaer", "Anaeróbico"),
    (r"vo2", "VO₂ máx"),
    (r"threshold|umbral|lactate|lactato", "Umbral"),
    (r"tempo", "Tempo"),
    (r"ritmo (de )?(marat|media|carrera|competi|objetivo)|(marathon|race|goal) pace", "Ritmo de carrera"),
    (r"interval|series|fartlek|\d+\s*[x×]\s*\d+", "Intervalos"),
    (r"long|larg|tirada", "Larga"),
    (r"base|aerob|easy|suave|rodaje", "Base"),
]
RAPIDOS = {"Sprint", "Anaeróbico", "VO₂ máx", "Umbral", "Tempo", "Ritmo de carrera", "Intervalos"}
RITMO_CARRERA = next(r for r, nombre in TIPOS if nombre == "Ritmo de carrera")
LARGA = next(r for r, nombre in TIPOS if nombre == "Larga")


# ─── Leer el entreno ───

def tipo_entreno(w):
    txt = f"{w.get('phrase') or ''} {w.get('title') or ''}".lower().replace("_", " ")
    return next((nombre for patron, nombre in TIPOS if re.search(patron, txt)), None)


def _pasos(steps):
    """Los pasos en una lista plana: [(paso, veces que se repite)]."""
    out = []
    for st in steps or []:
        if "repeat" in st:
            out += [(s, n * (st.get("repeat") or 1)) for s, n in _pasos(st.get("steps"))]
        else:
            out.append((st, 1))
    return out


def _seg(ritmo):
    m, s = str(ritmo).split(":")
    return int(m) * 60 + int(s)


def paso_rapido(w, u):
    """Ritmo (s/km) del paso más rápido si baja de `ritmo_rapido`; si no, None."""
    ritmos = []
    for st, _ in _pasos(w.get("steps")):
        goal = st.get("goal") or {}
        if goal.get("type") == "pace" and goal.get("fast"):
            ritmos.append(goal["fast"])
        elif goal.get("type") == "speed" and goal.get("hi"):
            ritmos.append(round(3600 / goal["hi"]))
    mejor = min(ritmos, default=None)
    return mejor if mejor is not None and mejor < _seg(u["ritmo_rapido"]) else None


def _medida(w, campo, tipo_fin):
    """Duración o distancia total; si Garmin no la da, la suma de los pasos."""
    if w.get(campo):
        return w[campo]
    return sum(n * st["end"]["value"] for st, n in _pasos(w.get("steps"))
               if (st.get("end") or {}).get("type") == tipo_fin)


def es_larga(w, u):
    """Texto con la medida si es tirada larga («90 min», «18 km»); si no, None."""
    minutos = _medida(w, "duration_sec", "time") / 60
    km = _medida(w, "distance_m", "distance") / 1000
    if minutos > u["larga_min"]:
        return f"{round(minutos)} min"
    if km > u["larga_km"]:
        return f"{km:.1f} km".replace(".0 ", " ").replace(".", ",")
    if tipo_entreno(w) == "Larga" and not minutos and not km:
        return "sin duración en Garmin"
    return None


def es_calidad(w, u):
    return tipo_entreno(w) in RAPIDOS or paso_rapido(w, u) is not None


def _a_ritmo_de_carrera(w, u):
    notas = " ".join(st.get("note") or "" for st, _ in _pasos(w.get("steps")))
    txt = f"{w.get('phrase') or ''} {w.get('title') or ''} {w.get('description') or ''} {notas}"
    return bool(re.search(RITMO_CARRERA, txt.lower().replace("_", " "))) or paso_rapido(w, u) is not None


def es_entreno_trail(w):
    return bool(re.search(r"trail|monta[ñn]a", f"{w.get('sport_key')} {w.get('title')}".lower()))


def _bajo_techo(w):
    return bool(re.search(r"treadmill|cinta|indoor", f"{w.get('sport_key')} {w.get('title')}".lower()))


# ─── Leer la carrera ───

def km_carrera(r):
    """La distancia más larga de la prueba (la misma que usa tu predicción)."""
    return max((float(k) for k in r.get("km") or []), default=None)


def es_trail(r, u):
    if r.get("type") in FUERA_DE_ASFALTO:
        return True
    km, desnivel = km_carrera(r), r.get("elevation_m")
    return bool(km and desnivel and desnivel / km >= u["desnivel_alto_m_por_km"])


def es_media_o_maraton(r, u):
    km = km_carrera(r)
    return bool(km and km >= u["carrera_larga_desde_km"] and not es_trail(r, u))


def es_10k(r, u):
    km = km_carrera(r)
    return bool(km and 9.5 <= km <= 10.5 and not es_trail(r, u))


# ─── REGLAS ───

def regla_carrera(r, u):
    """Regla 1."""
    if es_trail(r, u):
        return TRAIL, r["type"] if r.get("type") in FUERA_DE_ASFALTO else "Desnivel alto"
    km = km_carrera(r)
    if es_media_o_maraton(r, u):
        return MARATON, "Maratón" if km > 40 else "Media maratón" if km < 22 else f"Carrera de {km:g} km".replace(".", ",")
    if km is None:
        return CORTA, "Carrera en ruta sin distancia publicada"
    return CORTA, f"Carrera de {km:g} km".replace(".", ",")


def regla_entreno(w, u):
    """Reglas 4, 5, 6 y 8. None si no es un entreno de correr. Por el monte
    manda el terreno: van con las de trail aunque lleven series o sean largos.

    La 8 se cumple porque aquí nunca se devuelve un rol de competición
    (zapatillas.py lo vuelve a filtrar al buscar reservas)."""
    if family(w.get("sport_key") or w.get("sport")) != "run":
        return None
    if es_entreno_trail(w):
        return TRAIL, "Entreno de trail"
    tipo = tipo_entreno(w)

    # 4. Bloques rápidos, dure lo que dure
    if tipo in RAPIDOS:
        return CALIDAD, f"{tipo} con bloques rápidos"
    ritmo = paso_rapido(w, u)
    if ritmo:
        return CALIDAD, f"Bloques a {ritmo // 60}:{ritmo % 60:02d}/km"

    # 5. Tirada larga
    larga = es_larga(w, u)
    if larga:
        return CALIDAD, f"Tirada larga ({larga})"

    # 6. Base, recuperación o larga corta a ritmo suave
    return DIARIO, {"Recuperación": "Recuperación suave", "Larga": "Larga corta a ritmo suave"}.get(
        tipo, "Rodaje suave")


def candidata_alphafly(w, primera, u):
    """Regla 2: ¿sirve para probar las de maratón antes de `primera`, la primera
    media/maratón a la vista? Tempo, o tirada larga con bloques a ritmo de carrera."""
    if not primera or es_entreno_trail(w) or not regla_entreno(w, u):
        return False
    dias = _dias(w, primera)
    if not u["prueba_semanas_min"] * 7 <= dias <= u["prueba_semanas_max"] * 7:
        return False
    tipo = tipo_entreno(w)
    if tipo in ("Base", "Recuperación", "Sprint"):      # regla 8
        return False
    larga = es_larga(w, u) or re.search(LARGA, (w.get("title") or "").lower())
    return tipo == "Tempo" or bool(larga and _a_ritmo_de_carrera(w, u))


def candidata_vaporfly(w, carrera, u):
    """Regla 3: sesión de calidad en los 7 días previos a un 10K."""
    if not es_10k(carrera, u) or es_entreno_trail(w) or not regla_entreno(w, u) or not 1 <= _dias(w, carrera) <= 7:
        return False
    return es_calidad(w, u) and tipo_entreno(w) not in ("Base", "Recuperación", "Sprint")      # regla 8


def candidata_lluvia(w, u):
    """Regla 7: con lluvia fuerte, las de lluvia son una opción más en un rodaje
    suave. No cambia la recomendada, y en los largos (regla 5) ni se menciona."""
    regla = regla_entreno(w, u)
    return bool(regla) and regla[0] == DIARIO and not _bajo_techo(w)


def _dias(w, carrera):
    return (date.fromisoformat(carrera["date"]) - date.fromisoformat(w["date"])).days
