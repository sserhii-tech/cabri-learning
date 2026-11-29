import json
import re
from pathlib import Path
import httpx
from app.models import ProgressLog

FALLBACK_INSTRUCTIONS = """# Cabri G2 Flight Prep & MSFS Training Coach
Prepare a PPL(H) student flying the Guimbal Cabri G2 at Lelystad Airport (EHLE).
Clockwise main rotor: collective UP -> RIGHT pedal; collective DOWN -> LEFT pedal.
EHLE freqs: ATIS 120.730, Delivery 123.680, Tower 135.180. Elevation -13 ft AMSL.
RWY 05 = Left-Hand south-side circuit; RWY 23 = Right-Hand south-side circuit.
NR power-on green arc 515-540 RPM; VY 50 KIAS; Best Glide 80 KIAS; Power-Off VNE 110 KIAS; Power-On VNE 130 KIAS; Max hover wind 35 kt.
"""


def _js_object_to_json(obj_text: str) -> str:
    # Quote bare JS object keys like `completed_days:` -> `"completed_days":`
    quoted = re.sub(r'([{\[,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:', r'\1"\2":', obj_text)
    # Remove trailing commas before } or ]
    return re.sub(r',\s*([}\]])', r'\1', quoted)


def parse_data_js(raw_js: str) -> tuple[ProgressLog, str]:
    prog_match = re.search(
        r'DEFAULT_PROGRESS\s*:\s*(\{.*?\})\s*,\s*SKILL_INSTRUCTIONS\s*:',
        raw_js,
        flags=re.DOTALL,
    )
    if not prog_match:
        raise ValueError("Could not locate DEFAULT_PROGRESS in data.js")
    progress_dict = json.loads(_js_object_to_json(prog_match.group(1)))
    progress = ProgressLog.model_validate(progress_dict)

    inst_match = re.search(
        r'SKILL_INSTRUCTIONS\s*:\s*`((?:\\.|[^`])*)`',
        raw_js,
        flags=re.DOTALL,
    )
    if not inst_match:
        raise ValueError("Could not locate SKILL_INSTRUCTIONS in data.js")
    instructions = inst_match.group(1).replace("\\`", "`").replace("\\$", "$")
    return progress, instructions


class UpstreamSyncService:
    def __init__(self, repo: str, cache_dir: Path, client: httpx.AsyncClient | None = None):
        self.repo = repo
        self.cache_file = cache_dir / "upstream_data.js"
        self._client = client

    async def get_instructions_and_default(self, force_refresh: bool = False) -> tuple[ProgressLog, str]:
        url = f"https://raw.githubusercontent.com/{self.repo}/main/data.js"
        if force_refresh or not self.cache_file.exists():
            try:
                if self._client is not None:
                    resp = await self._client.get(url, timeout=10.0)
                else:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        resp = await client.get(url)
                if resp.status_code == 200:
                    parsed = parse_data_js(resp.text)
                    self.cache_file.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_file.write_text(resp.text, encoding="utf-8")
                    return parsed
            except (httpx.HTTPError, ValueError, KeyError):
                pass

        if self.cache_file.exists():
            try:
                return parse_data_js(self.cache_file.read_text(encoding="utf-8"))
            except (ValueError, KeyError):
                pass

        return ProgressLog(completed_days=[1, 2, 3, 4, 5], next_day=6), FALLBACK_INSTRUCTIONS
