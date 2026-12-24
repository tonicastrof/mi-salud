"""Zapatilla recomendada para cada entreno y carrera, y desgaste del material.

Qué rol toca en cada caso lo deciden las reglas de reglas_zapatillas.py; aquí
se busca la zapatilla de api/zapatillas.json que tiene ese rol, se le ponen los
km de Strava y, si está retirada o gastada, se pasa a la reserva.
"""
import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path

from . import reglas_zapatillas as reglas
from .tz import hoy
from .workouts import family

logger = logging.getLogger(__name__)
CONFIG = Path(__file__).resolve().parent.parent / "zapatillas.json"
AVISO_STRAVA = "añádela en Strava"
SEMANAS = 4


def cargar_config():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


# ─── Km de Strava ───

def _num(gear_id):
    """«g28701670» y «28701670» son la misma: la API y la web no coinciden."""
    return re.sub(r"\D", "", str(gear_id or ""))


def _palabras(nombre):
    return set(re.findall(r"[a-z0-9]+", (nombre or "").lower()))


def _en_strava(z, gear):
    """La zapatilla en el material de Strava: por id o, si no lo has puesto,
    porque el nombre de Strava lleva todas las palabras del nuestro."""
    pares = [g for g in gear or [] if g.get("type") == "Shoe"]
    if z.get("gear_id"):
        return next((g for g in pares if _num(g.get("id")) == _num(z["gear_id"])), None)
    iguales = [g for g in pares if _palabras(z["nombre"]) <= _palabras(g.get("name"))]
    # Con dos pares del mismo modelo, el nuevo es el que lleva menos km
    return min(iguales, key=lambda g: g.get("distance_km") or 0, default=None)


def material(strava, config=None, today=None):
    """Todas las zapatillas de la configuración con km, desgaste y previsión."""
    config = config or cargar_config()
    strava = strava or {}
    gear, today = strava.get("gear") or [], today or hoy()
    desde = (today - timedelta(days=SEMANAS * 7 - 1)).isoformat()
    aviso_pct = config["umbrales"]["aviso_desgaste_pct"]
    out = []
    for z in config["zapatillas"]:
        g = _en_strava(z, gear)
        gid = _num(g["id"]) if g else ""
        km, km_max = round((g or {}).get("distance_km") or 0), z["km_max"]
        recientes = sum(a.get("distance") or 0 for a in strava.get("activities") or []
                        if gid and _num(a.get("gear_id")) == gid
                        and desde <= (a.get("date") or "") <= today.isoformat())
        semana = round(recientes / SEMANAS, 1)
        pct = 100 * km / km_max
        aviso = None
        if not g:
            aviso = AVISO_STRAVA if gear else "sin km de Strava: sincroniza"
        elif pct > 100:
            aviso = "⚠️ vida útil superada"
        elif pct > aviso_pct:
            aviso = "⚠️ cerca de retirarla"
        limite = None
        if z["activa"] and semana and km < km_max:
            limite = (today + timedelta(weeks=(km_max - km) / semana)).isoformat()
        out.append({
            "nombre": z["nombre"], "corto": z.get("corto") or z["nombre"], "foto": z.get("foto"),
            "rol": z["rol"], "activa": bool(z["activa"]), "gear_id": g["id"] if g else z.get("gear_id"),
            "en_strava": bool(g), "km": km, "km_max": km_max, "pct": round(pct),
            "aviso": aviso, "km_semana": semana, "limite": limite,
        })
    return out


# ─── Del rol a la zapatilla ───

def _util(z):
    return z["activa"] and z["km"] <= z["km_max"]


def elegir(rol, zapas, reservas, competicion=False):
    """(zapatilla, la que tocaba si se ha pasado a la reserva)."""
    titular = next((z for z in zapas if z["rol"] == rol and z["activa"]),
                   next((z for z in zapas if z["rol"] == rol), None))
    vistos = []
    while rol and rol not in vistos:
        vistos.append(rol)
        permitido = competicion or rol not in reglas.ROLES_COMPETICION      # regla 8
        z = next((z for z in zapas if z["rol"] == rol and _util(z)), None) if permitido else None
        if z:
            return z, titular if rol != vistos[0] else None
        rol = reservas.get(rol)
    # Todas gastadas: mejor la que tocaba (con su aviso) que nada
    return (titular, None) if titular and titular["activa"] else (None, None)


def _ficha(z, motivo):
    return {k: z[k] for k in ("nombre", "corto", "foto", "km", "km_max", "pct", "aviso")} | {
        "motivo": motivo, "sugerencias": []}


class Recomendador:
    """Junta configuración, km y carreras para recomendar entreno a entreno."""

    def __init__(self, strava, carreras, config=None, today=None):
        self.config = config or cargar_config()
        self.u = self.config["umbrales"]
        self.today = today or hoy()
        self.strava = strava or {}
        self.zapas = material(self.strava, self.config, self.today)
        self.carreras = sorted((r for r in carreras or [] if r.get("date", "") >= self.today.isoformat()),
                               key=lambda r: r["date"])
        self.primera_larga = self._primera_larga()

    def _primera_larga(self):
        """La primera media/maratón: apuntada, o un objetivo del fichero de configuración."""
        objetivos = [r for r in self.config.get("objetivos") or [] if r["date"] >= self.today.isoformat()]
        largas = [r for r in self.carreras + objetivos if reglas.es_media_o_maraton(r, self.u)]
        return min(largas, key=lambda r: r["date"], default=None)

    def _recomendar(self, regla, competicion=False):
        if not regla:
            return None
        rol, razon = regla
        z, titular = elegir(rol, self.zapas, self.config["reservas"], competicion)
        if not z:
            return None
        motivo = f"{razon} → {z['corto']}"
        if titular:
            motivo += f" ({titular['corto']} {'superó su vida útil' if titular['activa'] else 'retirada'})"
        return _ficha(z, motivo)

    def carrera(self, r):
        return self._recomendar(reglas.regla_carrera(r, self.u), competicion=True)

    def _es_la_carrera(self, w):
        """Garmin mete la propia carrera en el calendario como un entreno más."""
        if not w.get("title") or family(w.get("sport_key") or w.get("sport")) != "run":
            return None
        titulo = w["title"].lower()
        for r in self.carreras:
            nombre = (r.get("name") or "").lower()
            if r["date"] == w.get("date") and nombre and (
                    titulo in nombre or nombre in titulo
                    or (reglas.tipo_entreno(w) is None and re.search(r"race|carrera|competi", titulo))):
                return r
        return None

    def entrenos(self, workouts, lluvia=None):
        """Copias de los entrenos con `zapatilla`. Los hechos se quedan sin ella.

        lluvia: fechas con lluvia fuerte. La previsión solo la tiene el navegador;
        con None se añade `zapatilla_lluvia` (la misma ficha con la sugerencia de
        lluvia) donde la habría, para que elija él."""
        out = []
        pruebas = self._pruebas_libres()
        con_vaporfly = set()        # carreras que ya tienen su sesión sugerida
        for w in sorted(workouts or [], key=lambda w: w.get("date") or ""):
            w = dict(w)
            out.append(w)
            if w.get("done"):
                continue
            r = self._es_la_carrera(w)
            if r:
                w["zapatilla"] = self.carrera(r)
                continue
            w["zapatilla"] = z = self._recomendar(reglas.regla_entreno(w, self.u))
            if not z:
                continue
            mojada = self._disponible(reglas.LLUVIA_TRAIL)
            if mojada and mojada["nombre"] != z["nombre"] and reglas.candidata_lluvia(w, self.u):
                con_lluvia = dict(z, sugerencias=[self._sugerencia(
                    mojada, f"Lluvia fuerte prevista: también te vale la {mojada['corto']}")])
                if lluvia is None:
                    w["zapatilla_lluvia"] = con_lluvia
                elif w["date"] in lluvia:
                    w["zapatilla"] = con_lluvia

            alphafly = self._disponible(reglas.MARATON)
            if pruebas > 0 and alphafly and reglas.candidata_alphafly(w, self.primera_larga, self.u):
                pruebas -= 1
                w["zapatilla"]["sugerencias"].append(self._sugerencia(
                    alphafly, f"Candidata a probar {alphafly['corto']} antes de {self.primera_larga['name']}"))
            vaporfly = self._disponible(reglas.CORTA)
            for r in self.carreras if vaporfly else []:
                if r["date"] not in con_vaporfly and reglas.candidata_vaporfly(w, r, self.u):
                    con_vaporfly.add(r["date"])
                    w["zapatilla"]["sugerencias"].append(self._sugerencia(
                        vaporfly, f"Puede ir con {vaporfly['corto']}: semana previa a {r['name']}"))
                    break
        return out

    def _disponible(self, rol):
        return next((z for z in self.zapas if z["rol"] == rol and _util(z)), None)

    @staticmethod
    def _sugerencia(z, texto):
        return {"nombre": z["nombre"], "foto": z["foto"], "km": z["km"], "aviso": z["aviso"], "texto": texto}

    def _pruebas_libres(self):
        """Sesiones que quedan para probar las de maratón: el máximo menos las
        ya corridas con ellas; ninguna si ya has competido con ellas."""
        z = self._disponible(reglas.MARATON)
        if not z:
            return 0
        usos = [a for a in self.strava.get("activities") or []
                if z["en_strava"] and _num(a.get("gear_id")) == _num(z["gear_id"])]
        if any(a.get("is_race") for a in usos):
            return 0
        return self.u["prueba_max_sesiones"] - len(usos)


# ─── Para los endpoints ───
# Un fallo aquí (p. ej. una coma de más en zapatillas.json) no puede tumbar el
# panel ni el dossier: se registra y se sigue sin recomendaciones.

def crear(strava, carreras):
    try:
        return Recomendador(strava, carreras)
    except Exception as e:
        logger.error(f"zapatillas: {e!r}")
        return None


def crear_desde_redis(strava):
    """Con las carreras apuntadas que haya en Redis."""
    try:
        from .races import upcoming_signed
        carreras = upcoming_signed()
    except Exception as e:
        logger.error(f"zapatillas, carreras: {e!r}")
        carreras = []
    return crear(strava, carreras)


def poner_en_entrenos(rec, workouts, lluvia=None):
    if not rec:
        return workouts
    try:
        return rec.entrenos(workouts, lluvia)
    except Exception as e:
        logger.error(f"zapatillas, entrenos: {e!r}")
        return workouts


def poner_en_carreras(payload, strava):
    """Añade `zapatilla` a las carreras apuntadas de races.payload()."""
    signed = [r for r in payload["items"] if r.get("signed")]
    rec = crear(strava, signed) if signed else None
    try:
        for r in signed if rec else []:
            r["zapatilla"] = rec.carrera(r)
    except Exception as e:
        logger.error(f"zapatillas, carreras: {e!r}")
    return payload


def resumen(rec):
    """Lo que enseña la tarjeta de material."""
    if not rec:
        return None
    return {"material": rec.zapas, "lluvia_fuerte_mm": rec.u["lluvia_fuerte_mm"]}


# ─── Dossier ───

def lineas_dossier(ficha):
    """«👟 Zapatilla: <nombre> (<km> km) — <motivo>» y, debajo, las sugerencias."""
    if not ficha:
        return []
    aviso = f" · {ficha['aviso']}" if ficha.get("aviso") else ""
    return [f"👟 Zapatilla: {ficha['nombre']} ({ficha['km']} km) — {ficha['motivo']}{aviso}"] + [
        f"💡 {s['texto']}" for s in ficha["sugerencias"]]


def lineas_carrera(rec, r):
    try:
        return lineas_dossier(rec.carrera(r)) if rec else []
    except Exception as e:
        logger.error(f"zapatillas, dossier: {e!r}")
        return []


def bloque_desgaste(rec):
    if not rec:
        return ""
    lines = ["## Desgaste de las zapatillas"]
    for z in rec.zapas:
        bits = [f"- {z['nombre']}: {z['km']}/{z['km_max']} km ({z['pct']} %)", prevision(z)]
        if z["aviso"]:
            bits.append(z["aviso"])
        lines.append(" · ".join(bits))
    return "\n".join(lines) + "\n"


def prevision(z):
    if not z["activa"]:
        return "retirada"
    if z["limite"]:
        return (f"{z['km_semana']:g} km/semana en las últimas {SEMANAS}, "
                f"llega al límite hacia el {date.fromisoformat(z['limite']).strftime('%d-%m-%Y')}")
    if z["km"] >= z["km_max"]:
        return "ya en el límite"
    return f"sin uso en las últimas {SEMANAS} semanas"
