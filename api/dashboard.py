import sys, os
sys.path.insert(0, os.path.dirname(__file__))
import json
from http.server import BaseHTTPRequestHandler
from _lib.cache import load
from _lib.analytics import build_analytics
from _lib.auth import authorized, deny
from _lib.workouts import mark_done
from _lib.strava_client import sport_category
from _lib import zapatillas


def _normalize(activities):
    """Las actividades guardadas antes de este cambio traen el pádel o la
    fuerza como "Run". Se recalcula la categoría desde sport_type para que se
    vea bien sin esperar al próximo sync."""
    out = []
    for a in activities or []:
        if a.get("sport_type"):
            cat = sport_category(a["sport_type"])
            if cat != a.get("sport"):
                a = dict(a, sport=cat)
                if cat != "Run":
                    a["pace"] = None
        out.append(a)
    return out

class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if not authorized(self.headers):
            return deny(self)
        g = load("garmin") or {}
        s = load("strava") or {}
        m = load("metrics") or {}
        meta = load("meta") or {}
        plan = load("garmin_plan") or {}
        acts = _normalize(s.get("activities", []))
        rec = zapatillas.crear_desde_redis(s)

        payload = {
            "meta": meta,
            "has_data": bool(meta),
            "profile": s.get("profile", {}),
            # Garmin hoy
            "daily": g.get("daily", {}),
            "sleep": g.get("sleep", {}),
            "heart_rate": g.get("heart_rate", {}),
            "stress": g.get("stress", {}),
            "body_battery": g.get("body_battery", []),
            "hrv": g.get("hrv", {}),
            "training_status": g.get("training_status", {}),
            "spo2": g.get("spo2", {}),
            "respiration": g.get("respiration", {}),
            # Garmin semanal
            "steps_week": g.get("steps_week", []),
            "hrv_week": g.get("hrv_week", []),
            "sleep_week": g.get("sleep_week", []),
            "stress_week": g.get("stress_week", []),
            "rhr_trend": g.get("rhr_trend", []),
            "body_battery_week": g.get("body_battery_week", []),
            # Garmin Coach / calendario
            "scheduled_workouts": zapatillas.poner_en_entrenos(
                rec, mark_done(plan.get("workouts"), acts)),
            "zapatillas": zapatillas.resumen(rec),
            # Strava
            "activities": acts,
            "analytics": build_analytics(acts),
            "gear": s.get("gear", []),
            "zones": s.get("zones", {}),
            # Calculadas
            "fitness": m.get("fitness", {}),
            "acwr": m.get("acwr", {}),
            "race_predictions": m.get("race_predictions", []),
            "readiness": m.get("readiness", {}),
            "training_summary": m.get("training_summary", {}),
            "vo2max_estimated": m.get("vo2max_estimated"),
            "vo2max_source": m.get("vo2max_source"),
            "vo2max_running_date": m.get("vo2max_running_date"),
            "vo2max_from_ftp": m.get("vo2max_from_ftp"),
            "race_basis": m.get("race_basis"),
        }

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(json.dumps(payload, default=str).encode())
