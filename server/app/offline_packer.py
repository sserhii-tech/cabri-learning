import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image
from app.checklists import serialize_checklists_catalog
from app.models import (
    EhleWeather,
    LessonData,
    OfflineAssetEntry,
    OfflineManifest,
    Orientation,
    PixelFormat,
    ProgressLog,
    QuizData,
)
from app.renderer import EinkRenderer

SAFE_ASSET_RE = re.compile(r"^[a-z0-9_]+\.(epd|json)\Z")


class OfflinePacker:
    """Packs pre-rendered e-ink screens, lesson pages, and quizzes into a SHA-256 versioned bundle."""

    def __init__(self, bundle_dir: Path, renderer: EinkRenderer):
        self.bundle_dir = bundle_dir
        self.renderer = renderer
        self.manifest_path = bundle_dir / "manifest.json"

    def _write_asset(self, name: str, data: bytes) -> OfflineAssetEntry:
        """Persist raw asset bytes to bundle_dir and return its SHA-256 manifest entry."""
        path = self.bundle_dir / name
        path.write_bytes(data)
        return OfflineAssetEntry(
            name=name,
            sha256=hashlib.sha256(data).hexdigest(),
            bytes=len(data),
        )

    def _write_frame(
        self,
        name: str,
        img: Image.Image,
        orientation: Orientation,
        pixel_format: PixelFormat = "1bit",
    ) -> OfflineAssetEntry:
        """Encode a rendered Pillow image into EPD bytes and write it as a bundle asset."""
        return self._write_asset(name, self.renderer.encode(img, orientation, pixel_format))

    def build_bundle(
        self,
        progress: ProgressLog,
        weather: EhleWeather,
        lesson: LessonData,
        quizzes: list[QuizData],
    ) -> OfflineManifest:
        """Render and write all offline kneeboard, lesson, and quiz assets with a versioned manifest."""
        self.bundle_dir.mkdir(parents=True, exist_ok=True)
        entries: list[OfflineAssetEntry] = []

        # Static + dynamic kneeboard diagrams
        kneeboard_frames: list[tuple[str, Image.Image, Orientation, PixelFormat]] = [
            ("ehle_circuit.epd", self.renderer.render_ehle_circuit_diagram(weather, "landscape"), "landscape", "4gray"),
            ("cabri_limits.epd", self.renderer.render_cabri_limits("landscape"), "landscape", "1bit"),
            ("cabri_flows.epd", self.renderer.render_cabri_flows("portrait"), "portrait", "1bit"),
            ("weak_spots.epd", self.renderer.render_weak_spots(progress, "portrait"), "portrait", "1bit"),
            ("idle_dashboard.epd", self.renderer.render_idle_dashboard(progress, weather, 100), "landscape", "4gray"),
            ("ehle_atis.epd", self.renderer.render_ehle_atis(weather, "landscape"), "landscape", "1bit"),
        ]
        for name, img, orientation, pixel_format in kneeboard_frames:
            entries.append(self._write_frame(name, img, orientation, pixel_format))

        # Cached lesson pages
        for idx in range(len(lesson.pages)):
            entries.append(
                self._write_frame(
                    f"lesson_p{idx}.epd",
                    self.renderer.render_lesson_page(lesson, idx, "portrait"),
                    "portrait",
                )
            )
        entries.append(
            self._write_asset(
                "checklists.json",
                json.dumps({"checklists": serialize_checklists_catalog()}).encode("utf-8"),
            )
        )
        entries.append(
            self._write_asset(
                "lesson_meta.json",
                json.dumps({"day": lesson.day, "title": lesson.title, "pages": len(lesson.pages)}).encode("utf-8"),
            )
        )

        # Pre-rendered offline quizzes (question + explanation bitmaps, max 2 quizzes)
        for qz_idx, quiz in enumerate(quizzes[:2]):
            meta_questions = []
            for q_idx, q in enumerate(quiz.questions):
                entries.append(
                    self._write_frame(
                        f"quiz_{qz_idx}_q{q_idx}.epd",
                        self.renderer.render_quiz_question(quiz, q_idx, "portrait"),
                        "portrait",
                    )
                )
                entries.append(
                    self._write_frame(
                        f"quiz_{qz_idx}_e{q_idx}.epd",
                        self.renderer.render_quiz_explanation(quiz, q_idx, q.correct, "portrait"),
                        "portrait",
                    )
                )
                meta_questions.append({"id": q.id, "correct": q.correct, "concept": q.concept})
            entries.append(
                self._write_asset(
                    f"quiz_{qz_idx}.json",
                    json.dumps({"id": f"offline_{qz_idx}", "topic": quiz.topic, "questions": meta_questions}).encode(
                        "utf-8"
                    ),
                )
            )

        version_hash = hashlib.sha256(
            "".join(f"{e.name}:{e.sha256}" for e in entries).encode("utf-8")
        ).hexdigest()[:12]
        manifest = OfflineManifest(
            version=version_hash,
            generated_at_utc=datetime.now(timezone.utc).isoformat(),
            assets=entries,
        )
        self.manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        return manifest

    def get_manifest(self) -> OfflineManifest | None:
        """Load the persisted offline manifest if present, otherwise return None."""
        if not self.manifest_path.exists():
            return None
        return OfflineManifest.model_validate_json(self.manifest_path.read_text(encoding="utf-8"))

    def get_asset_bytes(self, name: str) -> bytes:
        """Validate asset filename safely and return raw asset bytes, or raise FileNotFoundError."""
        if not SAFE_ASSET_RE.fullmatch(name):
            raise FileNotFoundError(name)
        path = self.bundle_dir / name
        if not path.exists():
            raise FileNotFoundError(name)
        return path.read_bytes()
