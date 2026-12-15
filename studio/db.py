import contextlib
import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional


def now_ms() -> int:
    return time.time_ns() // 1_000_000


class StudioDB:
    """SQLite-backed repository layer (PostgreSQL-ready schema) for ISL-Multi360 Studio."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def init_schema(self) -> None:
        with contextlib.closing(self._connect()) as db, db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS participants (
                    participant_id TEXT PRIMARY KEY,
                    age_range TEXT DEFAULT '',
                    preferred_language TEXT DEFAULT 'ISL',
                    isl_experience TEXT DEFAULT '',
                    proficiency TEXT DEFAULT '',
                    handedness TEXT DEFAULT 'right',
                    height_cm REAL DEFAULT NULL,
                    signing_background TEXT DEFAULT '',
                    consent_status TEXT DEFAULT 'pending',
                    consent_timestamp INTEGER DEFAULT NULL,
                    recruitment_group TEXT DEFAULT 'general',
                    split_assignment TEXT DEFAULT 'train',
                    notes TEXT DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    participant_id TEXT NOT NULL,
                    operator TEXT DEFAULT 'operator',
                    mode TEXT DEFAULT 'supervised',
                    status TEXT DEFAULT 'active',
                    calibration_id TEXT DEFAULT '',
                    started_at INTEGER NOT NULL,
                    ended_at INTEGER DEFAULT NULL,
                    FOREIGN KEY (participant_id) REFERENCES participants(participant_id)
                );

                CREATE TABLE IF NOT EXISTS vocabulary (
                    word_id TEXT PRIMARY KEY,
                    english_concept TEXT NOT NULL,
                    category TEXT NOT NULL,
                    isl_gloss TEXT NOT NULL,
                    reference_video_url TEXT DEFAULT '',
                    signing_variant TEXT DEFAULT 'standard',
                    handedness_meta TEXT DEFAULT 'two_handed',
                    linguistic_status TEXT DEFAULT 'pending',
                    active INTEGER DEFAULT 1,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sentences (
                    sentence_id TEXT PRIMARY KEY,
                    english_meaning TEXT NOT NULL,
                    isl_gloss_sequence TEXT NOT NULL,
                    reference_video_url TEXT DEFAULT '',
                    vocab_ids_json TEXT DEFAULT '[]',
                    linguistic_notes TEXT DEFAULT '',
                    non_manual_markers TEXT DEFAULT '',
                    linguistic_status TEXT DEFAULT 'pending',
                    active INTEGER DEFAULT 1,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT DEFAULT '',
                    participant_id TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    concept_id TEXT NOT NULL,
                    concept_label TEXT NOT NULL,
                    condition TEXT DEFAULT 'normal',
                    posture TEXT DEFAULT 'standing',
                    repetition INTEGER DEFAULT 1,
                    split TEXT DEFAULT 'train',
                    status TEXT DEFAULT 'pending',
                    take_id TEXT DEFAULT '',
                    skip_reason TEXT DEFAULT '',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS calibrations (
                    calibration_id TEXT PRIMARY KEY,
                    operator TEXT NOT NULL,
                    intrinsics_json TEXT DEFAULT '{}',
                    extrinsics_json TEXT DEFAULT '{}',
                    kinect_transform_json TEXT DEFAULT '{}',
                    leap_transform_json TEXT DEFAULT '{}',
                    signing_volume_notes TEXT DEFAULT '',
                    quality_status TEXT DEFAULT 'unverified',
                    valid INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    take_id TEXT NOT NULL,
                    reviewer TEXT DEFAULT 'researcher',
                    review_type TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    notes TEXT DEFAULT '',
                    handshape TEXT DEFAULT '',
                    orientation TEXT DEFAULT '',
                    location TEXT DEFAULT '',
                    movement TEXT DEFAULT '',
                    non_manual_markers TEXT DEFAULT '',
                    variant TEXT DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp_ms INTEGER NOT NULL,
                    actor TEXT NOT NULL,
                    role TEXT DEFAULT 'operator',
                    action TEXT NOT NULL,
                    target_type TEXT DEFAULT '',
                    target_id TEXT DEFAULT '',
                    details_json TEXT DEFAULT '{}'
                );
                """
            )

    def log_audit(
        self,
        actor: str,
        action: str,
        role: str = "operator",
        target_type: str = "",
        target_id: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        with contextlib.closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO audit_logs (timestamp_ms, actor, role, action, target_type, target_id, details_json) VALUES (?,?,?,?,?,?,?)",
                (now_ms(), actor, role, action, target_type, target_id, json.dumps(details or {})),
            )

    def get_audit_logs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM audit_logs ORDER BY timestamp_ms DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Participants ---
    def list_participants(self) -> List[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM participants ORDER BY participant_id ASC").fetchall()
            return [dict(r) for r in rows]

    def get_participant(self, pid: str) -> Optional[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            row = db.execute("SELECT * FROM participants WHERE participant_id = ?", (pid,)).fetchone()
            return dict(row) if row else None

    def upsert_participant(self, data: Dict[str, Any]) -> Dict[str, Any]:
        pid = data["participant_id"]
        existing = self.get_participant(pid)
        ts = existing["created_at"] if existing else now_ms()
        with contextlib.closing(self._connect()) as db, db:
            db.execute(
                """
                INSERT OR REPLACE INTO participants (
                    participant_id, age_range, preferred_language, isl_experience,
                    proficiency, handedness, height_cm, signing_background,
                    consent_status, consent_timestamp, recruitment_group,
                    split_assignment, notes, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    pid,
                    data.get("age_range", existing.get("age_range", "") if existing else ""),
                    data.get("preferred_language", existing.get("preferred_language", "ISL") if existing else "ISL"),
                    data.get("isl_experience", existing.get("isl_experience", "") if existing else ""),
                    data.get("proficiency", existing.get("proficiency", "") if existing else ""),
                    data.get("handedness", existing.get("handedness", "right") if existing else "right"),
                    data.get("height_cm", existing.get("height_cm") if existing else None),
                    data.get("signing_background", existing.get("signing_background", "") if existing else ""),
                    data.get("consent_status", existing.get("consent_status", "pending") if existing else "pending"),
                    data.get("consent_timestamp", existing.get("consent_timestamp") if existing else None),
                    data.get("recruitment_group", existing.get("recruitment_group", "general") if existing else "general"),
                    data.get("split_assignment", existing.get("split_assignment", "train") if existing else "train"),
                    data.get("notes", existing.get("notes", "") if existing else ""),
                    ts,
                ),
            )
        return self.get_participant(pid)  # type: ignore

    # --- Sessions ---
    def create_session(self, participant_id: str, operator: str = "operator", mode: str = "supervised", calibration_id: str = "") -> Dict[str, Any]:
        sid = uuid.uuid4().hex[:16]
        ts = now_ms()
        with contextlib.closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO sessions (session_id, participant_id, operator, mode, status, calibration_id, started_at) VALUES (?,?,?,?,?,?,?)",
                (sid, participant_id, operator, mode, "active", calibration_id, ts),
            )
        return self.get_session(sid)  # type: ignore

    def get_session(self, sid: str) -> Optional[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            row = db.execute("SELECT * FROM sessions WHERE session_id = ?", (sid,)).fetchone()
            return dict(row) if row else None

    def list_sessions(self, participant_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            if participant_id:
                rows = db.execute(
                    "SELECT * FROM sessions WHERE participant_id = ? ORDER BY started_at DESC", (participant_id,)
                ).fetchall()
            else:
                rows = db.execute("SELECT * FROM sessions ORDER BY started_at DESC LIMIT 100").fetchall()
            return [dict(r) for r in rows]

    def update_session_status(self, sid: str, status: str) -> Optional[Dict[str, Any]]:
        ended = now_ms() if status in ("completed", "stopped") else None
        with contextlib.closing(self._connect()) as db, db:
            if ended is not None:
                db.execute("UPDATE sessions SET status = ?, ended_at = ? WHERE session_id = ?", (status, ended, sid))
            else:
                db.execute("UPDATE sessions SET status = ? WHERE session_id = ?", (status, sid))
        return self.get_session(sid)

    # --- Vocabulary & Sentences ---
    def seed_vocabulary_from_glosses(self, glosses: List[Dict[str, Any]]) -> None:
        with contextlib.closing(self._connect()) as db, db:
            count_v = db.execute("SELECT COUNT(*) FROM vocabulary").fetchone()[0]
            count_s = db.execute("SELECT COUNT(*) FROM sentences").fetchone()[0]
            ts = now_ms()
            if count_v == 0:
                for g in glosses:
                    if g.get("mode", "isolated") == "isolated":
                        db.execute(
                            "INSERT OR IGNORE INTO vocabulary (word_id, english_concept, category, isl_gloss, linguistic_status, created_at) VALUES (?,?,?,?,?,?)",
                            (g["id"], g["label"], g.get("category", "General"), g["label"], "pilot", ts),
                        )
            if count_s == 0:
                for g in glosses:
                    if g.get("mode") == "continuous":
                        db.execute(
                            "INSERT OR IGNORE INTO sentences (sentence_id, english_meaning, isl_gloss_sequence, linguistic_status, created_at) VALUES (?,?,?,?,?)",
                            (g["id"], g["label"], g["label"], "pilot", ts),
                        )

    def list_vocabulary(self) -> List[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM vocabulary ORDER BY word_id ASC").fetchall()
            return [dict(r) for r in rows]

    def upsert_vocabulary(self, item: Dict[str, Any]) -> Dict[str, Any]:
        ts = now_ms()
        with contextlib.closing(self._connect()) as db, db:
            db.execute(
                """
                INSERT OR REPLACE INTO vocabulary (
                    word_id, english_concept, category, isl_gloss, reference_video_url,
                    signing_variant, handedness_meta, linguistic_status, active, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    item["word_id"],
                    item["english_concept"],
                    item.get("category", "General"),
                    item.get("isl_gloss", item["english_concept"]),
                    item.get("reference_video_url", ""),
                    item.get("signing_variant", "standard"),
                    item.get("handedness_meta", "two_handed"),
                    item.get("linguistic_status", "pending"),
                    1 if item.get("active", True) else 0,
                    ts,
                ),
            )
            row = db.execute("SELECT * FROM vocabulary WHERE word_id = ?", (item["word_id"],)).fetchone()
            return dict(row)

    def list_sentences(self) -> List[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM sentences ORDER BY sentence_id ASC").fetchall()
            return [dict(r) for r in rows]

    def upsert_sentence(self, item: Dict[str, Any]) -> Dict[str, Any]:
        ts = now_ms()
        with contextlib.closing(self._connect()) as db, db:
            db.execute(
                """
                INSERT OR REPLACE INTO sentences (
                    sentence_id, english_meaning, isl_gloss_sequence, reference_video_url,
                    vocab_ids_json, linguistic_notes, non_manual_markers, linguistic_status, active, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    item["sentence_id"],
                    item["english_meaning"],
                    item.get("isl_gloss_sequence", item["english_meaning"]),
                    item.get("reference_video_url", ""),
                    json.dumps(item.get("vocab_ids", [])),
                    item.get("linguistic_notes", ""),
                    item.get("non_manual_markers", ""),
                    item.get("linguistic_status", "pending"),
                    1 if item.get("active", True) else 0,
                    ts,
                ),
            )
            row = db.execute("SELECT * FROM sentences WHERE sentence_id = ?", (item["sentence_id"],)).fetchone()
            return dict(row)

    # --- Tasks ---
    def list_tasks(self, participant_id: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM tasks WHERE 1=1"
        params: List[Any] = []
        if participant_id:
            query += " AND participant_id = ?"
            params.append(participant_id)
        if status:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY task_id ASC"
        with contextlib.closing(self._connect()) as db:
            rows = db.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def create_tasks_bulk(self, tasks: List[Dict[str, Any]]) -> int:
        ts = now_ms()
        inserted = 0
        with contextlib.closing(self._connect()) as db, db:
            for t in tasks:
                cur = db.execute(
                    """
                    INSERT OR IGNORE INTO tasks (
                        task_id, session_id, participant_id, task_type, concept_id, concept_label,
                        condition, posture, repetition, split, status, take_id, skip_reason, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        t["task_id"],
                        t.get("session_id", ""),
                        t["participant_id"],
                        t["task_type"],
                        t["concept_id"],
                        t["concept_label"],
                        t.get("condition", "normal"),
                        t.get("posture", "standing"),
                        t.get("repetition", 1),
                        t.get("split", "train"),
                        t.get("status", "pending"),
                        t.get("take_id", ""),
                        t.get("skip_reason", ""),
                        ts,
                        ts,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
        return inserted

    def update_task(self, task_id: str, status: str, take_id: Optional[str] = None, skip_reason: Optional[str] = None) -> Optional[Dict[str, Any]]:
        ts = now_ms()
        with contextlib.closing(self._connect()) as db, db:
            if take_id is not None:
                db.execute(
                    "UPDATE tasks SET status = ?, take_id = ?, updated_at = ? WHERE task_id = ?",
                    (status, take_id, ts, task_id),
                )
            elif skip_reason is not None:
                db.execute(
                    "UPDATE tasks SET status = ?, skip_reason = ?, updated_at = ? WHERE task_id = ?",
                    (status, skip_reason, ts, task_id),
                )
            else:
                db.execute("UPDATE tasks SET status = ?, updated_at = ? WHERE task_id = ?", (status, ts, task_id))
            row = db.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            return dict(row) if row else None

    # --- Calibrations ---
    def list_calibrations(self) -> List[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM calibrations ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def create_calibration(self, data: Dict[str, Any]) -> Dict[str, Any]:
        cid = data.get("calibration_id") or f"CAL-{uuid.uuid4().hex[:8].upper()}"
        ts = now_ms()
        with contextlib.closing(self._connect()) as db, db:
            db.execute(
                """
                INSERT OR REPLACE INTO calibrations (
                    calibration_id, operator, intrinsics_json, extrinsics_json,
                    kinect_transform_json, leap_transform_json, signing_volume_notes,
                    quality_status, valid, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    cid,
                    data.get("operator", "operator"),
                    json.dumps(data.get("intrinsics", {})),
                    json.dumps(data.get("extrinsics", {})),
                    json.dumps(data.get("kinect_transform", {})),
                    json.dumps(data.get("leap_transform", {})),
                    data.get("signing_volume_notes", ""),
                    data.get("quality_status", "unverified"),
                    1 if data.get("valid", False) else 0,
                    ts,
                ),
            )
            row = db.execute("SELECT * FROM calibrations WHERE calibration_id = ?", (cid,)).fetchone()
            return dict(row)

    def validate_calibration(self, cid: str, valid: bool, quality_status: str) -> Optional[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db, db:
            db.execute(
                "UPDATE calibrations SET valid = ?, quality_status = ? WHERE calibration_id = ?",
                (1 if valid else 0, quality_status, cid),
            )
            row = db.execute("SELECT * FROM calibrations WHERE calibration_id = ?", (cid,)).fetchone()
            return dict(row) if row else None

    # --- Reviews ---
    def add_review(self, take_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        ts = now_ms()
        with contextlib.closing(self._connect()) as db, db:
            cur = db.execute(
                """
                INSERT INTO reviews (
                    take_id, reviewer, review_type, decision, notes,
                    handshape, orientation, location, movement, non_manual_markers, variant, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    take_id,
                    data.get("reviewer", "researcher"),
                    data.get("review_type", "technical"),
                    data["decision"],
                    data.get("notes", ""),
                    data.get("handshape", ""),
                    data.get("orientation", ""),
                    data.get("location", ""),
                    data.get("movement", ""),
                    data.get("non_manual_markers", ""),
                    data.get("variant", ""),
                    ts,
                ),
            )
            row = db.execute("SELECT * FROM reviews WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_reviews(self, take_id: str) -> List[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM reviews WHERE take_id = ? ORDER BY created_at DESC", (take_id,)
            ).fetchall()
            return [dict(r) for r in rows]
