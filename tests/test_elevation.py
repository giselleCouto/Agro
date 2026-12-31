"""Relevo: nunca parcial (rota sem relevo parece mais barata e ganha o ranking)."""
import asyncio
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agroroute import enrich, service
from agroroute.models import RouteJob, TenantConfig
from agroroute.providers import RawRoute

PTS = [[-20 - i * 0.001, -48.0] for i in range(150)]


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(enrich, "_ELEV_INTERVAL_S", 0.0)
    monkeypatch.setattr(enrich, "_elev_next_slot", 0.0)
    monkeypatch.setattr(enrich, "_elev_cache", {})


def _run(topo, meteo, points=PTS, times=1):
    calls = {"topo": 0, "meteo": 0}

    def handler(req):
        import json
        if "opentopodata" in req.url.host:
            calls["topo"] += 1
            n = len(json.loads(req.content)["locations"].split("|"))
            status = topo(calls["topo"])
            return httpx.Response(status, json={"results": [{"elevation": 500.0}] * n})
        calls["meteo"] += 1
        n = len(req.url.params["latitude"].split(","))
        return httpx.Response(meteo, json={"elevation": [700.0] * n})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return [await enrich.fetch_elevations(points, c) for _ in range(times)]
    return asyncio.run(go())[-1], calls


def test_retries_when_rate_limited():
    out, calls = _run(lambda n: 429 if n == 2 else 200, 200)
    assert out == [500.0] * 150 and calls == {"topo": 3, "meteo": 0}


def test_fallback_never_mixes_sources():
    out, _ = _run(lambda n: 200 if n == 1 else 429, 200)   # 1º lote ok, 2º recusado
    assert out == [700.0] * 150


def test_total_failure_is_all_none():
    out, _ = _run(lambda n: 200 if n == 1 else 503, 503)
    assert out == [None] * 150


def test_cache_avoids_repeated_requests():
    _, calls = _run(lambda n: 200, 200, times=3)
    assert calls["topo"] == 2


def test_requests_are_spaced_across_visitors(monkeypatch):
    monkeypatch.setattr(enrich, "_ELEV_INTERVAL_S", 0.05)
    seen = []

    def handler(req):
        seen.append(asyncio.get_running_loop().time())
        return httpx.Response(200, json={"results": [{"elevation": 1.0}]})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await asyncio.gather(*(enrich.fetch_elevations([[-20 - i, -48]], c) for i in range(4)))
    asyncio.run(go())
    assert len(seen) == 4 and all(b - a > 0.025 for a, b in zip(seen, seen[1:]))


@pytest.mark.parametrize("ok", [True, False])
def test_job_costs_every_route_with_or_without_relief(monkeypatch, ok):
    class P:
        async def routes(self, *a):
            return [RawRoute("r", "mock", [[-20, -48], [-20.1, -48 - k / 10], [-20.2, -48]], 25.0 + k, 30)
                    for k in range(4)]

    async def elev(points, client):
        return [500.0 + 40 * (i % 2) if ok else None for i in range(len(points))]
    monkeypatch.setattr(service, "provider_for_tenant", lambda t: P())
    monkeypatch.setattr(service, "fetch_elevations", elev)
    job = RouteJob(origin_lat=-20, origin_lon=-48, dest_lat=-20.2, dest_lon=-48, climate="seco")
    r = asyncio.run(service.compute_batch([job], TenantConfig(tenant_id="t", name="t", api_key="x"))).results[0]
    assert r.error is None and r.elevation_ok is ok and len(r.options) == 4
    assert all((o.ascent_m > 0) is ok for o in r.options)
