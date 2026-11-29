import hmac
import io
import uuid
from pathlib import Path
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from app.config import Settings, get_settings
from app.ehle_weather import EhleWeatherService
from app.gemini_service import GeminiCoachService
from app.github_sync import GithubSyncService
from app.models import (
    LessonCompleteRequest,
    LessonData,
    LessonPrepareRequest,
    Orientation,
    PixelFormat,
    ProgressLog,
    QuizData,
    QuizGenerateRequest,
    QuizHistoryItem,
    QuizSubmitRequest,
)
from app.offline_packer import OfflinePacker
from app.renderer import EinkRenderer
from app.upstream_sync import UpstreamSyncService

STATIC_DIR = Path(__file__).parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and wire the FastAPI cabri-bridge application with all services and routes."""
    cfg = settings or get_settings()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="Cabri G2 E-Ink Bridge", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|null)$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["X-Pixel-Format", "X-Orientation", "X-Total-Pages", "X-Audio-Id"],
    )
    renderer = EinkRenderer()
    upstream = UpstreamSyncService(cfg.github_repo, cfg.data_dir)
    github = GithubSyncService(cfg.github_repo, cfg.github_token, cfg.data_dir)
    weather_svc = EhleWeatherService(cfg.data_dir, cfg.ehle_metar_cache_seconds)
    gemini = GeminiCoachService(cfg.gemini_api_key, cfg.gemini_model, cfg.gemini_tts_model, cfg.allow_mock_ai)
    packer = OfflinePacker(cfg.data_dir / "offline_bundle", renderer)

    state: dict = {
        "lesson": None,
        "quizzes": {},      # quiz_id -> QuizData
        "ptt_replies": {},  # reply_id -> {title, pages, audio_id}
        "audio_clips": {},  # audio_id -> bytes (16kHz 16-bit mono PCM)
    }

    expected_auth = f"Bearer {cfg.device_token}"

    def require_token(authorization: str | None = Header(default=None)) -> None:
        if not authorization or not hmac.compare_digest(authorization, expected_auth):
            raise HTTPException(status_code=401, detail="Invalid or missing bearer token")

    async def _get_context() -> tuple[ProgressLog, str]:
        default_prog, instructions = await upstream.get_instructions_and_default()
        progress = await github.pull_progress(default_prog)
        return progress, instructions

    def _frame_response(
        img,
        orientation: Orientation,
        pixel_format: PixelFormat,
        total_pages: int = 1,
        audio_id: str = "",
    ) -> Response:
        raw = renderer.encode(img, orientation, pixel_format)
        return Response(
            content=raw,
            media_type="application/octet-stream",
            headers={
                "X-Pixel-Format": pixel_format,
                "X-Orientation": orientation,
                "X-Total-Pages": str(total_pages),
                "X-Audio-Id": audio_id,
            },
        )

    @app.get("/api/v1/health", dependencies=[Depends(require_token)])
    async def health():
        progress, _ = await _get_context()
        wx = await weather_svc.get_weather()
        man = packer.get_manifest()
        return {
            "ok": True,
            "next_day": progress.next_day,
            "completed_count": len(progress.completed_days),
            "ehle_rwy": f"{wx.active_rwy} {wx.circuit_dir}",
            "offline_bundle_version": man.version if man else None,
        }

    @app.post("/api/v1/lesson/prepare", dependencies=[Depends(require_token)])
    async def lesson_prepare(req: LessonPrepareRequest):
        progress, instructions = await _get_context()
        cached: LessonData | None = state["lesson"]
        if not req.force_refresh and cached and cached.day == progress.next_day:
            return {"day": cached.day, "title": cached.title, "pages": len(cached.pages), "cached": True}
        lesson = await gemini.generate_lesson(progress, instructions)
        state["lesson"] = lesson
        return {"day": lesson.day, "title": lesson.title, "pages": len(lesson.pages), "cached": False}

    @app.post("/api/v1/lesson/complete", dependencies=[Depends(require_token)])
    async def lesson_complete(req: LessonCompleteRequest):
        progress, _ = await _get_context()
        updated = progress.model_copy(
            update={
                "completed_days": sorted(set(progress.completed_days) | {req.day}),
                "next_day": max(progress.next_day, req.day + 1),
            }
        )
        merged, synced = await github.push_progress(updated)
        state["lesson"] = None
        return {"ok": True, "next_day": merged.next_day, "synced_github": synced}

    @app.post("/api/v1/quiz/generate", dependencies=[Depends(require_token)])
    async def quiz_generate(req: QuizGenerateRequest):
        progress, instructions = await _get_context()
        quiz = await gemini.generate_quiz(progress, instructions, count=req.count)
        quiz_id = uuid.uuid4().hex[:10]
        state["quizzes"][quiz_id] = quiz
        return {
            "quiz_id": quiz_id,
            "topic": quiz.topic,
            "question_count": len(quiz.questions),
            "questions": [{"id": q.id, "correct": q.correct, "concept": q.concept} for q in quiz.questions],
        }

    @app.post("/api/v1/quiz/submit", dependencies=[Depends(require_token)])
    async def quiz_submit(req: QuizSubmitRequest):
        progress, _ = await _get_context()
        updated = progress.model_copy(
            update={
                "quiz_history": [*progress.quiz_history, QuizHistoryItem(topic=req.topic, score=req.score)],
                "weak_spots_to_drill": [*progress.weak_spots_to_drill, *req.missed_concepts],
            }
        )
        merged, synced = await github.push_progress(updated)
        return {"ok": True, "synced_github": synced, "weak_spots_count": len(merged.weak_spots_to_drill)}

    @app.post("/api/v1/voice/ptt", dependencies=[Depends(require_token)])
    async def voice_ptt(request: Request, mode: str = Query(default="coach")):
        wav_bytes = await request.body()
        progress, instructions = await _get_context()
        reply_text, pages = await gemini.answer_voice_ptt(wav_bytes, mode, progress, instructions)
        pcm = await gemini.synthesize_pcm16(reply_text)
        reply_id = uuid.uuid4().hex[:10]
        audio_id = uuid.uuid4().hex[:10]
        state["audio_clips"][audio_id] = pcm
        state["ptt_replies"][reply_id] = {
            "title": "EHLE RT DRILL" if mode == "rt_drill" else "COACH REPLY",
            "pages": pages,
            "audio_id": audio_id,
        }
        return {
            "reply_id": reply_id,
            "pages": len(pages),
            "transcript_summary": reply_text[:180],
            "audio_id": audio_id,
        }

    @app.get("/api/v1/ehle/atis", dependencies=[Depends(require_token)])
    async def ehle_atis(include_audio: bool = False, force_refresh: bool = False):
        wx = await weather_svc.get_weather(force_refresh=force_refresh)
        audio_id = ""
        if include_audio:
            pcm = await gemini.synthesize_pcm16(wx.atis_script)
            audio_id = f"atis_{wx.observed_utc}"
            state["audio_clips"][audio_id] = pcm
        return {**wx.model_dump(), "audio_id": audio_id}

    @app.get("/api/v1/audio/{audio_id}", dependencies=[Depends(require_token)])
    async def get_audio(audio_id: str):
        pcm = state["audio_clips"].get(audio_id)
        if pcm is None:
            raise HTTPException(status_code=404, detail="Audio clip not found")
        return Response(content=pcm, media_type="application/octet-stream")

    async def _render_screen_image(
        screen_id: str,
        orientation: Orientation,
        page: int,
        quiz_id: str,
        chosen: str,
        reply_id: str,
        battery: int,
        online: bool,
    ):
        progress, instructions = await _get_context()
        wx = await weather_svc.get_weather()

        if screen_id == "home":
            return renderer.render_home(progress, wx, orientation, online=online, battery_pct=battery), orientation, "1bit", 1, ""
        if screen_id == "lesson":
            lesson: LessonData | None = state["lesson"]
            if lesson is None or lesson.day != progress.next_day:
                lesson = await gemini.generate_lesson(progress, instructions)
                state["lesson"] = lesson
            return renderer.render_lesson_page(lesson, page, orientation), orientation, "1bit", len(lesson.pages), ""
        if screen_id == "quiz_q":
            quiz: QuizData | None = state["quizzes"].get(quiz_id)
            if not quiz:
                raise HTTPException(status_code=404, detail="Quiz not found")
            idx = max(0, min(page, len(quiz.questions) - 1))
            selected = chosen.upper() if chosen else None
            return (
                renderer.render_quiz_question(quiz, idx, orientation, selected_opt=selected),
                orientation,
                "1bit",
                len(quiz.questions),
                "",
            )
        if screen_id == "quiz_e":
            quiz = state["quizzes"].get(quiz_id)
            if not quiz:
                raise HTTPException(status_code=404, detail="Quiz not found")
            idx = max(0, min(page, len(quiz.questions) - 1))
            choice = chosen.upper() if chosen else "A"
            return renderer.render_quiz_explanation(quiz, idx, choice, orientation), orientation, "1bit", len(quiz.questions), ""
        if screen_id == "ptt":
            rep = state["ptt_replies"].get(reply_id)
            if not rep:
                raise HTTPException(status_code=404, detail="PTT reply not found")
            pages = rep["pages"]
            idx = max(0, min(page, len(pages) - 1))
            return (
                renderer.render_ptt_reply(rep["title"], pages[idx], idx, len(pages), orientation),
                orientation,
                "1bit",
                len(pages),
                rep["audio_id"],
            )
        if screen_id == "ehle_atis":
            return renderer.render_ehle_atis(wx, orientation), orientation, "1bit", 1, ""
        if screen_id == "ehle_circuit":
            return renderer.render_ehle_circuit_diagram(wx, orientation), orientation, "4gray", 1, ""
        if screen_id == "cabri_limits":
            return renderer.render_cabri_limits(orientation), orientation, "1bit", 1, ""
        if screen_id == "cabri_flows":
            return renderer.render_cabri_flows(orientation), orientation, "1bit", 1, ""
        if screen_id == "weak_spots":
            return renderer.render_weak_spots(progress, orientation), orientation, "1bit", 1, ""
        if screen_id == "idle":
            return renderer.render_idle_dashboard(progress, wx, battery), "landscape", "4gray", 1, ""
        raise HTTPException(status_code=404, detail=f"Unknown screen_id: {screen_id}")

    @app.get("/api/v1/screen/{screen_id}", dependencies=[Depends(require_token)])
    async def get_screen(
        screen_id: str,
        orientation: Orientation = "portrait",
        page: int = 0,
        quiz_id: str = "",
        chosen: str = "",
        reply_id: str = "",
        battery: int = 100,
        online: bool = True,
    ):
        img, actual_orientation, fmt, total_pages, audio_id = await _render_screen_image(
            screen_id, orientation, page, quiz_id, chosen, reply_id, battery, online
        )
        return _frame_response(img, actual_orientation, fmt, total_pages=total_pages, audio_id=audio_id)

    @app.get("/api/v1/offline/manifest", dependencies=[Depends(require_token)])
    async def offline_manifest(rebuild: bool = False):
        man = None if rebuild else packer.get_manifest()
        if man is None:
            progress, instructions = await _get_context()
            wx = await weather_svc.get_weather()
            lesson: LessonData | None = state["lesson"]
            if lesson is None or lesson.day != progress.next_day:
                lesson = await gemini.generate_lesson(progress, instructions)
                state["lesson"] = lesson
            q1 = await gemini.generate_quiz(progress, instructions, count=10)
            q2 = await gemini.generate_quiz(progress, instructions, count=10)
            man = packer.build_bundle(progress, wx, lesson, [q1, q2])
        return man

    @app.get("/api/v1/offline/asset/{name}", dependencies=[Depends(require_token)])
    async def offline_asset(name: str):
        try:
            data = packer.get_asset_bytes(name)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Offline asset not found")
        media = "application/json" if name.endswith(".json") else "application/octet-stream"
        return Response(content=data, media_type=media)

    @app.get("/")
    async def root():
        return {"service": "cabri-bridge", "ok": True}

    @app.get("/debug/preview/{screen_id}", dependencies=[Depends(require_token)])
    async def debug_preview(screen_id: str, orientation: Orientation = "portrait", page: int = 0):
        img, _, _, _, _ = await _render_screen_image(screen_id, orientation, page, "", "", "", 95, True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")

    @app.get("/emulator", response_class=HTMLResponse)
    async def emulator_page():
        page_html = (STATIC_DIR / "emulator.html").read_text(encoding="utf-8")
        return HTMLResponse(page_html)

    return app


app = create_app()
