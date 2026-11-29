from pathlib import Path
import httpx
from app.ehle_weather import parse_ehle_metar, EhleWeatherService


def test_parse_metar_selects_rwy23_rh_and_calculates_crosswind():
    metar = "EHLE 291325Z 25014G22KT 9999 FEW025 SCT040 12/06 Q1018"
    wx = parse_ehle_metar(metar)
    assert wx.active_rwy == "23"
    assert wx.circuit_dir == "RH"
    assert wx.wind_dir_deg == 250
    assert wx.wind_speed_kt == 14
    assert wx.wind_gust_kt == 22
    assert wx.headwind_kt > 12.0
    assert wx.crosswind_from == "R"
    assert wx.hover_wind_warning is False
    assert wx.qnh_hpa == 1018
    assert "Runway two three in use" in wx.atis_script
    assert "right hand helicopter circuit" in wx.atis_script.lower()


def test_parse_metar_selects_rwy05_lh_and_flags_high_hover_wind():
    metar = "EHLE 291355Z 07026G36KT 8000 BKN018 08/05 Q1004"
    wx = parse_ehle_metar(metar)
    assert wx.active_rwy == "05"
    assert wx.circuit_dir == "LH"
    assert wx.hover_wind_warning is True
    assert wx.density_altitude_ft < 500
    assert "Runway zero five in use" in wx.atis_script
    assert "left hand helicopter circuit" in wx.atis_script.lower()


def test_parse_metar_handles_calm_and_negative_temps():
    metar = "EHLE 290625Z 00000KT CAVOK M02/M04 Q1025"
    wx = parse_ehle_metar(metar)
    assert wx.wind_speed_kt == 0
    assert wx.crosswind_from == "CALM"
    assert wx.temp_c == -2
    assert wx.dewpoint_c == -4


async def test_weather_service_caches_and_survives_offline(tmp_path: Path):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json=[{"rawOb": "EHLE 291325Z 24011KT 9999 FEW030 14/07 Q1015"}])
        raise httpx.ConnectError("offline")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = EhleWeatherService(tmp_path, cache_seconds=600, client=client)
        w1 = await svc.get_weather()
        w2 = await svc.get_weather()  # memory/disk cache hit
        w3 = await svc.get_weather(force_refresh=True)  # fails network, falls back to cache

    assert calls == 2
    assert w1.active_rwy == "23"
    assert w2.cached is True
    assert w3.cached is True
    assert w3.qnh_hpa == 1015


async def test_weather_service_cold_start_disk_fallback_retries_live_when_monotonic_small(tmp_path: Path, monkeypatch):
    (tmp_path / "ehle_metar.txt").write_text("EHLE 011000Z 05008KT 9999 FEW020 12/06 Q1010", encoding="utf-8")
    now_val = 10.0
    monkeypatch.setattr("app.ehle_weather.time.monotonic", lambda: now_val)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("transient boot network error")
        return httpx.Response(200, json=[{"rawOb": "EHLE 291400Z 23015KT 9999 SCT030 16/08 Q1022"}])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = EhleWeatherService(tmp_path, cache_seconds=600, client=client)
        w1 = await svc.get_weather()
        now_val = 15.0  # Still << cache_seconds
        w2 = await svc.get_weather()

    assert calls == 2
    assert w1.cached is True and w1.qnh_hpa == 1010
    assert w2.cached is False and w2.qnh_hpa == 1022


async def test_weather_service_null_item_json_falls_back_cleanly(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[None])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = EhleWeatherService(tmp_path, cache_seconds=600, client=client)
        wx = await svc.get_weather()

    assert wx.cached is True
    assert wx.station == "EHLE"
