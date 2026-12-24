from datetime import date, timedelta
from pathlib import Path

import pytest

from _lib import races, reglas_zapatillas as reglas, zapatillas
from _lib.coach_context import build_plan_block
from conftest import load_endpoint

HOY = date(2027, 1, 11)
GEAR = [{"id": "g1", "name": "New Balance FuelCell Rebel v5", "type": "Shoe", "distance_km": 100},
        {"id": "g2", "name": "New Balance FuelCell SC Trainer v3", "type": "Shoe", "distance_km": 200},
        {"id": "g28701670", "name": "Adidas Adizero EVO SL", "type": "Shoe", "distance_km": 643},
        {"id": "g26150866", "name": "Nike Vaporfly 3", "type": "Shoe", "distance_km": 268},
        {"id": "g5", "name": "Nike Alphafly 3", "type": "Shoe", "distance_km": 10},
        {"id": "g6", "name": "Joma Rase", "type": "Shoe", "distance_km": 50}]


def dia(n):
    return (HOY + timedelta(days=n)).isoformat()


def entreno(title="Base", minutos=45, n=1, **kw):
    return {"date": dia(n), "title": title, "sport_key": "running",
            "duration_sec": minutos * 60 if minutos else None, "steps": [], **kw}


def paso(fast, **kw):
    return {"type": "interval", "goal": {"type": "pace", "fast": fast, "slow": fast + 15}, **kw}


def carrera(km, n=30, type="Ruta", name="Carrera X"):
    return {"id": name, "name": name, "date": dia(n), "km": [km] if km else [], "type": type}


@pytest.fixture
def config():
    c = zapatillas.cargar_config()
    c["objetivos"] = []
    return c


def rec(config, carreras=(), km=None, actividades=(), gear=None):
    gear = [dict(g, distance_km=(km or {}).get(g["id"], g["distance_km"])) for g in (GEAR if gear is None else gear)]
    return zapatillas.Recomendador({"gear": gear, "activities": list(actividades)}, carreras, config, HOY)


def uno(r, w, lluvia=None):
    return r.entrenos([w], lluvia)[0].get("zapatilla")


def corto(ficha):
    return ficha and ficha["corto"]


def sugeridas(ws):
    return [[s["nombre"] for s in w["zapatilla"]["sugerencias"]] for w in ws]


# ─── Regla 1: carreras ───

@pytest.mark.parametrize("r, esperada", [
    (carrera(42.195), "Alphafly"),
    (carrera(21.0975), "Alphafly"),
    (carrera(10), "Vaporfly"),
    (carrera(5), "Vaporfly"),
    (carrera(None), "Vaporfly"),
    (carrera(42.195, type="Trail"), "Joma Rase"),
    (carrera(8, type="Cross"), "Joma Rase"),
    (dict(carrera(21.0975), elevation_m=900), "Joma Rase"),
    (dict(carrera(21.0975), elevation_m=150), "Alphafly"),
])
def test_regla_1_carreras(config, r, esperada):
    assert corto(rec(config).carrera(r)) == esperada


def test_regla_1_la_carrera_en_el_calendario_de_garmin(config):
    r = rec(config, [carrera(10, n=1, name="San Silvestre 10K")])
    assert corto(uno(r, entreno("San Silvestre 10K"))) == "Vaporfly"
    # «Carrera base» el mismo día es un rodaje, no la carrera
    assert corto(uno(r, entreno("Carrera base"))) == "Rebel v5"


# ─── Regla 2: probar las Alphafly ───

def test_regla_2_es_sugerencia_y_no_la_principal(config):
    z = uno(rec(config, [carrera(21.0975, n=30)]), entreno("Tempo 2x15"))
    assert z["corto"] == "SC Trainer"
    assert [s["nombre"] for s in z["sugerencias"]] == ["Nike Alphafly 3"]


@pytest.mark.parametrize("dias, sale", [(13, False), (14, True), (56, True), (57, False)])
def test_regla_2_entre_2_y_8_semanas(config, dias, sale):
    r = rec(config, [carrera(42.195, n=1 + dias)])
    assert bool(uno(r, entreno("Tempo"))["sugerencias"]) is sale


def test_regla_2_larga_solo_con_bloques_a_ritmo_de_carrera(config):
    r = rec(config, [carrera(42.195, n=30)])
    assert not uno(r, entreno("Tirada larga", 110))["sugerencias"]
    assert uno(r, entreno("Tirada larga", 110, description="Últimos 8 km a ritmo maratón"))["sugerencias"]
    assert uno(r, entreno("Tirada larga", 110, steps=[paso(250)]))["sugerencias"]
    assert not uno(r, entreno("Umbral 3x10"))["sugerencias"]


def test_regla_2_maximo_3_contando_las_ya_hechas(config):
    ws = [entreno("Tempo", n=n) for n in range(1, 6)]
    c = [carrera(21.0975, n=40)]
    assert [len(s) for s in sugeridas(rec(config, c).entrenos(ws))] == [1, 1, 1, 0, 0]
    hechas = [{"gear_id": "g5", "date": dia(-n), "distance": 10} for n in (3, 9)]
    assert [len(s) for s in sugeridas(rec(config, c, actividades=hechas).entrenos(ws))] == [1, 0, 0, 0, 0]
    # Si ya has competido con ellas no hay nada que probar
    compe = [{"gear_id": "g5", "date": dia(-60), "distance": 21, "is_race": True}]
    assert not any(sugeridas(rec(config, c, actividades=compe).entrenos(ws)))


def test_regla_2_no_cuenta_un_trail_largo_y_si_el_objetivo(config):
    assert not uno(rec(config, [carrera(42, n=30, type="Trail")]), entreno("Tempo"))["sugerencias"]
    config["objetivos"] = [{"name": "Maratón", "date": dia(30), "km": [42.195]}]
    assert uno(rec(config), entreno("Tempo"))["sugerencias"]


# ─── Regla 3: semana previa a un 10K ───

def test_regla_3_calidad_de_la_semana_del_10k(config):
    r = rec(config, [carrera(10, n=9)])
    ws = r.entrenos([entreno("Umbral", n=1), entreno("Base", n=3), entreno("Umbral", n=4), entreno("6x400", n=6)])
    assert sugeridas(ws) == [[], [], ["Nike Vaporfly 3"], []]      # solo una, y en los 7 días previos
    assert ws[2]["zapatilla"]["corto"] == "SC Trainer"


def test_regla_3_solo_10k(config):
    assert not uno(rec(config, [carrera(5, n=5)]), entreno("Umbral"))["sugerencias"]


# ─── Regla 4: bloques rápidos ───

@pytest.mark.parametrize("w", [
    entreno("Tempo"), entreno("Umbral 3x10"), entreno("Intervalos"), entreno("6x800"),
    entreno("Carrera", phrase="VO2MAX"), entreno("Sprint"), entreno("Carrera", phrase="LACTATE_THRESHOLD"),
    entreno("Ritmo maratón"), entreno("Marathon Pace"), entreno("Tempo", minutos=120),
    entreno("Base", steps=[paso(254)]),
    entreno("Carrera", steps=[{"repeat": 4, "steps": [paso(240)]}]),
    entreno("Carrera", steps=[{"goal": {"type": "speed", "lo": 13, "hi": 15}}]),
])
def test_regla_4_bloques_rapidos(config, w):
    assert corto(uno(rec(config), w)) == "SC Trainer"


def test_regla_4_a_4_15_justos_no_es_rapido(config):
    assert corto(uno(rec(config), entreno(steps=[paso(255)]))) == "Rebel v5"


@pytest.mark.parametrize("w", [
    entreno("Base", sport_key="trail_running"), entreno("Tempo", sport_key="trail_running"),
    entreno("Tirada larga por montaña", 120)])
def test_entrenos_de_trail(config, w):
    z = uno(rec(config, [carrera(10, n=5), carrera(42.195, n=30)]), w, {dia(1)})
    assert z["corto"] == "Joma Rase" and not z["sugerencias"]


# ─── Reglas 5 y 6: largas y suaves ───

@pytest.mark.parametrize("w, esperada", [
    (entreno("Base", 76), "SC Trainer"),
    (entreno("Base", 75), "Rebel v5"),
    (entreno("Base", 70, distance_m=16100), "SC Trainer"),
    (entreno("Base", 70, distance_m=16000), "Rebel v5"),
    (entreno("Tirada larga", None), "SC Trainer"),
    (entreno("Tirada larga", 70), "Rebel v5"),
    (entreno("Base", None, steps=[{"end": {"type": "time", "value": 5400}}]), "SC Trainer"),
    (entreno("Base", phrase="AEROBIC_BASE"), "Rebel v5"),
    (entreno("Recuperación", 30), "Rebel v5"),
    (entreno("Carrera", 40), "Rebel v5"),
])
def test_reglas_5_y_6(config, w, esperada):
    assert corto(uno(rec(config), w)) == esperada


# ─── Regla 7: lluvia fuerte ───

def con_lluvia(config, w):
    z = uno(rec(config), w, {dia(1)})
    return z["corto"], [s["nombre"] for s in z["sugerencias"]]


def test_regla_7_no_cambia_la_recomendada(config):
    assert con_lluvia(config, entreno("Base")) == ("Rebel v5", ["Adidas Adizero EVO SL"])
    assert not uno(rec(config), entreno("Base"), {dia(2)})["sugerencias"]


def test_regla_7_ni_en_largas_ni_en_calidad_ni_en_cinta(config):
    assert con_lluvia(config, entreno("Base", 100)) == ("SC Trainer", [])
    assert con_lluvia(config, entreno("Tempo")) == ("SC Trainer", [])
    assert con_lluvia(config, entreno("Base", sport_key="treadmill_running")) == ("Rebel v5", [])


def test_regla_7_solo_mientras_siga_activa(config):
    config["zapatillas"][2]["activa"] = False
    assert con_lluvia(config, entreno("Base")) == ("Rebel v5", [])


def test_regla_7_sin_prevision_se_mandan_las_dos(config):
    base, tempo = rec(config).entrenos([entreno("Base"), entreno("Tempo", n=2)])
    assert not base["zapatilla"]["sugerencias"] and base["zapatilla_lluvia"]["sugerencias"]
    assert "zapatilla_lluvia" not in tempo


# ─── Regla 8: nunca las de competición en suaves ni sprints ───

@pytest.mark.parametrize("titulo", ["Base", "Rodaje suave", "Recuperación", "Sprint"])
def test_regla_8(config, titulo):
    # Ni como sugerencia, ni aunque se pongan de reserva por error
    config["reservas"] = {"diario": "carrera_corta", "calidad_y_largas": "maraton"}
    r = rec(config, [carrera(10, n=5), carrera(42.195, n=30)], km={"g1": 701, "g2": 801})
    z = uno(r, entreno(titulo))
    assert z["corto"] in ("Rebel v5", "SC Trainer") and not z["sugerencias"]


# ─── Desgaste y reservas ───

def test_aviso_pasado_el_90(config):
    assert uno(rec(config, km={"g1": 630}), entreno())["aviso"] is None
    z = uno(rec(config, km={"g1": 631}), entreno())
    assert z["corto"] == "Rebel v5" and z["aviso"] == "⚠️ cerca de retirarla"


def test_reservas_por_desgaste(config):
    assert corto(uno(rec(config, km={"g1": 700}), entreno())) == "Rebel v5"
    z = uno(rec(config, km={"g1": 701}), entreno())
    assert z["corto"] == "SC Trainer" and "Rebel v5 superó su vida útil" in z["motivo"]
    assert corto(uno(rec(config, km={"g2": 801}), entreno("Tempo"))) == "Rebel v5"
    trail = carrera(20, type="Trail")
    assert corto(rec(config, km={"g6": 701}).carrera(trail)) == "EVO SL"
    assert corto(rec(config, km={"g6": 701, "g28701670": 751}).carrera(trail)) == "Rebel v5"


def test_reservas_por_inactiva(config):
    config["zapatillas"][0]["activa"] = False
    z = uno(rec(config), entreno())
    assert z["corto"] == "SC Trainer" and "Rebel v5 retirada" in z["motivo"]


def test_todas_gastadas_no_entra_en_bucle(config):
    z = uno(rec(config, km={"g1": 900, "g2": 900}), entreno())
    assert z["corto"] == "Rebel v5" and z["aviso"] == "⚠️ vida útil superada"


def test_dos_del_mismo_rol_usa_la_que_no_esta_gastada(config):
    config["zapatillas"].append(dict(config["zapatillas"][0], nombre="Otra diaria", corto="Otra", gear_id="g9"))
    assert corto(uno(rec(config, km={"g1": 701}), entreno())) == "Otra"


# ─── Km de Strava ───

def test_sin_strava_no_falla(config):
    reales = [g for g in GEAR if g["id"] in ("g28701670", "g26150866")]
    m = {z["corto"]: z for z in rec(config, gear=reales).zapas}
    assert m["Rebel v5"]["km"] == 0 and m["Rebel v5"]["aviso"] == "añádela en Strava"
    assert m["EVO SL"]["km"] == 643 and m["EVO SL"]["aviso"] is None
    assert "sincroniza" in rec(config, gear=[]).zapas[0]["aviso"]


def test_gear_id_con_o_sin_g(config):
    config["zapatillas"][2]["gear_id"] = "28701670"
    assert rec(config).zapas[2]["km"] == 643


def test_prevision_del_limite(config):
    acts = [{"gear_id": "g28701670", "date": dia(-n), "distance": 10} for n in (0, 7, 14, 27, 28)]
    evo = rec(config, actividades=acts).zapas[2]
    assert evo["km_semana"] == 10                      # el de hace 28 días queda fuera
    assert evo["limite"] == (HOY + timedelta(weeks=10.7)).isoformat()
    assert rec(config).zapas[2]["limite"] is None


# ─── Qué entrenos llevan zapatilla, dossier y configuración ───

def test_ni_bici_ni_hechos(config):
    r = rec(config)
    assert uno(r, entreno(sport_key="cycling")) is None
    assert uno(r, entreno(done=True)) is None


def test_dossier(config, monkeypatch):
    r = rec(config, [carrera(21.0975, n=30)])
    txt = build_plan_block(r.entrenos([entreno("Tempo", steps=[{"label": "Serie", "duration": "15 min"}])], set()))
    assert ("  - Serie · 15 min\n"
            "  👟 Zapatilla: New Balance SC Trainer v3 (200 km) — Tempo con bloques rápidos → SC Trainer\n"
            "  💡 Candidata a probar Alphafly") in txt
    monkeypatch.setattr(races, "upcoming_signed", lambda days=None: [carrera(10, name="Popular")])
    assert "👟 Zapatilla: Nike Vaporfly 3 (268 km) — Carrera de 10 km → Vaporfly" in races.coach_block(r)
    assert "👟" not in races.coach_block()
    assert "Adidas Adizero EVO SL: 643/750 km (86 %)" in zapatillas.bloque_desgaste(r)


def test_config_rota_no_tumba_la_app(tmp_path, monkeypatch):
    roto = tmp_path / "z.json"
    roto.write_text("{,}")
    monkeypatch.setattr(zapatillas, "CONFIG", roto)
    r = zapatillas.crear({}, [])
    ws = [entreno()]
    assert r is None and zapatillas.poner_en_entrenos(r, ws) == ws
    assert zapatillas.resumen(r) is None and zapatillas.bloque_desgaste(r) == ""


def test_dossier_del_endpoint(monkeypatch):
    coach = load_endpoint("coach")
    manana = (zapatillas.hoy() + timedelta(days=1)).isoformat()
    store = {"garmin_plan": {"workouts": [dict(entreno(), date=manana)]}, "strava": {"gear": GEAR, "activities": []}}
    monkeypatch.setattr(coach, "load", store.get)
    monkeypatch.setattr(races, "load", store.get)
    h = coach.handler.__new__(coach.handler)
    assert "👟 Zapatilla: New Balance Rebel v5 (100 km)" in h._build_dossier(None)
    assert "también te vale la EVO SL" not in h._build_dossier(None)
    assert "también te vale la EVO SL" in h._build_dossier(None, [manana])


def test_configuracion_valida():
    c = zapatillas.cargar_config()
    assert {z["rol"] for z in c["zapatillas"]} <= set(reglas.ROLES)
    assert set(c["reservas"]) == set(reglas.ROLES) and set(c["reservas"].values()) <= set(reglas.ROLES)
    for z in c["zapatillas"]:
        assert z["km_max"] > 0 and isinstance(z["activa"], bool) and z["foto"].startswith("/zapatillas/")
    for o in c["objetivos"]:
        date.fromisoformat(o["date"])


def test_mismo_objetivo_que_en_la_interfaz():
    html = (Path(__file__).resolve().parent.parent / "public/index.html").read_text()
    o = zapatillas.cargar_config()["objetivos"][0]
    assert f'name:"{o["name"]}",date:"{o["date"]}"' in html
