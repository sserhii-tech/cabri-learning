import asyncio
from contextlib import asynccontextmanager
import hmac
import io
import logging
import struct
import uuid
from pathlib import Path
from typing import Literal
import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from app.checklists import CABRI_CHECKLISTS, ChecklistStore, get_checklist
from app.config import Settings, get_settings
from app.ehle_weather import EhleWeatherService
from app.gemini_service import GeminiCoachService
from app.github_sync import GithubSyncService
from app.live_voice import run_live_voice_session
from app.mission_grader import evaluate_mission
from app.mission_store import MissionStore
from app.missions import MISSION_IDS, build_mission_brief, list_mission_briefs, recommend_mission_id
from app.models import (
    LessonCompleteRequest,
    LessonData,
    LessonPrepareRequest,
    MissionBrief,
    MissionCatalogItem,
    MissionEvaluation,
    MissionSelectRequest,
    MissionState,
    MsfsFlightDebrief,
    Orientation,
    PixelFormat,
    ProfileConfig,
    ProfileCreateRequest,
    ProfileSummary,
    ProgressLog,
    QuizData,
    QuizGenerateRequest,
    QuizHistoryItem,
    QuizSubmitRequest,
    SESSION_ID_RE,
)
from app.msfs_store import MsfsFlightStore
from app.offline_packer import OfflinePacker
from app.poh_focus import resolve_focus_version
from app.prefetch_manager import PrefetchManager
from app.prefetch_store import StaticAudioCache, coach_tts_cache_key, compute_context_signature
from app.profiles import ProfileStore
from app.renderer import EinkRenderer
from app.rt_drills import EHLE_FREQUENCIES, get_ehle_frequency, get_rt_drill, list_rt_drills
from app.rt_progress import RtProgressStore, parse_rt_grade_result
from app.srs_store import SrsStore, concepts_match
from app.upstream_sync import UpstreamSyncService

STATIC_DIR = Path(__file__).parent / "static"


def _normalize_weak_spots(spots: list[str]) -> list[str]:
    """Trim, collapse whitespace, and deduplicate detected weak-spot strings."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in spots:
        norm = " ".join(raw.split()).strip()
        if not norm:
            continue
        key = norm.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(norm[:160])
    return out


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and wire the FastAPI cabri-bridge application with all services and routes."""
    cfg = settings or get_settings()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        prefetch_mgr.start_background_scheduler()
        try:
            yield
        finally:
            await prefetch_mgr.stop()
            await http_client.aclose()

    app = FastAPI(title="Cabri G2 E-Ink Bridge", version="0.2.0", lifespan=_lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|null)$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Profile-Id"],
        expose_headers=["X-Pixel-Format", "X-Orientation", "X-Total-Pages", "X-Audio-Id"],
    )

    http_client = httpx.AsyncClient(
        timeout=45.0,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    )
    renderer = EinkRenderer()
    profile_store = ProfileStore(cfg.data_dir, default_github_repo=cfg.github_repo)
    upstream = UpstreamSyncService(cfg.github_repo, cfg.data_dir, client=http_client)
    weather_svc = EhleWeatherService(cfg.data_dir, cfg.ehle_metar_cache_seconds, client=http_client)
    gemini = GeminiCoachService(
        cfg.gemini_api_key,
        cfg.gemini_model,
        cfg.gemini_tts_model,
        cfg.allow_mock_ai,
        client=http_client,
        fast_model=cfg.gemini_fast_model,
        study_focus_mode=cfg.study_focus_mode,
    )
    audio_cache = StaticAudioCache(cfg.data_dir / "audio_cache")

    state: dict = {
        "lessons": {},          # profile_id -> LessonData
        "quizzes": {},          # quiz_id -> QuizData
        "profile_quizzes": {},  # profile_id -> list[(quiz_id, QuizData)] (last 5 served)
        "ptt_replies": {},      # reply_id -> {title, pages, audio_id, mode, drill_complete}
        "rt_turns": {},         # (profile_id, drill_id) -> list[(student_txt, atc_txt)]
        "audio_clips": {},      # audio_id -> bytes (16kHz 16-bit mono PCM)
        "audio_tasks": {},      # audio_id -> asyncio.Task (in-flight background TTS)
        "github_services": {},  # profile_id -> (key, GithubSyncService)
    }

    logger = logging.getLogger("cabri_bridge")

    def _start_tts_background(audio_id: str, spoken_text: str, *, persist: bool = False) -> None:
        """Synthesize TTS in the background so endpoints return immediately."""
        async def _run() -> None:
            try:
                pcm = await gemini.synthesize_pcm16(spoken_text)
                state["audio_clips"][audio_id] = pcm
                if persist:
                    audio_cache.put(audio_id, pcm)
            except Exception as exc:  # pragma: no cover - defensive guard for external API failure
                logger.warning("Background TTS failed for %s: %s", audio_id, exc)
            finally:
                state["audio_tasks"].pop(audio_id, None)

        state["audio_tasks"][audio_id] = asyncio.create_task(_run())

    expected_auth = f"Bearer {cfg.device_token}"

    def require_token(authorization: str | None = Header(default=None)) -> None:
        if not authorization or not hmac.compare_digest(authorization, expected_auth):
            raise HTTPException(status_code=401, detail="Invalid or missing bearer token")

    def resolve_profile(
        x_profile_id: str | None = Header(default=None),
        profile: str | None = Query(default=None),
    ) -> ProfileConfig:
        requested = profile or x_profile_id
        try:
            return profile_store.get_profile(requested)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _github_for(prof: ProfileConfig) -> GithubSyncService:
        cache_key = (prof.github_repo, prof.github_path, prof.sync_github)
        existing = state["github_services"].get(prof.id)
        if existing is not None and existing[0] == cache_key:
            return existing[1]
        svc = GithubSyncService(
            repo=prof.github_repo,
            token=cfg.github_token if prof.sync_github else "",
            cache_dir=profile_store.profile_dir(prof.id),
            client=http_client,
            github_path=prof.github_path,
            sync_enabled=prof.sync_github,
            cache_seconds=cfg.github_pull_cache_seconds,
        )
        state["github_services"][prof.id] = (cache_key, svc)
        return svc

    def _packer_for(prof: ProfileConfig) -> OfflinePacker:
        return OfflinePacker(profile_store.profile_dir(prof.id) / "offline_bundle", renderer)

    def _checklists_for(prof: ProfileConfig) -> ChecklistStore:
        return ChecklistStore(profile_store.profile_dir(prof.id))

    def _msfs_for(prof: ProfileConfig) -> MsfsFlightStore:
        return MsfsFlightStore(profile_store.profile_dir(prof.id))

    def _missions_for(prof: ProfileConfig) -> MissionStore:
        return MissionStore(profile_store.profile_dir(prof.id))

    def _rt_progress_for(prof: ProfileConfig) -> RtProgressStore:
        return RtProgressStore(profile_store.profile_dir(prof.id))

    def _srs_for(prof: ProfileConfig) -> SrsStore:
        return SrsStore(profile_store.profile_dir(prof.id))

    def _resolve_mission_rwy(
        wx,
        rwy_override: str = "auto",
        rwy_hint: str | None = None,
    ) -> Literal["05", "23"]:
        if rwy_override in ("05", "23"):
            return rwy_override
        if rwy_hint in ("05", "23"):
            return rwy_hint
        return "05" if wx.active_rwy == "05" else "23"

    def _resolve_active_mission(
        prof: ProfileConfig,
        progress: ProgressLog,
        wx,
        rwy_hint: str | None = None,
    ) -> tuple[MissionBrief, MissionState, str, bool]:
        mstate = _missions_for(prof).load()
        rec_id = recommend_mission_id(progress, wx=wx)
        is_manual = bool(mstate.armed_mission_id and mstate.armed_mission_id in MISSION_IDS)
        active_id = mstate.armed_mission_id if is_manual else rec_id
        rwy = _resolve_mission_rwy(wx, mstate.rwy_override, rwy_hint=rwy_hint)
        return build_mission_brief(active_id, rwy, wx=wx), mstate, rec_id, is_manual

    async def _get_context(prof: ProfileConfig, *, force_github: bool = False) -> tuple[ProgressLog, str]:
        default_prog, instructions = await upstream.get_instructions_and_default()
        fallback = default_prog if prof.sync_github else ProgressLog(completed_days=[], next_day=1)
        progress = await _github_for(prof).pull_progress(fallback, force_refresh=force_github)
        return progress, instructions

    prefetch_mgr = PrefetchManager(
        profile_store=profile_store,
        weather_svc=weather_svc,
        gemini=gemini,
        audio_cache=audio_cache,
        get_context=_get_context,
        enabled=cfg.prefetch_enabled,
        lesson_count=cfg.prefetch_lesson_count,
        quiz_count=cfg.prefetch_quiz_count,
        quiz_questions=cfg.prefetch_quiz_questions,
        morning_hour=cfg.prefetch_morning_hour,
        prefetch_rt_audio=cfg.prefetch_rt_audio,
        study_focus_mode=cfg.study_focus_mode,
    )
    app.state.prefetch_manager = prefetch_mgr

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

    @app.get("/")
    async def root():
        return {"service": "cabri-bridge", "ok": True}

    @app.get("/api/v1/health", dependencies=[Depends(require_token)])
    async def health(prof: ProfileConfig = Depends(resolve_profile)):
        progress, _ = await _get_context(prof)
        wx = await weather_svc.get_weather()
        man = _packer_for(prof).get_manifest()
        flight_store = _msfs_for(prof)
        latest_flight = flight_store.get_latest()
        mstate = _missions_for(prof).load()
        rt_sum = _rt_progress_for(prof).summary()
        active_mission_id = (
            mstate.armed_mission_id
            if mstate.armed_mission_id and mstate.armed_mission_id in MISSION_IDS
            else recommend_mission_id(progress, wx=wx)
        )
        return {
            "ok": True,
            "active_profile_id": prof.id,
            "profile_name": prof.display_name,
            "next_day": progress.next_day,
            "completed_count": len(progress.completed_days),
            "ehle_rwy": f"{wx.active_rwy} {wx.circuit_dir}",
            "offline_bundle_version": man.version if man else None,
            "msfs_flight_count": flight_store.count(),
            "latest_msfs_score": latest_flight.overall_score if latest_flight else None,
            "active_mission_id": active_mission_id,
            "rt_passed_count": rt_sum["passed_count"],
            "rt_practiced_count": rt_sum["practiced_count"],
            "rt_total_stages": rt_sum["total_stages"],
            "prefetch": {
                "enabled": cfg.prefetch_enabled,
                "fast_model": gemini.fast_model,
                "live_model": cfg.gemini_live_model,
                "study_focus": resolve_focus_version(cfg.study_focus_mode),
                **prefetch_mgr.store_for(prof.id).status_summary(),
            },
            "srs": _srs_for(prof).summary(external_weak_spots=progress.weak_spots_to_drill),
        }

    @app.post("/api/v1/prefetch/warm", dependencies=[Depends(require_token)])
    async def prefetch_warm(
        sync: bool = Query(default=False),
        include_audio: bool = Query(default=True),
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        if sync:
            result = await prefetch_mgr.refresh_profile(prof.id, include_audio=include_audio)
            return {"ok": True, "mode": "sync", **result}
        scheduled = prefetch_mgr.schedule_profile_refresh(
            prof.id,
            reason="manual_warm",
            include_audio=include_audio,
            force=True,
        )
        return {
            "ok": True,
            "mode": "background",
            "scheduled": scheduled,
            "profile_id": prof.id,
            "status": prefetch_mgr.store_for(prof.id).status_summary(),
        }

    @app.get("/api/v1/profiles", dependencies=[Depends(require_token)])
    async def list_profiles():
        default_prog, _ = await upstream.get_instructions_and_default()
        summaries: list[ProfileSummary] = []
        for prof in profile_store.list_profiles():
            fallback = default_prog if prof.sync_github else ProgressLog(completed_days=[], next_day=1)
            prog = _github_for(prof).load_local(fallback)
            summaries.append(
                ProfileSummary(
                    **prof.model_dump(),
                    next_day=prog.next_day,
                    completed_count=len(prog.completed_days),
                    active=(prof.id == profile_store.active_profile_id),
                )
            )
        return {
            "active_profile_id": profile_store.active_profile_id,
            "profiles": [s.model_dump() for s in summaries],
        }

    @app.post("/api/v1/profiles", dependencies=[Depends(require_token)])
    async def create_profile(req: ProfileCreateRequest):
        prof = profile_store.create_or_update_profile(req)
        state["github_services"].pop(prof.id, None)
        return prof.model_dump()

    @app.post("/api/v1/profiles/{profile_id}/select", dependencies=[Depends(require_token)])
    async def select_profile(profile_id: str):
        try:
            prof = profile_store.set_active_profile(profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True, "active_profile_id": prof.id, "profile": prof.model_dump()}

    @app.post("/api/v1/profiles/{profile_id}/reset", dependencies=[Depends(require_token)])
    async def reset_profile(profile_id: str):
        try:
            fresh = profile_store.reset_profile_progress(profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        pid = profile_id.strip().lower()
        state["lessons"].pop(pid, None)
        state["profile_quizzes"].pop(pid, None)
        state["github_services"].pop(pid, None)
        prefetch_mgr.store_for(pid).clear()
        SrsStore(profile_store.profile_dir(pid)).clear()
        return {"ok": True, "profile_id": pid, "next_day": fresh.next_day}

    @app.post("/api/v1/lesson/prepare", dependencies=[Depends(require_token)])
    async def lesson_prepare(req: LessonPrepareRequest, prof: ProfileConfig = Depends(resolve_profile)):
        progress, instructions = await _get_context(prof)
        pstore = prefetch_mgr.store_for(prof.id)
        cached: LessonData | None = state["lessons"].get(prof.id)
        if not req.force_refresh and cached and cached.day == progress.next_day:
            prefetch_mgr.schedule_profile_refresh(prof.id, reason="lesson_prepare_hit")
            return {"day": cached.day, "title": cached.title, "pages": len(cached.pages), "cached": True}
        active_focus_ver = resolve_focus_version(cfg.study_focus_mode)
        if not req.force_refresh:
            disk_rec = pstore.get_lesson_record(progress.next_day)
            if disk_rec is not None and disk_rec.focus_version == active_focus_ver:
                disk_lesson = disk_rec.lesson
                state["lessons"][prof.id] = disk_lesson
                prefetch_mgr.schedule_profile_refresh(prof.id, reason="lesson_disk_hit")
                return {
                    "day": disk_lesson.day,
                    "title": disk_lesson.title,
                    "pages": len(disk_lesson.pages),
                    "cached": True,
                }
        wx = await weather_svc.get_weather()
        latest_flight = _msfs_for(prof).get_latest()
        mission_eval = _missions_for(prof).get_evaluation(latest_flight.session_id) if latest_flight else None
        lesson = await gemini.generate_lesson(
            progress, instructions, latest_flight=latest_flight, mission_eval=mission_eval, weather=wx
        )
        state["lessons"][prof.id] = lesson
        ctx_sig = compute_context_signature(
            progress,
            latest_flight_id=latest_flight.session_id if latest_flight else None,
            rwy=wx.active_rwy,
            focus_version=active_focus_ver,
        )
        pstore.save_lesson(lesson, context_sig=ctx_sig, stale=False, focus_version=active_focus_ver)
        prefetch_mgr.schedule_profile_refresh(prof.id, reason="lesson_prepare_miss")
        return {"day": lesson.day, "title": lesson.title, "pages": len(lesson.pages), "cached": False}

    @app.post("/api/v1/lesson/complete", dependencies=[Depends(require_token)])
    async def lesson_complete(req: LessonCompleteRequest, prof: ProfileConfig = Depends(resolve_profile)):
        progress, _ = await _get_context(prof)
        updated = progress.model_copy(
            update={
                "completed_days": sorted(set(progress.completed_days) | {req.day}),
                "next_day": max(progress.next_day, req.day + 1),
            }
        )
        merged, synced = await _github_for(prof).push_progress(updated)
        state["lessons"].pop(prof.id, None)
        pstore = prefetch_mgr.store_for(prof.id)
        pstore.prune_lessons(min_day=merged.next_day)
        prefetch_mgr.schedule_profile_refresh(prof.id, reason="lesson_complete")
        return {"ok": True, "next_day": merged.next_day, "synced_github": synced}

    @app.post("/api/v1/quiz/generate", dependencies=[Depends(require_token)])
    async def quiz_generate(req: QuizGenerateRequest, prof: ProfileConfig = Depends(resolve_profile)):
        pstore = prefetch_mgr.store_for(prof.id)
        queued = pstore.pop_quiz(req.count, expected_focus_version=resolve_focus_version(cfg.study_focus_mode))
        was_cached = queued is not None
        if queued is not None:
            quiz = queued
            prefetch_mgr.schedule_profile_refresh(prof.id, reason="quiz_pop")
        else:
            progress, instructions = await _get_context(prof)
            wx = await weather_svc.get_weather()
            latest_flight = _msfs_for(prof).get_latest()
            mission_eval = _missions_for(prof).get_evaluation(latest_flight.session_id) if latest_flight else None
            srs_plan = _srs_for(prof).build_quiz_plan(
                external_weak_spots=progress.weak_spots_to_drill,
                count=req.count,
                slot_index=0,
            )
            quiz = await gemini.generate_quiz(
                progress,
                instructions,
                count=req.count,
                latest_flight=latest_flight,
                mission_eval=mission_eval,
                weather=wx,
                srs_plan=srs_plan,
            )
            prefetch_mgr.schedule_profile_refresh(prof.id, reason="quiz_miss")
        quiz_id = uuid.uuid4().hex[:10]
        state["quizzes"][quiz_id] = quiz
        recent_for_prof = state["profile_quizzes"].setdefault(prof.id, [])
        recent_for_prof.append((quiz_id, quiz))
        if len(recent_for_prof) > 5:
            del recent_for_prof[:-5]
        return {
            "quiz_id": quiz_id,
            "topic": quiz.topic,
            "question_count": len(quiz.questions),
            "cached": was_cached,
            "questions": [{"id": q.id, "correct": q.correct, "concept": q.concept} for q in quiz.questions],
        }

    @app.post("/api/v1/quiz/{quiz_id}/audio", dependencies=[Depends(require_token)])
    async def quiz_explanation_audio(quiz_id: str, page: int = 0, chosen: str = ""):
        quiz: QuizData | None = state["quizzes"].get(quiz_id)
        if not quiz:
            raise HTTPException(status_code=404, detail="Quiz not found")
        q_idx = max(0, min(page, len(quiz.questions) - 1))
        q = quiz.questions[q_idx]
        picked = (chosen or q.correct).upper()
        audio_id = f"quiz_{quiz_id}_{q_idx}_{picked}"
        if audio_id not in state["audio_clips"] and audio_id not in state["audio_tasks"]:
            verdict = "Correct." if picked == q.correct else f"Incorrect. The correct answer is {q.correct}."
            spoken = f"{verdict} {q.explanation}"
            _start_tts_background(audio_id, spoken)
        return {"audio_id": audio_id}

    @app.post("/api/v1/quiz/submit", dependencies=[Depends(require_token)])
    async def quiz_submit(req: QuizSubmitRequest, prof: ProfileConfig = Depends(resolve_profile)):
        progress, _ = await _get_context(prof)

        # Match the served QuizData (by quiz_id or latest profile quiz matching topic) so we can
        # infer correct_concepts + stems even when older ESP32 firmware only sends missed_concepts.
        matched_quiz: QuizData | None = None
        if req.quiz_id and req.quiz_id in state["quizzes"]:
            matched_quiz = state["quizzes"][req.quiz_id]
        else:
            for _qid, qdata in reversed(state["profile_quizzes"].get(prof.id, [])):
                if qdata.topic.strip().lower() == req.topic.strip().lower():
                    matched_quiz = qdata
                    break

        missed_items: list[tuple[str, str]] = []
        correct_items: list[tuple[str, str]] = []
        if matched_quiz is not None:
            matched_missed_flags = [False] * len(req.missed_concepts)
            for q in matched_quiz.questions:
                was_missed = False
                for idx, mc in enumerate(req.missed_concepts):
                    if concepts_match(q.concept, mc):
                        was_missed = True
                        matched_missed_flags[idx] = True
                if was_missed:
                    missed_items.append((q.concept, q.stem))
                else:
                    correct_items.append((q.concept, q.stem))
            for idx, mc in enumerate(req.missed_concepts):
                if not matched_missed_flags[idx] and mc.strip():
                    missed_items.append((mc.strip(), ""))
        else:
            missed_items = [(mc.strip(), "") for mc in req.missed_concepts if mc.strip()]
            correct_items = [(cc.strip(), "") for cc in req.correct_concepts if cc.strip()]

        srs_store = _srs_for(prof)
        srs_store.record_quiz_outcome(
            missed=missed_items,
            correct=correct_items,
            external_weak_spots=progress.weak_spots_to_drill,
        )

        updated = progress.model_copy(
            update={
                "quiz_history": [*progress.quiz_history, QuizHistoryItem(topic=req.topic, score=req.score)],
                "weak_spots_to_drill": [*progress.weak_spots_to_drill, *req.missed_concepts],
            }
        )
        merged, synced = await _github_for(prof).push_progress(updated)
        pstore = prefetch_mgr.store_for(prof.id)
        pstore.mark_quizzes_stale()
        if req.missed_concepts:
            pstore.mark_lessons_stale(merged.next_day + 1)
        prefetch_mgr.schedule_profile_refresh(prof.id, reason="quiz_submit")
        return {
            "ok": True,
            "synced_github": synced,
            "weak_spots_count": len(merged.weak_spots_to_drill),
            "srs": srs_store.summary(external_weak_spots=merged.weak_spots_to_drill),
        }

    @app.get("/api/v1/missions", dependencies=[Depends(require_token)])
    async def list_missions(prof: ProfileConfig = Depends(resolve_profile)):
        progress, _ = await _get_context(prof)
        wx = await weather_svc.get_weather()
        mstore = _missions_for(prof)
        mstate = mstore.load()
        rec_id = recommend_mission_id(progress, wx=wx)
        rwy = _resolve_mission_rwy(wx, mstate.rwy_override)
        circuit_dir = "LH" if rwy == "05" else "RH"
        items: list[MissionCatalogItem] = []
        for brief in list_mission_briefs(rwy, wx=wx):
            last_ev, attempts = mstore.latest_for_mission(brief.id)
            items.append(
                MissionCatalogItem(
                    mission=brief,
                    is_armed=(mstate.armed_mission_id == brief.id),
                    is_recommended=(rec_id == brief.id),
                    last_verdict=(last_ev.verdict if last_ev else None),
                    last_score=(last_ev.score if last_ev else None),
                    attempt_count=attempts,
                )
            )
        return {
            "profile_id": prof.id,
            "active_rwy": rwy,
            "circuit_dir": circuit_dir,
            "recommended_mission_id": rec_id,
            "armed_mission_id": mstate.armed_mission_id,
            "rwy_override": mstate.rwy_override,
            "missions": [i.model_dump() for i in items],
        }

    @app.get("/api/v1/missions/active", dependencies=[Depends(require_token)])
    async def get_active_mission(prof: ProfileConfig = Depends(resolve_profile)):
        progress, _ = await _get_context(prof)
        wx = await weather_svc.get_weather()
        mission, _mstate, _rec_id, is_manual = _resolve_active_mission(prof, progress, wx)
        last_eval, _ = _missions_for(prof).latest_for_mission(mission.id)
        return {
            "profile_id": prof.id,
            "active_rwy": mission.rwy,
            "circuit_dir": mission.circuit_dir,
            "selection_mode": ("manual" if is_manual else "auto"),
            "mission": mission.model_dump(),
            "last_evaluation": (last_eval.model_dump() if last_eval else None),
        }

    @app.post("/api/v1/missions/select", dependencies=[Depends(require_token)])
    async def select_mission(req: MissionSelectRequest, prof: ProfileConfig = Depends(resolve_profile)):
        mstore = _missions_for(prof)
        req_id = req.mission_id.strip()
        if req_id.lower() == "auto":
            mstore.set_armed(None, rwy_override=req.rwy_override)
        else:
            if req_id not in MISSION_IDS:
                raise HTTPException(status_code=404, detail=f"Unknown mission_id: {req.mission_id}")
            mstore.set_armed(req_id, rwy_override=req.rwy_override)
        progress, _ = await _get_context(prof)
        wx = await weather_svc.get_weather()
        mission, mstate, _rec_id, is_manual = _resolve_active_mission(prof, progress, wx)
        return {
            "ok": True,
            "profile_id": prof.id,
            "selection_mode": ("manual" if is_manual else "auto"),
            "armed_mission_id": mstate.armed_mission_id,
            "rwy_override": mstate.rwy_override,
            "mission": mission.model_dump(),
        }

    @app.post("/api/v1/flights/debrief", dependencies=[Depends(require_token)])
    async def ingest_flight_debrief(
        debrief: MsfsFlightDebrief,
        merge_weak_spots: bool = Query(default=True),
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        store = _msfs_for(prof)
        saved = store.save(debrief)

        mstore = _missions_for(prof)
        mstate = mstore.load()
        mission_eval: MissionEvaluation | None = None
        raw_weak_spots = list(saved.detected_weak_spots)
        if mstate.armed_mission_id and mstate.armed_mission_id in MISSION_IDS:
            wx = await weather_svc.get_weather()
            rwy = _resolve_mission_rwy(wx, mstate.rwy_override, rwy_hint=saved.ehle.inferred_rwy)
            brief = build_mission_brief(mstate.armed_mission_id, rwy, wx=wx)
            mission_eval = evaluate_mission(saved, brief)
            valid_session_ids = {s.session_id for s in store.list_summaries(limit=50)}
            mstore.save_evaluation(saved.session_id, mission_eval, valid_session_ids=valid_session_ids)
            raw_weak_spots.extend(mission_eval.failed_weak_spots)

        weak_spots_added = 0
        synced_github = False
        if merge_weak_spots:
            normalized = _normalize_weak_spots(raw_weak_spots)
            if normalized:
                progress, _ = await _get_context(prof)
                existing_keys = {" ".join(s.split()).lower() for s in progress.weak_spots_to_drill if s.strip()}
                new_spots = [spot for spot in normalized if spot.lower() not in existing_keys]
                weak_spots_added = len(new_spots)
                if new_spots:
                    updated = progress.model_copy(
                        update={"weak_spots_to_drill": [*progress.weak_spots_to_drill, *new_spots]}
                    )
                    _, synced_github = await _github_for(prof).push_progress(updated)
                    pstore = prefetch_mgr.store_for(prof.id)
                    pstore.mark_quizzes_stale()
                    pstore.mark_lessons_stale(updated.next_day + 1)
                    prefetch_mgr.schedule_profile_refresh(prof.id, reason="msfs_debrief")

        response: dict = {
            "ok": True,
            "session_id": saved.session_id,
            "profile_id": prof.id,
            "overall_score": saved.overall_score,
            "weak_spots_added": weak_spots_added,
            "synced_github": synced_github,
            "total_flights": store.count(),
        }
        if mission_eval is not None:
            response["mission_evaluation"] = {
                "mission_id": mission_eval.mission_id,
                "mission_title": mission_eval.mission_title,
                "verdict": mission_eval.verdict,
                "score": mission_eval.score,
                "passed_checks": sum(1 for c in mission_eval.checks if c.status == "pass"),
                "total_checks": len(mission_eval.checks),
            }
        return response

    @app.get("/api/v1/flights", dependencies=[Depends(require_token)])
    async def list_flights(
        limit: int = Query(default=20, ge=1, le=50),
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        summaries = _msfs_for(prof).list_summaries(limit=limit)
        evals = _missions_for(prof).load().evaluations
        enriched = []
        for s in summaries:
            ev = evals.get(s.session_id)
            if ev is not None:
                s = s.model_copy(
                    update={
                        "mission_id": ev.mission_id,
                        "mission_verdict": ev.verdict,
                        "mission_score": ev.score,
                    }
                )
            enriched.append(s)
        return {
            "profile_id": prof.id,
            "flights": [s.model_dump() for s in enriched],
        }

    @app.get("/api/v1/flights/latest", dependencies=[Depends(require_token)])
    async def get_latest_flight(prof: ProfileConfig = Depends(resolve_profile)):
        latest = _msfs_for(prof).get_latest()
        if latest is None:
            raise HTTPException(status_code=404, detail="No MSFS flights recorded for this profile")
        return latest

    @app.get("/api/v1/flights/{session_id}", dependencies=[Depends(require_token)])
    async def get_flight_by_id(session_id: str, prof: ProfileConfig = Depends(resolve_profile)):
        try:
            flight = _msfs_for(prof).get_by_id(session_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if flight is None:
            raise HTTPException(status_code=404, detail=f"Flight not found: {session_id}")
        return flight

    @app.post("/api/v1/flights/{session_id}/evaluate", dependencies=[Depends(require_token)])
    async def evaluate_flight_mission(
        session_id: str,
        mission_id: str | None = Query(default=None),
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        store = _msfs_for(prof)
        try:
            flight = store.get_by_id(session_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if flight is None:
            raise HTTPException(status_code=404, detail=f"Flight not found: {session_id}")

        mstore = _missions_for(prof)
        mstate = mstore.load()
        wx = await weather_svc.get_weather()
        if mission_id is not None:
            target_mission_id = mission_id.strip()
            if target_mission_id not in MISSION_IDS:
                raise HTTPException(status_code=404, detail=f"Unknown mission_id: {mission_id}")
        elif mstate.armed_mission_id and mstate.armed_mission_id in MISSION_IDS:
            target_mission_id = mstate.armed_mission_id
        else:
            progress, _ = await _get_context(prof)
            target_mission_id = recommend_mission_id(progress, wx=wx)
        rwy = _resolve_mission_rwy(wx, mstate.rwy_override, rwy_hint=flight.ehle.inferred_rwy)
        brief = build_mission_brief(target_mission_id, rwy, wx=wx)
        ev = evaluate_mission(flight, brief)
        valid_session_ids = {s.session_id for s in store.list_summaries(limit=50)}
        mstore.save_evaluation(flight.session_id, ev, valid_session_ids=valid_session_ids)
        return ev

    @app.get("/api/v1/flights/{session_id}/evaluation", dependencies=[Depends(require_token)])
    async def get_flight_evaluation(session_id: str, prof: ProfileConfig = Depends(resolve_profile)):
        if not SESSION_ID_RE.fullmatch(session_id):
            raise HTTPException(status_code=400, detail=f"Invalid session_id: {session_id!r}")
        ev = _missions_for(prof).get_evaluation(session_id)
        if ev is None:
            raise HTTPException(status_code=404, detail=f"Mission evaluation not found: {session_id}")
        return ev

    def _wav_duration_seconds(data: bytes) -> float | None:
        if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            return None
        byte_rate = struct.unpack_from("<I", data, 28)[0]
        data_size = struct.unpack_from("<I", data, 40)[0]
        if byte_rate == 0:
            return None
        return min(data_size, len(data) - 44) / byte_rate

    @app.post("/api/v1/voice/ptt", dependencies=[Depends(require_token)])
    async def voice_ptt(
        request: Request,
        mode: str = Query(default="coach"),
        flight_index: int | None = Query(default=None, ge=0),
        session_id: str | None = Query(default=None),
        drill_id: str | None = Query(default=None),
        freq: str | None = Query(default=None),
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        wav_bytes = await request.body()
        if mode != "debrief":
            duration_s = _wav_duration_seconds(wav_bytes)
            if duration_s is not None and duration_s < 2.0:
                raise HTTPException(
                    status_code=400,
                    detail=f"PTT audio too short ({duration_s:.1f}s < 2.0s minimum)",
                )
        progress, instructions = await _get_context(prof)
        store = _msfs_for(prof)
        if session_id:
            try:
                selected_flight = store.get_by_id(session_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if selected_flight is None:
                raise HTTPException(status_code=404, detail=f"Flight not found: {session_id}")
        elif flight_index is not None:
            flights = store.list_debriefs(limit=50)
            selected_flight = flights[min(flight_index, len(flights) - 1)] if flights else None
        else:
            selected_flight = store.get_latest()

        wx = await weather_svc.get_weather()
        mission_eval = (
            _missions_for(prof).get_evaluation(selected_flight.session_id) if selected_flight else None
        )
        rt_drill = get_rt_drill(drill_id, wx) if (mode == "rt_drill" and drill_id) else None
        tuned_freq = get_ehle_frequency(freq) if freq else (
            get_ehle_frequency(rt_drill.default_freq_id) if rt_drill is not None else None
        )
        reply_text, pages = await gemini.answer_voice_ptt(
            wav_bytes,
            mode,
            progress,
            instructions,
            latest_flight=selected_flight,
            mission_eval=mission_eval,
            weather=wx,
            rt_drill=rt_drill,
            tuned_freq=tuned_freq,
        )
        reply_id = uuid.uuid4().hex[:10]
        audio_id = uuid.uuid4().hex[:10]
        _start_tts_background(audio_id, reply_text)
        reply_title = (
            f"EHLE RT • {tuned_freq.short} {tuned_freq.mhz}"
            if (mode == "rt_drill" and tuned_freq is not None)
            else (
                "EHLE RT DRILL"
                if mode == "rt_drill"
                else ("MSFS DEBRIEF" if mode == "debrief" else "COACH REPLY")
            )
        )
        state["ptt_replies"][reply_id] = {
            "title": reply_title,
            "pages": pages,
            "audio_id": audio_id,
            "mode": mode,
            "drill_complete": False,
        }
        if mode == "rt_drill" and rt_drill is not None:
            rt_key = (prof.id, rt_drill.id)
            state["rt_turns"].setdefault(rt_key, []).append(("(voice transmission)", reply_text))
            state["rt_turns"][rt_key] = state["rt_turns"][rt_key][-8:]
        return {
            "reply_id": reply_id,
            "pages": len(pages),
            "transcript_summary": reply_text[:180],
            "audio_id": audio_id,
        }

    @app.websocket("/api/v1/voice/live")
    async def voice_live_ws(
        ws: WebSocket,
        mode: str = Query(default="rt_drill"),
        drill_id: str | None = Query(default=None),
        freq: str | None = Query(default=None),
        profile: str | None = Query(default=None),
        token: str | None = Query(default=None),
    ):
        auth_header = ws.headers.get("authorization") or ""
        header_ok = bool(auth_header) and hmac.compare_digest(auth_header, expected_auth)
        query_ok = bool(token) and hmac.compare_digest(token, cfg.device_token)
        if not (header_ok or query_ok):
            await ws.close(code=1008, reason="Invalid or missing bearer token")
            return

        requested_prof = profile or ws.headers.get("x-profile-id")
        try:
            prof = profile_store.get_profile(requested_prof)
        except KeyError:
            await ws.close(code=1008, reason="Unknown profile")
            return

        await ws.accept()
        progress, _ = await _get_context(prof)
        wx = await weather_svc.get_weather()
        rt_drill = get_rt_drill(drill_id, wx) if (mode == "rt_drill" and drill_id) else None
        tuned_freq = get_ehle_frequency(freq) if freq else (
            get_ehle_frequency(rt_drill.default_freq_id) if rt_drill is not None else None
        )

        def _store_live_reply(
            reply_id: str,
            title: str,
            pages: list[str],
            pcm16: bytes,
            drill_complete: bool = False,
        ) -> None:
            audio_id = f"live_{reply_id}"
            if pcm16:
                state["audio_clips"][audio_id] = pcm16
            state["ptt_replies"][reply_id] = {
                "title": title,
                "pages": pages,
                "audio_id": audio_id if pcm16 else "",
                "mode": mode,
                "drill_complete": drill_complete,
            }
            if mode == "rt_drill" and drill_complete and rt_drill is not None:
                joined = "\n".join(pages)
                if "NO CALL RECORDED" not in joined.upper() and "NO TRANSMISSION CAPTURED" not in joined.upper():
                    verdict, score = parse_rt_grade_result(joined)
                    _rt_progress_for(prof).record_result(rt_drill.id, rt_drill.stage_num, verdict, score)

        rt_key = (prof.id, rt_drill.id if rt_drill is not None else "general")

        def _on_live_turn(student_txt: str, atc_txt: str) -> None:
            if mode == "rt_drill":
                state["rt_turns"].setdefault(rt_key, []).append((student_txt, atc_txt))
                state["rt_turns"][rt_key] = state["rt_turns"][rt_key][-8:]

        async def _grade_live_drill(
            session_turns: list[tuple[str, str]],
            active_freq,
        ) -> tuple[str, list[str], bytes]:
            stage = rt_drill or list_rt_drills(wx)[0]
            turns_to_grade = session_turns or list(state["rt_turns"].get(rt_key, []))
            grade_text, pages = await gemini.grade_rt_drill(
                stage,
                wx,
                turns_to_grade,
                tuned_freq=active_freq or tuned_freq,
            )
            pcm16 = await gemini.synthesize_pcm16(grade_text)
            state["rt_turns"].pop(rt_key, None)
            return grade_text, pages, pcm16

        ws_connect_override = getattr(app.state, "live_ws_connect", None)
        await run_live_voice_session(
            ws,
            api_key=cfg.gemini_api_key,
            model=cfg.gemini_live_model,
            voice=cfg.gemini_live_voice,
            allow_mock=cfg.allow_mock_ai,
            mode=mode,
            weather=wx,
            progress=progress,
            rt_drill=rt_drill,
            tuned_freq=tuned_freq,
            store_reply=_store_live_reply,
            ws_connect=ws_connect_override,
            on_turn=_on_live_turn,
            grade_fn=_grade_live_drill if mode == "rt_drill" else None,
        )

    @app.get("/api/v1/rt_drills", dependencies=[Depends(require_token)])
    async def get_rt_drills(prof: ProfileConfig = Depends(resolve_profile)):
        wx = await weather_svc.get_weather()
        drills = list_rt_drills(wx)
        rt_store = _rt_progress_for(prof)
        rt_state = rt_store.load()
        return {
            "active_rwy": wx.active_rwy,
            "qnh_hpa": wx.qnh_hpa,
            "rt_progress": rt_store.summary(),
            "frequencies": [
                {"id": f.id, "short": f.short, "mhz": f.mhz, "station": f.station, "rx_only": f.rx_only}
                for f in EHLE_FREQUENCIES
            ],
            "drills": [
                {
                    "id": d.id,
                    "stage_num": d.stage_num,
                    "level_badge": d.level_badge,
                    "title": d.title,
                    "frequency_label": d.frequency_label,
                    "default_freq_id": d.default_freq_id,
                    "situation": d.situation,
                    "task": d.task,
                    "checklist": list(d.checklist),
                    "example_call": d.example_call,
                    "progress": rt_state.stages[d.id].model_dump() if d.id in rt_state.stages else None,
                }
                for d in drills
            ],
        }

    @app.post("/api/v1/rt_drills/{stage_idx}/example_audio", dependencies=[Depends(require_token)])
    async def rt_drill_example_audio(stage_idx: int):
        wx = await weather_svc.get_weather()
        drills = list_rt_drills(wx)
        idx = max(0, min(stage_idx, len(drills) - 1))
        stage = drills[idx]
        audio_id = f"rt_ex_{stage.id}_{wx.active_rwy}_{wx.qnh_hpa}_{wx.atis_letter}"
        if audio_id not in state["audio_clips"] and not audio_cache.has(audio_id) and audio_id not in state["audio_tasks"]:
            _start_tts_background(audio_id, stage.example_call, persist=True)
        return {"audio_id": audio_id, "drill_id": stage.id, "example_call": stage.example_call}

    @app.post("/api/v1/rt_drills/{stage_idx}/grade", dependencies=[Depends(require_token)])
    async def rt_drill_grade(
        stage_idx: int,
        freq: str | None = Query(default=None),
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        wx = await weather_svc.get_weather()
        drills = list_rt_drills(wx)
        idx = max(0, min(stage_idx, len(drills) - 1))
        stage = drills[idx]
        tuned_freq = get_ehle_frequency(freq) if freq else get_ehle_frequency(stage.default_freq_id)
        rt_key = (prof.id, stage.id)
        turns = list(state["rt_turns"].get(rt_key, []))
        grade_text, pages = await gemini.grade_rt_drill(stage, wx, turns, tuned_freq=tuned_freq)
        state["rt_turns"].pop(rt_key, None)

        recorded = None
        if turns:
            verdict, score = parse_rt_grade_result(grade_text)
            recorded = _rt_progress_for(prof).record_result(stage.id, stage.stage_num, verdict, score)

        reply_id = uuid.uuid4().hex[:10]
        audio_id = uuid.uuid4().hex[:10]
        _start_tts_background(audio_id, grade_text)
        state["ptt_replies"][reply_id] = {
            "title": f"RT GRADE • STAGE {stage.stage_num}",
            "pages": pages,
            "audio_id": audio_id,
            "mode": "rt_drill",
            "drill_complete": True,
        }
        return {
            "reply_id": reply_id,
            "pages": len(pages),
            "audio_id": audio_id,
            "drill_id": stage.id,
            "drill_complete": True,
            "verdict": recorded.verdict if recorded else None,
            "score": recorded.last_score if recorded else None,
            "summary": grade_text[:180],
        }

    @app.get("/api/v1/progress", dependencies=[Depends(require_token)])
    async def get_progress(
        force_refresh: bool = False,
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        progress, _ = await _get_context(prof, force_github=force_refresh)
        summaries = _msfs_for(prof).list_summaries(limit=50)
        mstate = _missions_for(prof).load()
        passed_missions = len(
            {ev.mission_id for ev in mstate.evaluations.values() if ev.verdict == "PASS"}
        )
        rt_sum = _rt_progress_for(prof).summary()
        scores = [s.overall_score for s in summaries]
        return {
            "profile_id": prof.id,
            "progress": progress.model_dump(),
            "completed_count": len(progress.completed_days),
            "total_days": 37,
            "rt_progress": rt_sum,
            "msfs_flight_count": len(summaries),
            "latest_msfs_score": scores[0] if scores else None,
            "best_msfs_score": max(scores) if scores else None,
            "passed_missions": passed_missions,
        }

    @app.get("/api/v1/ehle/atis", dependencies=[Depends(require_token)])
    async def ehle_atis(include_audio: bool = False, force_refresh: bool = False):
        wx = await weather_svc.get_weather(force_refresh=force_refresh)
        audio_id = ""
        if include_audio:
            audio_id = f"atis_{wx.observed_utc}"
            cached_pcm = None if force_refresh else (state["audio_clips"].get(audio_id) or audio_cache.get(audio_id))
            if cached_pcm is not None:
                state["audio_clips"][audio_id] = cached_pcm
            else:
                pcm = await gemini.synthesize_pcm16(wx.atis_script)
                state["audio_clips"][audio_id] = pcm
                audio_cache.put(audio_id, pcm)
        return {**wx.model_dump(), "audio_id": audio_id}

    @app.get("/api/v1/checklists", dependencies=[Depends(require_token)])
    async def list_checklists(prof: ProfileConfig = Depends(resolve_profile)):
        return {"checklists": _checklists_for(prof).list_with_state()}

    @app.post("/api/v1/checklists/{list_id}/toggle", dependencies=[Depends(require_token)])
    async def toggle_checklist_item(
        list_id: str,
        item: int = Query(ge=0),
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        try:
            return _checklists_for(prof).toggle_item(list_id, item)
        except (KeyError, IndexError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/checklists/{list_id}/reset", dependencies=[Depends(require_token)])
    async def reset_checklist(list_id: str, prof: ProfileConfig = Depends(resolve_profile)):
        try:
            return _checklists_for(prof).reset_list(list_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/audio/{audio_id}", dependencies=[Depends(require_token)])
    async def get_audio(audio_id: str):
        task = state["audio_tasks"].get(audio_id)
        if task is not None:
            await task
        pcm = state["audio_clips"].get(audio_id)
        if pcm is None:
            pcm = audio_cache.get(audio_id)
            if pcm is not None:
                state["audio_clips"][audio_id] = pcm
        if pcm is None:
            raise HTTPException(status_code=404, detail="Audio clip not found")
        return Response(content=pcm, media_type="application/octet-stream")

    @app.get("/api/v1/tts/pcm", dependencies=[Depends(require_token)])
    async def get_tts_pcm(text: str = Query(min_length=1, max_length=320)):
        """Synthesize (or serve disk-cached) 16 kHz 16-bit mono PCM for short spoken cues (e.g. MSFS Live Coach)."""
        norm = " ".join(text.split()).strip()
        if not norm:
            raise HTTPException(status_code=400, detail="Text must not be empty")
        audio_id = coach_tts_cache_key(norm)
        pcm = state["audio_clips"].get(audio_id) or audio_cache.get(audio_id)
        cache_hit = pcm is not None
        if pcm is None:
            pcm = await gemini.synthesize_pcm16(norm)
            if pcm:
                audio_cache.put(audio_id, pcm)
        if pcm:
            state["audio_clips"][audio_id] = pcm
        return Response(
            content=pcm or b"",
            media_type="application/octet-stream",
            headers={
                "X-Audio-Id": audio_id,
                "X-Cache": "HIT" if cache_hit else "MISS",
            },
        )

    @app.post("/api/v1/tts/warm_coach", dependencies=[Depends(require_token)])
    async def warm_coach_tts():
        """Trigger background pre-warming of core MSFS Live Coach spoken callouts."""
        existing = state.get("coach_warm_task")
        if existing is None or existing.done():
            state["coach_warm_task"] = asyncio.create_task(prefetch_mgr.warm_coach_audio())
            started = True
        else:
            started = False
        return {"ok": True, "started": started}

    async def _render_screen_image(
        screen_id: str,
        orientation: Orientation,
        page: int,
        quiz_id: str,
        chosen: str,
        reply_id: str,
        battery: int,
        online: bool,
        prof: ProfileConfig,
        wifi_ssid: str = "",
        bridge_url: str = "",
        sound: bool = True,
        cursor: int | None = None,
        list_id: str = "preflight",
        volume: int = 70,
        msfs_url: str = "",
        force_refresh: bool = False,
    ):
        progress, instructions = await _get_context(prof, force_github=force_refresh)
        wx = await weather_svc.get_weather()

        if screen_id == "home":
            rt_sum = _rt_progress_for(prof).summary()
            return (
                renderer.render_home(
                    progress,
                    wx,
                    orientation,
                    online=online,
                    battery_pct=battery,
                    profile_label=prof.id,
                    cursor=cursor,
                    rt_passed_count=rt_sum["passed_count"],
                ),
                orientation,
                "1bit",
                1,
                "",
            )
        if screen_id == "comms":
            rt_sum = _rt_progress_for(prof).summary()
            return (
                renderer.render_comms_hub(
                    wx,
                    orientation=orientation,
                    cursor=cursor,
                    rt_passed_count=rt_sum["passed_count"],
                ),
                orientation,
                "1bit",
                1,
                "",
            )
        if screen_id == "sim_practice":
            summaries = _msfs_for(prof).list_summaries(limit=50)
            mstate = _missions_for(prof).load()
            armed_title = ""
            if mstate.armed_mission_id and mstate.armed_mission_id in MISSION_IDS:
                rwy = _resolve_mission_rwy(wx, mstate.rwy_override)
                armed_title = build_mission_brief(mstate.armed_mission_id, rwy, wx=wx).title
            return (
                renderer.render_sim_practice_hub(
                    flight_count=len(summaries),
                    latest_score=(summaries[0].overall_score if summaries else None),
                    armed_mission_title=armed_title,
                    msfs_url=msfs_url,
                    orientation=orientation,
                    cursor=cursor,
                ),
                orientation,
                "1bit",
                1,
                "",
            )
        if screen_id == "kneepad":
            return renderer.render_kneepad_hub(progress, orientation=orientation, cursor=cursor), orientation, "1bit", 1, ""
        if screen_id == "settings":
            man = _packer_for(prof).get_manifest()
            off_txt = f"v{man.version[:8]} ({len(man.assets)} files)" if man else "Not synced (press S3)"
            return (
                renderer.render_settings(
                    active_profile=prof,
                    profiles=profile_store.list_profiles(),
                    bridge_url=bridge_url,
                    wifi_ssid=wifi_ssid,
                    sound_enabled=sound,
                    offline_status=off_txt,
                    orientation=orientation,
                    cursor=cursor,
                    volume_pct=volume,
                    msfs_url=msfs_url,
                ),
                orientation,
                "1bit",
                1,
                "",
            )
        if screen_id == "lesson":
            lesson: LessonData | None = state["lessons"].get(prof.id)
            if lesson is None or lesson.day != progress.next_day:
                pstore = prefetch_mgr.store_for(prof.id)
                lesson = pstore.get_lesson(progress.next_day)
                if lesson is None:
                    latest_flight = _msfs_for(prof).get_latest()
                    mission_eval = (
                        _missions_for(prof).get_evaluation(latest_flight.session_id) if latest_flight else None
                    )
                    lesson = await gemini.generate_lesson(
                        progress, instructions, latest_flight=latest_flight, mission_eval=mission_eval, weather=wx
                    )
                    pstore.save_lesson(lesson, stale=False)
                state["lessons"][prof.id] = lesson
            return renderer.render_lesson_page(lesson, page, orientation), orientation, "1bit", len(lesson.pages), ""
        if screen_id == "quiz_q":
            quiz: QuizData | None = state["quizzes"].get(quiz_id)
            if not quiz:
                raise HTTPException(status_code=404, detail="Quiz not found")
            q_idx = max(0, min(page, len(quiz.questions) - 1))
            return (
                renderer.render_quiz_question(
                    quiz,
                    q_idx,
                    orientation,
                    selected_opt=(chosen.upper() or (["A", "B", "C", "D"][cursor] if cursor in (0, 1, 2, 3) else None)),
                ),
                orientation,
                "1bit",
                len(quiz.questions),
                "",
            )
        if screen_id == "quiz_e":
            quiz = state["quizzes"].get(quiz_id)
            if not quiz:
                raise HTTPException(status_code=404, detail="Quiz not found")
            q_idx = max(0, min(page, len(quiz.questions) - 1))
            return (
                renderer.render_quiz_explanation(quiz, q_idx, (chosen or "A").upper(), orientation, cursor=cursor),
                orientation,
                "1bit",
                len(quiz.questions),
                "",
            )
        if screen_id == "ptt":
            rep = state["ptt_replies"].get(reply_id)
            if not rep:
                raise HTTPException(status_code=404, detail="PTT reply not found")
            pages = rep["pages"]
            idx = max(0, min(page, len(pages) - 1))
            return (
                renderer.render_ptt_reply(
                    rep["title"],
                    pages[idx],
                    idx,
                    len(pages),
                    orientation,
                    is_rt=(rep.get("mode") == "rt_drill" or "RT" in rep.get("title", "")),
                    drill_complete=bool(rep.get("drill_complete", False)),
                ),
                orientation,
                "1bit",
                len(pages),
                rep["audio_id"],
            )
        if screen_id == "rt_drill":
            drills = list_rt_drills(wx)
            idx = max(0, min(page, len(drills) - 1))
            rt_stage_prog = _rt_progress_for(prof).load().stages.get(drills[idx].id)
            return (
                renderer.render_rt_drill(
                    drills[idx],
                    idx,
                    len(drills),
                    orientation=orientation,
                    cursor=cursor,
                    stage_progress=rt_stage_prog,
                ),
                orientation,
                "1bit",
                len(drills),
                "",
            )
        if screen_id == "ehle_atis":
            return renderer.render_ehle_atis(wx, orientation, cursor=cursor), orientation, "1bit", 1, ""
        if screen_id == "ehle_circuit":
            return renderer.render_ehle_circuit_diagram(wx, orientation, cursor=cursor), orientation, "4gray", 1, ""
        if screen_id == "cabri_limits":
            return renderer.render_cabri_limits(orientation, cursor=cursor), orientation, "1bit", 1, ""
        if screen_id == "cabri_flows":
            return renderer.render_cabri_flows(orientation, cursor=cursor), orientation, "1bit", 1, ""
        if screen_id == "weak_spots":
            return renderer.render_weak_spots(progress, orientation, cursor=cursor), orientation, "1bit", 1, ""
        if screen_id == "progress":
            summaries = _msfs_for(prof).list_summaries(limit=50)
            scores = [s.overall_score for s in summaries]
            mstate = _missions_for(prof).load()
            passed_missions = len(
                {ev.mission_id for ev in mstate.evaluations.values() if ev.verdict == "PASS"}
            )
            rt_state = _rt_progress_for(prof).load()
            rt_drills = list_rt_drills(wx)
            return (
                renderer.render_progress(
                    progress,
                    profile_label=prof.id,
                    page_idx=page,
                    orientation=orientation,
                    flight_count=len(summaries),
                    latest_msfs_score=(scores[0] if scores else None),
                    best_msfs_score=(max(scores) if scores else None),
                    passed_missions=passed_missions,
                    sync_label=("GitHub" if prof.sync_github else "Local"),
                    rt_state=rt_state,
                    rt_drills=rt_drills,
                ),
                orientation,
                "1bit",
                2,
                "",
            )
        if screen_id == "mission":
            mstore = _missions_for(prof)
            mstate = mstore.load()
            rec_id = recommend_mission_id(progress, wx=wx)
            rwy = _resolve_mission_rwy(wx, mstate.rwy_override)
            briefs = list_mission_briefs(rwy, wx=wx)
            total_missions = len(briefs)
            idx = max(0, min(page, total_missions - 1))
            brief = briefs[idx]
            last_eval, _ = mstore.latest_for_mission(brief.id)
            return (
                renderer.render_mission_brief(
                    brief,
                    index=idx,
                    total=total_missions,
                    wx=wx,
                    is_armed=(mstate.armed_mission_id == brief.id),
                    is_recommended=(rec_id == brief.id),
                    last_eval=last_eval,
                    orientation=orientation,
                    cursor=cursor,
                ),
                orientation,
                "4gray",
                total_missions,
                "",
            )
        if screen_id == "msfs_debrief":
            flights = _msfs_for(prof).list_debriefs(limit=50)
            total_flights = len(flights)
            if total_flights == 0:
                debrief = None
                idx = 0
                ev = None
                waypoints = None
            else:
                idx = max(0, min(page, total_flights - 1))
                debrief = flights[idx]
                ev = _missions_for(prof).get_evaluation(debrief.session_id)
                if ev is not None:
                    try:
                        waypoints = build_mission_brief(ev.mission_id, ev.rwy).waypoints
                    except KeyError:
                        waypoints = None
                else:
                    waypoints = None
            return (
                renderer.render_msfs_debrief(
                    debrief,
                    index=idx,
                    total=total_flights,
                    orientation=orientation,
                    cursor=cursor,
                    evaluation=ev,
                    mission_waypoints=waypoints,
                ),
                orientation,
                "4gray",
                max(1, total_flights),
                "",
            )
        if screen_id == "checklist":
            try:
                cl = get_checklist(list_id or CABRI_CHECKLISTS[0].id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            checked = set(_checklists_for(prof).get_checked(cl.id))
            return (
                renderer.render_checklist(cl, checked, cursor=(cursor or 0), orientation=orientation),
                orientation,
                "1bit",
                len(cl.items),
                "",
            )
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
        wifi_ssid: str = "",
        bridge_url: str = "",
        sound: bool = True,
        cursor: int | None = None,
        list_id: str = "preflight",
        volume: int = Query(default=70, ge=0, le=100),
        msfs_url: str = "",
        force_refresh: bool = False,
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        img, actual_orient, fmt, total_pages, audio_id = await _render_screen_image(
            screen_id,
            orientation,
            page,
            quiz_id,
            chosen,
            reply_id,
            battery,
            online,
            prof,
            wifi_ssid=wifi_ssid,
            bridge_url=bridge_url,
            sound=sound,
            cursor=cursor,
            list_id=list_id,
            volume=volume,
            msfs_url=msfs_url,
            force_refresh=force_refresh,
        )
        return _frame_response(img, actual_orient, fmt, total_pages=total_pages, audio_id=audio_id)

    @app.get("/api/v1/offline/manifest", dependencies=[Depends(require_token)])
    async def offline_manifest(rebuild: bool = False, prof: ProfileConfig = Depends(resolve_profile)):
        packer = _packer_for(prof)
        man = None if rebuild else packer.get_manifest()
        if man is None:
            progress, instructions = await _get_context(prof, force_github=rebuild)
            wx = await weather_svc.get_weather()
            latest_flight = _msfs_for(prof).get_latest()
            mission_eval = (
                _missions_for(prof).get_evaluation(latest_flight.session_id) if latest_flight else None
            )
            lesson: LessonData | None = state["lessons"].get(prof.id)
            if lesson is None or lesson.day != progress.next_day:
                lesson = await gemini.generate_lesson(
                    progress, instructions, latest_flight=latest_flight, mission_eval=mission_eval, weather=wx
                )
                state["lessons"][prof.id] = lesson
            q1 = await gemini.generate_quiz(
                progress, instructions, count=10, latest_flight=latest_flight, mission_eval=mission_eval, weather=wx
            )
            q2 = await gemini.generate_quiz(
                progress, instructions, count=10, latest_flight=latest_flight, mission_eval=mission_eval, weather=wx
            )
            man = packer.build_bundle(progress, wx, lesson, [q1, q2])
        return man

    @app.get("/api/v1/offline/asset/{name}", dependencies=[Depends(require_token)])
    async def offline_asset(name: str, prof: ProfileConfig = Depends(resolve_profile)):
        try:
            data = _packer_for(prof).get_asset_bytes(name)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Offline asset not found")
        media = "application/json" if name.endswith(".json") else "application/octet-stream"
        return Response(content=data, media_type=media)

    @app.get("/debug/preview/{screen_id}", dependencies=[Depends(require_token)])
    async def debug_preview(
        screen_id: str,
        orientation: Orientation = "portrait",
        page: int = 0,
        prof: ProfileConfig = Depends(resolve_profile),
    ):
        img, _, _, _, _ = await _render_screen_image(
            screen_id, orientation, page, "", "", "", 95, True, prof
        )
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")

    @app.get("/emulator", response_class=HTMLResponse)
    async def emulator_page():
        page_html = (STATIC_DIR / "emulator.html").read_text(encoding="utf-8")
        return HTMLResponse(page_html)

    return app


app = create_app()
