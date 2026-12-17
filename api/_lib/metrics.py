"""
Calculador de Métricas Derivadas
CTL/ATL/TSB, Ratio Agudo:Crónico, Predicciones de carrera, Training Readiness.
"""

import math
from datetime import datetime, timedelta
from .tz import ahora


def current_body_battery(garmin_data: dict) -> int:
    """Body Battery de ahora mismo: el resumen diario y, si no, el último punto
    de la curva del día. Nunca el máximo, que al despertarte es casi siempre 100."""
    daily = garmin_data.get("daily") or {}
    value = daily.get("body_battery_current") or 0
    if not value:
        timeline = garmin_data.get("body_battery") or []
        if timeline:
            value = timeline[-1].get("battery") or 0
    return int(value or 0)


def calculate_fitness_fatigue_form(activities: list, max_history_days: int = 400) -> dict:
    """
    Calcula CTL (Fitness), ATL (Fatiga), TSB (Forma) usando
    los valores de Relative Effort (suffer_score) de Strava.

    CTL = media exponencial ponderada de 42 días
    ATL = media exponencial ponderada de 7 días
    TSB = CTL - ATL

    La simulación arranca en la actividad más antigua disponible (con tope de
    max_history_days) y siembra ambas medias con la carga media de las dos
    primeras semanas. Antes arrancaba 56 días atrás con un CTL fijo de 20: como
    el CTL tarda ~42 días en olvidar de dónde parte, ese 20 seguía pesando un
    26% en el valor final, infravaloraba el Fitness y hundía la Forma.
    """
    if not activities:
        return {"timeline": [], "current": {"ctl": 0, "atl": 0, "tsb": 0}}

    # Crear mapa de carga diaria
    today = ahora().date()

    daily_load = {}
    for a in activities:
        try:
            date = datetime.fromisoformat(a["date"]).date()
        except (ValueError, KeyError):
            continue
        if date > today:
            continue
        effort = a.get("effort", 0) or 0
        daily_load[date] = daily_load.get(date, 0) + effort

    if not daily_load:
        return {"timeline": [], "current": {"ctl": 0, "atl": 0, "tsb": 0}}

    start_date = max(min(daily_load), today - timedelta(days=max_history_days))
    history_days = (today - start_date).days + 1

    # Semilla: carga media diaria de las dos primeras semanas que conocemos.
    # Representa el entrenamiento que ya arrastrabas antes de los datos.
    seed_days = min(14, history_days)
    seed = sum(
        daily_load.get(start_date + timedelta(days=i), 0) for i in range(seed_days)
    ) / seed_days

    # Calcular CTL/ATL/TSB día a día
    ctl = float(seed)
    atl = float(seed)
    timeline = []

    current_date = start_date
    while current_date <= today:
        load = daily_load.get(current_date, 0)
        ctl = ctl + (load - ctl) / 42
        atl = atl + (load - atl) / 7
        tsb = ctl - atl

        timeline.append({
            "date": current_date.isoformat(),
            "ctl": round(ctl, 1),
            "atl": round(atl, 1),
            "tsb": round(tsb, 1),
            "load": load,
        })
        current_date += timedelta(days=1)

    current = timeline[-1] if timeline else {"ctl": 0, "atl": 0, "tsb": 0}

    # Interpretar forma
    tsb_val = current["tsb"]
    if tsb_val > 15:
        status = "desentrenado"
        emoji = "📉"
        advice = "Llevas mucho tiempo sin carga — vuelve progresivamente"
    elif tsb_val > 5:
        status = "descansado"
        emoji = "🟢"
        advice = "Buen momento para competir o hacer un test"
    elif tsb_val > -5:
        status = "equilibrado"
        emoji = "🟡"
        advice = "Puedes entrenar con normalidad"
    elif tsb_val > -15:
        status = "cargando"
        emoji = "🔶"
        advice = "Acumulando fatiga — vigila la recuperación"
    else:
        status = "fatigado"
        emoji = "🔴"
        advice = "Considera descanso activo o descarga"

    return {
        "timeline": timeline[-28:],  # Últimos 28 días
        "current": {
            "ctl": current["ctl"],
            "atl": current["atl"],
            "tsb": current["tsb"],
            "status": status,
            "emoji": emoji,
            "advice": advice,
            # Con menos de 42 días de historial el CTL aún no ha convergido:
            # el Fitness (y por tanto la Forma) hay que cogerlos con pinzas.
            "history_days": history_days,
            "warmup": history_days < 42,
        },
    }


def calculate_acwr(activities: list) -> dict:
    """
    Ratio Agudo:Crónico (Acute:Chronic Workload Ratio).

    Trabaja con VENTANAS MÓVILES de 7 días que terminan hoy, no con semanas
    naturales de lunes a domingo: aguda = hoy-6→hoy, crónica = media de los
    últimos 28 días. Es lo correcto para el ACWR (siempre 7 días completos),
    pero NO es el mismo número que la barra de la gráfica «Volumen por
    semana», que va de lunes a hoy y está a medias hasta el domingo.

    Esa diferencia es la que hacía que la misma carga apareciese como 202 en
    la gráfica y como 400 en el informe. Ahora la salida dice explícitamente
    qué ventana cubre cada valor para que no se puedan confundir.

    Zona segura: 0.8 — 1.3. Riesgo: > 1.5.
    """
    today = ahora().date()

    def window_load(days_back_start, days_back_end):
        """Carga en la ventana [days_back_end, days_back_start) días atrás."""
        total = 0
        for a in activities:
            try:
                date = datetime.fromisoformat(a["date"]).date()
            except (ValueError, KeyError):
                continue
            days_ago = (today - date).days
            if days_back_end <= days_ago < days_back_start:
                total += a.get("effort", 0) or 0
        return total

    w1 = window_load(7, 0)       # hoy-6  → hoy
    w2 = window_load(14, 7)      # hoy-13 → hoy-7
    w3 = window_load(21, 14)
    w4 = window_load(28, 21)
    acute = w1
    chronic = (w1 + w2 + w3 + w4) / 4

    ratio = round(acute / chronic, 2) if chronic > 0 else 0

    if ratio > 1.5:
        risk = "alto"
        emoji = "⚠️"
        color = "red"
    elif ratio > 1.3:
        risk = "atención"
        emoji = "⚡"
        color = "orange"
    elif ratio >= 0.8:
        risk = "óptimo"
        emoji = "✅"
        color = "green"
    else:
        risk = "bajo"
        emoji = "📉"
        color = "blue"

    def _range(days_back_start, days_back_end):
        ini = today - timedelta(days=days_back_start - 1)
        fin = today - timedelta(days=days_back_end)
        return f"{ini.isoformat()}→{fin.isoformat()}"

    return {
        "ratio": ratio,
        "acute_load": acute,
        "acute_days": 7,
        "chronic_load": round(chronic),
        "chronic_days": 28,
        "risk": risk,
        "emoji": emoji,
        "color": color,
        # Ventanas móviles de 7 días, de la más antigua a la más reciente.
        # Ojo: NO son semanas de lunes a domingo (ver docstring).
        "weekly_loads": [w4, w3, w2, w1],
        "window": "rolling_7d",
        "rolling_loads": [
            {"load": w4, "label": "día -28 a -22", "range": _range(28, 21)},
            {"load": w3, "label": "día -21 a -15", "range": _range(21, 14)},
            {"load": w2, "label": "día -14 a -8", "range": _range(14, 7)},
            {"load": w1, "label": "últimos 7 días", "range": _range(7, 0)},
        ],
    }


# Distancias que se predicen. La maratón usa un exponente de Riegel algo más
# alto (1,08): con 1,06 la fórmula es optimista en 42 km para quien no es élite,
# porque no ve el muro de glucógeno ni el volumen de tiradas largas.
RACE_DISTANCES = [
    {"name": "5K", "km": 5.0, "exp": 1.06},
    {"name": "10K", "km": 10.0, "exp": 1.06},
    {"name": "Media Maratón", "km": 21.0975, "exp": 1.06},
    {"name": "Maratón", "km": 42.195, "exp": 1.08},
]


def _hms(seconds):
    seconds = int(round(seconds))
    h, m, s = seconds // 3600, (seconds % 3600) // 60, seconds % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def riegel(seconds, km_from, km_to, exp=1.06):
    """Tiempo equivalente en otra distancia (Riegel: T2 = T1·(D2/D1)^exp)."""
    return seconds * (km_to / km_from) ** exp


def best_recent_performance(activities, days=120, min_km=3.0, max_km=30.0):
    """
    La carrera reciente que mejor dice tu nivel: de las salidas a pie de
    3-30 km de los últimos `days` días, la que da el 10K equivalente más rápido.

    Antes la «base» era el mejor ritmo medio de cualquier salida ≥4,8 km
    multiplicado por 5, como si un 10K a 3:46 fuese un 5K a 3:46.
    """
    cutoff = ahora().date() - timedelta(days=days)
    best = None
    for a in activities or []:
        if a.get("sport") != "Run":
            continue
        km = a.get("distance") or 0
        secs = a.get("moving_time_sec") or 0
        if not (min_km <= km <= max_km) or secs <= 0:
            continue
        try:
            d = datetime.fromisoformat(a["date"]).date()
        except (ValueError, KeyError, TypeError):
            continue
        if d < cutoff:
            continue
        eq10 = riegel(secs, km, 10.0)
        if best is None or eq10 < best["eq_10k"]:
            best = {"km": km, "seconds": secs, "name": a.get("name", ""),
                    "date": a.get("date"), "id": a.get("id"),
                    "is_race": bool(a.get("is_race")), "eq_10k": eq10}
    return best


def predict_race_times(basis) -> list:
    """Predicciones por Riegel desde una carrera real (`best_recent_performance`)."""
    if not basis:
        return []
    out = []
    for d in RACE_DISTANCES:
        secs = riegel(basis["seconds"], basis["km"], d["km"], d["exp"])
        pace = secs / d["km"]
        out.append({
            "distance": d["name"],
            "km": d["km"],
            "time": _hms(secs),
            "time_seconds": int(round(secs)),
            "pace": f"{int(pace // 60)}:{int(pace % 60):02d}/km",
        })
    return out


def calculate_training_readiness(
    sleep_score=None,
    hrv=None,
    body_battery=None,
    atl: float = 0,
    resting_hr=None,
    resting_hr_baseline=None,
    hrv_baseline=None,
) -> dict:
    """
    Readiness — cálculo PROPIO de esta app (no es el Training Readiness de
    Garmin). Sueño 30 %, HRV 25 %, Body Battery 25 %, carga 20 %, y resta
    puntos si la FC en reposo está por encima de tu media.

    - La HRV se puntúa contra TU rango normal (`hrv_baseline` = (bajo, alto),
      el «equilibrado» de Garmin). Sin él, contra un 20-100 ms genérico.
    - Si falta un componente no se rellena con un valor inventado (antes:
      sueño 70, HRV 60): se reparte su peso entre los que sí hay.
    """
    comps = {}
    if sleep_score:
        comps["sleep"] = (sleep_score, 30)
    if hrv:
        if hrv_baseline and hrv_baseline[0] and hrv_baseline[1] and hrv_baseline[1] > hrv_baseline[0]:
            lo, hi = hrv_baseline
            # Dentro de tu rango: 60-100. Por debajo cae rápido; por encima, 100.
            if hrv >= lo:
                hrv_norm = min(100, 60 + 40 * (hrv - lo) / (hi - lo))
            else:
                hrv_norm = max(0, 60 - 60 * (lo - hrv) / max(1, lo * 0.25))
        else:
            hrv_norm = min(100, max(0, (hrv - 20) * 100 / 80))
        comps["hrv"] = (hrv_norm, 25)
    if body_battery:
        comps["body_battery"] = (body_battery, 25)
    load_score = max(0, 100 - (atl or 0) * 1.5)
    comps["load"] = (load_score, 20)

    total_w = sum(w for _, w in comps.values())
    readiness = sum(v * w for v, w in comps.values()) / total_w if total_w else 0
    missing = [k for k in ("sleep", "hrv", "body_battery") if k not in comps]

    rhr_penalty = 0
    if resting_hr and resting_hr_baseline:
        hr_diff = resting_hr - resting_hr_baseline
        if hr_diff > 5:
            rhr_penalty = 8
        elif hr_diff > 3:
            rhr_penalty = 4
    readiness -= rhr_penalty

    readiness = max(0, min(100, round(readiness)))
    # Con solo la carga no hay readiness que valga
    if len(comps) == 1:
        readiness = None

    atl = atl or 0
    if atl > 50:
        recovery_hours = 48
    elif atl > 30:
        recovery_hours = 36
    elif atl > 15:
        recovery_hours = 24
    else:
        recovery_hours = 12

    if readiness is None:
        status, emoji = "Sin datos de sueño, HRV ni Body Battery", "⚪"
    elif readiness >= 75:
        status, emoji = "Listo para entrenar fuerte", "🟢"
    elif readiness >= 55:
        status, emoji = "OK para entreno moderado", "🟡"
    elif readiness >= 35:
        status, emoji = "Entreno suave o descanso activo", "🟠"
    else:
        status, emoji = "Día de descanso recomendado", "🔴"

    def comp(k):
        return {"value": round(comps[k][0]) if k in comps else None,
                "weight": {"sleep": 30, "hrv": 25, "body_battery": 25, "load": 20}[k]}

    return {
        "score": readiness,
        "status": status,
        "emoji": emoji,
        "recovery_hours": recovery_hours,
        "source": "propio",
        "missing": missing,
        "rhr_penalty": rhr_penalty,
        "rhr_baseline": resting_hr_baseline,
        "hrv_baseline": list(hrv_baseline) if hrv_baseline else None,
        "breakdown": {k: comp(k) for k in ("sleep", "hrv", "body_battery", "load")},
    }


def calculate_training_summary(activities: list, days: int = 21) -> dict:
    """Resumen de entrenamiento de los últimos N días (hoy incluido)."""
    # days-1: con days=21 la ventana es hoy-20→hoy, 21 días. Antes cogía 22.
    cutoff = ahora().date() - timedelta(days=days - 1)

    recent = []
    for a in activities:
        try:
            date = datetime.fromisoformat(a["date"]).date()
        except (ValueError, KeyError):
            continue
        if cutoff <= date <= ahora().date():
            recent.append(a)

    total_km = sum(a.get("distance", 0) for a in recent)
    total_elev = sum(a.get("elevation", 0) for a in recent)
    total_cal = sum(a.get("calories") or 0 for a in recent)
    total_time = sum(a.get("moving_time_sec", 0) for a in recent)

    by_sport = {}
    for a in recent:
        sport = a.get("sport", "Other")
        by_sport[sport] = by_sport.get(sport, 0) + a.get("distance", 0)

    return {
        "days": days,
        "count": len(recent),
        "total_km": round(total_km, 1),
        "total_elevation": total_elev,
        "total_calories": total_cal,
        "total_time_hours": round(total_time / 3600, 1),
        "by_sport": by_sport,
    }


def _rhr_baseline(garmin_data):
    """Tu FC en reposo normal: mediana de los días con dato de la semana
    anterior y de la tendencia de 8 semanas. Antes era un 52 fijo."""
    vals = [x.get("rhr") for x in (garmin_data.get("hrv_week") or [])[:-1]]
    vals += [x.get("rhr") for x in (garmin_data.get("rhr_trend") or [])]
    vals = sorted(v for v in vals if v)
    if len(vals) < 3:
        return None
    return vals[len(vals) // 2]


def calculate_all(garmin_data: dict, strava_data: dict, previous: dict = None) -> dict:
    """Calcula todas las métricas derivadas.

    `previous` son las métricas del cálculo anterior: si hoy Garmin no devuelve
    VO₂max (solo lo actualiza tras correr con GPS y FC), se conserva el último
    que dio, en vez de caer a la estimación desde el FTP de bici.
    """
    previous = previous or {}
    activities = strava_data.get("activities", [])
    profile = strava_data.get("profile", {})
    daily = garmin_data.get("daily", {})
    sleep = garmin_data.get("sleep", {})
    hrv = garmin_data.get("hrv", {})

    # VO₂max — el del reloj manda. La fórmula desde el FTP es de ciclismo y no
    # vale para correr: solo se usa, avisándolo, si Garmin no ha dado nunca uno.
    training_status = garmin_data.get("training_status", {}) or {}
    ftp = profile.get("ftp")
    weight = profile.get("weight")

    vo2max_ftp = None
    if ftp and weight:
        vo2max_ftp = round((ftp / weight) * 10.8 + 7)

    vo2max_run = training_status.get("vo2max_running")
    vo2max_run_date = training_status.get("date") if vo2max_run else None
    if not vo2max_run and previous.get("vo2max_running_garmin"):
        vo2max_run = previous["vo2max_running_garmin"]
        vo2max_run_date = previous.get("vo2max_running_date")
    vo2max = round(vo2max_run) if vo2max_run else vo2max_ftp
    vo2max_source = "garmin_running" if vo2max_run else ("ftp_estimate" if vo2max_ftp else None)

    fitness = calculate_fitness_fatigue_form(activities)
    acwr = calculate_acwr(activities)

    # Predicciones: desde tu mejor carrera reciente, no desde el VO₂max
    basis = best_recent_performance(activities)
    races = predict_race_times(basis)

    hrv_baseline = None
    if hrv.get("baseline_low") and hrv.get("baseline_high"):
        hrv_baseline = (hrv["baseline_low"], hrv["baseline_high"])
    readiness = calculate_training_readiness(
        sleep_score=sleep.get("score"),
        hrv=hrv.get("last_night_avg"),
        # Body Battery de ahora, no el máximo del día
        body_battery=current_body_battery(garmin_data) or daily.get("body_battery_high"),
        atl=fitness["current"]["atl"],
        resting_hr=daily.get("resting_hr"),
        resting_hr_baseline=_rhr_baseline(garmin_data),
        hrv_baseline=hrv_baseline,
    )

    summary = calculate_training_summary(activities)

    return {
        "vo2max_estimated": vo2max,
        "vo2max_source": vo2max_source,
        "vo2max_running_garmin": vo2max_run,
        "vo2max_running_date": vo2max_run_date,
        "vo2max_from_ftp": vo2max_ftp,
        "garmin_training_status": training_status,
        "fitness": fitness,
        "acwr": acwr,
        "race_predictions": races,
        "race_basis": basis,
        "readiness": readiness,
        "training_summary": summary,
    }
