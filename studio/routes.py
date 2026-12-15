import csv
import io
import json
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .db import StudioDB, now_ms


class ParticipantIn(BaseModel):
    participant_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{2,24}$")
    age_range: str = ""
    preferred_language: str = "ISL"
    isl_experience: str = ""
    proficiency: str = ""
    handedness: str = "right"
    height_cm: Optional[float] = None
    signing_background: str = ""
    consent_status: str = "pending"
    recruitment_group: str = "general"
    split_assignment: str = "train"
    notes: str = ""


class ConsentIn(BaseModel):
    consent_status: str = Field(..., pattern=r"^(granted|revoked|pending)$")
    operator: str = "operator"


class SessionCreateIn(BaseModel):
    participant_id: str
    operator: str = "operator"
    mode: str = Field("supervised", pattern=r"^(supervised|autonomous)$")
    calibration_id: str = ""


class SessionControlIn(BaseModel):
    status: str = Field(..., pattern=r"^(active|paused|completed|stopped)$")
    operator: str = "operator"


class VocabularyIn(BaseModel):
    word_id: str
    english_concept: str
    category: str = "General"
    isl_gloss: str = ""
    reference_video_url: str = ""
    signing_variant: str = "standard"
    handedness_meta: str = "two_handed"
    linguistic_status: str = "pending"
    active: bool = True


class SentenceIn(BaseModel):
    sentence_id: str
    english_meaning: str
    isl_gloss_sequence: str = ""
    reference_video_url: str = ""
    vocab_ids: List[str] = Field(default_factory=list)
    linguistic_notes: str = ""
    non_manual_markers: str = ""
    linguistic_status: str = "pending"
    active: bool = True


class ScheduleGenerateIn(BaseModel):
    participant_ids: List[str]
    repetitions: int = Field(2, ge=1, le=10)
    conditions: List[str] = Field(default_factory=lambda: ["normal"])
    posture: str = "standing"
    include_isolated: bool = True
    include_sentences: bool = True
    max_words: Optional[int] = None
    sentences_per_participant: int = Field(5, ge=0, le=100)
    operator: str = "researcher"


class TaskUpdateIn(BaseModel):
    status: str = Field(..., pattern=r"^(pending|in_progress|completed|skipped|retake_required)$")
    take_id: Optional[str] = None
    skip_reason: Optional[str] = None
    operator: str = "operator"


class CalibrationIn(BaseModel):
    calibration_id: Optional[str] = None
    operator: str = "operator"
    intrinsics: Dict[str, Any] = Field(default_factory=dict)
    extrinsics: Dict[str, Any] = Field(default_factory=dict)
    kinect_transform: Dict[str, Any] = Field(default_factory=dict)
    leap_transform: Dict[str, Any] = Field(default_factory=dict)
    signing_volume_notes: str = ""


class CalibrationValidateIn(BaseModel):
    valid: bool
    quality_status: str = "verified"
    operator: str = "researcher"


class LinguisticReviewIn(BaseModel):
    decision: str = Field(..., pattern=r"^(approved|rejected|correction_requested|ambiguous)$")
    reviewer: str = "guide"
    notes: str = ""
    handshape: str = ""
    orientation: str = ""
    location: str = ""
    movement: str = ""
    non_manual_markers: str = ""
    variant: str = ""


def create_studio_router(
    db: StudioDB,
    data_root: Path,
    takes_dir: Path,
    get_takes_fn: Callable[[], List[Dict[str, Any]]],
    get_take_fn: Callable[[str], Dict[str, Any]],
) -> APIRouter:
    router = APIRouter(prefix="/api/studio", tags=["studio"])

    # --- Participants & Consent ---
    @router.get("/participants")
    def list_participants():
        return {"items": db.list_participants()}

    @router.post("/participants")
    def upsert_participant(body: ParticipantIn):
        if body.split_assignment not in ("train", "val", "test", "anchor"):
            raise HTTPException(400, "Invalid split_assignment")
        p = db.upsert_participant(body.model_dump())
        db.log_audit("operator", "participant_upsert", "operator", "participant", p["participant_id"], {"split": p["split_assignment"]})
        return p

    @router.post("/participants/{pid}/consent")
    def update_consent(pid: str, body: ConsentIn):
        existing = db.get_participant(pid)
        if not existing:
            raise HTTPException(404, "Participant not found")
        existing["consent_status"] = body.consent_status
        existing["consent_timestamp"] = now_ms() if body.consent_status == "granted" else None
        p = db.upsert_participant(existing)
        db.log_audit(body.operator, f"consent_{body.consent_status}", "operator", "participant", pid)
        return p

    # --- Sessions ---
    @router.get("/sessions")
    def list_sessions(participant_id: Optional[str] = None):
        return {"items": db.list_sessions(participant_id)}

    @router.post("/sessions")
    def create_session(body: SessionCreateIn):
        p = db.get_participant(body.participant_id)
        if not p:
            raise HTTPException(404, "Participant not found")
        if p["consent_status"] != "granted":
            raise HTTPException(409, "Participant consent must be granted before starting a session")
        s = db.create_session(body.participant_id, body.operator, body.mode, body.calibration_id)
        db.log_audit(body.operator, "session_start", "operator", "session", s["session_id"], {"participant_id": body.participant_id, "mode": body.mode})
        return s

    @router.post("/sessions/{sid}/control")
    def control_session(sid: str, body: SessionControlIn):
        s = db.update_session_status(sid, body.status)
        if not s:
            raise HTTPException(404, "Session not found")
        db.log_audit(body.operator, f"session_{body.status}", "operator", "session", sid)
        return s

    # --- Vocabulary & Sentences ---
    @router.get("/vocabulary")
    def list_vocabulary():
        return {"items": db.list_vocabulary()}

    @router.post("/vocabulary")
    def upsert_vocabulary(body: VocabularyIn):
        v = db.upsert_vocabulary(body.model_dump())
        db.log_audit("researcher", "vocabulary_upsert", "researcher", "vocabulary", v["word_id"])
        return v

    @router.get("/sentences")
    def list_sentences():
        return {"items": db.list_sentences()}

    @router.post("/sentences")
    def upsert_sentence(body: SentenceIn):
        s = db.upsert_sentence(body.model_dump())
        db.log_audit("researcher", "sentence_upsert", "researcher", "sentence", s["sentence_id"])
        return s

    # --- Task Scheduler ---
    @router.get("/tasks")
    def list_tasks(participant_id: Optional[str] = None, status: Optional[str] = None):
        return {"items": db.list_tasks(participant_id, status)}

    @router.post("/scheduler/generate")
    def generate_schedule(body: ScheduleGenerateIn):
        vocab = [v for v in db.list_vocabulary() if v["active"]]
        if body.max_words is not None:
            vocab = vocab[: body.max_words]
        sentences = [s for s in db.list_sentences() if s["active"]]

        tasks_to_create: List[Dict[str, Any]] = []
        for pid in body.participant_ids:
            p = db.get_participant(pid)
            if not p:
                raise HTTPException(404, f"Participant {pid} not found")
            split = p["split_assignment"]
            if body.include_isolated:
                for cond_idx, cond in enumerate(body.conditions):
                    cond_code = f"C{cond_idx:02d}"
                    for v in vocab:
                        for rep in range(1, body.repetitions + 1):
                            tid = f"I-{v['word_id']}-{pid}-{cond_code}-R{rep:02d}"
                            tasks_to_create.append(
                                {
                                    "task_id": tid,
                                    "participant_id": pid,
                                    "task_type": "isolated",
                                    "concept_id": v["word_id"],
                                    "concept_label": v["isl_gloss"] or v["english_concept"],
                                    "condition": cond,
                                    "posture": body.posture,
                                    "repetition": rep,
                                    "split": split,
                                }
                            )
            if body.include_sentences and sentences:
                selected_sents = sentences[: body.sentences_per_participant]
                for s in selected_sents:
                    tid = f"S-{s['sentence_id']}-{pid}-C00-R01"
                    tasks_to_create.append(
                        {
                            "task_id": tid,
                            "participant_id": pid,
                            "task_type": "sentence",
                            "concept_id": s["sentence_id"],
                            "concept_label": s["isl_gloss_sequence"] or s["english_meaning"],
                            "condition": body.conditions[0] if body.conditions else "normal",
                            "posture": body.posture,
                            "repetition": 1,
                            "split": split,
                        }
                    )

        inserted = db.create_tasks_bulk(tasks_to_create)
        db.log_audit(
            body.operator,
            "schedule_generate",
            "researcher",
            "scheduler",
            "bulk",
            {"requested": len(tasks_to_create), "inserted": inserted},
        )
        return {"requested": len(tasks_to_create), "inserted": inserted}

    @router.patch("/tasks/{task_id}")
    def update_task(task_id: str, body: TaskUpdateIn):
        t = db.update_task(task_id, body.status, body.take_id, body.skip_reason)
        if not t:
            raise HTTPException(404, "Task not found")
        db.log_audit(body.operator, f"task_{body.status}", "operator", "task", task_id, {"take_id": body.take_id, "skip_reason": body.skip_reason})
        return t

    # --- Calibrations ---
    @router.get("/calibrations")
    def list_calibrations():
        return {"items": db.list_calibrations()}

    @router.post("/calibrations")
    def create_calibration(body: CalibrationIn):
        cal = db.create_calibration(body.model_dump())
        db.log_audit(body.operator, "calibration_create", "operator", "calibration", cal["calibration_id"])
        return cal

    @router.post("/calibrations/{cid}/validate")
    def validate_calibration(cid: str, body: CalibrationValidateIn):
        cal = db.validate_calibration(cid, body.valid, body.quality_status)
        if not cal:
            raise HTTPException(404, "Calibration not found")
        db.log_audit(body.operator, "calibration_validate", "researcher", "calibration", cid, {"valid": body.valid, "quality_status": body.quality_status})
        return cal

    # --- Reviews (Linguistic & Technical separation) ---
    @router.get("/takes/{take_id}/reviews")
    def list_take_reviews(take_id: str):
        return {"items": db.list_reviews(take_id)}

    @router.post("/takes/{take_id}/linguistic-review")
    def add_linguistic_review(take_id: str, body: LinguisticReviewIn):
        get_take_fn(take_id)  # validates take exists
        rev = db.add_review(
            take_id,
            {
                **body.model_dump(),
                "review_type": "linguistic",
            },
        )
        db.log_audit(body.reviewer, f"linguistic_review_{body.decision}", "guide", "take", take_id)
        return rev

    # --- Analytics & Dataset Intelligence ---
    @router.get("/analytics")
    def get_analytics():
        participants = db.list_participants()
        tasks = db.list_tasks()
        takes = get_takes_fn()
        vocab = db.list_vocabulary()
        sentences = db.list_sentences()

        split_counts = {"train": 0, "val": 0, "test": 0, "anchor": 0}
        for p in participants:
            sp = p.get("split_assignment", "train")
            split_counts[sp] = split_counts.get(sp, 0) + 1

        condition_counts: Dict[str, int] = {}
        status_counts: Dict[str, int] = {}
        for t in takes:
            c = t.get("condition", "normal")
            condition_counts[c] = condition_counts.get(c, 0) + 1
            st = t.get("status", "unknown")
            status_counts[st] = status_counts.get(st, 0) + 1

        disk = shutil.disk_usage(data_root)
        return {
            "participants_total": len(participants),
            "participants_consented": sum(1 for p in participants if p["consent_status"] == "granted"),
            "splits": split_counts,
            "vocabulary_count": len(vocab),
            "sentences_count": len(sentences),
            "tasks_total": len(tasks),
            "tasks_completed": sum(1 for t in tasks if t["status"] == "completed"),
            "tasks_pending": sum(1 for t in tasks if t["status"] == "pending"),
            "takes_total": len(takes),
            "takes_by_status": status_counts,
            "takes_by_condition": condition_counts,
            "storage": {
                "total_gb": round(disk.total / (1024 ** 3), 2),
                "used_gb": round(disk.used / (1024 ** 3), 2),
                "free_gb": round(disk.free / (1024 ** 3), 2),
            },
        }

    @router.get("/dataset-card")
    def get_dataset_card():
        participants = db.list_participants()
        takes = get_takes_fn()
        vocab = db.list_vocabulary()
        sentences = db.list_sentences()
        return {
            "name": "ISL-Multi360",
            "version": "0.3-studio",
            "participants_registered": len(participants),
            "vocabulary_concepts": len(vocab),
            "sentence_prompts": len(sentences),
            "total_takes_recorded": len(takes),
            "modalities": [
                "3x Mobile RGB (LEFT, CENTER, RIGHT)",
                "Kinect V2 (Depth u16le, IR u16le, BodyIndex u8, Skeleton CSV)",
                "Ultraleap / Leap Motion (3D Hand & Bone CSV)",
            ],
            "note": "Dataset scientific validation requires expert linguistic review and technical synchronization verification.",
        }

    @router.get("/export")
    def export_dataset(
        format: str = Query("json", pattern=r"^(json|csv|jsonl)$"),
        status: Optional[str] = None,
        condition: Optional[str] = None,
        participant: Optional[str] = None,
    ):
        takes = get_takes_fn()
        filtered = []
        for t in takes:
            if status and t.get("status") != status:
                continue
            if condition and t.get("condition") != condition:
                continue
            if participant and t.get("participant") != participant:
                continue
            filtered.append(t)

        if format == "json":
            return {"count": len(filtered), "takes": filtered}
        if format == "jsonl":
            lines = "\n".join(json.dumps(t) for t in filtered)
            return StreamingResponse(
                io.StringIO(lines),
                media_type="application/x-ndjson",
                headers={"Content-Disposition": "attachment; filename=isl_multi360_export.jsonl"},
            )
        # CSV
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "participant", "gloss", "repetition", "mode", "condition", "posture", "status", "capture_tier", "sync_verified", "created_ms"])
        for t in filtered:
            writer.writerow([
                t.get("id", ""),
                t.get("participant", ""),
                t.get("gloss", ""),
                t.get("repetition", ""),
                t.get("mode", ""),
                t.get("condition", ""),
                t.get("posture", ""),
                t.get("status", ""),
                t.get("capture_tier", ""),
                t.get("sync_verified", False),
                t.get("created_ms", 0),
            ])
        buf.seek(0)
        return StreamingResponse(
            buf,
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=isl_multi360_export.csv"},
        )

    @router.get("/audit")
    def get_audit(limit: int = Query(100, ge=1, le=500)):
        return {"items": db.get_audit_logs(limit)}

    @router.get("/conditions")
    def get_conditions():
        cond_file = data_root.parent / "conditions.csv"
        items = []
        if cond_file.exists():
            with cond_file.open("r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    items.append(row)
        return {"items": items}

    return router
