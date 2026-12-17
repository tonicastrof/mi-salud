"""Que los números no engañen: deportes, calorías, nulos, predicciones,
readiness y comparativas semanales."""
from datetime import datetime, timedelta

import pytest

from _lib import analytics, metrics
from _lib.strava_client import sport_category, list_calories


HOY = datetime(2026, 12, 17, 12, 0)  # jueves


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(metrics, "ahora", lambda: HOY)
    monkeypatch.setattr(analytics, "ahora", lambda: HOY)


def act(days_ago, sport="Run", km=10.0, secs=3000, **kw):
    d = (HOY - timedelta(days=days_ago)).date().isoformat()
    return {"date": d, "sport": sport, "distance": km, "moving_time_sec": secs,
            "effort": 50, **kw}


# ─── Deportes y calorías ───

@pytest.mark.parametrize("st,cat", [
    ("Run", "Run"), ("TrailRun", "Run"), ("GravelRide", "Ride"),
    ("Walk", "Hike"), ("Padel", "Other"), ("WeightTraining", "Other"),
    ("Workout", "Other"), ("", "Other"),
])
def test_pádel_y_fuerza_no_son_carrera(st, cat):
    assert sport_category(st) == cat


def test_calorías_bici_desde_kj_sin_factor_mecánico():
    assert list_calories({"kilojoules": 1200}, "Ride") == 1200


def test_calorías_carrera_desde_potencia_no_se_inventan():
    # 820 kJ de potencia de carrera × 0,239 daba los 196 kcal de 8,7 km
    assert list_calories({"kilojoules": 820}, "Run") is None
    assert list_calories({"calories": 568}, "Run") == 568


# ─── Predicciones ───

def test_predicción_desde_la_mejor_carrera_reciente():
    acts = [
        act(11, km=9.918, secs=2240, name="Mar de Boiro"),   # 3:46/km
        act(2, km=8.7, secs=2402),                            # rodaje
        act(200, km=10, secs=2000),                           # demasiado antigua
        act(3, sport="Ride", km=50, secs=7800),
    ]
    basis = metrics.best_recent_performance(acts)
    assert basis["name"] == "Mar de Boiro"
    preds = {p["distance"]: p for p in metrics.predict_race_times(basis)}
    assert set(preds) == {"5K", "10K", "Media Maratón", "Maratón"}
    # Riegel 1,06 en el 10K: casi el tiempo real; maratón con 1,08 ~2:58
    assert 2240 < preds["10K"]["time_seconds"] < 2270
    assert 2 * 3600 + 55 * 60 < preds["Maratón"]["time_seconds"] < 3 * 3600 + 2 * 60


def test_sin_carreras_no_hay_predicción():
    assert metrics.predict_race_times(metrics.best_recent_performance([])) == []


# ─── Readiness ───

def test_readiness_no_inventa_componentes_que_faltan():
    r = metrics.calculate_training_readiness(sleep_score=80, hrv=None,
                                             body_battery=None, atl=20)
    assert r["missing"] == ["hrv", "body_battery"]
    assert r["breakdown"]["hrv"]["value"] is None
    # solo sueño (80) y carga (70): media ponderada 30/20
    assert r["score"] == round((80 * 30 + 70 * 20) / 50)


def test_readiness_sin_datos_es_nulo():
    r = metrics.calculate_training_readiness(atl=10)
    assert r["score"] is None


def test_hrv_contra_tu_rango_normal():
    dentro = metrics.calculate_training_readiness(hrv=70, hrv_baseline=(60, 80), atl=0)
    debajo = metrics.calculate_training_readiness(hrv=50, hrv_baseline=(60, 80), atl=0)
    assert dentro["breakdown"]["hrv"]["value"] == 80
    assert debajo["breakdown"]["hrv"]["value"] < 60


def test_vo2_de_garmin_se_conserva_si_hoy_no_llega():
    m = metrics.calculate_all(
        {"training_status": {}},
        {"profile": {"ftp": 250, "weight": 70}, "activities": []},
        previous={"vo2max_running_garmin": 58.4, "vo2max_running_date": "2026-12-10"},
    )
    assert m["vo2max_source"] == "garmin_running"
    assert m["vo2max_estimated"] == 58
    assert m["vo2max_running_date"] == "2026-12-10"


# ─── Semana: por deporte y al mismo punto ───

def test_volumen_semanal_separa_carrera_y_bici():
    acts = [act(1, km=10), act(2, sport="Ride", km=50), act(3, sport="Other", km=0)]
    w = analytics.weekly_volume(acts, 2)[-1]
    assert w["run_km"] == 10 and w["ride_km"] == 50 and w["km"] == 60


def test_comparativa_al_mismo_día_de_la_semana():
    # Semana en curso (lun 14 → jue 17): 20 km de carrera.
    # Semanas anteriores: 20 km hasta el jueves + tirada de 20 el domingo.
    acts = [act(3, km=10), act(1, km=10)]
    for w in range(1, 5):
        base = 7 * w
        acts += [act(base + 3, km=10), act(base + 1, km=10), act(base - 3, km=20)]
    s = analytics.build_analytics(acts)["summary"]
    assert s["this_week_run_km"] == 20
    assert s["avg_run_km_same_point_4w"] == 20   # justo: mismo punto, misma cifra
    assert s["avg_run_week_km_4w"] == 40          # la semana entera sí era más


def test_eficiencia_en_tendencia_de_carrera():
    rows = analytics.pace_trend([act(1, km=10, secs=3000, avg_hr=150)])
    # 200 m/min ÷ 150 ppm
    assert rows[0]["eff"] == 1.33


# ─── Sync de Strava: procesar el listado de punta a punta ───

def test_listado_de_strava_se_procesa_entero():
    """Un fallo aquí tira el sync entero y la app se queda con lo de ayer."""
    from _lib.strava_client import StravaClient
    s = StravaClient.__new__(StravaClient)
    raw = [
        {"id": 1, "name": "3x8min", "type": "Run", "sport_type": "Run", "distance": 12106.0,
         "moving_time": 3077, "elapsed_time": 3148, "total_elevation_gain": 10,
         "start_date_local": "2026-12-17T17:55:13Z", "average_heartrate": 160,
         "suffer_score": 105, "kilojoules": 900, "map": {"summary_polyline": ""}},
        {"id": 2, "name": "Bici", "type": "Ride", "sport_type": "GravelRide", "distance": 50056.0,
         "moving_time": 7823, "elapsed_time": 8395, "start_date_local": "2026-12-05T10:20:05Z",
         "kilojoules": 1271},
        {"id": 3, "name": "Pádel", "type": "Workout", "sport_type": "Padel", "distance": 0,
         "moving_time": 5400, "elapsed_time": 5400, "start_date_local": "2026-12-03T19:00:00Z"},
    ]
    pages = iter([raw, []])
    s._get = lambda ep, params=None: next(pages)
    acts = s.get_activities(count=200)
    run, ride, padel = acts
    assert (run["sport"], run["date"], run["pace"], run["calories"]) == ("Run", "2026-12-17", "4:14", None)
    assert run["date_formatted"] == "17 Dic 2026"
    assert (ride["sport"], ride["calories"], ride["avg_speed"]) == ("Ride", 1271, "23.1 km/h")
    assert (padel["sport"], padel["pace"], padel["avg_speed"]) == ("Other", None, None)
