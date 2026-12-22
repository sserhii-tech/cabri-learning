from __future__ import annotations

from dataclasses import dataclass

STUDY_FOCUS_DEFAULT = "poh_s1_s7_aero"
ACTIVE_FOCUS_VERSION = "poh_s1_s7_aero_v2"

_DISABLED_MODES = frozenset({"", "off", "none", "disabled", "false", "0"})


@dataclass(frozen=True)
class FocusTrack:
    index: int
    title: str
    poh_topics: str
    aero_topics: str
    cabri_link: str


FOCUS_TRACKS: tuple[FocusTrack, ...] = (
    FocusTrack(
        index=0,
        title="POH Sec 1 Basics (Dimensions, Rotors, Gearboxes) + Lift, AoA & Drag",
        poh_topics=(
            "POH Sec 1: overall length 8.05 m (26.4 ft), fuselage 6.31 m, hub height 2.37 m, fin 2.50 m, "
            "skid track 1.60 m; 3-blade CW articulated main rotor (7.20 m dia, 180 mm chord, 530 RPM); "
            "7-blade shrouded Fenestron (600 mm dia, 42 mm chord, 5148 RPM); transmission ratios "
            "(poly-V belt 0.855/1 reducing, MGB 11/47 reducing, TGB 25/11 increasing); DOA vs EASA-approved sections."
        ),
        aero_topics=(
            "Aerodynamics fundamentals: airfoil chord line, relative airflow, Pitch Angle vs Angle of Attack (AoA), "
            "how lift works (Bernoulli pressure difference + Newton's 3rd law downward air deflection), "
            "Induced vs Profile vs Parasite drag, and rotor coning angle (lift vs centrifugal force)."
        ),
        cabri_link=(
            "Connect blade RPM (530 RPM) and centrifugal force directly to why low NR causes excessive coning, "
            "and why collective changes blade pitch angle while descent/upflow changes relative airflow and AoA."
        ),
    ),
    FocusTrack(
        index=1,
        title="POH Sec 1 & 7 Powerplant, Fuel & Induction + Ground Effect & Density Altitude",
        poh_topics=(
            "POH Sec 1 & 7: Lycoming O360-J2A (4-cyl horizontally opposed, 5.9 L / 361 cu.in, air-cooled squirrel-cage "
            "blower + oil cooler, carbureted, nominal 2650 RPM, green 2585-2700 RPM); 108 kW / 145 hp continuous vs "
            "119 kW / 160 hp 5-min rating (<=30 kt IAS, AVGAS only); 170 L (45 US gal) crash-resistant tank "
            "(1.5 L unusable), AVGAS 100 LL / UL 91 vs alternate mogas limits; air intake in MGB bay (both cold & hot "
            "carb air are filtered), submersed electric booster + engine-driven fuel pumps, gascolator."
        ),
        aero_topics=(
            "Physics of flight: air density (sigma) & Density Altitude (hot/high/humid = thinner air -> more pitch/power "
            "needed for same lift), Ground Effect (IGE vs OGE within ~1 rotor diameter = 7.20 m / 23.6 ft: ground "
            "blocks downwash & shrinks tip vortices -> smaller induced flow -> bigger AoA for less power), and "
            "Total Rotor Thrust (collective = magnitude, cyclic = tilt direction)."
        ),
        cabri_link=(
            "Tie hot/humid EHLE days and HOGE vs HIGE power required to the Cabri's 145 hp MCP / 160 hp 5-min "
            "MLI PWR limit and why carb heat reduces air density (hotter air = slightly less power)."
        ),
    ),
    FocusTrack(
        index=2,
        title="POH Sec 7 Airframe, Rotor Hub & Skids + Dissymmetry of Lift, Precession & Coriolis",
        poh_topics=(
            "POH Sec 7: 3-section airframe (composite sandwich main fuselage, steel-truss engine section between "
            "front & aft firewalls, composite aft tailboom/fin/shroud); soft elastomeric landing-gear mounts tuned "
            "against ground resonance (no hydraulic dampers) + carbide wear shoes; stroking seats (no hard objects "
            "under seats!); forged aluminum main rotor hub with fiberglass winding, composite blades with large "
            "internal steel tip weights + stainless erosion cap, elastomeric spherical thrust bearing (pitch/flap/lead-lag), "
            "elastomeric lead-lag dampers, reciprocal droop-stop ring; Fenestron laminated steel tension-torsion pack."
        ),
        aero_topics=(
            "Helicopter rotor physics: Dissymmetry of Lift in forward flight (advancing blade = tip speed + airspeed, "
            "retreating = tip speed - airspeed) solved by blade flapping (advancing flaps UP -> lower AoA, retreating "
            "flaps DOWN -> higher AoA); Gyroscopic Precession / ~90 deg phase lag; Coriolis Effect (flapping moves "
            "blade CG closer to mast -> ice-skater spin-up -> in-plane lead-lag forces); Ground Resonance."
        ),
        cabri_link=(
            "Show WHY every Cabri part exists physically: spherical elastomeric bearing enables flapping, lead-lag "
            "dampers tame Coriolis forces, and soft elastomeric skid mounts prevent ground resonance."
        ),
    ),
    FocusTrack(
        index=3,
        title="POH Sec 7 Transmission, Clutch, Controls & Rotor Brake + Torque, Translating Tendency & Autorotation",
        poh_topics=(
            "POH Sec 7: engine shifts on elastomeric mounts to tension poly-V belt via oil-pressure actuator + 4-way "
            "distributor (CLUTCH light OFF >3.6 bar; freezes on electrical loss; non-return valve holds pressure on "
            "oil loss; gas spring keeps disengaged during long stop); freewheeling unit; splash-lubricated MGB & TGB "
            "spiral bevel gears with sight gages & self-closing magnetic chip detectors; steel tail driveshaft on 3 "
            "bearings; removable tool-less left dual controls; cyclic dual-axis electric trim (no friction); rotor "
            "brake on fore tail driveshaft (yellow overhead handle, amber BRAKE light + clutch interlock, max 150 RPM)."
        ),
        aero_topics=(
            "Newton's 3rd Law & Torque Reaction (Cabri CW main rotor viewed from above): "
            "(1) Collective UP / power increase -> reaction torque pulls nose LEFT -> apply RIGHT pedal; "
            "(2) Collective DOWN / power reduction / ENGINE FAILURE in hover -> engine torque disappears while "
            "Fenestron thrust (still pitched for hover) pulls nose RIGHT -> apply LEFT pedal; "
            "(3) Translating Tendency -> Fenestron pushes tail LEFT (nose RIGHT), which pushes the whole helicopter "
            "LEFT -> counter with slight RIGHT cyclic (right-skid-low hover); "
            "(4) Autorotation physics -> freewheeling unit decouples engine; upward airflow drives inner/driven blade "
            "region forward to keep NR turning."
        ),
        cabri_link=(
            "Connect Cabri's freewheeling unit + heavy internal steel blade tip weights (high rotor inertia) directly "
            "to smooth, forgiving autorotation entry and flare energy."
        ),
    ),
    FocusTrack(
        index=4,
        title="POH Sec 7 Electrical, Breakers, Ignition & Governor + ETL, Blowback & Transverse Flow",
        poh_topics=(
            "POH Sec 7: 12 V 25 Ah battery + 13.7 V 60 A alternator; MASTER switch disconnects all EXCEPT 5 direct-battery "
            "circuits (BARC NR backup, PLASMA ignition, doors remote lock, 13.7 V aux socket, select Sec 9 gear); "
            "mixed ignition (1 constant-timing Bendix magneto + 1 variable-timing battery-fed LSE Plasma II HG via "
            "cabin Plasma breaker — ONLY direct-battery cabin breaker); push-pull cabin breakers (wait before reset, "
            "NEVER try twice) vs 4x 5A battery-shelter breakers; ground starter inhibits (>80 s running / anti-theft, "
            "disabled in flying mode); electric governor engages >2000 NM (400 NR) via friction clutch (pilot can "
            "always overpower; GOV switch -> blue GOV OFF light)."
        ),
        aero_topics=(
            "Transition to forward flight physics: Effective Translational Lift (ETL ~16-24 kt: rotor leaves own "
            "downwash into undisturbed air -> induced flow drops -> extra lift), Transverse Flow Effect (~10-20 kt "
            "vibration + roll from front disc getting clean air before rear + 90 deg phase lag), and Blowback / "
            "Flapback (front flaps up -> nose pitches up -> needs gentle forward cyclic)."
        ),
        cabri_link=(
            "Link accelerating through ETL at EHLE to why power required drops sharply (MLI falls) and why the "
            "governor smoothly trims throttle as power demand changes."
        ),
    ),
    FocusTrack(
        index=5,
        title="POH Sec 1 & 7 EPM, BARC, Abbreviations & Cabin Equipment + Vortex Ring State Physics",
        poh_topics=(
            "POH Sec 1 & 7: EPM flight screen (MLI PWR/FLO, dual NR/NM, 4-brick carb heat, fuel flow modes via key #3: "
            "rem time / inst L/h auto <10 L / avg, XXX failed sensor, yellow degraded MLI; startup flight log of 36 "
            "flights + self-test page; hot start in flying mode; start blue arrow <=300/>=420 NR; tech time >=450/<=400 "
            "vs logged time >=100 NR; AUTO carb heat); BARC independent alarm (TRUST OVER EPM IN DOUBT! MASTER ON "
            "self-test, 45 s off to re-test; BACKUP/MAIN/MUTE switch; NR thresholds >=594, >540, <515, <=466 RPM; "
            "flying mode >=450/<=400; independent LOW FUEL <12 L); key abbreviations (MLI, PWR, FLO, MCP, BARC, EPM, "
            "MTOW 700 kg, Vy 50 kt); luggage (200 L / 40 kg right bay, 5 kg fwd cabin), ELT ARMED, anti-theft manual "
            "bypass, cabin heater uses engine cooling air (CLOSE IMMEDIATELY ON ENGINE FIRE)."
        ),
        aero_topics=(
            "Vortex Ring State (VRS / settling with power) physics: descending into your own turbulent downwash "
            "(>300 fpm descent + <20 kt airspeed + power applied) traps air in a recirculation donut around the tips -> "
            "pulling MORE collective increases downwash and makes sink WORSE! Recovery: fly out of the vortex with "
            "forward cyclic (or Vuichard) and lower collective."
        ),
        cabri_link=(
            "Contrast normal steep approach airspeed/sink control with VRS, and explain why the independent BARC "
            "NR horn/lights and EPM MLI/carb-heat scan keep you safe during low-speed approaches."
        ),
    ),
)

# Concise, authoritative ground-truth reference distilled from Guimbal Cabri G2 Flight Manual J40-001 (Issue 10/10.1)
CABRI_POH_S1_S7_AND_AERO_REFERENCE = """## Flight School Priority Focus (Active Assignment for First Flight Lesson)
The student's flight school assigned **Cabri G2 Flight Manual (Ref J40-001, Issue 10/10.1) Section 1 (General) and Section 7 (Systems Description)** for her first lesson, and she also needs steady, crystal-clear reinforcement on **Basics of Helicopter Aerodynamics & Physics of Flight** (her current weak area).

### Authoritative Cabri G2 POH Ground Truth (NEVER contradict or substitute R22/generic numbers)
- **Section 1 (General):** EASA TC `R.145`, DOA `EASA.21J.211` (Sec 2/3/4/5/9 EASA Approved; Sec 0/1/6/7/8 Guimbal DOA).
  - *Dimensions:* Overall length (rotor turning) `8.05 m` (`26.4 ft`), fuselage `6.31 m` (`20.7 ft`), hub height `2.37 m`, vertical fin `2.50 m`, tail skid clearance `0.83 m`, cabin width `1.24 m`, horiz. stab `1.24 m`, skid track `1.60 m` (`5.25 ft`).
  - *Main Rotor:* 3-blade, articulated, soft-in-plane, clockwise from above; dia `7.20 m` (`23.6 ft`), chord `180 mm`, nominal `530 RPM`.
  - *Tail Rotor (Fenestron):* Shrouded 7-blade; dia `600 mm` (`23.6 in`), chord `42 mm`, nominal `5148 RPM`.
  - *Transmission Ratios:* Poly-V belt `0.855/1` (reducing); MGB spiral bevel `11/47` (reducing); TGB spiral bevel `25/11` (increasing).
  - *Powerplant:* Lycoming `O360-J2A`, 4-cyl horizontally opposed, `5.9 L` (`361 cu.in`), direct drive, air-cooled (squirrel-cage blower + oil cooler), normally aspirated, carbureted, 1 Bendix magneto + 1 `LSE Plasma II HG` electronic ignition. Nominal `2650 RPM` (green `2585-2700 RPM`). Continuous `108 kW` (`145 hp`); 5-min rating `119 kW` (`160 hp`, max `30 kt IAS`, AVGAS only).
  - *Fuel:* `170 L` (`45 US gal`) max, `1.5 L` (`0.4 gal`) unusable. Approved: `AVGAS 100 LL`, `AVGAS UL 91`. Alternate: automotive unleaded (mixable in any proportion, but alternate-fuel limits including no yellow-arc 5-min power apply whenever any portion is in tank).
  - *Abbreviations & Units:* `MLI` (Multiple Limit Indicator), `PWR` (Power limit first), `FLO` (Full throttle limit first), `MCP`, `NR`/`NM`, `EPM`, `BARC` (Fuel & rotor alarm device), `RRM/GOV`, `MTOW 700 kg / 1543 lb`, `Vy 50 kt IAS`, `HIGE/HOGE`, `Z/Zp/Zσ`; `1 m=3.2808 ft`, `1 nm=1.852 km`, `1 kg=2.2046 lb`, `1 US gal=3.7854 L`, `1 bar=14.5038 psi`, `1013.25 mbar=29.92 in.Hg`.
- **Section 7 (Systems Description):**
  - *Airframe & Gear:* 3 sections (composite sandwich main fuselage; steel-truss engine bay between front/aft firewalls; composite aft tailboom/fin/shroud/stab). 2 bows + skids on **soft elastomeric mounts** tuned against **ground resonance** (no hydraulic dampers) + carbide wear shoes. 2 high-energy **stroking seats** (NO hard objects underneath).
  - *Dynamic Systems:* Forged aluminum hub belted with fiberglass winding; carbon/fiberglass blades with **large internal steel tip weights + lead balance** (high rotor inertia for autorotation) & 2-section stainless-steel erosion cap; **elastomeric spherical thrust bearing** (pitch/flap/lead-lag); **elastomeric lead-lag dampers**; reciprocal droop-stop ring. Fenestron: 7 reinforced-plastic blades, stainless-steel laminated tension-torsion pack, TGB on 3-tube mount.
  - *Transmission, Controls & Brake:* Engine shifts slightly on elastomeric mounts to tension poly-V belt via oil-pressure actuator + 4-way distributor (`CLUTCH` light OFF `>3.6 bar`; electrical loss -> freezes; oil loss -> non-return valve holds tension; gas spring keeps disengaged during long stop). Upper pulley -> **freewheeling unit** -> MGB (92 deg) & steel tail driveshaft on 3 bearings -> TGB. MGB & TGB: splash-lubricated spiral bevel gears, sight gages, **self-closing magnetic chip detectors**. Left controls removable without tools (stowed in fwd cabin luggage). Cyclic has **no friction** (dual-axis electric trim, first-to-activate priority); collective has twist grip + friction knob; pedals via flexible push-pull cable. Rotor brake: disc on fore tail driveshaft, yellow overhead pull handle, amber `BRAKE` light + prevents clutching (max `150 RPM`).
  - *Induction, Ignition & Fuel:* Air intake inside MGB bay -> firewall duct -> air filter behind carb (**both cold and hot carb air are filtered**); carb inlet temp probe feeds EPM. Mixed ignition: constant-timing magneto + variable-timing `LSE Plasma II HG` **direct-fed from battery** via cabin `Plasma` breaker. Fuel: 1 crash-resistant `170 L` tank, submersed electric booster pump + engine-driven pump, cutoff valve, gascolator w/ drain, tank drain, flow/pressure senders.
  - *Electrical & Breakers:* `12 V 25 Ah` battery + `13.7 V 60 A` alternator. **`MASTER` disconnects all EXCEPT 5 direct-battery circuits:** (1) `BARC` NR backup, (2) `PLASMA` ignition, (3) Doors remote lock, (4) `13.7 V` aux socket, (5) some Sec 9 gear. Ground starter inhibits: >80 s after crank release w/ engine running, or anti-theft locked (auto-disabled in "Rotor in flying mode"). 8 switches (`MASTER`, `STROBE`, `PUMP`, `ALT.`, guarded `CLUTCH`, `NAV. LT`, `LDG. LT`, 3-pos `CARB. HEAT` `HOT`/`AUTO`/`COLD`). Cabin push-pull breakers (wait a few sec before reset; **never try twice**); **`Plasma` (5A)** is the ONLY direct-battery breaker on the cabin panel. Battery shelter (`4x 5A`): `Auxiliaries` (direct batt, pull >1 mo storage), `Master relay`, `Voltage regulator`, `BARC backup` (direct batt). ELT in luggage bay -> keep `ARMED`.
  - *EPM:* MLI (`PWR`/`FLO`), dual NR/NM, 4-brick Carb Heat, temps/pressures, `BATT.`, CO/chip/fire boxes; keys `#1` chrono, `#2` zero/config, `#3` fuel flow (remaining time / inst `L/h` auto `<10 L` / avg `L/h moy.`), `#4/#5` brightness. `XXX` = failed sensor; yellow MLI = degraded. Startup: Logo -> Welcome -> Flight log (last `36` flights) -> Sensors/alarms self-test -> Flight screen (**hot start** in flying mode skips straight to Flight screen). Start blue arrow deactivates `>=420 NR` / reactivates `<=300 NR`. Tech flight time `NR >=450` to `<=400`; logged flight time `>=100 NR`. Carb heat `AUTO` keeps out of yellow zone (pause on `AUTO` switching `HOT`/`COLD`).
  - *BARC (Independent — ALWAYS trust over EPM in doubt):* MASTER ON light+horn self-test (re-test requires MASTER OFF `45 s` on `MAIN`). NR switch: `BACKUP` (direct batt, green `515-540 RPM` light ON), `MAIN` (normal), `MUTE` (temp mute). Thresholds: `>=594` cont. High + intermittent horn; `>540` flashing High; `<515` flashing Low; `<=466` cont. Low + cont. horn. "Rotor in flying mode": `>=450` on / `<=400` off. `LOW FUEL` independent `<12 L` + short horn.
  - *Governor, Cabin & Heating:* Governor drives twist grip via friction clutch (overpower anytime), engages `>2000 NM` (`400 NR`), disengages below or via collective `GOV` switch (`GOV OFF` blue light). Non-heated belly pitot + static port. Anti-theft manual bypass: backup key on right firewall -> luggage/doors -> 8-bit DIP code on left console. Luggage: right `200 L / 40 kg (88 lb)`, fwd cabin `5 kg (11 lb)` (dual controls + 13.7 V socket), soft items only under stroking seats. Cabin heater/defogger uses engine cooling blower air — **CLOSE IMMEDIATELY ON ENGINE FIRE**.

### Aerodynamics & Physics Teaching Style (Student Weak Point)
- Always explain physics with **simple, visual, everyday analogies** (e.g., spinning ice skater for Coriolis, flat hand out a car window for AoA, flying out of your own dirty wake for ETL) before using formulas or jargon.
- Always link each aerodynamic phenomenon directly to **how the Cabri G2 hardware handles it** and **what the pilot feels/does on the controls**:
  - **CW main rotor (viewed from above) — NEVER confuse with CCW US helicopters (R22/Bell):**
    - Power UP / collective UP -> reaction torque twists fuselage CCW (**nose LEFT**) -> apply **RIGHT pedal**.
    - Power DOWN / collective DOWN / **ENGINE FAILURE in hover** -> reaction torque disappears while Fenestron thrust (still pitched for hover) pushes tail LEFT (**nose yaws RIGHT**) -> apply **LEFT pedal**!
    - **Translating tendency:** Fenestron pushes tail LEFT -> whole helicopter drifts **LEFT** -> slight **RIGHT cyclic** (right skid low).
"""


def resolve_focus_version(mode: str | None = STUDY_FOCUS_DEFAULT) -> str:
    """Return active study-focus version identifier, or 'none' if disabled."""
    norm = (mode or "").strip().lower()
    if norm in _DISABLED_MODES:
        return "none"
    return ACTIVE_FOCUS_VERSION


def is_focus_enabled(mode: str | None = STUDY_FOCUS_DEFAULT) -> bool:
    return resolve_focus_version(mode) != "none"


def select_focus_track(day: int) -> FocusTrack:
    idx = max(0, int(day) - 1) % len(FOCUS_TRACKS)
    return FOCUS_TRACKS[idx]


def build_priority_focus_system_block(mode: str | None = STUDY_FOCUS_DEFAULT) -> str:
    if not is_focus_enabled(mode):
        return ""
    return CABRI_POH_S1_S7_AND_AERO_REFERENCE


def build_lesson_focus_directive(day: int, mode: str | None = STUDY_FOCUS_DEFAULT) -> str:
    if not is_focus_enabled(mode):
        return ""
    track = select_focus_track(day)
    return (
        f"PRIORITY TAILORING FOR DAY {day} (60% Priority Focus / 40% Diluted Regular Syllabus):\n"
        f"- Focus Track ({track.index + 1}/{len(FOCUS_TRACKS)}): {track.title}\n"
        f"- Priority POH Sec 1/7 slice (~35% of lesson): {track.poh_topics}\n"
        f"- Priority Aerodynamics & Physics slice (~25% of lesson, explain intuitively with a plain-English analogy): "
        f"{track.aero_topics}\n"
        f"- Hardware-to-Physics bridge: {track.cabri_link}\n"
        f"- Dilution & Balance (~40% of lesson): Keep it well-diluted with the student's regular Day {day} PPL(H) "
        f"syllabus topic, live EHLE south-side circuit/weather (RWY 05 LH / RWY 23 RH), practical cockpit flows, "
        f"or radio/MSFS practice so it stays engaging and operational rather than dry rote memorization."
    )


def build_quiz_focus_directive(day: int, count: int, mode: str | None = STUDY_FOCUS_DEFAULT) -> str:
    if not is_focus_enabled(mode):
        return ""
    track = select_focus_track(day)
    priority_n = max(1, round(count * 0.6))
    general_n = max(0, count - priority_n)
    aero_min = max(1, min(2, priority_n // 2))
    return (
        f" PRIORITY MIX ({priority_n} of {count} questions on Flight School Priority, {general_n} of {count} diluted "
        f"across general syllabus/EHLE/limitations/emergencies/RT): "
        f"Make ~{priority_n} questions test Cabri G2 POH Section 1 (General), POH Section 7 (Systems Description), "
        f"and foundational Helicopter Aerodynamics & Physics (include at least {aero_min} intuitive physics/aero "
        f"cause-and-effect questions with plain-English 'why' explanations, emphasizing Track {track.index + 1}: "
        f"{track.title} while rotating across other Sec 1/7 & Aero topics). "
        f"Keep the remaining ~{general_n} questions diluted across the normal PPL(H) syllabus, weak spots, and EHLE ops."
    )
