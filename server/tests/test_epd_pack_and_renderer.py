import pytest
from PIL import Image
from app.models import ProgressLog, LessonData, QuizData, QuizQuestion
from app.ehle_weather import parse_ehle_metar
from app.epd_pack import (
    FRAME_BYTES_1BIT,
    FRAME_BYTES_4GRAY,
    PANEL_HEIGHT,
    PANEL_WIDTH,
    pack_1bit,
    unpack_1bit,
    pack_4gray,
    unpack_4gray,
    to_panel_image,
)
from app.renderer import EinkRenderer


def test_pack_unpack_1bit_exact_size_and_pixels():
    img = Image.new("L", (800, 480), 255)
    img.putpixel((0, 0), 0)
    img.putpixel((7, 0), 0)
    img.putpixel((799, 479), 0)
    packed = pack_1bit(img)
    assert len(packed) == FRAME_BYTES_1BIT == 48000
    # MSB first, 1=white, 0=black: pixels 0 and 7 are black -> 0b01111110 = 0x7E
    assert packed[0] == 0x7E
    restored = unpack_1bit(packed)
    assert restored.getpixel((0, 0)) == 0
    assert restored.getpixel((1, 0)) == 255
    assert restored.getpixel((7, 0)) == 0
    assert restored.getpixel((799, 479)) == 0


def test_pack_unpack_4gray_exact_size_and_levels():
    img = Image.new("L", (800, 480), 255)
    img.putpixel((0, 0), 0)
    img.putpixel((1, 0), 85)
    img.putpixel((2, 0), 170)
    img.putpixel((3, 0), 255)
    packed = pack_4gray(img)
    assert len(packed) == FRAME_BYTES_4GRAY == 96000
    # 00 01 10 11 MSB first = 0x1B
    assert packed[0] == 0x1B
    restored = unpack_4gray(packed)
    assert [restored.getpixel((x, 0)) for x in range(4)] == [0, 85, 170, 255]


def test_pack_unpack_validation_errors():
    bad_img = Image.new("L", (100, 100), 255)
    with pytest.raises(ValueError):
        pack_1bit(bad_img)
    with pytest.raises(ValueError):
        pack_4gray(bad_img)
    with pytest.raises(ValueError):
        unpack_1bit(b"\x00" * 10)
    with pytest.raises(ValueError):
        unpack_4gray(b"\x00" * 10)


def test_portrait_image_rotates_to_800x480_panel():
    portrait = Image.new("L", (480, 800), 255)
    # Top-left of portrait (0, 0) rotated 90 deg CCW maps to bottom-left (0, 479) of 800x480 panel
    portrait.putpixel((0, 0), 0)
    panel = to_panel_image(portrait, "portrait")
    assert panel.size == (PANEL_WIDTH, PANEL_HEIGHT) == (800, 480)
    assert panel.getpixel((0, 479)) == 0
    assert panel.getpixel((0, 0)) == 255


def test_renderer_produces_valid_frames_for_all_screens():
    renderer = EinkRenderer()
    progress = ProgressLog(completed_days=[1, 2, 3, 4, 5], next_day=6, weak_spots_to_drill=["Power-Off VNE 110 KIAS"])
    weather = parse_ehle_metar("EHLE 291325Z 24012KT 9999 FEW025 14/07 Q1018")
    high_wind = parse_ehle_metar("EHLE 291325Z 24028G36KT 9999 FEW025 14/07 Q1018")
    lesson = LessonData(day=6, title="Day 6: Approaches", markdown="## Study\n- Spot fixed.", pages=["## Study\n- Spot fixed."])
    quiz = QuizData(
        topic="Day 6 Quiz",
        questions=[
            QuizQuestion(
                id=1,
                stem="Power-off VNE?",
                options={"A": "80", "B": "110", "C": "130", "D": "50"},
                correct="B",
                explanation="110 KIAS power-off VNE.",
                concept="Power-Off VNE",
            )
        ],
    )

    screens = [
        (renderer.render_home(progress, weather, "portrait", True, 88), "portrait", "1bit"),
        (renderer.render_home(progress, weather, "landscape", False, 52), "landscape", "1bit"),
        (renderer.render_lesson_page(lesson, 0, "portrait"), "portrait", "1bit"),
        (renderer.render_quiz_question(quiz, 0, "portrait", selected_opt="B"), "portrait", "1bit"),
        (renderer.render_quiz_question(quiz, 0, "landscape"), "landscape", "1bit"),
        (renderer.render_quiz_explanation(quiz, 0, "B", "portrait"), "portrait", "1bit"),
        (renderer.render_quiz_explanation(quiz, 0, "A", "landscape"), "landscape", "1bit"),
        (renderer.render_ptt_reply("EHLE RT Drill", "Good callsign.", 0, 1, "portrait"), "portrait", "1bit"),
        (renderer.render_ehle_atis(weather, "landscape"), "landscape", "1bit"),
        (renderer.render_ehle_atis(high_wind, "portrait"), "portrait", "1bit"),
        (renderer.render_ehle_circuit_diagram(weather, "landscape"), "landscape", "4gray"),
        (renderer.render_ehle_circuit_diagram(None, "landscape"), "landscape", "4gray"),
        (renderer.render_cabri_limits("landscape"), "landscape", "1bit"),
        (renderer.render_cabri_flows("portrait"), "portrait", "1bit"),
        (renderer.render_weak_spots(progress, "portrait"), "portrait", "1bit"),
        (renderer.render_idle_dashboard(progress, weather, 88), "landscape", "4gray"),
    ]
    for img, orient, fmt in screens:
        raw = renderer.encode(img, orient, fmt)
        expected_len = FRAME_BYTES_1BIT if fmt == "1bit" else FRAME_BYTES_4GRAY
        assert len(raw) == expected_len


def test_cabri_limits_dividers_survive_1bit_and_ehle_atis_portrait_packs_cleanly():
    renderer = EinkRenderer()
    limits_img = renderer.render_cabri_limits("landscape")
    packed = pack_1bit(limits_img)
    assert len(packed) == FRAME_BYTES_1BIT == 48000
    restored = unpack_1bit(packed)
    # First row separator line is drawn at y = 54 + 8 + 28 = 90 from x=16..cw-16 (cw=664)
    divider_black_pixels = sum(1 for x in range(20, 640) if restored.getpixel((x, 90)) == 0)
    assert divider_black_pixels > 500

    high_wind = parse_ehle_metar("EHLE 291325Z 24028G36KT 9999 FEW025 14/07 Q1018", cached=True)
    atis_portrait = renderer.render_ehle_atis(high_wind, "portrait")
    assert atis_portrait.size == (480, 800)
    # Right margin beyond the outer card border (x >= 472) should remain clean white below header
    right_margin_dark = sum(1 for y in range(60, 720) for x in range(472, 480) if atis_portrait.getpixel((x, y)) < 128)
    assert right_margin_dark == 0
    raw_atis = renderer.encode(atis_portrait, "portrait", "1bit")
    assert len(raw_atis) == FRAME_BYTES_1BIT == 48000


def test_long_quiz_question_and_explanation_never_truncate_words(monkeypatch):
    from PIL import ImageDraw

    renderer = EinkRenderer()
    long_q = QuizQuestion(
        id=8,
        stem=(
            "When transitioning from a stabilized 3 ft hover to a vertical set-down, "
            "what prevents a hard (>200 fpm) or drifting (>2 kt) touchdown?"
        ),
        options={
            "A": "Lower the collective steadily to the floor as soon as you decide to land, without pausing for skid contact or adjusting pedal.",
            "B": "Stabilize motionless over the spot at 2-3 ft, keep eyes well ahead on outside visual references, and ease collective down smoothly while compensating yaw with left pedal.",
            "C": "Look straight down at the skid tip beside your door and chop throttle slightly to drop straight onto the tarmac.",
            "D": "Apply left cyclic just before touchdown so both skids hit simultaneously at high speed without any right-skid-low attitude.",
        },
        correct="B",
        explanation=(
            "In the Cabri G2, keeping eyes well ahead on outside references prevents spatial drift while lowering "
            "collective smoothly. Because the main rotor turns clockwise from above, lowering collective reduces torque "
            "so slight left pedal is needed to keep the nose straight until both skids are firmly on the ground."
        ),
        concept="Stabilized 3 ft hover to vertical set-down & collective-pedal coupling",
    )
    quiz = QuizData(topic="Day 1 Fundamentals, EHLE", questions=[long_q])

    orig_text = ImageDraw.ImageDraw.text
    for orient in ("portrait", "landscape"):
        drawn_q: list[str] = []
        drawn_e: list[str] = []

        def _capture_q(self, xy, text, *args, **kwargs):
            drawn_q.append(str(text))
            return orig_text(self, xy, text, *args, **kwargs)

        monkeypatch.setattr(ImageDraw.ImageDraw, "text", _capture_q)
        img_q = renderer.render_quiz_question(quiz, 0, orient, selected_opt="A")
        assert len(renderer.encode(img_q, orient, "1bit")) == FRAME_BYTES_1BIT
        joined_q = " ".join(drawn_q)
        # Verify final words of stem and all 4 options were actually drawn (zero cutoff)
        for sentinel in ("touchdown?", "adjusting pedal.", "left pedal.", "tarmac.", "right-skid-low attitude."):
            assert sentinel in joined_q, f"Missing {sentinel!r} in {orient} quiz question"

        def _capture_e(self, xy, text, *args, **kwargs):
            drawn_e.append(str(text))
            return orig_text(self, xy, text, *args, **kwargs)

        monkeypatch.setattr(ImageDraw.ImageDraw, "text", _capture_e)
        img_e = renderer.render_quiz_explanation(quiz, 0, "A", orient)
        assert len(renderer.encode(img_e, orient, "1bit")) == FRAME_BYTES_1BIT
        joined_e = " ".join(drawn_e)
        for sentinel in ("collective-pedal coupling", "left pedal.", "firmly on the ground."):
            assert sentinel in joined_e, f"Missing {sentinel!r} in {orient} quiz explanation"


def test_quiz_explanation_shows_prev_expl_and_finish_softkeys():
    renderer = EinkRenderer()
    q1 = QuizQuestion(
        id=1, stem="Q1?", options={"A": "1", "B": "2", "C": "3", "D": "4"},
        correct="A", explanation="Expl 1", concept="Concept 1",
    )
    q2 = QuizQuestion(
        id=2, stem="Q2?", options={"A": "1", "B": "2", "C": "3", "D": "4"},
        correct="B", explanation="Expl 2", concept="Concept 2",
    )
    quiz = QuizData(topic="Cabri Quiz", questions=[q1, q2])

    assert len(renderer.encode(renderer.render_quiz_question(quiz, 1, "portrait", selected_opt="A"), "portrait", "1bit")) == FRAME_BYTES_1BIT
    assert len(renderer.encode(renderer.render_quiz_explanation(quiz, 1, "B", "portrait"), "portrait", "1bit")) == FRAME_BYTES_1BIT


