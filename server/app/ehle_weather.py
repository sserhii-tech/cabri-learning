import math
import re
import time
from pathlib import Path
import httpx
from app.models import EhleWeather

EHLE_ELEVATION_FT = -13
RWY_05_HDG = 52
RWY_23_HDG = 232
FALLBACK_METAR = "EHLE 011200Z 23008KT 9999 FEW030 15/08 Q1013"

ICAO_PHONETIC: tuple[str, ...] = (
    "Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel",
    "India", "Juliett", "Kilo", "Lima", "Mike", "November", "Oscar", "Papa",
    "Quebec", "Romeo", "Sierra", "Tango", "Uniform", "Victor", "Whiskey",
    "X-ray", "Yankee", "Zulu",
)


def derive_atis_info(observed_utc: str) -> tuple[str, str]:
    """Derive a realistic 30-minute rotating EHLE ATIS designator (A-Z / Alpha-Zulu) from METAR DDHHMMZ."""
    m = re.fullmatch(r"(\d{2})(\d{2})(\d{2})Z", (observed_utc or "").strip())
    if not m:
        return "A", "Alpha"
    hour = int(m.group(2)) % 24
    minute = int(m.group(3)) % 60
    idx = (hour * 2 + (1 if minute >= 30 else 0)) % 26
    return chr(ord("A") + idx), ICAO_PHONETIC[idx]


def _parse_signed_temp(token: str) -> int:
    """Parse a METAR temperature token where leading 'M' denotes negative Celsius."""
    return -int(token[1:]) if token.startswith("M") else int(token)


def _wind_components(wind_dir: int | None, speed_kt: int, rwy_hdg: int) -> tuple[float, float, str]:
    """Compute headwind, absolute crosswind (kt), and crosswind side ('L', 'R', or 'CALM')."""
    if wind_dir is None or speed_kt == 0:
        return 0.0, 0.0, "CALM"
    angle_deg = ((wind_dir - rwy_hdg + 540) % 360) - 180
    rad = math.radians(angle_deg)
    headwind = round(speed_kt * math.cos(rad), 1)
    crosswind_signed = speed_kt * math.sin(rad)
    crosswind = round(abs(crosswind_signed), 1)
    side = "CALM" if crosswind < 0.5 else ("R" if crosswind_signed > 0 else "L")
    return headwind, crosswind, side


def _density_altitude_ft(elev_ft: int, qnh_hpa: int, oat_c: int) -> int:
    """Estimate density altitude in feet from field elevation, QNH (hPa), and OAT (C)."""
    pressure_alt = elev_ft + (1013 - qnh_hpa) * 30
    isa_temp_c = 15.0 - 0.00198 * pressure_alt
    return int(round(pressure_alt + 120.0 * (oat_c - isa_temp_c)))


def parse_ehle_metar(metar_raw: str, cached: bool = False) -> EhleWeather:
    """Parse a raw EHLE METAR string into runway selection, wind math, DA, and ATIS script."""
    raw = " ".join(metar_raw.strip().split())
    time_m = re.search(r"\b(\d{6}Z)\b", raw)
    observed = time_m.group(1) if time_m else "000000Z"

    wind_m = re.search(r"\b(VRB|\d{3})(\d{2,3})(?:G(\d{2,3}))?KT\b", raw)
    if wind_m:
        dir_tok, spd_tok, gust_tok = wind_m.groups()
        wind_dir = None if dir_tok == "VRB" or (dir_tok == "000" and int(spd_tok) == 0) else int(dir_tok)
        wind_speed = int(spd_tok)
        wind_gust = int(gust_tok) if gust_tok else None
    else:
        wind_dir, wind_speed, wind_gust = None, 0, None

    hw05, cw05, side05 = _wind_components(wind_dir, wind_speed, RWY_05_HDG)
    hw23, cw23, side23 = _wind_components(wind_dir, wind_speed, RWY_23_HDG)
    if hw05 > hw23:
        active_rwy, circuit_dir = "05", "LH"
        headwind, crosswind, crosswind_from = hw05, cw05, side05
    else:
        active_rwy, circuit_dir = "23", "RH"
        headwind, crosswind, crosswind_from = hw23, cw23, side23

    temp_m = re.search(r"\b(M?\d{2})/(M?\d{2})\b", raw)
    temp_c = _parse_signed_temp(temp_m.group(1)) if temp_m else 15
    dew_c = _parse_signed_temp(temp_m.group(2)) if temp_m else 8

    qnh_m = re.search(r"\bQ(\d{4})\b", raw)
    qnh = int(qnh_m.group(1)) if qnh_m else 1013

    vis_m = re.search(r"\b(CAVOK|\d{4})\b", raw)
    vis_str = "CAVOK" if (vis_m and vis_m.group(1) == "CAVOK") else (f"{vis_m.group(1)} m" if vis_m else "9999 m")

    cloud_tokens = re.findall(r"\b(?:FEW|SCT|BKN|OVC)\d{3}(?:CB|TCU)?\b", raw)
    clouds_str = " ".join(cloud_tokens) if cloud_tokens else ("CAVOK" if "CAVOK" in raw else "NSC")

    peak_wind = max(wind_speed, wind_gust or 0)
    hover_warn = peak_wind >= 25
    da_ft = _density_altitude_ft(EHLE_ELEVATION_FT, qnh, temp_c)

    rwy_spoken = "zero five" if active_rwy == "05" else "two three"
    circ_spoken = "left hand" if circuit_dir == "LH" else "right hand"
    wind_spoken = (
        "wind calm"
        if wind_speed == 0
        else f"wind {'variable' if wind_dir is None else f'{wind_dir:03d} degrees'}, {wind_speed} knots"
        + (f", gusting {wind_gust} knots" if wind_gust else "")
    )
    atis_letter, atis_phonetic = derive_atis_info(observed)
    atis_script = (
        f"Lelystad Information {atis_phonetic}, time {observed[2:6]} Zulu. "
        f"Runway {rwy_spoken} in use, {circ_spoken} helicopter circuit south side. "
        f"{wind_spoken.capitalize()}. Visibility {vis_str}, clouds {clouds_str}. "
        f"Temperature {temp_c}, dewpoint {dew_c}. QNH {qnh} hectopascals. "
        f"Advise on initial contact you have Information {atis_phonetic}."
    )

    return EhleWeather(
        station="EHLE",
        metar_raw=raw,
        observed_utc=observed,
        wind_dir_deg=wind_dir,
        wind_speed_kt=wind_speed,
        wind_gust_kt=wind_gust,
        active_rwy=active_rwy,
        circuit_dir=circuit_dir,
        headwind_kt=headwind,
        crosswind_kt=crosswind,
        crosswind_from=crosswind_from,
        hover_wind_warning=hover_warn,
        qnh_hpa=qnh,
        temp_c=temp_c,
        dewpoint_c=dew_c,
        density_altitude_ft=da_ft,
        visibility_str=vis_str,
        clouds_str=clouds_str,
        atis_letter=atis_letter,
        atis_phonetic=atis_phonetic,
        atis_script=atis_script,
        cached=cached,
    )


class EhleWeatherService:
    """Fetches, parses, and caches live EHLE METAR observations with offline fallback."""

    def __init__(self, cache_dir: Path, cache_seconds: int = 600, client: httpx.AsyncClient | None = None):
        self.cache_file = cache_dir / "ehle_metar.txt"
        self.cache_seconds = cache_seconds
        self._client = client
        self._last_fetch: float | None = None
        self._cached_raw: str | None = None

    async def get_weather(self, force_refresh: bool = False) -> EhleWeather:
        """Return parsed EHLE weather from cache or aviationweather.gov, falling back offline."""
        now = time.monotonic()
        if (
            not force_refresh
            and self._cached_raw
            and self._last_fetch is not None
            and (now - self._last_fetch) < self.cache_seconds
        ):
            return parse_ehle_metar(self._cached_raw, cached=True)

        url = "https://aviationweather.gov/api/data/metar?ids=EHLE&format=json"
        try:
            if self._client is not None:
                resp = await self._client.get(url, timeout=8.0)
            else:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    resp = await client.get(url)
            if resp.status_code == 200:
                items = resp.json()
                if isinstance(items, list) and items and isinstance(items[0], dict) and items[0].get("rawOb"):
                    raw = items[0]["rawOb"]
                    self._cached_raw = raw
                    self._last_fetch = now
                    self.cache_file.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_file.write_text(raw, encoding="utf-8")
                    return parse_ehle_metar(raw, cached=False)
        except (httpx.HTTPError, ValueError, KeyError):
            pass

        if self._cached_raw:
            return parse_ehle_metar(self._cached_raw, cached=True)
        if self.cache_file.exists():
            raw = self.cache_file.read_text(encoding="utf-8").strip()
            if raw:
                self._cached_raw = raw
                return parse_ehle_metar(raw, cached=True)
        return parse_ehle_metar(FALLBACK_METAR, cached=True)
