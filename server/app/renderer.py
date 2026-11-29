import math
import textwrap
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from app.checklists import ChecklistDefinition
from app.epd_pack import encode_frame
from app.models import EhleWeather, LessonData, Orientation, PixelFormat, ProfileConfig, ProgressLog, QuizData

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
]
FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]
FONT_MONO_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "C:/Windows/Fonts/consolab.ttf",
    "C:/Windows/Fonts/courbd.ttf",
]


def _load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _format_wind_dir(wind_dir_deg: int | None) -> str:
    return f"{wind_dir_deg:03d}°" if wind_dir_deg is not None else "VRB"


class EinkRenderer:
    """Pure-Pillow deterministic renderer for all Cabri G2 Coach e-ink screens."""

    def __init__(self):
        self.f_xs = _load_font(FONT_CANDIDATES, 14)
        self.f_sm = _load_font(FONT_CANDIDATES, 17)
        self.f_md = _load_font(FONT_CANDIDATES, 20)
        self.f_b_sm = _load_font(FONT_BOLD_CANDIDATES, 16)
        self.f_b_md = _load_font(FONT_BOLD_CANDIDATES, 21)
        self.f_b_lg = _load_font(FONT_BOLD_CANDIDATES, 28)
        self.f_mono = _load_font(FONT_MONO_CANDIDATES, 18)
        self.f_mono_lg = _load_font(FONT_MONO_CANDIDATES, 26)

    def encode(self, img: Image.Image, orientation: Orientation, pixel_format: PixelFormat = "1bit") -> bytes:
        """Encode a logical-orientation Pillow image into packed EPD bytes."""
        return encode_frame(img, orientation, pixel_format)

    def _canvas(self, orientation: Orientation) -> tuple[Image.Image, ImageDraw.ImageDraw, int, int]:
        w, h = (480, 800) if orientation == "portrait" else (800, 480)
        img = Image.new("L", (w, h), 255)
        return img, ImageDraw.Draw(img), w, h

    def _draw_header(self, draw: ImageDraw.ImageDraw, w: int, title: str, right_badge: str) -> int:
        draw.rectangle([0, 0, w, 46], fill=0)
        draw.text((14, 11), title, fill=255, font=self.f_b_md)
        bbox = draw.textbbox((0, 0), right_badge, font=self.f_mono)
        bw = bbox[2] - bbox[0]
        draw.text((w - bw - 14, 13), right_badge, fill=255, font=self.f_mono)
        return 54

    def _draw_softkey_box(
        self,
        draw: ImageDraw.ImageDraw,
        rect: list[int],
        idx: int,
        label: str,
        active: bool,
        pad_x: int,
        label_dy: int,
    ) -> None:
        fill_bg = 0 if active else 255
        fill_fg = 255 if active else 0
        draw.rounded_rectangle(rect, radius=6, fill=fill_bg, outline=0, width=2)
        draw.text((rect[0] + pad_x, rect[1] + 4), f"S{idx + 1}", fill=fill_fg, font=self.f_xs)
        draw.text((rect[0] + pad_x, rect[1] + label_dy), label[:11], fill=fill_fg, font=self.f_b_sm)

    def _draw_softkeys(
        self,
        draw: ImageDraw.ImageDraw,
        w: int,
        h: int,
        orientation: Orientation,
        labels: list[str],
        active_idx: int | None = None,
    ) -> tuple[int, int]:
        """Draw 4 softkey boxes aligned to the physical short-edge button bar.

        Returns usable content area ``(content_w, content_h_bottom)``.
        """
        padded = (labels + ["", "", "", ""])[:4]
        if orientation == "portrait":
            bar_h = 62
            y0 = h - bar_h
            draw.line([0, y0, w, y0], fill=0, width=2)
            slot_w = w // 4
            for i, label in enumerate(padded):
                x0, x1 = i * slot_w + 4, (i + 1) * slot_w - 4
                self._draw_softkey_box(
                    draw, [x0, y0 + 6, x1, h - 6], i, label, active_idx == i, pad_x=8, label_dy=22
                )
            return w, y0 - 4

        bar_w = 132
        x0 = w - bar_w
        draw.line([x0, 46, x0, h], fill=0, width=2)
        slot_h = (h - 46) // 4
        for i, label in enumerate(padded):
            y0 = 46 + i * slot_h + 6
            y1 = 46 + (i + 1) * slot_h - 6
            self._draw_softkey_box(
                draw, [x0 + 6, y0, w - 6, y1], i, label, active_idx == i, pad_x=8, label_dy=28
            )
        return x0 - 4, h

    def _draw_wrapped(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        x: int,
        y: int,
        max_w: int,
        max_y: int,
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
        line_h: int,
        fill: int = 0,
    ) -> int:
        approx_chars = max(18, int(max_w / max(7, line_h * 0.45)))
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                y += line_h // 2
                continue
            cur_font = self.f_b_md if stripped.startswith("#") else font
            clean = stripped.lstrip("# ").replace("**", "")
            for line in textwrap.wrap(clean, width=approx_chars) or [""]:
                if y + line_h > max_y:
                    return y
                draw.text((x, y), line, fill=fill, font=cur_font)
                y += line_h
        return y

    def render_home(
        self,
        progress: ProgressLog,
        weather: EhleWeather,
        orientation: Orientation = "portrait",
        online: bool = True,
        battery_pct: int = 100,
        profile_label: str = "",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render the Home screen with study progress, EHLE strip, and weak spots."""
        img, draw, w, h = self._canvas(orientation)
        badge = f"{'ONLINE' if online else 'OFFLINE'} {battery_pct}%"
        title = f"CABRI G2 • {profile_label[:12].upper()}" if profile_label else "CABRI G2 COACH"
        y = self._draw_header(draw, w, title, badge)
        sk_active = cursor if cursor in (0, 1, 2, 3) else None
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Lesson", "Quiz", "EHLE ATIS", "Kneeboard"], active_idx=sk_active
        )

        # Status card
        draw.rounded_rectangle([14, y + 8, cw - 14, y + 132], radius=8, outline=0, width=2)
        draw.text((28, y + 18), f"NEXT LESSON: DAY {progress.next_day} / 37", fill=0, font=self.f_b_lg)
        done = len(progress.completed_days)
        bar_w = cw - 56
        draw.rectangle([28, y + 60, 28 + bar_w, y + 78], outline=0, width=2)
        fill_w = int(bar_w * min(1.0, done / 37.0))
        if fill_w > 2:
            draw.rectangle([30, y + 62, 28 + fill_w, y + 76], fill=0)
        draw.text((28, y + 90), f"Completed: {done}/37  |  Quizzes: {len(progress.quiz_history)}", fill=0, font=self.f_sm)

        # Live EHLE Strip
        y2 = y + 148
        draw.rounded_rectangle([14, y2, cw - 14, y2 + 96], radius=8, fill=240, outline=0, width=2)
        draw.text((28, y2 + 12), f"EHLE ACTIVE: RWY {weather.active_rwy} ({weather.circuit_dir} SOUTH)", fill=0, font=self.f_b_md)
        wind_txt = (
            f"WIND {_format_wind_dir(weather.wind_dir_deg)}/{weather.wind_speed_kt}kt  "
            f"QNH {weather.qnh_hpa}  DA {weather.density_altitude_ft}ft"
        )
        draw.text((28, y2 + 44), wind_txt, fill=0, font=self.f_mono)
        draw.text((28, y2 + 70), "ATIS 120.730  |  DEL 123.680  |  TWR 135.180", fill=0, font=self.f_xs)

        # Top weak spots
        y3 = y2 + 114
        draw.text((18, y3), "WEAK SPOTS TO DRILL", fill=0, font=self.f_b_md)
        y3 += 30
        spots = progress.weak_spots_to_drill[:4] or ["No weak spots logged yet!"]
        for spot in spots:
            y3 = self._draw_wrapped(draw, f"- {spot}", 22, y3, cw - 40, cy_max - 26, self.f_sm, 22)
            y3 += 6

        set_sel = cursor == 4
        pill_x0, pill_y0, pill_x1, pill_y1 = cw - 118, cy_max - 30, cw - 14, cy_max - 4
        draw.rounded_rectangle([pill_x0, pill_y0, pill_x1, pill_y1], radius=5, fill=(0 if set_sel else 255), outline=0, width=2)
        draw.text((pill_x0 + 12, pill_y0 + 4), "Settings", fill=(255 if set_sel else 0), font=self.f_b_sm)
        draw.text((18, cy_max - 24), "Knob: Navigate | PTT: Voice | 2x HOME: Flip", fill=0, font=self.f_xs)
        return img

    def render_lesson_page(self, lesson: LessonData, page_idx: int, orientation: Orientation = "portrait") -> Image.Image:
        """Render a single paginated lesson page."""
        img, draw, w, h = self._canvas(orientation)
        pages = lesson.pages or [lesson.markdown]
        total = len(pages)
        idx = max(0, min(page_idx, total - 1))
        y = self._draw_header(draw, w, f"DAY {lesson.day} LESSON", f"P {idx + 1}/{total}")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Prev", "Next", "Quiz 10Q", "Complete"])
        self._draw_wrapped(draw, pages[idx], 18, y + 10, cw - 36, cy_max - 10, self.f_md, 26)
        return img

    def render_quiz_question(
        self,
        quiz: QuizData,
        q_idx: int,
        orientation: Orientation = "portrait",
        selected_opt: str | None = None,
    ) -> Image.Image:
        """Render a multiple-choice quiz question with A/B/C/D options."""
        img, draw, w, h = self._canvas(orientation)
        q = quiz.questions[q_idx]
        active_idx = {"A": 0, "B": 1, "C": 2, "D": 3}.get(selected_opt or "")
        y = self._draw_header(draw, w, quiz.topic[:24], f"Q {q_idx + 1}/{len(quiz.questions)}")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Ans A", "Ans B", "Ans C", "Ans D"], active_idx=active_idx
        )

        y = self._draw_wrapped(draw, q.stem, 18, y + 12, cw - 36, y + 210, self.f_b_md, 27)
        y += 14
        for letter in ("A", "B", "C", "D"):
            box_h = 74 if orientation == "portrait" else 56
            if y + box_h > cy_max - 4:
                break
            is_sel = selected_opt == letter
            draw.rounded_rectangle(
                [16, y, cw - 16, y + box_h], radius=6, fill=(0 if is_sel else 255), outline=0, width=2
            )
            self._draw_wrapped(
                draw,
                f"{letter}) {q.options[letter]}",
                26,
                y + 10,
                cw - 52,
                y + box_h - 4,
                self.f_sm,
                21,
                fill=(255 if is_sel else 0),
            )
            y += box_h + 10
        return img

    def render_quiz_explanation(
        self,
        quiz: QuizData,
        q_idx: int,
        chosen_opt: str,
        orientation: Orientation = "portrait",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render immediate quiz answer feedback and explanation."""
        img, draw, w, h = self._canvas(orientation)
        q = quiz.questions[q_idx]
        is_correct = chosen_opt == q.correct
        verdict = "CORRECT" if is_correct else f"INCORRECT (ANS: {q.correct})"
        y = self._draw_header(draw, w, verdict, f"Q {q_idx + 1}/{len(quiz.questions)}")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Next Q", "Listen", "WeakSpot", "Home"], active_idx=cursor
        )

        draw.rounded_rectangle([16, y + 10, cw - 16, y + 84], radius=6, fill=(240 if is_correct else 0), outline=0, width=2)
        fg = 0 if is_correct else 255
        draw.text((28, y + 20), f"Your answer: {chosen_opt}  |  Correct: {q.correct}", fill=fg, font=self.f_b_md)
        draw.text((28, y + 50), f"Concept: {q.concept[:42]}", fill=fg, font=self.f_sm)

        self._draw_wrapped(draw, q.explanation, 18, y + 102, cw - 36, cy_max - 12, self.f_md, 27)
        return img

    def render_ptt_reply(
        self,
        title: str,
        page_text: str,
        page_idx: int,
        total_pages: int,
        orientation: Orientation = "portrait",
    ) -> Image.Image:
        """Render a paginated PTT voice coach or RT drill reply screen."""
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, title[:24], f"P {page_idx + 1}/{max(1, total_pages)}")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Play Audio", "Next Pg", "RT Mode", "Home"])
        self._draw_wrapped(draw, page_text, 18, y + 12, cw - 36, cy_max - 12, self.f_md, 26)
        return img

    def render_ehle_atis(
        self, weather: EhleWeather, orientation: Orientation = "landscape", cursor: int | None = None
    ) -> Image.Image:
        """Render the live/cached EHLE weather and ATIS frequency card."""
        img, draw, w, h = self._canvas(orientation)
        tag = f"CACHED {weather.observed_utc}" if weather.cached else weather.observed_utc
        header_title = "EHLE WEATHER & ATIS" if orientation == "portrait" else "EHLE LIVE WEATHER & ATIS"
        y = self._draw_header(draw, w, header_title, tag)
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Play ATIS", "Refresh", "Circuit", "Home"], active_idx=cursor
        )

        if orientation == "portrait":
            draw.rounded_rectangle([14, y + 8, cw - 14, y + 118], radius=8, fill=0)
            draw.text((24, y + 16), f"ACTIVE RWY {weather.active_rwy} ({weather.circuit_dir} SOUTH)", fill=255, font=self.f_b_md)
            draw.text((24, y + 50), "ATIS 120.730  |  DEL 123.680", fill=255, font=self.f_mono)
            draw.text((24, y + 78), "TWR 135.180   |  ELEV -13 FT", fill=255, font=self.f_mono)
            y2 = y + 132
        else:
            draw.rounded_rectangle([14, y + 8, cw - 14, y + 108], radius=8, fill=0)
            draw.text((28, y + 18), f"ACTIVE RWY {weather.active_rwy}  ({weather.circuit_dir} SOUTH CIRCUIT)", fill=255, font=self.f_b_lg)
            draw.text((28, y + 60), "ATIS 120.730   DEL 123.680   TWR 135.180   ELEV -13 FT", fill=255, font=self.f_mono)
            y2 = y + 124

        gust_suffix = f" G{weather.wind_gust_kt}" if weather.wind_gust_kt else ""
        cols = [
            ("WIND", f"{_format_wind_dir(weather.wind_dir_deg)} / {weather.wind_speed_kt}kt{gust_suffix}"),
            ("HEAD / XWIND", f"HW {weather.headwind_kt:+.0f}kt  XW {weather.crosswind_kt:.0f}kt {weather.crosswind_from}"),
            ("QNH / DA", f"QNH {weather.qnh_hpa}  |  DA {weather.density_altitude_ft} ft"),
            ("TEMP / VIS", f"{weather.temp_c}/{weather.dewpoint_c}°C  |  {weather.visibility_str}"),
        ]
        val_x = 152 if orientation == "portrait" else 168
        val_font = self.f_sm if orientation == "portrait" else self.f_mono
        for label, val in cols:
            draw.text((20, y2), f"{label}:", fill=0, font=self.f_b_sm)
            draw.text((val_x, y2), val, fill=0, font=val_font)
            y2 += 34

        if weather.hover_wind_warning:
            if orientation == "portrait":
                draw.rectangle([16, y2 + 4, cw - 16, y2 + 64], fill=0)
                self._draw_wrapped(
                    draw,
                    "CAUTION: HIGH WIND — CHECK CABRI 35 KT HOVER LIMIT",
                    24,
                    y2 + 12,
                    cw - 48,
                    y2 + 60,
                    self.f_b_sm,
                    22,
                    fill=255,
                )
                y2 += 72
            else:
                draw.rectangle([16, y2 + 4, cw - 16, y2 + 40], fill=0)
                draw.text((28, y2 + 12), "CAUTION: HIGH WIND — CHECK CABRI 35 KT HOVER LIMIT", fill=255, font=self.f_b_sm)
                y2 += 48

        draw.line([16, y2 + 6, cw - 16, y2 + 6], fill=0, width=1)
        self._draw_wrapped(draw, f"RAW METAR: {weather.metar_raw}", 18, y2 + 16, cw - 36, cy_max - 10, self.f_sm, 22)
        return img

    def render_ehle_circuit_diagram(
        self,
        weather: EhleWeather | None = None,
        orientation: Orientation = "landscape",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render the EHLE RWY 05/23 south-side helicopter circuit diagram."""
        img, draw, w, h = self._canvas(orientation)
        rwy_label = f"RWY {weather.active_rwy} {weather.circuit_dir}" if weather else "OFFLINE MAP"
        y = self._draw_header(draw, w, "EHLE HELICOPTER CIRCUIT (SOUTH)", rwy_label)
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Limits", "Flows", "ATIS", "Checklists"], active_idx=cursor
        )

        # Runway 05/23 oriented SW -> NE across upper-middle of diagram
        cx, cy = cw // 2, y + 115
        dx, dy = 165, -72  # roughly 052 deg visual slope
        p05 = (cx - dx, cy - dy)
        p23 = (cx + dx, cy + dy)
        draw.line([p05, p23], fill=0, width=16)
        draw.line([p05, p23], fill=255, width=2)
        draw.text((p05[0] - 40, p05[1] - 10), "05", fill=0, font=self.f_b_lg)
        draw.text((p23[0] + 12, p23[1] - 16), "23", fill=0, font=self.f_b_lg)

        # North arrow
        draw.text((24, y + 14), "N", fill=0, font=self.f_b_md)
        draw.line([(31, y + 38), (31, y + 76)], fill=0, width=3)
        draw.polygon([(31, y + 34), (25, y + 46), (37, y + 46)], fill=0)

        # Fixed-wing north separation label
        draw.text((cx - 125, y + 16), "NORTH SIDE: FIXED-WING TRAFFIC", fill=110, font=self.f_b_sm)

        # South-side helicopter circuit box
        south_poly = [
            (p05[0] + 10, p05[1] + 24),
            (p23[0] + 10, p23[1] + 24),
            (p23[0] + 50, p23[1] + 135),
            (p05[0] + 50, p05[1] + 135),
            (p05[0] + 10, p05[1] + 24),
        ]
        draw.line(south_poly, fill=85, width=4)
        draw.text((cx - 110, cy + 88), "HELI CIRCUIT: 500 ft AMSL / 70 KIAS", fill=0, font=self.f_b_sm)
        draw.text((cx - 110, cy + 114), "RWY 05 = LEFT-HAND   |   RWY 23 = RIGHT-HAND", fill=0, font=self.f_sm)

        # Wind arrow if weather provided
        if weather and weather.wind_dir_deg is not None and weather.wind_speed_kt > 0:
            wx0, wy0 = cw - 92, y + 66
            draw.ellipse([wx0 - 34, wy0 - 34, wx0 + 34, wy0 + 34], outline=0, width=2)
            rad = math.radians(weather.wind_dir_deg - 90)
            x1 = wx0 + int(28 * math.cos(rad))
            y1 = wy0 + int(28 * math.sin(rad))
            x2 = wx0 - int(22 * math.cos(rad))
            y2 = wy0 - int(22 * math.sin(rad))
            draw.line([(x1, y1), (x2, y2)], fill=0, width=3)
            draw.text((wx0 - 32, wy0 + 38), f"{weather.wind_dir_deg:03d}°/{weather.wind_speed_kt}kt", fill=0, font=self.f_xs)

        # Footer frequency strip
        fy = cy_max - 64
        draw.rounded_rectangle([14, fy, cw - 14, cy_max - 8], radius=6, fill=230, outline=0, width=2)
        draw.text((24, fy + 10), "ATIS: 120.730   DEL: 123.680   TWR: 135.180   ELEV: -13 ft", fill=0, font=self.f_mono)
        draw.text((24, fy + 34), "Hover 3 ft AGL  |  Ground Effect <= 24 ft (7.2 m)  |  Taxi 3-5 kt", fill=0, font=self.f_xs)
        return img

    def render_cabri_limits(
        self, orientation: Orientation = "landscape", cursor: int | None = None
    ) -> Image.Image:
        """Render the Guimbal Cabri G2 key operational limits table."""
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, "GUIMBAL CABRI G2 — KEY LIMITS", "OFFLINE")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["EHLE Map", "Flows", "WeakSpots", "Checklists"], active_idx=cursor
        )

        rows = [
            ("Main Rotor", "Clockwise (above) -> Coll UP = RIGHT pedal, DOWN = LEFT"),
            ("NR Power-On", "515 - 540 RPM green arc (governed ~530 RPM)"),
            ("Normal Climb (VY)", "50 KIAS   |   Safe Climb Gate: 30 KIAS / 300 ft AGL"),
            ("Circuit Cruise", "70 KIAS @ 500 ft AMSL (EHLE south side)"),
            ("Best Glide / Range", "80 KIAS   |   Power-Off VNE: 110 KIAS"),
            ("Power-On VNE", "130 KIAS SL (-2 KIAS per 1,000 ft altitude)"),
            ("Max Hover Wind", "35 knots all-quadrant (strong Fenestron weathercock)"),
            ("Transverse Flow", "10 - 20 KIAS (vibration + right roll -> left cyclic)"),
            ("ETL Band", "16 - 24 KIAS (takeoff nose-up / final sink + right pedal)"),
            ("VRS Envelope", "<24 KIAS + >300 fpm descent + 20-100% power"),
        ]
        row_y = y + 8
        for k, v in rows:
            if row_y + 34 > cy_max:
                break
            draw.text((18, row_y), k, fill=0, font=self.f_b_sm)
            draw.text((195, row_y), v, fill=0, font=self.f_sm)
            draw.line([16, row_y + 28, cw - 16, row_y + 28], fill=0, width=1)
            row_y += 34
        return img

    def render_cabri_flows(
        self, orientation: Orientation = "portrait", cursor: int | None = None
    ) -> Image.Image:
        """Render the Cabri G2 critical emergency and approach flows card."""
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, "CABRI G2 — CRITICAL FLOWS", "OFFLINE")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["EHLE Map", "Limits", "WeakSpots", "Checklists"], active_idx=cursor
        )
        flows = (
            "## HOVER ENGINE FAILURE\n"
            "- DO NOT lower collective.\n"
            "- Immediate LEFT pedal to stop right yaw.\n"
            "- Hold level attitude; cushion with up-collective before touchdown.\n\n"
            "## AUTOROTATION ENTRY\n"
            "- Collective FULL DOWN + LEFT pedal + aft cyclic to 50 KIAS (or 80 KIAS max range).\n"
            "- Check NR 515-540 RPM; gates at 500 / 300 ft; ~60 ft flare, level, cushion.\n\n"
            "## VRS RECOVERY\n"
            "- Forward cyclic past 24 KIAS BEFORE raising collective (or Vuichard: right cyclic + right pedal + up-collective).\n\n"
            "## SHORT-FINAL ETL LOSS (<16 KT)\n"
            "- Expect nose-down pitch & sink -> aft cyclic + up-collective + RIGHT pedal."
        )
        self._draw_wrapped(draw, flows, 18, y + 10, cw - 36, cy_max - 10, self.f_sm, 23)
        return img

    def render_weak_spots(
        self, progress: ProgressLog, orientation: Orientation = "portrait", cursor: int | None = None
    ) -> Image.Image:
        """Render the logged weak-spots drill list."""
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, "WEAK SPOTS TO DRILL", f"{len(progress.weak_spots_to_drill)} ITEMS")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Quiz 10Q", "EHLE Map", "Limits", "Home"], active_idx=cursor
        )
        cur_y = y + 14
        for idx, spot in enumerate(progress.weak_spots_to_drill or ["All clear!"], start=1):
            cur_y = self._draw_wrapped(draw, f"{idx}. {spot}", 18, cur_y, cw - 36, cy_max - 12, self.f_md, 25)
            cur_y += 10
        return img

    def render_idle_dashboard(self, progress: ProgressLog, weather: EhleWeather, battery_pct: int = 100) -> Image.Image:
        """Render the 4-gray landscape idle desk dashboard."""
        img, draw, w, h = self._canvas("landscape")
        y = self._draw_header(draw, w, "CABRI G2  •  EHLE FLIGHT DESK", f"DAY {progress.next_day}/37  |  {battery_pct}%")
        # Left pane: EHLE Active Runway & Weather
        draw.rounded_rectangle([16, y + 10, 390, h - 18], radius=8, outline=0, width=2)
        draw.rectangle([16, y + 10, 390, y + 54], fill=0)
        draw.text((28, y + 20), f"EHLE RWY {weather.active_rwy} ({weather.circuit_dir} SOUTH)", fill=255, font=self.f_b_md)
        info = (
            f"Wind: {_format_wind_dir(weather.wind_dir_deg)} / {weather.wind_speed_kt} kt\n"
            f"HW: {weather.headwind_kt:+.0f} kt  |  XW: {weather.crosswind_kt:.0f} kt {weather.crosswind_from}\n"
            f"QNH: {weather.qnh_hpa} hPa  |  DA: {weather.density_altitude_ft} ft\n"
            f"Temp: {weather.temp_c}/{weather.dewpoint_c}°C  |  {weather.visibility_str}\n\n"
            "ATIS 120.730  DEL 123.680\n"
            "TWR 135.180   ELEV -13 ft"
        )
        self._draw_wrapped(draw, info, 28, y + 68, 344, h - 26, self.f_mono, 26)

        # Right pane: Progress & Top Weak Spots
        draw.rounded_rectangle([406, y + 10, w - 16, h - 18], radius=8, outline=0, width=2)
        draw.text((422, y + 22), f"NEXT: DAY {progress.next_day}  ({len(progress.completed_days)}/37 DONE)", fill=0, font=self.f_b_md)
        draw.line([418, y + 54, w - 28, y + 54], fill=0, width=2)
        cur_y = y + 66
        for spot in (progress.weak_spots_to_drill[:4] or ["Ready for next flight!"]):
            cur_y = self._draw_wrapped(draw, f"- {spot}", 422, cur_y, w - 456, h - 42, self.f_sm, 22)
            cur_y += 8
        draw.text((422, h - 40), "Press any button or knob to wake", fill=90, font=self.f_xs)
        return img

    def render_settings(
        self,
        active_profile: ProfileConfig,
        profiles: list[ProfileConfig],
        bridge_url: str = "",
        wifi_ssid: str = "",
        sound_enabled: bool = True,
        offline_status: str = "Not synced",
        orientation: Orientation = "portrait",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render the on-device e-ink Settings & Pilot Profile screen."""
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, "DEVICE SETTINGS", active_profile.id.upper()[:10])
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Next Prof", "Sound", "Sync Pack", "WiFi AP"], active_idx=cursor
        )

        card_h = 136 if orientation == "portrait" else 118
        draw.rounded_rectangle([14, y + 8, cw - 14, y + 8 + card_h], radius=8, outline=0, width=2)
        ssid_txt = wifi_ssid or "Not configured"
        url_txt = (bridge_url or "Local bridge")[:36]
        sound_txt = "ON (TTS + Chimes)" if sound_enabled else "MUTED"
        step = 28 if orientation == "portrait" else 24
        draw.text((26, y + 16), f"Wi-Fi:   {ssid_txt[:28]}", fill=0, font=self.f_sm)
        draw.text((26, y + 16 + step), f"Bridge:  {url_txt}", fill=0, font=self.f_sm)
        draw.text((26, y + 16 + step * 2), f"Audio:   {sound_txt}", fill=0, font=self.f_sm)
        draw.text((26, y + 16 + step * 3), f"Offline: {offline_status[:30]}", fill=0, font=self.f_sm)

        py = y + card_h + 20
        draw.text((18, py), "PILOT PROFILES (S1 TO SWITCH)", fill=0, font=self.f_b_md)
        py += 32
        for prof in profiles[:5]:
            row_h = 54 if orientation == "portrait" else 42
            if py + row_h > cy_max - 26:
                break
            is_act = prof.id == active_profile.id
            draw.rounded_rectangle(
                [16, py, cw - 16, py + row_h],
                radius=6,
                fill=(0 if is_act else 255),
                outline=0,
                width=2,
            )
            fg = 255 if is_act else 0
            sync_tag = f"GitHub: {prof.github_repo}" if prof.sync_github else "Local JSON only"
            prefix = "> " if is_act else "  "
            draw.text((26, py + 7), f"{prefix}{prof.display_name} ({prof.id})", fill=fg, font=self.f_b_sm)
            if row_h >= 50:
                draw.text((38, py + 28), sync_tag[:42], fill=fg, font=self.f_xs)
            py += row_h + 8

        draw.text((18, cy_max - 22), "S3: Sync Flight-Bag Pack | S4: Wi-Fi Setup | HOME: Back", fill=0, font=self.f_xs)
        return img

    def render_checklist(
        self,
        checklist: ChecklistDefinition,
        checked_indices: set[int],
        cursor: int = 0,
        orientation: Orientation = "portrait",
    ) -> Image.Image:
        """Render an interactive Cabri G2 cockpit checklist navigable via EC11 knob."""
        img, draw, w, h = self._canvas(orientation)
        total = len(checklist.items)
        done = len(checked_indices)
        all_done = total > 0 and done >= total
        y = self._draw_header(draw, w, checklist.title[:26], f"{done}/{total}")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Prev List", "Next List", "Reset", "EHLE Map"])

        cur_y = y + 8
        if all_done:
            draw.rounded_rectangle([14, cur_y, cw - 14, cur_y + 38], radius=6, fill=0)
            draw.text((28, cur_y + 9), "CHECKLIST COMPLETE  (S2: NEXT LIST | S3: RESET)", fill=255, font=self.f_b_sm)
            cur_y += 46

        footer_y = cy_max - 24
        row_h = 54 if orientation == "portrait" else 44
        max_visible = max(1, (footer_y - cur_y) // (row_h + 6))
        clamped_cursor = max(0, min(cursor, max(0, total - 1)))
        start_idx = max(0, min(clamped_cursor - max_visible // 2, max(0, total - max_visible)))
        end_idx = min(total, start_idx + max_visible)

        for idx in range(start_idx, end_idx):
            item = checklist.items[idx]
            is_sel = idx == clamped_cursor
            is_chk = idx in checked_indices
            bg = 0 if is_sel else 255
            fg = 255 if is_sel else 0
            draw.rounded_rectangle([14, cur_y, cw - 14, cur_y + row_h], radius=6, fill=bg, outline=0, width=(3 if is_sel else 1))

            # Checkbox
            bx0, by0 = 24, cur_y + (row_h - 22) // 2
            bx1, by1 = bx0 + 22, by0 + 22
            draw.rectangle([bx0, by0, bx1, by1], fill=(fg if is_chk else bg), outline=fg, width=2)
            if is_chk:
                # Crisp checkmark inside filled box
                draw.line([(bx0 + 4, by0 + 11), (bx0 + 9, by1 - 5), (bx1 - 4, by0 + 5)], fill=bg, width=3)

            if orientation == "portrait":
                draw.text((56, cur_y + 6), item.challenge[:34], fill=fg, font=self.f_b_sm)
                draw.text((56, cur_y + 28), f"-> {item.response[:34]}", fill=fg, font=self.f_sm)
            else:
                draw.text((56, cur_y + 12), item.challenge[:30], fill=fg, font=self.f_b_sm)
                resp_txt = item.response[:24]
                bbox = draw.textbbox((0, 0), resp_txt, font=self.f_mono)
                rw = bbox[2] - bbox[0]
                draw.text((cw - rw - 24, cur_y + 12), resp_txt, fill=fg, font=self.f_mono)

            cur_y += row_h + 6

        scroll_hint = f"[{start_idx + 1}-{end_idx}/{total}] " if total > max_visible else ""
        draw.text(
            (16, footer_y),
            f"{scroll_hint}Knob: Select | Push: Tick | SIM/TRAINING REF - VERIFY POH",
            fill=0,
            font=self.f_xs,
        )
        return img

