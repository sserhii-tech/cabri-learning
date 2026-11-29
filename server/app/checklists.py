import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ChecklistItem:
    challenge: str
    response: str


@dataclass(frozen=True)
class ChecklistDefinition:
    id: str
    title: str
    items: tuple[ChecklistItem, ...]


CABRI_CHECKLISTS: tuple[ChecklistDefinition, ...] = (
    ChecklistDefinition(
        id="preflight",
        title="1. PRE-FLIGHT CHECK",
        items=(
            ChecklistItem("Docs & Maint (A.R.O.W.)", "CHECKED"),
            ChecklistItem("Tie-downs & Blade Covers", "REMOVED"),
            ChecklistItem("Master ON -> Fuel & Lights", "CHECK -> OFF"),
            ChecklistItem("Main Blades & Tip Bolts", "CLEAN / LOCKED"),
            ChecklistItem("Fenestron & Tail Boom", "CLEAR / SECURE"),
            ChecklistItem("Fuel Sump Drain", "NO WATER"),
            ChecklistItem("Cowlings, Exhaust, Mounts", "SECURE"),
            ChecklistItem("Pitot & Static Ports", "CLEAR"),
            ChecklistItem("Cyclic & Collective", "FULL & FREE"),
            ChecklistItem("Unused Harness & Extinguisher", "BUCKLED / SECURE"),
        ),
    ),
    ChecklistDefinition(
        id="engine_start",
        title="2. ENGINE START",
        items=(
            ChecklistItem("Harnesses & Doors", "FASTENED / CLOSED"),
            ChecklistItem("Fuel Shut-Off Valve", "ON"),
            ChecklistItem("Mixture", "FULL RICH"),
            ChecklistItem("Fuel Pump", "ON -> PRESS CHECK"),
            ChecklistItem("Throttle", "START (4-6%)"),
            ChecklistItem("Manual Prime", "AS REQ (4-6 STROKES)"),
            ChecklistItem("Plasma & Mag Ignitions", "ON (BEEPER CHECK)"),
            ChecklistItem("Rotor Area", "CLEAR"),
            ChecklistItem("Starter (Collective)", "ENGAGE -> LIGHT OUT"),
            ChecklistItem("Oil Pressure & Alternator", "GREEN <30s / ON"),
        ),
    ),
    ChecklistDefinition(
        id="runup_clutch",
        title="3. CLUTCH & RUN-UP",
        items=(
            ChecklistItem("Throttle", "IDLE STOP"),
            ChecklistItem("Clutch Switch", "ON -> LIGHT OUT"),
            ChecklistItem("Rotor / Eng Needles", "SYNCED / CYCLIC CTR"),
            ChecklistItem("Engine Speed (EPM)", "SET 2000 RPM"),
            ChecklistItem("Plasma Test (<=5s)", "MAX -300 RPM -> ON"),
            ChecklistItem("Magneto Test (<=5s)", "MAX -100 RPM -> ON"),
            ChecklistItem("Carb Heat", "CHECK AUTO / HOT"),
            ChecklistItem("Governor & NR", "ON / 530 RPM GREEN"),
        ),
    ),
    ChecklistDefinition(
        id="hover_taxi",
        title="4. HOVER & TAXI",
        items=(
            ChecklistItem("EPM & MLI", "ALL GREEN / NO WARN"),
            ChecklistItem("EHLE ATIS & Delivery", "120.730 / 123.680"),
            ChecklistItem("Pick-Up Attitude", "RIGHT SKID LOW"),
            ChecklistItem("Up-Collective Coupling", "ADD RIGHT PEDAL"),
            ChecklistItem("3 ft Hover & Wind Check", "STABLE (<=35 KT)"),
            ChecklistItem("Hover Taxi Speed", "3-5 KT BRISK WALK"),
        ),
    ),
    ChecklistDefinition(
        id="takeoff",
        title="5. BEFORE TAKEOFF",
        items=(
            ChecklistItem("EHLE Tower Clearance", "135.180 MHZ"),
            ChecklistItem("Active RWY & South Circuit", "05 LH / 23 RH"),
            ChecklistItem("NR Green Arc & Governor", "515-540 RPM / ON"),
            ChecklistItem("Carb Heat", "AS REQUIRED"),
            ChecklistItem("ETL Transition (16-24 kt)", "FWD CYCLIC"),
            ChecklistItem("Climb Gate -> VY", "30 KT/300 FT -> 50 KT"),
        ),
    ),
    ChecklistDefinition(
        id="landing",
        title="6. APPROACH & LANDING",
        items=(
            ChecklistItem("EHLE South Circuit", "500 FT / 70 KIAS"),
            ChecklistItem("Windshield Spot", "SPOT FIXED"),
            ChecklistItem("Glide vs. Closure", "COLL=ANGLE / CYC=SPD"),
            ChecklistItem("VRS Guard", "<24 KT & <300 FPM"),
            ChecklistItem("ETL Loss (<16 kt)", "AFT + COLL + R PEDAL"),
            ChecklistItem("3 ft Hover -> Setdown", "LEVEL / SMOOTH"),
        ),
    ),
    ChecklistDefinition(
        id="shutdown",
        title="7. SHUTDOWN",
        items=(
            ChecklistItem("Collective & Frictions", "FULL DOWN / SET"),
            ChecklistItem("Throttle Cool-Down", "IDLE ~2 MIN"),
            ChecklistItem("Avionics & Electrics", "OFF"),
            ChecklistItem("Mixture / Throttle", "CUT-OFF"),
            ChecklistItem("Rotor Brake", "BELOW 170 RPM"),
            ChecklistItem("Ignitions, Master, Fuel", "ALL OFF"),
            ChecklistItem("Controls & Tie-Downs", "SECURED"),
        ),
    ),
    ChecklistDefinition(
        id="emergency",
        title="8. EMERGENCY MEMORY",
        items=(
            ChecklistItem("Hover Eng Fail: Coll", "DO NOT LOWER"),
            ChecklistItem("Hover Eng Fail: Yaw", "IMMED LEFT PEDAL"),
            ChecklistItem("Hover Eng Fail: Touchdown", "LEVEL + CUSHION"),
            ChecklistItem("Auto Entry", "COLL DOWN + L PEDAL"),
            ChecklistItem("Auto Speed & NR", "50/80 KT | 515-540"),
            ChecklistItem("Auto Flare (~60 ft)", "FLARE -> LEVEL -> CUSH"),
            ChecklistItem("VRS Recovery", "FWD CYC >24 KT FIRST"),
            ChecklistItem("Low NR Horn", "LOWER COLL + THROTTLE"),
            ChecklistItem("Governor Failure", "MANUAL THROTTLE"),
        ),
    ),
)

_BY_ID: dict[str, ChecklistDefinition] = {c.id: c for c in CABRI_CHECKLISTS}


def get_checklist(list_id: str) -> ChecklistDefinition:
    cl = _BY_ID.get(list_id.strip().lower())
    if cl is None:
        raise KeyError(f"Unknown checklist: {list_id}")
    return cl


def serialize_checklists_catalog() -> list[dict]:
    return [
        {
            "id": c.id,
            "title": c.title,
            "items": [{"challenge": it.challenge, "response": it.response} for it in c.items],
        }
        for c in CABRI_CHECKLISTS
    ]


class ChecklistStore:
    """Persists ticked item indices per checklist inside a profile directory."""

    def __init__(self, profile_dir: Path):
        self.state_file = profile_dir / "checklists_state.json"

    def _load(self) -> dict[str, list[int]]:
        if not self.state_file.exists():
            return {}
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {k: [int(i) for i in v] for k, v in raw.items() if isinstance(v, list)}
        except (ValueError, TypeError):
            pass
        return {}

    def _save(self, data: dict[str, list[int]]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def get_checked(self, list_id: str) -> list[int]:
        cl = get_checklist(list_id)
        raw = self._load().get(cl.id, [])
        return sorted({i for i in raw if 0 <= i < len(cl.items)})

    def toggle_item(self, list_id: str, item_idx: int) -> dict:
        cl = get_checklist(list_id)
        if not (0 <= item_idx < len(cl.items)):
            raise IndexError(f"Item index {item_idx} out of range for {cl.id}")
        data = self._load()
        current = set(self.get_checked(cl.id))
        if item_idx in current:
            current.remove(item_idx)
        else:
            current.add(item_idx)
        checked_sorted = sorted(current)
        data[cl.id] = checked_sorted
        self._save(data)

        # Advance cursor to next unchecked item (wrapping around) or stay on current if all done
        next_cursor = item_idx
        for offset in range(1, len(cl.items) + 1):
            cand = (item_idx + offset) % len(cl.items)
            if cand not in current:
                next_cursor = cand
                break

        return {
            "list_id": cl.id,
            "checked": checked_sorted,
            "completed_count": len(checked_sorted),
            "total_count": len(cl.items),
            "all_done": len(checked_sorted) == len(cl.items),
            "next_cursor": next_cursor,
        }

    def reset_list(self, list_id: str) -> dict:
        cl = get_checklist(list_id)
        data = self._load()
        data[cl.id] = []
        self._save(data)
        return {
            "list_id": cl.id,
            "checked": [],
            "completed_count": 0,
            "total_count": len(cl.items),
            "all_done": False,
            "next_cursor": 0,
        }

    def list_with_state(self) -> list[dict]:
        saved = self._load()
        result = []
        for c in CABRI_CHECKLISTS:
            checked = sorted({i for i in saved.get(c.id, []) if 0 <= i < len(c.items)})
            result.append(
                {
                    "id": c.id,
                    "title": c.title,
                    "items": [{"challenge": it.challenge, "response": it.response} for it in c.items],
                    "checked": checked,
                    "completed_count": len(checked),
                    "total_count": len(c.items),
                    "all_done": len(checked) == len(c.items),
                }
            )
        return result
