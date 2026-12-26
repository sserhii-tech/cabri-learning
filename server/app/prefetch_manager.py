from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Awaitable, Callable

from app.ehle_weather import EhleWeatherService
from app.gemini_service import GeminiCoachService
from app.mission_store import MissionStore
from app.models import EhleWeather, ProfileConfig, ProgressLog
from app.msfs_store import MsfsFlightStore
from app.poh_focus import STUDY_FOCUS_DEFAULT, resolve_focus_version
from app.prefetch_store import PrefetchStore, StaticAudioCache, coach_tts_cache_key, compute_context_signature
from app.profiles import ProfileStore
from app.rt_drills import list_rt_drills
from app.srs_store import SrsStore

logger = logging.getLogger("cabri_bridge.prefetch")

# Core spoken callouts emitted by msfs-companion Live Coach (pre-warmed once onto Synology disk
# so ESP32 eyes-out hover/circuit voice coaching plays in <20 ms with zero TTS wait).
LIVE_COACH_CORE_PHRASES: tuple[str, ...] = (
    # Priority-1 Safety Warnings
    "Vortex ring state! Forward cyclic!",
    "Rotor RPM low, lower collective",
    "Rotor RPM high, raise collective",
    "High manifold pressure, ease collective",
    "Warning! North of runway, return to south side circuit",
    # Hover & 4-Axis Corrections
    "Hold steady",
    "Easy collective up, right pedal",
    "Easy collective down, left pedal",
    "Collective up, right pedal",
    "Collective down, left pedal",
    "Forward cyclic",
    "Aft cyclic",
    "Left cyclic",
    "Right cyclic",
    "Right pedal",
    "Left pedal",
    "Raise collective smoothly, right pedal and slight right cyclic",
    "Pick up to hover",
    "Pick up to four foot hover",
    "Establish four foot hover",
    "Stop drift before touchdown",
    "Check sink rate",
    "Lower collective smoothly to set down",
    "Hold hover stop",
    # Pedal Turns, Takeoff, Circuit, Approaches & Autorotation
    "Begin steady pedal turn",
    "Ease pedal, slow rotation",
    "Forward cyclic, accelerate through E T L",
    "Passing E T L, forward cyclic",
    "Climb at fifty knots",
    "Climb to five hundred feet",
    "Climb on profile",
    "Collective up for climb",
    "Ease collective slightly",
    "Forward cyclic, target fifty knots",
    "Aft cyclic, target fifty knots",
    "Adjust cyclic for fifty knots",
    "Hold five hundred feet",
    "Adjust altitude to five hundred feet",
    "Adjust speed to seventy knots",
    "Downwind on profile",
    "On profile",
    "Final approach",
    "On approach glide",
    "Aft cyclic, slow down",
    "Forward cyclic, speed up",
    "Aft cyclic, slow approach",
    "Forward cyclic for airspeed",
    "Aft cyclic, decelerate to hover",
    "Aft cyclic, decelerate to hover stop",
    "Lower collective for glide",
    "Arrest sink rate with collective",
    "Approach for touch and go",
    "Final approach, full stop",
    "Enter autorotation, collective down, left pedal, split needles",
    "Autorotation glide on profile",
    "Forward cyclic for glide speed",
    "Aft cyclic, hold sixty to eighty knots",
    "Flare! Aft cyclic!",
    "Level skids and cushion with collective",
)


class PrefetchManager:
    """Coalesced async background worker that pre-generates lessons, adaptive quiz queues, and static audio."""

    def __init__(
        self,
        *,
        profile_store: ProfileStore,
        weather_svc: EhleWeatherService,
        gemini: GeminiCoachService,
        audio_cache: StaticAudioCache,
        get_context: Callable[[ProfileConfig], Awaitable[tuple[ProgressLog, str]]],
        enabled: bool = True,
        lesson_count: int = 3,
        quiz_count: int = 5,
        quiz_questions: int = 10,
        morning_hour: int = 6,
        prefetch_rt_audio: bool = True,
        study_focus_mode: str = STUDY_FOCUS_DEFAULT,
    ):
        self.profile_store = profile_store
        self.weather_svc = weather_svc
        self.gemini = gemini
        self.audio_cache = audio_cache
        self.get_context = get_context
        self.enabled = enabled
        self.lesson_count = max(1, lesson_count)
        self.quiz_count = max(1, quiz_count)
        self.quiz_questions = max(1, quiz_questions)
        self.morning_hour = max(0, min(23, morning_hour))
        self.prefetch_rt_audio = prefetch_rt_audio
        self.study_focus_mode = study_focus_mode

        self._profile_tasks: dict[str, asyncio.Task] = {}
        self._rerun_requested: set[str] = set()
        self._include_audio_requested: set[str] = set()
        self._scheduler_task: asyncio.Task | None = None
        self._audio_lock = asyncio.Lock()
        self._last_morning_date: str | None = None
        self._running = False

    def store_for(self, profile_id: str) -> PrefetchStore:
        return PrefetchStore(self.profile_store.profile_dir(profile_id))

    def start_background_scheduler(self) -> None:
        """Start startup warm-up + daily morning refresh loop (called from FastAPI lifespan)."""
        self._running = True
        if not self.enabled:
            return
        if self._scheduler_task is None or self._scheduler_task.done():
            self._scheduler_task = asyncio.create_task(self._scheduler_loop())

    async def stop(self) -> None:
        """Cancel all background prefetch tasks cleanly on shutdown."""
        self._running = False
        tasks: list[asyncio.Task] = []
        if self._scheduler_task is not None and not self._scheduler_task.done():
            self._scheduler_task.cancel()
            tasks.append(self._scheduler_task)
        for task in list(self._profile_tasks.values()):
            if not task.done():
                task.cancel()
                tasks.append(task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._profile_tasks.clear()
        self._rerun_requested.clear()
        self._include_audio_requested.clear()
        self._scheduler_task = None

    def schedule_profile_refresh(
        self,
        profile_id: str,
        *,
        reason: str = "event",
        include_audio: bool = False,
        force: bool = False,
    ) -> bool:
        """Schedule a coalesced background refill for a profile. Returns True if scheduled."""
        if not self.enabled and not force:
            return False
        if not self._running and not force:
            return False

        pid = profile_id.strip().lower()
        if include_audio:
            self._include_audio_requested.add(pid)

        existing = self._profile_tasks.get(pid)
        if existing is not None and not existing.done():
            self._rerun_requested.add(pid)
            return True

        logger.info("Scheduling prefetch refresh for profile=%s reason=%s", pid, reason)
        self._profile_tasks[pid] = asyncio.create_task(self._run_profile_loop(pid))
        return True

    async def _run_profile_loop(self, profile_id: str) -> None:
        try:
            while True:
                self._rerun_requested.discard(profile_id)
                include_audio = profile_id in self._include_audio_requested
                self._include_audio_requested.discard(profile_id)
                try:
                    await self.refresh_profile(profile_id, include_audio=include_audio)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Prefetch refresh failed for profile=%s: %s", profile_id, exc)
                if profile_id not in self._rerun_requested:
                    break
        finally:
            self._profile_tasks.pop(profile_id, None)

    async def _scheduler_loop(self) -> None:
        """Run an initial warm-up on container boot, then a fresh morning refill daily at morning_hour."""
        try:
            # Yield briefly so uvicorn finishes binding port before heavy background calls
            await asyncio.sleep(2.0)
            if self.gemini.api_key:
                active = self.profile_store.get_profile(None)
                self._last_morning_date = datetime.now().date().isoformat()
                self.schedule_profile_refresh(active.id, reason="startup", include_audio=self.prefetch_rt_audio)

            while self._running:
                await asyncio.sleep(60.0)
                if not self.gemini.api_key:
                    continue
                now = datetime.now()
                today = now.date().isoformat()
                if now.hour >= self.morning_hour and self._last_morning_date != today:
                    self._last_morning_date = today
                    active = self.profile_store.get_profile(None)
                    store = self.store_for(active.id)
                    store.mark_quizzes_stale()
                    self.schedule_profile_refresh(
                        active.id,
                        reason=f"morning_{today}",
                        include_audio=self.prefetch_rt_audio,
                    )
        except asyncio.CancelledError:
            return

    async def warm_static_audio(self, wx: EhleWeather | None = None) -> int:
        """Pre-generate and persist EHLE ATIS + all 11 RT drill example calls for current RWY/QNH."""
        if not self.prefetch_rt_audio:
            return 0
        async with self._audio_lock:
            weather = wx or await self.weather_svc.get_weather()
            synthesized = 0

            atis_id = f"atis_{weather.observed_utc}"
            if not self.audio_cache.has(atis_id):
                pcm = await self.gemini.synthesize_pcm16(weather.atis_script)
                self.audio_cache.put(atis_id, pcm)
                synthesized += 1

            for stage in list_rt_drills(weather):
                audio_id = f"rt_ex_{stage.id}_{weather.active_rwy}_{weather.qnh_hpa}_{weather.atis_letter}"
                if not self.audio_cache.has(audio_id):
                    pcm = await self.gemini.synthesize_pcm16(stage.example_call)
                    self.audio_cache.put(audio_id, pcm)
                    synthesized += 1
            return synthesized

    async def warm_coach_audio(self) -> int:
        """Pre-synthesize core MSFS Live Coach spoken callouts onto disk cache (idempotent)."""
        if not self.gemini.api_key:
            return 0
        async with self._audio_lock:
            synthesized = 0
            for phrase in LIVE_COACH_CORE_PHRASES:
                audio_id = coach_tts_cache_key(phrase)
                if not self.audio_cache.has(audio_id):
                    try:
                        pcm = await self.gemini.synthesize_pcm16(phrase)
                        if pcm:
                            self.audio_cache.put(audio_id, pcm)
                            synthesized += 1
                    except Exception as exc:
                        logger.warning("Coach TTS warm failed for %r: %s", phrase, exc)
                    await asyncio.sleep(0.05)
            return synthesized

    async def refresh_profile(
        self,
        profile_id: str,
        *,
        include_audio: bool = False,
        max_steps: int | None = None,
    ) -> dict:
        """Top up pre-generated lessons (next N days) and adaptive quiz queue (N quizzes), then refresh stale slots."""
        prof = self.profile_store.get_profile(profile_id)
        store = self.store_for(prof.id)
        progress, instructions = await self.get_context(prof)
        wx = await self.weather_svc.get_weather()

        msfs_store = MsfsFlightStore(self.profile_store.profile_dir(prof.id))
        mission_store = MissionStore(self.profile_store.profile_dir(prof.id))
        srs_store = SrsStore(self.profile_store.profile_dir(prof.id))
        latest_flight = msfs_store.get_latest()
        mission_eval = mission_store.get_evaluation(latest_flight.session_id) if latest_flight else None
        slot_cursor = 0

        focus_ver = resolve_focus_version(self.study_focus_mode)
        store.mark_outdated_focus_stale(focus_ver)

        ctx_sig = compute_context_signature(
            progress,
            latest_flight_id=latest_flight.session_id if latest_flight else None,
            rwy=wx.active_rwy,
            focus_version=focus_ver,
        )

        target_days = [progress.next_day + offset for offset in range(self.lesson_count)]
        store.prune_lessons(min_day=progress.next_day, max_day=target_days[-1])

        lessons_generated = 0
        quizzes_generated = 0
        quizzes_refreshed = 0
        audio_generated = 0
        steps_done = 0

        def _budget_left() -> bool:
            return max_steps is None or steps_done < max_steps

        async def _generate_lesson_for_day(day: int) -> None:
            nonlocal lessons_generated, steps_done
            projected_completed = sorted(set(progress.completed_days) | set(range(1, day)))
            projected_progress = progress.model_copy(
                update={"next_day": day, "completed_days": projected_completed}
            )
            lesson = await self.gemini.generate_lesson(
                projected_progress,
                instructions,
                latest_flight=latest_flight,
                mission_eval=mission_eval,
                weather=wx,
            )
            # Ensure lesson.day matches the requested target day even if model omitted/shifted it
            if lesson.day != day:
                lesson = lesson.model_copy(update={"day": day})
            store.save_lesson(lesson, context_sig=ctx_sig, stale=False, focus_version=focus_ver)
            lessons_generated += 1
            steps_done += 1

        # Priority 1: Current day lesson must always be ready first (and match active study focus)
        cur_day = target_days[0]
        cur_rec = store.get_lesson_record(cur_day)
        if _budget_left() and (cur_rec is None or cur_rec.focus_version != focus_ver):
            await _generate_lesson_for_day(cur_day)

        # Priority 2: Ensure at least 1 quiz is immediately available in the queue
        queue = store.load_quiz_queue()
        matching_count = sum(1 for item in queue.items if item.count == self.quiz_questions)
        if _budget_left() and matching_count == 0:
            avoid = store.queued_concepts()
            srs_plan = srs_store.build_quiz_plan(
                external_weak_spots=progress.weak_spots_to_drill,
                count=self.quiz_questions,
                slot_index=slot_cursor,
                exclude_concepts=avoid,
            )
            slot_cursor += 1
            quiz = await self.gemini.generate_quiz(
                progress,
                instructions,
                count=self.quiz_questions,
                latest_flight=latest_flight,
                mission_eval=mission_eval,
                weather=wx,
                avoid_concepts=avoid,
                srs_plan=srs_plan,
            )
            store.append_quiz(quiz, count=self.quiz_questions, context_sig=ctx_sig, focus_version=focus_ver)
            quizzes_generated += 1
            steps_done += 1

        # Priority 3: Lookahead lessons (next_day + 1 .. next_day + lesson_count - 1)
        for day in target_days[1:]:
            if not _budget_left():
                break
            rec = store.get_lesson_record(day)
            if rec is None or rec.focus_version != focus_ver:
                await _generate_lesson_for_day(day)

        # Priority 4: Fill remaining quiz queue up to quiz_count (e.g., 5 x 10 = 50 questions)
        while _budget_left():
            queue = store.load_quiz_queue()
            matching = [i for i in queue.items if i.count == self.quiz_questions]
            if len(matching) >= self.quiz_count:
                break
            avoid = store.queued_concepts()
            srs_plan = srs_store.build_quiz_plan(
                external_weak_spots=progress.weak_spots_to_drill,
                count=self.quiz_questions,
                slot_index=slot_cursor,
                exclude_concepts=avoid,
            )
            slot_cursor += 1
            quiz = await self.gemini.generate_quiz(
                progress,
                instructions,
                count=self.quiz_questions,
                latest_flight=latest_flight,
                mission_eval=mission_eval,
                weather=wx,
                avoid_concepts=avoid,
                srs_plan=srs_plan,
            )
            store.append_quiz(quiz, count=self.quiz_questions, context_sig=ctx_sig, focus_version=focus_ver)
            quizzes_generated += 1
            steps_done += 1

        # Priority 5: Incrementally update any stale queued quizzes (after a quiz submission or MSFS debrief)
        while _budget_left():
            queue = store.load_quiz_queue()
            stale_item = next(
                (i for i in queue.items if i.stale and i.count == self.quiz_questions),
                None,
            )
            if stale_item is None:
                break
            # Reload progress in case another submission arrived mid-loop
            progress, instructions = await self.get_context(prof)
            latest_flight = msfs_store.get_latest()
            mission_eval = mission_store.get_evaluation(latest_flight.session_id) if latest_flight else None
            ctx_sig = compute_context_signature(
                progress,
                latest_flight_id=latest_flight.session_id if latest_flight else None,
                rwy=wx.active_rwy,
                focus_version=focus_ver,
            )
            avoid = store.queued_concepts(exclude_slot_id=stale_item.slot_id)
            srs_plan = srs_store.build_quiz_plan(
                external_weak_spots=progress.weak_spots_to_drill,
                count=stale_item.count,
                slot_index=slot_cursor,
                exclude_concepts=avoid,
            )
            slot_cursor += 1
            quiz = await self.gemini.generate_quiz(
                progress,
                instructions,
                count=stale_item.count,
                latest_flight=latest_flight,
                mission_eval=mission_eval,
                weather=wx,
                avoid_concepts=avoid,
                srs_plan=srs_plan,
            )
            if store.replace_quiz_slot(
                stale_item.slot_id,
                quiz,
                count=stale_item.count,
                context_sig=ctx_sig,
                focus_version=focus_ver,
            ):
                quizzes_refreshed += 1
            steps_done += 1

        # Priority 6: Refresh any stale pre-generated lessons (e.g., weak spots changed)
        for day in target_days:
            if not _budget_left():
                break
            rec = store.get_lesson_record(day)
            if rec is not None and rec.stale:
                await _generate_lesson_for_day(day)

        # Priority 7: Warm static ATIS & 11 RT example audio clips on disk
        if include_audio and _budget_left():
            audio_generated = await self.warm_static_audio(wx=wx)

        return {
            "profile_id": prof.id,
            "lessons_generated": lessons_generated,
            "quizzes_generated": quizzes_generated,
            "quizzes_refreshed": quizzes_refreshed,
            "audio_generated": audio_generated,
            "status": store.status_summary(),
        }
