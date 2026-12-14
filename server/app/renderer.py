import math
import textwrap
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from app.checklists import ChecklistDefinition
from app.epd_pack import encode_frame
from app.models import (
    EhleWeather,
    LessonData,
    MissionBrief,
    MissionEvaluation,
    MissionWaypoint,
    MsfsFlightDebrief,
    Orientation,
    PixelFormat,
    ProfileConfig,
    ProgressLog,
    QuizData,
)
from app.rt_drills import EHLE_FREQUENCIES, RT_DRILL_IDS, RtDrillStage, freq_index_for_id
from app.rt_progress import RtProgressState, RtStageProgress


def _clip_segment(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """Liang-Barsky line clipping against an axis-aligned viewport rectangle."""
    dx = x1 - x0
    dy = y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - xmin), (dx, xmax - x0), (-dy, y0 - ymin), (dy, ymax - y0)):
        if abs(p) < 1e-9:
            if q < 0.0:
                return None
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return None
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return None
                if r < t1:
                    t1 = r
    return (
        (int(round(x0 + t0 * dx)), int(round(y0 + t0 * dy))),
        (int(round(x0 + t1 * dx)), int(round(y0 + t1 * dy))),
    )


def _pick_scale_bar_m(m_per_px: float, max_px: int = 84) -> tuple[int, int]:
    """Select a crisp round meter scale bar length fitting within max_px."""
    for meters in (2000, 1000, 500, 250, 100, 50, 25, 10):
        px = int(round(meters / max(1e-6, m_per_px)))
        if 28 <= px <= max_px:
            return meters, px
    meters = 100
    px = max(24, min(max_px, int(round(meters / max(1e-6, m_per_px)))))
    return meters, px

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
        self.f_xxs = _load_font(FONT_CANDIDATES, 12)
        self.f_13 = _load_font(FONT_CANDIDATES, 13)
        self.f_xs = _load_font(FONT_CANDIDATES, 14)
        self.f_sm = _load_font(FONT_CANDIDATES, 17)
        self.f_md = _load_font(FONT_CANDIDATES, 20)
        self.f_b_xxs = _load_font(FONT_BOLD_CANDIDATES, 13)
        self.f_b_xs = _load_font(FONT_BOLD_CANDIDATES, 14)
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
        bbox = draw.textbbox((0, 0), right_badge, font=self.f_mono)
        bw = bbox[2] - bbox[0]
        max_title_w = max(80, w - bw - 38)
        safe_title = self._truncate_to_width(draw, title, self.f_b_md, max_title_w)
        draw.text((14, 11), safe_title, fill=255, font=self.f_b_md)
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

    def _wrap_lines(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
        max_w: int,
    ) -> list[str]:
        """Word-wrap text using exact rendered pixel widths so lines never overflow or waste space."""
        if max_w <= 20:
            return [text] if text else []
        out: list[str] = []
        for para in text.splitlines():
            words = para.split()
            if not words:
                out.append("")
                continue
            cur = ""
            for word in words:
                candidate = f"{cur} {word}" if cur else word
                if draw.textlength(candidate, font=font) <= max_w:
                    cur = candidate
                else:
                    if cur:
                        out.append(cur)
                        cur = ""
                    if draw.textlength(word, font=font) <= max_w:
                        cur = word
                    else:
                        # Hard-break an unusually long token on character boundaries
                        chunk = ""
                        for ch in word:
                            if chunk and draw.textlength(chunk + ch, font=font) > max_w:
                                out.append(chunk)
                                chunk = ch
                            else:
                                chunk += ch
                        cur = chunk
            if cur:
                out.append(cur)
        return out

    def _layout_rich_text(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        max_w: int,
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
        heading_font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
        line_h: int,
    ) -> tuple[list[tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont, int]], int]:
        """Lay out markdown-lite text into (line, font, y_advance) tuples and total pixel height."""
        rows: list[tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont, int]] = []
        total_h = 0
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                gap = max(6, line_h // 2)
                rows.append(("", font, gap))
                total_h += gap
                continue
            is_heading = stripped.startswith("#")
            cur_font = heading_font if is_heading else font
            clean = stripped.lstrip("# ").replace("**", "")
            wrapped = self._wrap_lines(draw, clean, cur_font, max_w) or [""]
            adv = line_h + (2 if is_heading else 0)
            for line in wrapped:
                rows.append((line, cur_font, adv))
                total_h += adv
        return rows, total_h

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
        heading_font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None,
    ) -> int:
        rows, _ = self._layout_rich_text(draw, text, max_w, font, heading_font or self.f_b_md, line_h)
        for line, cur_font, adv in rows:
            if y + adv > max_y:
                return y
            if line:
                draw.text((x, y), line, fill=fill, font=cur_font)
            y += adv
        return y

    def _draw_fitted_wrapped(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        x: int,
        y: int,
        max_w: int,
        max_y: int,
        fill: int = 0,
        tiers: list[tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, ImageFont.FreeTypeFont | ImageFont.ImageFont, int]] | None = None,
    ) -> int:
        """Render rich wrapped text using the largest font tier that fits completely within max_y."""
        avail_h = max(24, max_y - y)
        font_tiers = tiers or [
            (self.f_md, self.f_b_md, 26),
            (self.f_sm, self.f_b_sm, 22),
            (self.f_xs, self.f_b_xs, 18),
            (self.f_13, self.f_b_xxs, 16),
            (self.f_xxs, self.f_b_xxs, 15),
        ]
        chosen_rows: list[tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont, int]] = []
        for body_font, head_font, lh in font_tiers:
            rows, total_h = self._layout_rich_text(draw, text, max_w, body_font, head_font, lh)
            chosen_rows = rows
            if total_h <= avail_h:
                break
        for line, cur_font, adv in chosen_rows:
            if y + adv > max_y:
                return y
            if line:
                draw.text((x, y), line, fill=fill, font=cur_font)
            y += adv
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
        rt_passed_count: int = 0,
    ) -> Image.Image:
        """Render the 6-category Home menu with compact Day/EHLE strip."""
        img, draw, w, h = self._canvas(orientation)
        badge = f"{'ONLINE' if online else 'OFFLINE'} {battery_pct}%"
        title = f"CABRI G2 • {profile_label[:12].upper()}" if profile_label else "CABRI G2 COACH"
        y = self._draw_header(draw, w, title, badge)
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Lesson", "Quiz", "Sim Prac", "Kneepad"], active_idx=None
        )

        # Compact status banner (Day progress + Live EHLE active RWY)
        done = len(progress.completed_days)
        banner_h = 68 if orientation == "portrait" else 56
        draw.rounded_rectangle([14, y + 6, cw - 14, y + 6 + banner_h], radius=8, fill=240, outline=0, width=2)
        draw.text(
            (26, y + 13),
            f"DAY {progress.next_day}/37 ({done} done)  |  EHLE RWY {weather.active_rwy} {weather.circuit_dir}",
            fill=0,
            font=self.f_b_sm,
        )
        wind_txt = (
            f"WND {_format_wind_dir(weather.wind_dir_deg)}/{weather.wind_speed_kt}kt  "
            f"QNH {weather.qnh_hpa}  DA {weather.density_altitude_ft}ft  "
            f"WS:{len(progress.weak_spots_to_drill)}"
        )
        draw.text(
            (26, y + (40 if orientation == "portrait" else 34)),
            self._truncate_to_width(draw, wind_txt, self.f_mono, cw - 52),
            fill=0,
            font=self.f_mono,
        )

        # 7 Category Menu (EC11 rotary selectable: 0..6)
        done_pct = int(round((done / 37.0) * 100)) if done else 0
        categories = (
            ("1. Lesson", f"Day {progress.next_day}/37 study & key flows"),
            ("2. Quiz", f"10Q/20Q drill ({len(progress.weak_spots_to_drill)} weak spots)"),
            ("3. Communications trainer", "EHLE RT drills (123.680 / 135.180) & ATIS"),
            ("4. Simulator practice", "MSFS Live Coach, Missions & Debriefs"),
            ("5. Kneepad mode", "Checklists, EHLE Map, Limits & Flows"),
            ("6. My Progress", f"{done}/37 days • {rt_passed_count}/11 RT • {len(progress.quiz_history)} quizzes"),
            ("7. Settings", "Profile, Volume, Wi-Fi & MSFS PC URL"),
        )
        selected_idx = cursor if cursor in range(len(categories)) else 0
        list_y = y + 6 + banner_h + (10 if orientation == "portrait" else 6)
        footer_h = 24
        avail_h = max(120, (cy_max - footer_h) - list_y)
        gap = 6 if orientation == "portrait" else 4
        row_h = max(32, (avail_h - gap * (len(categories) - 1)) // len(categories))

        for idx, (cat_title, cat_sub) in enumerate(categories):
            ry0 = list_y + idx * (row_h + gap)
            ry1 = ry0 + row_h
            is_sel = idx == selected_idx
            draw.rounded_rectangle(
                [14, ry0, cw - 14, ry1],
                radius=7,
                fill=(0 if is_sel else 255),
                outline=0,
                width=(3 if is_sel else 2),
            )
            fg = 255 if is_sel else 0
            prefix = "> " if is_sel else "  "
            if row_h >= 56:
                draw.text((24, ry0 + 8), f"{prefix}{cat_title}", fill=fg, font=self.f_b_md)
                draw.text(
                    (40, ry0 + 36),
                    self._truncate_to_width(draw, cat_sub, self.f_xs, cw - 68),
                    fill=fg,
                    font=self.f_xs,
                )
            else:
                draw.text((24, ry0 + max(4, (row_h - 18) // 2)), f"{prefix}{cat_title}", fill=fg, font=self.f_b_sm)
                sub_short = self._truncate_to_width(draw, cat_sub, self.f_xs, max(120, cw - 290))
                sb = draw.textbbox((0, 0), sub_short, font=self.f_xs)
                sw = sb[2] - sb[0]
                if cw - sw - 26 > 265:
                    draw.text((cw - sw - 24, ry0 + max(6, (row_h - 14) // 2)), sub_short, fill=fg, font=self.f_xs)

        draw.text(
            (18, cy_max - 22),
            "Knob: Select & Push | PTT: Coach | Hold HOME: Sleep | 2x: Rotate",
            fill=0,
            font=self.f_xs,
        )
        return img

    def _render_category_hub(
        self,
        title: str,
        badge: str,
        banner_line1: str,
        banner_line2: str,
        items: list[tuple[str, str]],
        softkeys: list[str],
        orientation: Orientation = "portrait",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render a clean numbered sub-menu hub for Comms, Sim Practice, or Kneepad."""
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, title, badge)
        sk_active = cursor if cursor in (0, 1, 2, 3) else None
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, softkeys, active_idx=sk_active)

        banner_h = 62 if orientation == "portrait" else 52
        draw.rounded_rectangle([14, y + 6, cw - 14, y + 6 + banner_h], radius=8, fill=240, outline=0, width=2)
        draw.text(
            (26, y + 12),
            self._truncate_to_width(draw, banner_line1, self.f_b_sm, cw - 52),
            fill=0,
            font=self.f_b_sm,
        )
        draw.text(
            (26, y + (36 if orientation == "portrait" else 31)),
            self._truncate_to_width(draw, banner_line2, self.f_mono, cw - 52),
            fill=0,
            font=self.f_mono,
        )

        selected_idx = cursor if (cursor is not None and 0 <= cursor < len(items)) else 0
        list_y = y + 6 + banner_h + 12
        avail_h = max(120, (cy_max - 28) - list_y)
        gap = 8 if orientation == "portrait" else 6
        row_h = min(74, max(40, (avail_h - gap * (len(items) - 1)) // max(1, len(items))))

        for idx, (label, desc) in enumerate(items):
            ry0 = list_y + idx * (row_h + gap)
            ry1 = ry0 + row_h
            is_sel = idx == selected_idx
            draw.rounded_rectangle(
                [14, ry0, cw - 14, ry1],
                radius=7,
                fill=(0 if is_sel else 255),
                outline=0,
                width=(3 if is_sel else 2),
            )
            fg = 255 if is_sel else 0
            prefix = "> " if is_sel else "  "
            draw.text((24, ry0 + 8), f"{prefix}{label}", fill=fg, font=self.f_b_md if row_h >= 56 else self.f_b_sm)
            if row_h >= 50:
                draw.text(
                    (40, ry0 + (36 if row_h >= 58 else 28)),
                    self._truncate_to_width(draw, desc, self.f_xs, cw - 64),
                    fill=fg,
                    font=self.f_xs,
                )

        draw.text((18, cy_max - 22), "Knob / S1-S4: Open | PTT: Speak | HOME: Main Menu", fill=0, font=self.f_xs)
        return img

    def render_comms_hub(
        self,
        weather: EhleWeather,
        orientation: Orientation = "portrait",
        cursor: int | None = None,
        rt_passed_count: int = 0,
    ) -> Image.Image:
        """Render Category 3: Communications Trainer hub."""
        return self._render_category_hub(
            title="COMMUNICATIONS TRAINER",
            badge=f"RWY {weather.active_rwy}",
            banner_line1=f"EHLE ACTIVE RWY {weather.active_rwy} ({weather.circuit_dir} SOUTH CIRCUIT)",
            banner_line2="ATIS 120.730 | DEL 123.680 | TWR 135.180 | INFO 124.300",
            items=[
                ("1. Live EHLE ATIS & METAR", f"Wind {_format_wind_dir(weather.wind_dir_deg)}/{weather.wind_speed_kt}kt | QNH {weather.qnh_hpa} | Spoken ATIS"),
                ("2. EHLE Radio Telephony Drill", f"{rt_passed_count}/11 stages passed • Hold PTT for ATC"),
                ("3. EHLE Circuit & Frequencies", "South-side helicopter circuit diagram & callpoints"),
                ("4. Back to Main Menu", "Return to 6-category Home screen"),
            ],
            softkeys=["EHLE ATIS", "RT Drill", "EHLE Map", "Home"],
            orientation=orientation,
            cursor=cursor,
        )

    def render_sim_practice_hub(
        self,
        flight_count: int = 0,
        latest_score: int | None = None,
        armed_mission_title: str = "",
        msfs_url: str = "",
        orientation: Orientation = "portrait",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render Category 4: Simulator Practice hub (Live Coach, Missions, Debriefs)."""
        score_str = f"Latest {latest_score}/100 ({flight_count} flights)" if latest_score is not None else f"{flight_count} synced flights"
        host_str = msfs_url if msfs_url else "Set MSFS PC IP in Settings"
        return self._render_category_hub(
            title="SIMULATOR PRACTICE",
            badge="MSFS 2024",
            banner_line1=f"ARMED: {armed_mission_title or 'Auto-Recommended EHLE Mission'}",
            banner_line2=f"LIVE COACH: {host_str[:38]}",
            items=[
                ("1. Live Coach (MSFS LAN)", "Real-time 4-axis director, cues & drill scoring"),
                ("2. Instructor Missions", "9 EHLE briefs with live/custom weather prescriptions"),
                ("3. MSFS Flight Debriefs", f"{score_str} — ENU track & envelope"),
                ("4. Back to Main Menu", "Return to 6-category Home screen"),
            ],
            softkeys=["Live Coach", "Missions", "Debriefs", "Home"],
            orientation=orientation,
            cursor=cursor,
        )

    def render_kneepad_hub(
        self,
        progress: ProgressLog,
        orientation: Orientation = "portrait",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render Category 5: Kneepad Mode hub (100% offline-ready aviation kneeboard)."""
        return self._render_category_hub(
            title="KNEPPAD MODE" if False else "KNEEPAD MODE",
            badge="OFFLINE OK",
            banner_line1="CABRI G2 AVIATION KNEEBOARD (100% OFFLINE)",
            banner_line2="EHLE -13ft | NR 515-540 RPM | VNE 130kt | Max Hover 35kt",
            items=[
                ("1. Cabri G2 Checklists", "8 interactive tickable preflight-to-emergency lists"),
                ("2. EHLE Circuit Diagram", "RWY 05 LH / RWY 23 RH south-side helicopter circuit"),
                ("3. Cabri V-Speeds & Limits", "NR green arc, Vy 50kt, VNE 130kt, MAP/wind limits"),
                ("4. Normal & Emergency Flows", "Hover, ETL, VRS recovery, autorotation, engine fail"),
                ("5. Weak Spots to Drill", f"{len(progress.weak_spots_to_drill)} tracked concepts from quizzes & MSFS"),
            ],
            softkeys=["Checklists", "EHLE Map", "Limits", "Flows"],
            orientation=orientation,
            cursor=cursor,
        )

    def render_lesson_page(self, lesson: LessonData, page_idx: int, orientation: Orientation = "portrait") -> Image.Image:
        """Render a single paginated lesson page (auto-fits font so no text is cut off)."""
        img, draw, w, h = self._canvas(orientation)
        pages = lesson.pages or [lesson.markdown]
        total = len(pages)
        idx = max(0, min(page_idx, total - 1))
        y = self._draw_header(draw, w, f"DAY {lesson.day} LESSON", f"P {idx + 1}/{total}")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Prev", "Next", "Quiz 10Q", "Complete"])
        self._draw_fitted_wrapped(draw, pages[idx], 18, y + 10, cw - 36, cy_max - 8)
        return img

    def render_quiz_question(
        self,
        quiz: QuizData,
        q_idx: int,
        orientation: Orientation = "portrait",
        selected_opt: str | None = None,
    ) -> Image.Image:
        """Render a multiple-choice quiz question with dynamically sized boxes so no text is truncated."""
        img, draw, w, h = self._canvas(orientation)
        q = quiz.questions[q_idx]
        active_idx = {"A": 0, "B": 1, "C": 2, "D": 3}.get(selected_opt or "")
        y_top = self._draw_header(draw, w, quiz.topic, f"Q {q_idx + 1}/{len(quiz.questions)}")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Ans A", "Ans B", "Ans C", "Ans D"], active_idx=active_idx
        )

        letters = ("A", "B", "C", "D")
        avail_h = max(120, (cy_max - 8) - (y_top + 10))
        stem_max_w = cw - 36
        opt_max_w = cw - 52

        # Try progressively more compact typography tiers until the full stem + all 4 options fit completely
        tiers = [
            (self.f_b_md, 25, self.f_sm, 21, 10, 12, 10),
            (self.f_b_md, 24, self.f_sm, 20, 8, 10, 8),
            (self.f_b_sm, 20, self.f_sm, 20, 7, 10, 7),
            (self.f_b_sm, 19, self.f_xs, 17, 6, 8, 6),
            (self.f_b_xs, 17, self.f_13, 15, 5, 6, 5),
            (self.f_b_xxs, 15, self.f_xxs, 14, 4, 5, 4),
        ]

        chosen_layout = None
        for stem_font, stem_lh, opt_font, opt_lh, pad_y, stem_gap, opt_gap in tiers:
            stem_lines = self._wrap_lines(draw, q.stem, stem_font, stem_max_w) or [""]
            opt_wrapped = {
                letter: self._wrap_lines(draw, f"{letter}) {q.options[letter]}", opt_font, opt_max_w) or [f"{letter})"]
                for letter in letters
            }
            stem_h = len(stem_lines) * stem_lh
            box_heights = {
                letter: max(opt_lh + pad_y * 2, len(opt_wrapped[letter]) * opt_lh + pad_y * 2)
                for letter in letters
            }
            total_h = stem_h + stem_gap + sum(box_heights.values()) + opt_gap * (len(letters) - 1)
            chosen_layout = (
                stem_font,
                stem_lh,
                opt_font,
                opt_lh,
                pad_y,
                stem_gap,
                opt_gap,
                stem_lines,
                opt_wrapped,
                box_heights,
                total_h,
            )
            if total_h <= avail_h:
                break

        assert chosen_layout is not None
        (
            stem_font,
            stem_lh,
            opt_font,
            opt_lh,
            pad_y,
            stem_gap,
            opt_gap,
            stem_lines,
            opt_wrapped,
            box_heights,
            total_h,
        ) = chosen_layout

        # If comfortable vertical slack remains, add gentle breathing room to short option boxes
        slack = max(0, avail_h - total_h)
        min_box_h = 56 if orientation == "portrait" else 44
        for letter in letters:
            if box_heights[letter] < min_box_h and slack > 0:
                add = min(slack, min_box_h - box_heights[letter])
                box_heights[letter] += add
                slack -= add

        y = y_top + 10
        for line in stem_lines:
            draw.text((18, y), line, fill=0, font=stem_font)
            y += stem_lh
        y += stem_gap

        for letter in letters:
            bh = box_heights[letter]
            is_sel = selected_opt == letter
            draw.rounded_rectangle(
                [16, y, cw - 16, y + bh], radius=6, fill=(0 if is_sel else 255), outline=0, width=2
            )
            lines = opt_wrapped[letter]
            text_block_h = len(lines) * opt_lh
            ty = y + max(pad_y, (bh - text_block_h) // 2)
            for line in lines:
                draw.text((26, ty), line, fill=(255 if is_sel else 0), font=opt_font)
                ty += opt_lh
            y += bh + opt_gap
        return img

    def render_quiz_explanation(
        self,
        quiz: QuizData,
        q_idx: int,
        chosen_opt: str,
        orientation: Orientation = "portrait",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render immediate quiz answer feedback and full explanation with zero text truncation."""
        img, draw, w, h = self._canvas(orientation)
        q = quiz.questions[q_idx]
        is_correct = chosen_opt == q.correct
        verdict = "CORRECT" if is_correct else f"INCORRECT (ANS: {q.correct})"
        y = self._draw_header(draw, w, verdict, f"Q {q_idx + 1}/{len(quiz.questions)}")
        next_lbl = "Finish" if q_idx + 1 >= len(quiz.questions) else "Next Q"
        s3_lbl = "Prev Expl" if q_idx > 0 else "WeakSpot"
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, [next_lbl, "Listen", s3_lbl, "Home"], active_idx=cursor
        )

        # Dynamic-height summary banner (wraps full Concept without chopping)
        concept_lines = self._wrap_lines(draw, f"Concept: {q.concept}", self.f_sm, cw - 56) or [""]
        banner_h = 44 + len(concept_lines) * 20 + 10
        draw.rounded_rectangle(
            [16, y + 10, cw - 16, y + 10 + banner_h],
            radius=6,
            fill=(240 if is_correct else 0),
            outline=0,
            width=2,
        )
        fg = 0 if is_correct else 255
        draw.text((28, y + 18), f"Your answer: {chosen_opt}  |  Correct: {q.correct}", fill=fg, font=self.f_b_md)
        cy = y + 46
        for cline in concept_lines:
            draw.text((28, cy), cline, fill=fg, font=self.f_sm)
            cy += 20

        body_y = y + 10 + banner_h + 12
        correct_text = q.options.get(q.correct, "")
        full_body = (
            f"# Correct Answer ({q.correct})\n{correct_text}\n\n# Explanation\n{q.explanation}"
            if correct_text
            else q.explanation
        )
        self._draw_fitted_wrapped(draw, full_body, 18, body_y, cw - 36, cy_max - 8)
        return img

    def render_ptt_reply(
        self,
        title: str,
        page_text: str,
        page_idx: int,
        total_pages: int,
        orientation: Orientation = "portrait",
        is_rt: bool = False,
        drill_complete: bool = False,
    ) -> Image.Image:
        """Render a paginated PTT voice coach or RT drill reply screen (auto-fits font)."""
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, title, f"P {page_idx + 1}/{max(1, total_pages)}")
        if is_rt and drill_complete:
            s2_lbl = "Next Pg" if (page_idx + 1 < total_pages) else "Next Drill"
            softkeys = ["Replay", s2_lbl, "Retry", "Back"]
        elif is_rt:
            softkeys = ["Replay", "Next Pg", "Grade", "Back"]
        else:
            softkeys = ["Play Audio", "Next Pg", "RT Mode", "Home"]
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, softkeys)

        body_bottom = cy_max - 8
        if is_rt:
            cta_h = 30
            cta_y0 = cy_max - cta_h - 4
            draw.rounded_rectangle([14, cta_y0, cw - 14, cy_max - 4], radius=6, fill=0)
            cta_txt = (
                "DRILL COMPLETE! S2: NEXT STAGE • S3: RETRY"
                if drill_complete
                else "HOLD PTT TO READ BACK • S3: FINISH & GRADE"
            )
            draw.text(
                (22, cta_y0 + 7),
                self._truncate_to_width(draw, cta_txt, self.f_b_xxs, cw - 44),
                fill=255,
                font=self.f_b_xxs,
            )
            body_bottom = cta_y0 - 6

        self._draw_fitted_wrapped(draw, page_text, 18, y + 12, cw - 36, body_bottom)
        return img

    def render_rt_drill(
        self,
        stage: RtDrillStage,
        index: int,
        total: int,
        orientation: Orientation = "portrait",
        cursor: int | None = None,
        active_freq_id: str | None = None,
        stage_progress: RtStageProgress | None = None,
    ) -> Image.Image:
        """Render a progressive EHLE Radio Telephony (RT) training card with COM1 frequency selector."""
        img, draw, w, h = self._canvas(orientation)
        header_title = f"RT TRAINER • {stage.level_badge}"
        if stage_progress is not None and stage_progress.passed:
            prog_tag = f"PASS {stage_progress.best_score}/10" if stage_progress.best_score is not None else "PASS"
            hdr_badge = f"{prog_tag} • {index + 1}/{max(1, total)}"
        elif stage_progress is not None:
            prog_tag = f"PRAC {stage_progress.best_score}/10" if stage_progress.best_score is not None else "PRAC"
            hdr_badge = f"{prog_tag} • {index + 1}/{max(1, total)}"
        else:
            hdr_badge = f"{index + 1}/{max(1, total)}"
        y = self._draw_header(draw, w, header_title, hdr_badge)
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Prev", "Next", "Example", "ATIS"], active_idx=None
        )

        # Compact banner: Stage Title + Frequency/RWY context
        is_emerg = stage.level_badge in ("URGENCY", "MAYDAY")
        banner_h = 54 if orientation == "portrait" else 46
        draw.rounded_rectangle(
            [14, y + 6, cw - 14, y + 6 + banner_h],
            radius=7,
            fill=(0 if is_emerg else 255),
            outline=0,
            width=(3 if is_emerg else 2),
        )
        bfg = 255 if is_emerg else 0
        draw.text(
            (22, y + 10),
            self._truncate_to_width(draw, stage.title, self.f_b_sm, cw - 44),
            fill=bfg,
            font=self.f_b_sm,
        )
        draw.text(
            (22, y + (34 if orientation == "portrait" else 28)),
            self._truncate_to_width(draw, stage.frequency_label, self.f_mono, cw - 44),
            fill=bfg,
            font=self.f_mono,
        )

        # COM1 VHF Radio Tuner Bar (controlled via EC11 rotary encoder!)
        if active_freq_id is not None:
            tuned_idx = freq_index_for_id(active_freq_id, fallback=freq_index_for_id(stage.default_freq_id))
        elif cursor is not None and 0 <= cursor < len(EHLE_FREQUENCIES):
            tuned_idx = cursor
        else:
            tuned_idx = freq_index_for_id(stage.default_freq_id)
        tuned = EHLE_FREQUENCIES[tuned_idx]

        com_y0 = y + 6 + banner_h + 6
        com_h = 40 if orientation == "portrait" else 34
        gap = 4
        n_freqs = len(EHLE_FREQUENCIES)
        strip_x0 = 14
        strip_w = cw - 28
        pill_w = (strip_w - gap * (n_freqs - 1)) // n_freqs
        for f_idx, freq in enumerate(EHLE_FREQUENCIES):
            px0 = strip_x0 + f_idx * (pill_w + gap)
            px1 = px0 + pill_w if f_idx < n_freqs - 1 else (cw - 14)
            is_tuned = f_idx == tuned_idx
            draw.rounded_rectangle(
                [px0, com_y0, px1, com_y0 + com_h],
                radius=5,
                fill=(0 if is_tuned else 255),
                outline=0,
                width=(2 if is_tuned else 1),
            )
            fg = 255 if is_tuned else 0
            # Center short label + MHz inside each frequency pill
            lbl_short = freq.short
            lbl_mhz = freq.mhz[:6] if orientation == "portrait" else freq.mhz
            sw = int(draw.textlength(lbl_short, font=self.f_b_xxs))
            mw = int(draw.textlength(lbl_mhz, font=self.f_xxs))
            cx = (px0 + px1) // 2
            draw.text((cx - sw // 2, com_y0 + (4 if orientation == "portrait" else 2)), lbl_short, fill=fg, font=self.f_b_xxs)
            draw.text((cx - mw // 2, com_y0 + (21 if orientation == "portrait" else 17)), lbl_mhz, fill=fg, font=self.f_xxs)

        # Bottom PTT / COM1 status bar
        cta_h = 30
        cta_y0 = cy_max - cta_h - 4
        draw.rounded_rectangle([14, cta_y0, cw - 14, cy_max - 4], radius=6, fill=0)
        if tuned.rx_only:
            cta_txt = f"COM1 {tuned.short} {tuned.mhz} (RX ONLY) • CLICK KNOB: LISTEN"
        else:
            cta_txt = f"COM1 {tuned.short} {tuned.mhz} • HOLD PTT TO TX • KNOB: TUNE"
        draw.text(
            (22, cta_y0 + 7),
            self._truncate_to_width(draw, cta_txt, self.f_b_xxs, cw - 44),
            fill=255,
            font=self.f_b_xxs,
        )

        # Body content: Situation + Your Task + Phraseology Checklist (auto-fitted so zero text clips!)
        checklist_md = "\n".join(f"- {item}" for item in stage.checklist)
        body = (
            f"# SITUATION\n{stage.situation}\n\n"
            f"# YOUR TASK\n{stage.task}\n\n"
            f"# PHRASEOLOGY GUIDE\n{checklist_md}"
        )
        body_y = com_y0 + com_h + 8
        self._draw_fitted_wrapped(
            draw,
            body,
            18,
            body_y,
            cw - 36,
            cta_y0 - 6,
            tiers=[
                (self.f_sm, self.f_b_sm, 21),
                (self.f_xs, self.f_b_xs, 18),
                (self.f_13, self.f_b_xxs, 15),
                (self.f_xxs, self.f_b_xxs, 13),
            ],
        )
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
            draw.text((24, y + 16), f"INFO {weather.atis_phonetic.upper()} ({weather.atis_letter}) • RWY {weather.active_rwy} {weather.circuit_dir}", fill=255, font=self.f_b_md)
            draw.text((24, y + 50), "ATIS 120.730  |  DEL 123.680", fill=255, font=self.f_mono)
            draw.text((24, y + 78), "TWR 135.180   |  ELEV -13 FT", fill=255, font=self.f_mono)
            y2 = y + 132
        else:
            draw.rounded_rectangle([14, y + 8, cw - 14, y + 108], radius=8, fill=0)
            draw.text((28, y + 18), f"INFO {weather.atis_phonetic.upper()} ({weather.atis_letter})  •  RWY {weather.active_rwy} ({weather.circuit_dir} SOUTH)", fill=255, font=self.f_b_lg)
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
        if orientation == "portrait":
            for k, v in rows:
                if row_y + 40 > cy_max:
                    break
                draw.text((18, row_y), k, fill=0, font=self.f_b_sm)
                end_y = self._draw_wrapped(draw, v, 24, row_y + 20, cw - 42, cy_max - 4, self.f_xs, 17)
                draw.line([16, end_y + 4, cw - 16, end_y + 4], fill=0, width=1)
                row_y = end_y + 10
        else:
            for k, v in rows:
                if row_y + 34 > cy_max:
                    break
                draw.text((18, row_y + 2), k, fill=0, font=self.f_b_sm)
                end_y = self._draw_wrapped(draw, v, 190, row_y + 2, cw - 206, cy_max - 4, self.f_xs, 17)
                sep_y = max(row_y + 28, end_y + 4)
                draw.line([16, sep_y, cw - 16, sep_y], fill=0, width=1)
                row_y = sep_y + 7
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
        self._draw_fitted_wrapped(draw, flows, 18, y + 10, cw - 36, cy_max - 8)
        return img

    def render_weak_spots(
        self, progress: ProgressLog, orientation: Orientation = "portrait", cursor: int | None = None
    ) -> Image.Image:
        """Render the logged weak-spots drill list (auto-fits so all items stay visible)."""
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, "WEAK SPOTS TO DRILL", f"{len(progress.weak_spots_to_drill)} ITEMS")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Quiz 10Q", "EHLE Map", "Limits", "Home"], active_idx=cursor
        )
        spots = progress.weak_spots_to_drill or ["All clear!"]
        body = "\n\n".join(f"{idx}. {spot}" for idx, spot in enumerate(spots, start=1))
        self._draw_fitted_wrapped(draw, body, 18, y + 12, cw - 36, cy_max - 8)
        return img

    def render_progress(
        self,
        progress: ProgressLog,
        *,
        profile_label: str = "",
        page_idx: int = 0,
        orientation: Orientation = "portrait",
        flight_count: int = 0,
        latest_msfs_score: int | None = None,
        best_msfs_score: int | None = None,
        passed_missions: int = 0,
        sync_label: str = "GitHub",
        rt_state: RtProgressState | None = None,
        rt_drills: list[RtDrillStage] | None = None,
    ) -> Image.Image:
        """Render the 2-page PPL(H) Training Progress Viewer (Syllabus + RT Drills + Quizzes + Weak Spots)."""
        img, draw, w, h = self._canvas(orientation)
        page = 0 if page_idx <= 0 else 1
        prof_tag = profile_label[:10].upper() if profile_label else "PILOT"
        title = f"PROGRESS • {prof_tag}" if page == 0 else f"RT, QUIZZES & WEAK SPOTS • {prof_tag}"
        y = self._draw_header(draw, w, title, f"P {page + 1}/2")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Overview", "History", "Sync Log", "Home"], active_idx=page
        )

        # Parse average quiz percentage from "X/Y" entries
        pct_vals: list[float] = []
        for qh in progress.quiz_history:
            parts = qh.score.strip().split("/")
            if len(parts) == 2:
                try:
                    num, den = float(parts[0]), float(parts[1])
                    if den > 0:
                        pct_vals.append((num / den) * 100.0)
                except ValueError:
                    pass
        avg_quiz_pct = int(round(sum(pct_vals) / len(pct_vals))) if pct_vals else None
        completed_set = {d for d in progress.completed_days if 1 <= d <= 37}
        done_count = len(completed_set)
        done_pct = int(round((done_count / 37.0) * 100))

        rt_stages_map = rt_state.stages if rt_state is not None else {}
        rt_total = len(RT_DRILL_IDS)
        rt_passed = sum(1 for did in RT_DRILL_IDS if rt_stages_map.get(did) and rt_stages_map[did].passed)
        rt_practiced = sum(1 for did in RT_DRILL_IDS if did in rt_stages_map)

        if page == 0:
            # 1. 37-Day Syllabus Card with progress bar + visual day grid
            is_port = orientation == "portrait"
            cols = 10 if is_port else 13
            rows = (37 + cols - 1) // cols
            cell_h = 26 if is_port else 22
            cell_gap = 4
            grid_h = rows * cell_h + (rows - 1) * cell_gap
            card1_h = (52 if is_port else 44) + grid_h + 10
            c1_y0 = y + 6
            c1_y1 = c1_y0 + card1_h
            draw.rounded_rectangle([14, c1_y0, cw - 14, c1_y1], radius=8, outline=0, width=2)
            draw.text(
                (24, c1_y0 + 7),
                f"37-DAY SYLLABUS  •  NEXT DAY {progress.next_day}  ({done_count}/37 = {done_pct}%)",
                fill=0,
                font=self.f_b_sm if is_port else self.f_b_xs,
            )

            # Progress bar
            bar_y0 = c1_y0 + (30 if is_port else 25)
            bar_h = 11 if is_port else 9
            bar_x0, bar_x1 = 24, cw - 24
            draw.rectangle([bar_x0, bar_y0, bar_x1, bar_y0 + bar_h], outline=0, width=2)
            fill_w = int((bar_x1 - bar_x0 - 4) * min(1.0, done_count / 37.0))
            if fill_w > 0:
                draw.rectangle([bar_x0 + 2, bar_y0 + 2, bar_x0 + 2 + fill_w, bar_y0 + bar_h - 2], fill=0)

            # 37-day completion grid
            gx0 = 24
            gw = cw - 48
            cell_w = max(20, (gw - cell_gap * (cols - 1)) // cols)
            gy0 = bar_y0 + bar_h + (8 if is_port else 6)
            for day_num in range(1, 38):
                idx = day_num - 1
                r = idx // cols
                c = idx % cols
                cx0 = gx0 + c * (cell_w + cell_gap)
                cy0 = gy0 + r * (cell_h + cell_gap)
                cx1 = cx0 + cell_w
                cy1 = cy0 + cell_h
                is_done = day_num in completed_set
                is_next = day_num == progress.next_day
                if is_done:
                    draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=4, fill=0, outline=0, width=1)
                    fg = 255
                elif is_next:
                    draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=4, fill=255, outline=0, width=3)
                    fg = 0
                else:
                    draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=4, fill=255, outline=0, width=1)
                    fg = 0
                lbl = str(day_num)
                fnt = self.f_b_xxs if (is_done or is_next) else self.f_xxs
                tb = draw.textbbox((0, 0), lbl, font=fnt)
                tw = tb[2] - tb[0]
                th = tb[3] - tb[1]
                draw.text((cx0 + (cell_w - tw) // 2, cy0 + (cell_h - th) // 2 - 1), lbl, fill=fg, font=fnt)

            # 2. 4-Column Metrics Strip (Quizzes, RT Drills, Weak Spots, MSFS Sim)
            m_y0 = c1_y1 + (8 if is_port else 6)
            m_h = 68 if is_port else 56
            m_y1 = m_y0 + m_h
            gap = 6
            box_w = (cw - 28 - 3 * gap) // 4
            sim_sub = (
                f"Best {best_msfs_score}"
                if best_msfs_score is not None
                else (f"Last {latest_msfs_score}" if latest_msfs_score is not None else f"{passed_missions}/9 msn")
            )
            stats = [
                ("QUIZZES", str(len(progress.quiz_history)), f"Avg {avg_quiz_pct}%" if avg_quiz_pct is not None else "None"),
                ("RT DRILLS", f"{rt_passed}/{rt_total}", f"{rt_practiced} tried" if rt_practiced else "Stage 0"),
                ("WEAK SPTS", str(len(progress.weak_spots_to_drill)), "To drill" if progress.weak_spots_to_drill else "Clear"),
                ("MSFS SIM", f"{flight_count} flts", sim_sub),
            ]
            for i, (s_hdr, s_val, s_sub) in enumerate(stats):
                bx0 = 14 + i * (box_w + gap)
                bx1 = bx0 + box_w
                draw.rounded_rectangle([bx0, m_y0, bx1, m_y1], radius=7, outline=0, width=2)
                draw.text((bx0 + 7, m_y0 + 5), s_hdr, fill=0, font=self.f_b_xxs)
                draw.text(
                    (bx0 + 7, m_y0 + (22 if is_port else 18)),
                    s_val,
                    fill=0,
                    font=self.f_b_sm if is_port else self.f_b_xs,
                )
                draw.text((bx0 + 7, m_y1 - (18 if is_port else 15)), s_sub[:11], fill=0, font=self.f_xxs)

            # 3. 11-Stage EHLE RT Drills Strip (0..10 visual completion cells)
            rt_y0 = m_y1 + (8 if is_port else 6)
            rt_cell_h = 26 if is_port else 22
            rt_h = (32 if is_port else 26) + rt_cell_h + 10
            rt_y1 = rt_y0 + rt_h
            draw.rounded_rectangle([14, rt_y0, cw - 14, rt_y1], radius=8, outline=0, width=2)
            draw.text(
                (24, rt_y0 + 6),
                f"EHLE RT DRILLS  •  {rt_passed}/{rt_total} PASSED ({rt_practiced} PRACTICED)",
                fill=0,
                font=self.f_b_xs if is_port else self.f_b_xxs,
            )
            rt_gap = 4
            rt_cell_w = max(20, (cw - 48 - rt_gap * (rt_total - 1)) // rt_total)
            rt_gy0 = rt_y0 + (28 if is_port else 23)
            for s_idx, did in enumerate(RT_DRILL_IDS):
                rec = rt_stages_map.get(did)
                rx0 = 24 + s_idx * (rt_cell_w + rt_gap)
                rx1 = rx0 + rt_cell_w
                ry1 = rt_gy0 + rt_cell_h
                if rec is not None and rec.passed:
                    draw.rounded_rectangle([rx0, rt_gy0, rx1, ry1], radius=4, fill=0, outline=0, width=1)
                    rfg = 255
                    rfnt = self.f_b_xxs
                elif rec is not None:
                    draw.rounded_rectangle([rx0, rt_gy0, rx1, ry1], radius=4, fill=255, outline=0, width=3)
                    rfg = 0
                    rfnt = self.f_b_xxs
                else:
                    draw.rounded_rectangle([rx0, rt_gy0, rx1, ry1], radius=4, fill=255, outline=0, width=1)
                    rfg = 0
                    rfnt = self.f_xxs
                rlbl = str(s_idx)
                tb = draw.textbbox((0, 0), rlbl, font=rfnt)
                tw = tb[2] - tb[0]
                th = tb[3] - tb[1]
                draw.text((rx0 + (rt_cell_w - tw) // 2, rt_gy0 + (rt_cell_h - th) // 2 - 1), rlbl, fill=rfg, font=rfnt)

            # 4. Recent Quizzes Card
            q_y0 = rt_y1 + (8 if is_port else 6)
            q_y1 = cy_max - 22
            draw.rounded_rectangle([14, q_y0, cw - 14, q_y1], radius=8, outline=0, width=2)
            draw.text((24, q_y0 + 6), "RECENT QUIZZES", fill=0, font=self.f_b_sm if is_port else self.f_b_xs)
            draw.text((cw - 134, q_y0 + 8), f"Sync: {sync_label[:10]}", fill=0, font=self.f_xxs)
            draw.line([22, q_y0 + 26, cw - 22, q_y0 + 26], fill=0, width=1)
            row_y = q_y0 + 31
            row_step = 26 if is_port else 20
            recent = list(reversed(progress.quiz_history))
            if not recent:
                draw.text((24, row_y + 2), "No quizzes completed yet. Press HOME -> Quiz!", fill=0, font=self.f_xs)
            else:
                for qh in recent:
                    if row_y + row_step > q_y1 - 4:
                        break
                    sc_txt = qh.score.strip()
                    sb = draw.textbbox((0, 0), sc_txt, font=self.f_b_xs)
                    sc_w = sb[2] - sb[0]
                    topic_max_w = max(100, (cw - 56) - sc_w - 12)
                    topic_txt = self._truncate_to_width(draw, qh.topic, self.f_xs, topic_max_w)
                    draw.text((24, row_y), topic_txt, fill=0, font=self.f_xs)
                    draw.text((cw - 24 - sc_w, row_y), sc_txt, fill=0, font=self.f_b_xs)
                    row_y += row_step

            draw.text(
                (16, cy_max - 18),
                "S2/Knob: RT Scores, Quiz Log & Weak Spots | S3: Sync GH",
                fill=0,
                font=self.f_xxs,
            )
            return img

        # Page 2: RT Drill Stage Scores (top) + Quiz History (mid) + Weak Spots (bottom)
        is_port = orientation == "portrait"
        usable_top = y + 6
        usable_bot = cy_max - 22
        total_h = max(240, usable_bot - usable_top)
        rt_card_h = int(total_h * (0.34 if is_port else 0.42))
        quiz_card_h = int(total_h * (0.33 if is_port else 0.29))

        # Top card: 11-Stage RT Drill Breakdown (2 columns)
        rt_y0 = usable_top
        rt_y1 = rt_y0 + rt_card_h
        draw.rounded_rectangle([14, rt_y0, cw - 14, rt_y1], radius=8, outline=0, width=2)
        draw.text(
            (24, rt_y0 + 6),
            f"EHLE RT DRILLS ({rt_passed}/{rt_total} PASSED)",
            fill=0,
            font=self.f_b_xs if is_port else self.f_b_xxs,
        )
        draw.line([22, rt_y0 + 24, cw - 22, rt_y0 + 24], fill=0, width=1)
        rt_short_names = [
            "0 Basics", "1 Startup", "2 Hover Taxi", "3 Downwind", "4 Landing", "5 Leave Cct",
            "6 Inbound", "7 Go-Around", "8 Say Again", "9 PAN-PAN", "10 MAYDAY",
        ]
        if rt_drills and len(rt_drills) == rt_total:
            rt_short_names = [
                f"{d.stage_num} {d.title.split('.', 1)[-1].strip()[:13]}"
                for d in rt_drills
            ]
        col_w = (cw - 48) // 2
        rt_row_step = max(18, (rt_card_h - 32) // 6)
        for s_idx, did in enumerate(RT_DRILL_IDS):
            col = 0 if s_idx < 6 else 1
            row = s_idx if s_idx < 6 else (s_idx - 6)
            rx = 24 + col * (col_w + 8)
            ry = rt_y0 + 28 + row * rt_row_step
            if ry + 14 > rt_y1 - 4:
                continue
            rec = rt_stages_map.get(did)
            if rec is not None and rec.passed:
                st_txt = f"PASS {rec.best_score}" if rec.best_score is not None else "PASS"
            elif rec is not None:
                st_txt = f"PRAC {rec.best_score}" if rec.best_score is not None else "PRAC"
            else:
                st_txt = "--"
            sb = draw.textbbox((0, 0), st_txt, font=self.f_b_xxs)
            st_w = sb[2] - sb[0]
            nm_txt = self._truncate_to_width(draw, rt_short_names[s_idx], self.f_xxs, max(60, col_w - st_w - 8))
            draw.text((rx, ry), nm_txt, fill=0, font=self.f_xxs)
            draw.text((rx + col_w - st_w - 4, ry), st_txt, fill=0, font=self.f_b_xxs)

        # Middle card: Quiz History
        qz_y0 = rt_y1 + 6
        qz_y1 = qz_y0 + quiz_card_h
        draw.rounded_rectangle([14, qz_y0, cw - 14, qz_y1], radius=8, outline=0, width=2)
        avg_str = f"  |  Avg {avg_quiz_pct}%" if avg_quiz_pct is not None else ""
        draw.text(
            (24, qz_y0 + 6),
            f"QUIZ HISTORY ({len(progress.quiz_history)}{avg_str})",
            fill=0,
            font=self.f_b_xs if is_port else self.f_b_xxs,
        )
        draw.line([22, qz_y0 + 24, cw - 22, qz_y0 + 24], fill=0, width=1)
        qy = qz_y0 + 28
        q_step = 22 if is_port else 18
        recent = list(reversed(progress.quiz_history))
        if not recent:
            draw.text((24, qy + 4), "No quizzes recorded yet.", fill=0, font=self.f_xs)
        else:
            for qh in recent:
                if qy + q_step > qz_y1 - 4:
                    break
                sc_txt = qh.score.strip()
                sb = draw.textbbox((0, 0), sc_txt, font=self.f_b_xxs)
                sc_w = sb[2] - sb[0]
                topic_txt = self._truncate_to_width(draw, qh.topic, self.f_xxs, max(100, (cw - 56) - sc_w - 12))
                draw.text((24, qy), topic_txt, fill=0, font=self.f_xxs)
                draw.text((cw - 24 - sc_w, qy), sc_txt, fill=0, font=self.f_b_xxs)
                qy += q_step

        # Bottom card: Weak Spots to Drill
        ws_y0 = qz_y1 + 6
        draw.rounded_rectangle([14, ws_y0, cw - 14, usable_bot], radius=8, outline=0, width=2)
        draw.text(
            (24, ws_y0 + 6),
            f"WEAK SPOTS TO DRILL ({len(progress.weak_spots_to_drill)})",
            fill=0,
            font=self.f_b_xs if is_port else self.f_b_xxs,
        )
        draw.line([22, ws_y0 + 24, cw - 22, ws_y0 + 24], fill=0, width=1)
        spots = progress.weak_spots_to_drill or ["All clear! No weak spots logged."]
        ws_body = "\n".join(f"{idx}. {spot}" for idx, spot in enumerate(spots, start=1))
        self._draw_fitted_wrapped(draw, ws_body, 24, ws_y0 + 28, cw - 48, usable_bot - 5)

        draw.text(
            (16, cy_max - 18),
            "S1/Knob: Back to 37-Day Overview | S3: Pull Latest Sync",
            fill=0,
            font=self.f_xxs,
        )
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
        volume_pct: int = 70,
        msfs_url: str = "",
    ) -> Image.Image:
        """Render the on-device e-ink Settings, Volume & Pilot Profile screen."""
        img, draw, w, h = self._canvas(orientation)
        vol = max(0, min(100, int(volume_pct)))
        y = self._draw_header(draw, w, "DEVICE SETTINGS", active_profile.id.upper()[:10])
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Next Prof", "Vol -/+", "Sync Pack", "WiFi AP"], active_idx=cursor
        )

        card_h = 166 if orientation == "portrait" else 142
        draw.rounded_rectangle([14, y + 8, cw - 14, y + 8 + card_h], radius=8, outline=0, width=2)
        ssid_txt = wifi_ssid or "Not configured"
        url_txt = (bridge_url or "Local bridge")[:36]
        msfs_txt = (msfs_url or "Not set (port 8765)")[:34]
        eff_vol = vol if sound_enabled else 0
        step = 28 if orientation == "portrait" else 24
        draw.text((26, y + 16), f"Wi-Fi:   {ssid_txt[:28]}", fill=0, font=self.f_sm)
        draw.text((26, y + 16 + step), f"Bridge:  {url_txt}", fill=0, font=self.f_sm)
        draw.text((26, y + 16 + step * 2), f"MSFS PC: {msfs_txt}", fill=0, font=self.f_sm)

        # Volume bar row
        vol_y = y + 16 + step * 3
        vol_lbl = f"Volume:  {eff_vol}%" if (sound_enabled and eff_vol > 0) else "Volume:  MUTED"
        draw.text((26, vol_y), vol_lbl, fill=0, font=self.f_b_sm)
        bar_x0 = 188
        bar_x1 = cw - 28
        if bar_x1 - bar_x0 >= 60:
            draw.rectangle([bar_x0, vol_y + 2, bar_x1, vol_y + 18], outline=0, width=2)
            fill_w = int((bar_x1 - bar_x0 - 4) * (eff_vol / 100.0))
            if fill_w > 0:
                draw.rectangle([bar_x0 + 2, vol_y + 4, bar_x0 + 2 + fill_w, vol_y + 16], fill=0)

        draw.text((26, y + 16 + step * 4), f"Offline: {offline_status[:30]}", fill=0, font=self.f_sm)

        py = y + card_h + 18
        draw.text((18, py), "PILOT PROFILES (S1 TO SWITCH)", fill=0, font=self.f_b_md)
        py += 30
        for prof in profiles[:5]:
            row_h = 50 if orientation == "portrait" else 38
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
            if row_h >= 48:
                draw.text((38, py + 27), sync_tag[:42], fill=fg, font=self.f_xs)
            py += row_h + 7

        draw.text((18, cy_max - 22), "S2/Knob: Volume | S3: Sync Pack | S4: Wi-Fi AP & OTA", fill=0, font=self.f_xs)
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


    def _truncate_to_width(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
        max_w: int,
    ) -> str:
        if max_w <= 0:
            return ""
        if draw.textbbox((0, 0), text, font=font)[2] <= max_w:
            return text
        ellipsis = "..."
        trimmed = text
        while trimmed and draw.textbbox((0, 0), trimmed + ellipsis, font=font)[2] > max_w:
            trimmed = trimmed[:-1]
        return (trimmed.rstrip() + ellipsis) if trimmed else ellipsis

    def _draw_card_header_bar(
        self,
        draw: ImageDraw.ImageDraw,
        box: tuple[int, int, int, int],
        header_h: int,
        fill: int,
        radius: int = 8,
    ) -> None:
        x0, y0, x1, _ = box
        draw.rounded_rectangle([x0, y0, x1, y0 + header_h], radius=radius, fill=fill)
        draw.rectangle([x0, y0 + min(radius, header_h // 2), x1, y0 + header_h], fill=fill)

    def _wrap_lines_to_width(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
        max_w: int,
        max_lines: int,
    ) -> list[str]:
        words = text.split()
        if not words or max_lines <= 0:
            return []
        lines: list[str] = []
        cur = ""
        for idx, word in enumerate(words):
            cand = f"{cur} {word}".strip()
            if draw.textbbox((0, 0), cand, font=font)[2] <= max_w:
                cur = cand
                continue
            if cur:
                lines.append(cur)
                if len(lines) >= max_lines:
                    lines[-1] = self._truncate_to_width(draw, f"{lines[-1]} {' '.join(words[idx:])}", font, max_w)
                    return lines
                cur = word
            else:
                lines.append(self._truncate_to_width(draw, word, font, max_w))
                if len(lines) >= max_lines:
                    return lines
                cur = ""
        if cur and len(lines) < max_lines:
            lines.append(self._truncate_to_width(draw, cur, font, max_w))
        return lines

    def _draw_mission_map(
        self,
        draw: ImageDraw.ImageDraw,
        box: tuple[int, int, int, int],
        mission: MissionBrief,
        wx: EhleWeather,
    ) -> None:
        x0, y0, x1, y1 = box
        self._draw_card_header_bar(draw, box, 26, fill=170)
        draw.line([x0, y0 + 26, x1, y0 + 26], fill=0, width=2)

        rwy_tag = f"RWY {mission.rwy} {mission.circuit_dir}"
        tb = draw.textbbox((0, 0), rwy_tag, font=self.f_xs)
        tag_w = (tb[2] - tb[0]) + 14
        draw.text((x1 - (tb[2] - tb[0]) - 10, y0 + 7), rwy_tag, fill=0, font=self.f_xs)
        raw_title = "EHLE 05/23 BRIEF" if (x1 - x0) < 360 else "EHLE RWY 05/23 BRIEF"
        map_title = self._truncate_to_width(draw, raw_title, self.f_b_sm, (x1 - x0) - 20 - tag_w)
        draw.text((x0 + 10, y0 + 6), map_title, fill=0, font=self.f_b_sm)

        px0, py0, px1, py1 = x0 + 8, y0 + 32, x1 - 8, y1 - 26
        rad = math.radians(49.0)
        re, rn = math.sin(rad), math.cos(rad)
        xs = [0.0, -950.0 * re, 950.0 * re]
        ys = [0.0, -950.0 * rn, 950.0 * rn]
        for wp in mission.waypoints:
            pad_m = wp.radius_m * 0.6
            xs.extend([wp.east_m - pad_m, wp.east_m + pad_m])
            ys.extend([wp.north_m - pad_m, wp.north_m + pad_m])

        min_e, max_e = min(xs), max(xs)
        min_n, max_n = min(ys), max(ys)
        span_e = max(200.0, max_e - min_e) * 1.25
        span_n = max(200.0, max_n - min_n) * 1.25
        mid_e = (min_e + max_e) * 0.5
        mid_n = (min_n + max_n) * 0.5
        vw = max(40, px1 - px0)
        vh = max(40, py1 - py0)
        m_per_px = max(span_e / vw, span_n / vh)
        cx_px = (px0 + px1) * 0.5
        cy_px = (py0 + py1) * 0.5

        def to_px(e_m: float, n_m: float) -> tuple[float, float]:
            return cx_px + (e_m - mid_e) / m_per_px, cy_px - (n_m - mid_n) / m_per_px

        # EHLE RWY 05/23 (049 deg true)
        r0 = to_px(-950.0 * re, -950.0 * rn)
        r1 = to_px(950.0 * re, 950.0 * rn)
        clipped = _clip_segment(r0[0], r0[1], r1[0], r1[1], px0 + 4, py0 + 4, px1 - 4, py1 - 4)
        if clipped:
            c0, c1 = clipped
            draw.line([c0, c1], fill=85, width=9)
            draw.line([c0, c1], fill=255, width=2)
            lx0 = max(px0 + 4, min(px1 - 28, c0[0] + 6))
            ly0 = max(py0 + 2, min(py1 - 20, c0[1] - 22))
            lx1 = max(px0 + 4, min(px1 - 28, c1[0] - 24))
            ly1 = max(py0 + 2, min(py1 - 20, c1[1] + 6))
            for lx, ly, tag in ((lx0, ly0, "05"), (lx1, ly1, "23")):
                tb2 = draw.textbbox((0, 0), tag, font=self.f_xs)
                tw, th = tb2[2] - tb2[0], tb2[3] - tb2[1]
                draw.rectangle([lx - 2, ly, lx + tw + 3, ly + th + 4], fill=255)
                draw.text((lx, ly), tag, fill=0, font=self.f_xs)

        # North indicator
        nx, ny = px0 + 12, py0 + 6
        draw.text((nx - 4, ny), "N", fill=85, font=self.f_xs)
        draw.line([(nx, ny + 15), (nx, ny + 32)], fill=85, width=2)
        draw.polygon([(nx, ny + 13), (nx - 4, ny + 20), (nx + 4, ny + 20)], fill=85)

        # Sequence connectors between waypoints (and closing loop for circuits)
        if len(mission.waypoints) >= 2:
            pairs = list(zip(mission.waypoints, mission.waypoints[1:]))
            if len(mission.waypoints) >= 3:
                pairs.append((mission.waypoints[-1], mission.waypoints[0]))
            for wa, wb in pairs:
                ax, ay = to_px(wa.east_m, wa.north_m)
                bx, by = to_px(wb.east_m, wb.north_m)
                seg = _clip_segment(ax, ay, bx, by, px0 + 2, py0 + 2, px1 - 2, py1 - 2)
                if seg:
                    draw.line([seg[0], seg[1]], fill=85, width=2)

        # Waypoint rings, numbered markers, and code pills
        seq_num = 0
        for wp in mission.waypoints:
            wx_px, wy_px = to_px(wp.east_m, wp.north_m)
            ix, iy = int(round(wx_px)), int(round(wy_px))
            r_px = max(10, min(28, int(round(wp.radius_m / m_per_px))))
            if px0 <= ix <= px1 and py0 <= iy <= py1:
                draw.ellipse([ix - r_px, iy - r_px, ix + r_px, iy + r_px], outline=85, width=2)
                mr = 9
                draw.ellipse([ix - mr, iy - mr, ix + mr, iy + mr], fill=0, outline=255, width=1)
                if wp.code == "PAD":
                    marker_txt = "H"
                else:
                    seq_num += 1
                    marker_txt = str(seq_num)
                mb = draw.textbbox((0, 0), marker_txt, font=self.f_xs)
                mw, mh = mb[2] - mb[0], mb[3] - mb[1]
                draw.text((ix - mw // 2 - mb[0], iy - mh // 2 - mb[1]), marker_txt, fill=255, font=self.f_xs)

                cb = draw.textbbox((0, 0), wp.code, font=self.f_xs)
                cw_tag, ch_tag = cb[2] - cb[0], cb[3] - cb[1]
                tx = max(px0 + 2, min(px1 - cw_tag - 6, ix + mr + 4))
                ty = max(py0 + 2, min(py1 - ch_tag - 6, iy - ch_tag // 2 - 2))
                draw.rectangle([tx - 2, ty, tx + cw_tag + 3, ty + ch_tag + 4], fill=255)
                draw.text((tx, ty), wp.code, fill=0, font=self.f_xs)

        # Bottom scale bar + wind summary
        draw.line([x0, y1 - 24, x1, y1 - 24], fill=170, width=1)
        meters, bar_px = _pick_scale_bar_m(m_per_px)
        bx0, by = x0 + 10, y1 - 9
        draw.line([(bx0, by - 4), (bx0, by), (bx0 + bar_px, by), (bx0 + bar_px, by - 4)], fill=0, width=2)
        draw.text((bx0 + bar_px + 5, y1 - 20), f"{meters}m", fill=0, font=self.f_xs)
        wnd_txt = f"WND {_format_wind_dir(wx.wind_dir_deg)}/{wx.wind_speed_kt}kt"
        wb2 = draw.textbbox((0, 0), wnd_txt, font=self.f_xs)
        draw.text((x1 - (wb2[2] - wb2[0]) - 8, y1 - 20), wnd_txt, fill=85, font=self.f_xs)

        draw.rounded_rectangle([x0, y0, x1, y1], radius=8, outline=0, width=2)

    def render_mission_brief(
        self,
        mission: MissionBrief,
        index: int,
        total: int,
        wx: EhleWeather,
        is_armed: bool = False,
        is_recommended: bool = False,
        last_eval: MissionEvaluation | None = None,
        orientation: Orientation = "landscape",
        cursor: int | None = None,
    ) -> Image.Image:
        """Render the 4-gray Instructor Pilot Mission Briefing & Waypoint Map screen."""
        img, draw, w, h = self._canvas(orientation)
        clamped_total = max(1, total)
        clamped_idx = max(0, min(index, clamped_total - 1))
        sk_active = cursor if cursor in (0, 1, 2, 3) else None

        hdr_title = f"INSTRUCTOR • RWY {mission.rwy} {mission.circuit_dir}"
        y = self._draw_header(draw, w, hdr_title, f"M {clamped_idx + 1}/{clamped_total}")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Prev Msn", "Next Msn", "Arm Msn", "Debrief"], active_idx=sk_active
        )

        state_lbl = "ARMED" if is_armed else ("RECOMMENDED" if is_recommended else "AVAILABLE")
        meta_txt = f"Days {mission.syllabus_days} | {state_lbl} | Wind {_format_wind_dir(wx.wind_dir_deg)}/{wx.wind_speed_kt}kt"
        draw.text((14, y + 2), self._truncate_to_width(draw, meta_txt, self.f_xs, cw - 28), fill=0, font=self.f_xs)

        if orientation == "landscape":
            map_box = (12, y + 24, 336, cy_max - 10)
            card_box = (346, y + 24, cw - 10, cy_max - 10)
        else:
            map_box = (14, y + 24, cw - 14, y + 276)
            card_box = (14, y + 286, cw - 14, cy_max - 8)

        self._draw_mission_map(draw, map_box, mission, wx)

        cx0, cy0, cx1, cy1 = card_box
        self._draw_card_header_bar(draw, card_box, 34, fill=0)
        badge = "[ARMED]" if is_armed else ("[AUTO]" if is_recommended else "")
        badge_w = 0
        if badge:
            bb = draw.textbbox((0, 0), badge, font=self.f_xs)
            badge_w = (bb[2] - bb[0]) + 10
            draw.text((cx1 - (bb[2] - bb[0]) - 10, cy0 + 9), badge, fill=255, font=self.f_xs)
        title_fit = self._truncate_to_width(draw, mission.title.upper(), self.f_b_sm, (cx1 - cx0) - 20 - badge_w)
        draw.text((cx0 + 10, cy0 + 8), title_fit, fill=255, font=self.f_b_sm)

        inner_w = (cx1 - cx0) - 20
        ty = cy0 + 40
        for line in self._wrap_lines_to_width(draw, mission.summary, self.f_xs, inner_w, max_lines=2):
            draw.text((cx0 + 10, ty), line, fill=0, font=self.f_xs)
            ty += 17

        ty += 4
        strip_h = 28
        strip_y0 = cy1 - strip_h
        sw = mission.sim_weather
        if sw is not None and ty + 40 < strip_y0:
            gust_txt = f"G{sw.wind_gust_kt}" if sw.wind_gust_kt is not None else ""
            w_txt = f"{_format_wind_dir(sw.wind_dir_deg)}/{sw.wind_speed_kt}{gust_txt}kt"
            prefix = "LIVE WX:" if sw.mode == "live" else "SET MSFS:"
            wx_line = f"{prefix} {w_txt} {sw.temp_c}C Q{sw.qnh_hpa}"
            box_h = 43 if sw.advisories else 26
            if ty + box_h + 18 < strip_y0:
                draw.rounded_rectangle(
                    [cx0 + 8, ty, cx1 - 8, ty + box_h],
                    radius=4,
                    fill=(170 if sw.mode == "live" else 255),
                    outline=0,
                    width=(1 if sw.mode == "live" else 2),
                )
                draw.text(
                    (cx0 + 13, ty + 4),
                    self._truncate_to_width(draw, wx_line, self.f_b_sm, inner_w - 8),
                    fill=0,
                    font=self.f_b_sm,
                )
                if sw.advisories:
                    adv_txt = self._truncate_to_width(draw, sw.advisories[0], self.f_xs, inner_w - 8)
                    draw.text((cx0 + 13, ty + 23), adv_txt, fill=0, font=self.f_xs)
                ty += box_h + 7
        else:
            draw.line([cx0 + 8, ty, cx1 - 8, ty], fill=170, width=1)
            ty += 7

        if ty + 20 < strip_y0:
            draw.text((cx0 + 10, ty), "PASS CRITERIA", fill=0, font=self.f_b_sm)
            ty += 22
            for idx_c, crit in enumerate(mission.criteria_lines[:4]):
                if ty + 18 > strip_y0 - 4:
                    break
                c_fit = self._truncate_to_width(draw, crit, self.f_xs, inner_w)
                draw.text((cx0 + 10, ty), c_fit, fill=0, font=self.f_xs)
                ty += 19
                if idx_c < 3 and ty + 16 <= strip_y0 - 4:
                    draw.line([cx0 + 8, ty - 2, cx1 - 8, ty - 2], fill=170, width=1)
                    ty += 3

        draw.rounded_rectangle([cx0, strip_y0, cx1, cy1], radius=8, fill=170)
        draw.rectangle([cx0, strip_y0, cx1, strip_y0 + 8], fill=170)
        draw.line([cx0, strip_y0, cx1, strip_y0], fill=0, width=1)
        if last_eval is not None:
            passed_cnt = sum(1 for c in last_eval.checks if c.status == "pass")
            status_txt = f"LAST: {last_eval.verdict} {last_eval.score}/100 ({passed_cnt}/{len(last_eval.checks)} OK)"
        else:
            status_txt = "NOT FLOWN YET — Press S3 / Knob to Arm"
        draw.text(
            (cx0 + 10, strip_y0 + 6),
            self._truncate_to_width(draw, status_txt, self.f_xs, inner_w),
            fill=0,
            font=self.f_xs,
        )

        draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=8, outline=0, width=2)
        return img

    def _draw_msfs_track_map(
        self,
        draw: ImageDraw.ImageDraw,
        box: tuple[int, int, int, int],
        debrief: MsfsFlightDebrief,
        evaluation: MissionEvaluation | None = None,
        mission_waypoints: list[MissionWaypoint] | None = None,
    ) -> None:
        x0, y0, x1, y1 = box
        self._draw_card_header_bar(draw, box, 26, fill=170)
        draw.line([x0, y0 + 26, x1, y0 + 26], fill=0, width=2)
        s_tag = ""
        tag_w = 0
        if debrief.ehle.near_ehle:
            s_tag = (
                f"RWY {debrief.ehle.inferred_rwy} {debrief.ehle.south_side_pct:.0f}%S"
                if debrief.ehle.south_side_pct is not None
                else f"RWY {debrief.ehle.inferred_rwy}"
            )
            tb = draw.textbbox((0, 0), s_tag, font=self.f_xs)
            tag_w = (tb[2] - tb[0]) + 14
            draw.text((x1 - (tb[2] - tb[0]) - 10, y0 + 7), s_tag, fill=0, font=self.f_xs)
        raw_title = (
            ("EHLE 05/23 (ENU)" if (x1 - x0) < 360 else "EHLE RWY 05/23 (ENU)")
            if debrief.ehle.near_ehle
            else "GROUND TRACK (ENU)"
        )
        map_title = self._truncate_to_width(draw, raw_title, self.f_b_sm, (x1 - x0) - 20 - tag_w)
        draw.text((x0 + 10, y0 + 6), map_title, fill=0, font=self.f_b_sm)

        px0, py0, px1, py1 = x0 + 8, y0 + 32, x1 - 8, y1 - 26
        pts = debrief.track_enu_m
        xs = [p.east_m for p in pts]
        ys = [p.north_m for p in pts]
        if debrief.ehle.near_ehle:
            if not xs:
                xs, ys = [-700.0, 700.0], [-700.0, 700.0]
            elif max(max(abs(v) for v in xs), max(abs(v) for v in ys)) <= 3500.0:
                xs = [*xs, 0.0]
                ys = [*ys, 0.0]
        elif not xs:
            xs, ys = [-200.0, 200.0], [-200.0, 200.0]

        if mission_waypoints:
            for wp in mission_waypoints:
                if abs(wp.east_m) <= 3500.0 and abs(wp.north_m) <= 3500.0:
                    xs.append(wp.east_m)
                    ys.append(wp.north_m)

        min_e, max_e = min(xs), max(xs)
        min_n, max_n = min(ys), max(ys)
        span_e = max(120.0, max_e - min_e) * 1.28
        span_n = max(120.0, max_n - min_n) * 1.28
        mid_e = (min_e + max_e) * 0.5
        mid_n = (min_n + max_n) * 0.5
        vw = max(40, px1 - px0)
        vh = max(40, py1 - py0)
        m_per_px = max(span_e / vw, span_n / vh)
        cx_px = (px0 + px1) * 0.5
        cy_px = (py0 + py1) * 0.5

        def to_px(e_m: float, n_m: float) -> tuple[float, float]:
            return cx_px + (e_m - mid_e) / m_per_px, cy_px - (n_m - mid_n) / m_per_px

        if debrief.ehle.near_ehle:
            rad = math.radians(49.0)
            re, rn = math.sin(rad), math.cos(rad)
            r0 = to_px(-1350.0 * re, -1350.0 * rn)
            r1 = to_px(1350.0 * re, 1350.0 * rn)
            clipped = _clip_segment(r0[0], r0[1], r1[0], r1[1], px0 + 4, py0 + 4, px1 - 4, py1 - 4)
            if clipped:
                c0, c1 = clipped
                draw.line([c0, c1], fill=85, width=9)
                draw.line([c0, c1], fill=255, width=2)
                lx0 = max(px0 + 4, min(px1 - 28, c0[0] + 6))
                ly0 = max(py0 + 2, min(py1 - 20, c0[1] - 22))
                lx1 = max(px0 + 4, min(px1 - 28, c1[0] - 24))
                ly1 = max(py0 + 2, min(py1 - 20, c1[1] + 6))
                for lx, ly, tag in ((lx0, ly0, "05"), (lx1, ly1, "23")):
                    tb = draw.textbbox((0, 0), tag, font=self.f_xs)
                    tw, th = tb[2] - tb[0], tb[3] - tb[1]
                    draw.rectangle([lx - 2, ly, lx + tw + 3, ly + th + 4], fill=255)
                    draw.text((lx, ly), tag, fill=0, font=self.f_xs)

        # North indicator
        nx, ny = px0 + 12, py0 + 6
        draw.text((nx - 4, ny), "N", fill=85, font=self.f_xs)
        draw.line([(nx, ny + 15), (nx, ny + 32)], fill=85, width=2)
        draw.polygon([(nx, ny + 13), (nx - 4, ny + 20), (nx + 4, ny + 20)], fill=85)

        # Target mission waypoint rings drawn behind the flight track
        if mission_waypoints:
            hit_set = set(evaluation.gates_hit) if evaluation is not None else set()
            for wp in mission_waypoints:
                wx_px, wy_px = to_px(wp.east_m, wp.north_m)
                ix, iy = int(round(wx_px)), int(round(wy_px))
                if not (px0 <= ix <= px1 and py0 <= iy <= py1):
                    continue
                r_px = max(8, min(26, int(round(wp.radius_m / m_per_px))))
                is_hit = evaluation is not None and wp.code in hit_set
                ring_c = 85 if is_hit else 170
                tag_c = 0 if is_hit else 85
                draw.ellipse([ix - r_px, iy - r_px, ix + r_px, iy + r_px], outline=ring_c, width=2)
                cb = draw.textbbox((0, 0), wp.code, font=self.f_xs)
                cw_tag, ch_tag = cb[2] - cb[0], cb[3] - cb[1]
                tx = max(px0 + 2, min(px1 - cw_tag - 6, ix + 6))
                ty = max(py0 + 2, min(py1 - ch_tag - 6, iy - ch_tag // 2 - 2))
                draw.rectangle([tx - 2, ty, tx + cw_tag + 3, ty + ch_tag + 4], fill=255)
                draw.text((tx, ty), wp.code, fill=tag_c, font=self.f_xs)

        if len(pts) >= 2:
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                ax, ay = to_px(a.east_m, a.north_m)
                bx, by = to_px(b.east_m, b.north_m)
                seg = _clip_segment(ax, ay, bx, by, px0 + 2, py0 + 2, px1 - 2, py1 - 2)
                if seg:
                    on_ground = a.phase == "ground" and b.phase == "ground"
                    draw.line([seg[0], seg[1]], fill=(85 if on_ground else 0), width=(2 if on_ground else 3))

        if pts:
            sx, sy = to_px(pts[0].east_m, pts[0].north_m)
            if px0 <= sx <= px1 and py0 <= sy <= py1:
                ix, iy = int(round(sx)), int(round(sy))
                draw.ellipse([ix - 4, iy - 4, ix + 4, iy + 4], fill=255, outline=0, width=2)
            ex, ey = to_px(pts[-1].east_m, pts[-1].north_m)
            if px0 <= ex <= px1 and py0 <= ey <= py1:
                ix, iy = int(round(ex)), int(round(ey))
                draw.ellipse([ix - 4, iy - 4, ix + 4, iy + 4], fill=0, outline=0, width=1)
        else:
            draw.text((px0 + 26, (py0 + py1) // 2 - 8), "No ENU track points", fill=85, font=self.f_sm)

        # Bottom scale bar + legend
        draw.line([x0, y1 - 24, x1, y1 - 24], fill=170, width=1)
        meters, bar_px = _pick_scale_bar_m(m_per_px)
        bx0, by = x0 + 10, y1 - 9
        draw.line([(bx0, by - 4), (bx0, by), (bx0 + bar_px, by), (bx0 + bar_px, by - 4)], fill=0, width=2)
        draw.text((bx0 + bar_px + 5, y1 - 20), f"{meters}m", fill=0, font=self.f_xs)
        leg = "Blk=Air Gry=Gnd"
        lb = draw.textbbox((0, 0), leg, font=self.f_xs)
        draw.text((x1 - (lb[2] - lb[0]) - 8, y1 - 20), leg, fill=85, font=self.f_xs)

        draw.rounded_rectangle([x0, y0, x1, y1], radius=8, outline=0, width=2)

    def _draw_msfs_metrics(
        self,
        draw: ImageDraw.ImageDraw,
        box: tuple[int, int, int, int],
        debrief: MsfsFlightDebrief,
        evaluation: MissionEvaluation | None = None,
    ) -> None:
        x0, y0, x1, y1 = box
        self._draw_card_header_bar(draw, box, 34, fill=0)
        env = debrief.envelope
        if evaluation is not None:
            hdr_txt = f"SCORE {debrief.overall_score}/100  |  {evaluation.verdict}"
        else:
            rwy_tag = f"RWY {debrief.ehle.inferred_rwy}" if debrief.ehle.near_ehle else (debrief.airport_icao or "SIM")
            hdr_txt = f"SCORE {debrief.overall_score}/100  |  {rwy_tag}"
        draw.text(
            (x0 + 10, y0 + 7),
            self._truncate_to_width(draw, hdr_txt, self.f_b_sm, (x1 - x0) - 20),
            fill=255,
            font=self.f_b_sm,
        )

        tds = debrief.touchdowns
        if tds:
            last_td = tds[-1]
            td_txt = f"{len(tds)} {last_td.grade} ({last_td.vertical_speed_fpm:.0f}fpm) b:{env.skid_bounce_count}"
        else:
            td_txt = f"0 | bnc {env.skid_bounce_count}"

        hvs = debrief.hover_segments
        if hvs:
            avg_h = int(round(sum(h.score for h in hvs) / len(hvs)))
            avg_d = sum(h.mean_drift_radius_m for h in hvs) / len(hvs)
            hv_txt = f"{len(hvs)} seg • {avg_h}/100 ({avg_d:.1f}m)"
        else:
            hv_txt = "None"

        rows = [
            ("NR", f"{env.nr_min_rpm:.0f}-{env.nr_max_rpm:.0f} RPM ({env.nr_in_green_pct:.0f}% grn)"),
            ("MAP/TRQ", f"{env.max_map_inhg:.1f} inHg | {env.max_torque_ft_lb:.0f} lb-ft"),
            ("VRS/WND", f"{env.vrs_risk_events} ({env.vrs_risk_seconds:.1f}s) | {env.max_wind_kt:.0f} kt"),
            ("TD/BNC", td_txt),
            ("HOVER", hv_txt),
        ]
        ry = y0 + 40
        label_w = max(
            102,
            max((draw.textbbox((0, 0), f"{lbl}:", font=self.f_b_sm)[2] for lbl, _ in rows), default=88) + 18,
        )
        val_max_w = max(60, (x1 - x0) - label_w - 10)
        for lbl, val in rows:
            if ry + 24 > y1 - 50:
                break
            draw.text((x0 + 10, ry), f"{lbl}:", fill=0, font=self.f_b_sm)
            draw.text((x0 + label_w, ry + 1), self._truncate_to_width(draw, val, self.f_xs, val_max_w), fill=0, font=self.f_xs)
            draw.line([x0 + 8, ry + 22, x1 - 8, ry + 22], fill=170, width=1)
            ry += 25

        wy = ry + 6
        if wy + 24 < y1 - 6:
            if evaluation is not None:
                passed = sum(1 for c in evaluation.checks if c.status == "pass")
                total_chk = len(evaluation.checks)
                sec_hdr = self._truncate_to_width(
                    draw,
                    f"MISSION: {evaluation.mission_title} ({passed}/{total_chk})",
                    self.f_b_sm,
                    (x1 - x0) - 20,
                )
                draw.text((x0 + 10, wy), sec_hdr, fill=0, font=self.f_b_sm)
                wy += 22
                priority = {"fail": 0, "warn": 1, "pass": 2}
                prefix_map = {"fail": "[X]", "warn": "[!]", "pass": "[OK]"}
                ordered = sorted(evaluation.checks, key=lambda c: priority.get(c.status, 3))
                max_line_w = (x1 - x0) - 20
                for chk in ordered:
                    if wy + 16 > y1 - 6:
                        break
                    tag = prefix_map.get(chk.status, "[OK]")
                    line = self._truncate_to_width(draw, f"{tag} {chk.label}: {chk.measured}", self.f_xs, max_line_w)
                    draw.text((x0 + 10, wy), line, fill=(0 if chk.status in ("fail", "warn") else 85), font=self.f_xs)
                    wy += 17
            else:
                draw.text((x0 + 10, wy), "WEAK SPOTS TO DRILL", fill=0, font=self.f_b_sm)
                wy += 22
                spots = debrief.detected_weak_spots[:4]
                if not spots:
                    draw.text((x0 + 12, wy), "No weak spots — clean flight!", fill=85, font=self.f_sm)
                else:
                    for spot in spots:
                        if wy + 16 > y1 - 6:
                            break
                        wy = self._draw_wrapped(draw, f"- {spot}", x0 + 10, wy, (x1 - x0) - 20, y1 - 6, self.f_xs, 17)
                        wy += 3

        draw.rounded_rectangle([x0, y0, x1, y1], radius=8, outline=0, width=2)

    def render_msfs_debrief(
        self,
        debrief: MsfsFlightDebrief | None,
        index: int = 0,
        total: int = 0,
        orientation: Orientation = "landscape",
        cursor: int | None = None,
        evaluation: MissionEvaluation | None = None,
        mission_waypoints: list[MissionWaypoint] | None = None,
    ) -> Image.Image:
        """Render the 4-gray MSFS 2024 flight debrief scorecard and EHLE ENU ground track."""
        img, draw, w, h = self._canvas(orientation)
        sk_active = cursor if cursor in (0, 1, 2, 3) else None

        if debrief is None:
            y = self._draw_header(draw, w, "MSFS 2024 FLIGHT DEBRIEF", "0 FLIGHTS")
            cw, cy_max = self._draw_softkeys(
                draw, w, h, orientation, ["Prev Flt", "Next Flt", "PTT Coach", "Home"], active_idx=sk_active
            )
            box = (16, y + 14, cw - 16, cy_max - 16)
            self._draw_card_header_bar(draw, box, 44, fill=170)
            draw.line([16, y + 58, cw - 16, y + 58], fill=0, width=2)
            draw.text((30, y + 26), "NO MSFS FLIGHTS SYNCED YET", fill=0, font=self.f_b_md)
            guide = (
                "- Fly Guimbal Cabri G2 in MSFS 2024 with msfs-companion running.\n\n"
                "- Open Cabri Bridge settings in msfs-companion and set Bridge URL + Device Token.\n\n"
                "- Enable Auto-Sync or click Sync to Cabri Bridge on any flight debrief.\n\n"
                "- Synced flights render here with EHLE RWY 05/23 ground track, NR/MAP/VRS envelope, and PTT voice coaching."
            )
            self._draw_wrapped(draw, guide, 28, y + 74, cw - 56, cy_max - 48, self.f_sm, 23)
            draw.text((28, cy_max - 38), "Tip: Hold PTT after syncing for telemetry-aware debriefs.", fill=85, font=self.f_xs)
            draw.rounded_rectangle(box, radius=8, outline=0, width=2)
            return img

        clamped_total = max(1, total)
        clamped_idx = max(0, min(index, clamped_total - 1))
        airport_tag = debrief.airport_icao or ("EHLE" if debrief.ehle.near_ehle else "SIM")
        title = f"MSFS {airport_tag} • {debrief.overall_score}/100"
        y = self._draw_header(draw, w, title, f"F {clamped_idx + 1}/{clamped_total}")
        cw, cy_max = self._draw_softkeys(
            draw, w, h, orientation, ["Prev Flt", "Next Flt", "PTT Coach", "Home"], active_idx=sk_active
        )

        ts_short = debrief.started_at_utc[:16].replace("T", " ")
        meta_txt = f"{debrief.aircraft_title[:24]} | {debrief.duration_s:.0f}s ({debrief.airborne_s:.0f}s air) | {ts_short}Z"
        draw.text((14, y + 2), self._truncate_to_width(draw, meta_txt, self.f_xs, cw - 28), fill=0, font=self.f_xs)

        if orientation == "landscape":
            map_box = (12, y + 24, 336, cy_max - 10)
            stats_box = (346, y + 24, cw - 10, cy_max - 10)
        else:
            map_box = (14, y + 24, cw - 14, y + 276)
            stats_box = (14, y + 286, cw - 14, cy_max - 8)

        self._draw_msfs_track_map(
            draw, map_box, debrief, evaluation=evaluation, mission_waypoints=mission_waypoints
        )
        self._draw_msfs_metrics(draw, stats_box, debrief, evaluation=evaluation)
        return img
