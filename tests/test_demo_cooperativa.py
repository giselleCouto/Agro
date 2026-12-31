"""Cenário de cooperativa (?demo=cooperativa) separado da demo de cana."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from agroroute.api import app
from agroroute.cost import compute_cost
from agroroute.models import DEFAULT_FLEET, ClimateState, Segment, VehicleSpec
from agroroute.tenancy import scenario_of

client = TestClient(app)


def _start(scenario=None):
    url = "/v1/demo/start" + (f"?scenario={scenario}" if scenario else "")
    r = client.post(url)
    assert r.status_code == 200
    return r.json(), {"X-API-Key": r.json()["api_key"]}


def test_coop_session_has_light_fleet_only():
    meta, h = _start("cooperativa")
    cfg = client.get("/v1/tenant/config", headers=h).json()
    assert cfg["is_demo"] and cfg["scenario"] == "cooperativa"
    vs = client.get("/v1/vehicles", headers=h).json()
    assert set(vs) == {"vuc", "toco", "truck"}
    assert meta["sample"]["vehicle_id"] in vs
    assert client.get("/v1/billing/status", headers=h).json()["routes_per_month"] == 5
    fleet = client.get("/v1/fleet", headers=h).json()["vehicles"]
    assert fleet and {v["type"] for v in fleet} <= set(vs)
    dash = client.get("/v1/dashboard", headers=h).json()
    assert dash["routes"]["routes"] > 0
    assert {r["vehicle_id"] for r in dash["recent_routes"]} <= set(vs)


def test_cane_demo_is_unchanged():
    meta, h = _start()
    cfg = client.get("/v1/tenant/config", headers=h).json()
    assert cfg["is_demo"] and cfg["scenario"] is None
    assert set(client.get("/v1/vehicles", headers=h).json()) == set(DEFAULT_FLEET)
    assert meta["region"] == "Triângulo Mineiro (MG)"
    assert meta["sample"]["vehicle_id"] == "rodotrem"
    assert client.get("/v1/ingest/stats", headers=h).json()["telemetry_records"] >= 100
    a = client.post("/v1/assistant", json={"question": "como otimizar?"}, headers=h).json()
    assert "talhões" in a["answer"]


def test_coop_blocks_advanced_features_and_unknown_scenario():
    _, h = _start("cooperativa")
    assert client.get("/v1/billing/dev/activate?plan_id=essencial", headers=h).status_code == 403
    assert client.post("/v1/demo/start?scenario=outro").status_code == 422


def test_coop_sessions_expire_like_the_others():
    from agroroute.api import store
    _, h = _start("cooperativa")
    tid = client.get("/v1/tenant/config", headers=h).json()["tenant_id"]
    assert scenario_of(tid) == "cooperativa"
    assert tid in store.expired_demo_sessions(-10)


@pytest.mark.parametrize("q", [
    "ajuda", "qual a economia das minhas rotas?", "previsão de demanda", "qual meu plano?",
    "como otimizar várias rotas?", "manutenção", "minha frota", "xyz", "estoque perto de vencer"])
def test_coop_assistant_has_no_cane_words_or_savings_claims(q):
    _, h = _start("cooperativa")
    r = client.post("/v1/assistant", json={"question": q}, headers=h).json()
    text = r["answer"] + " ".join(r["data"].get("suggestions", []))
    assert not re.search(r"cana|usina|talh|safra|economi|calculadora", text, re.I), text


def _seg(km, slope=0.0):
    return Segment(lat0=0, lon0=0, lat1=0, lon1=0, dist_km=km, slope_pct=slope)


def test_fixed_consumption_replaces_the_heavy_truck_model():
    toco = VehicleSpec(id="toco", name="Toco", tare_t=5, payload_t=7, axles=2,
                       maintenance_rs_km=0.9, fuel_km_l=4.5)
    c = compute_cost([_seg(45, 3)], [], toco, 1.0, ClimateState.SECO, 1.0, 6.10)
    assert c.fuel_liters == 20.0 and c.fuel_cost == 122.0        # 90 km a 4,5 km/L
    assert c.maintenance_cost == 81.0 and c.total_cost == 203.0
    routed = compute_cost([_seg(44)], [], toco, 1.0, ClimateState.SECO, 1.0, 6.10, distance_km=45)
    assert routed.fuel_liters == 20.0                             # vale a distância do roteirizador
    one_way = compute_cost([_seg(45)], [], toco, 1.0, ClimateState.SECO, 1.0, 6.10, round_trip=False)
    assert one_way.fuel_liters == 10.0


def test_heavy_trucks_keep_the_physical_model():
    assert all(v.fuel_km_l is None for v in DEFAULT_FLEET.values())
    c = compute_cost([_seg(10)], [], DEFAULT_FLEET["rodotrem"], 1.0, ClimateState.SECO, 1.0, 6.0,
                     round_trip=False)
    # R0 * 70 t * 10 km, com o multiplicador da superfície desconhecida (1,05)
    assert c.fuel_liters == pytest.approx(0.0030 * 70 * 10 * 1.05, abs=0.01)


def test_prototype_page_keeps_fictitious_notice_and_makes_no_promise():
    html = client.get("/app/redistribuicao").text
    assert "Protótipo · dados fictícios" in html
    assert "ainda precisam ser definidas" in html
    assert not re.search(r"reduz\w* a zero", html)
