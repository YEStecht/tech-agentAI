"""SQLite storage for practices and indexed file metadata."""

import os
import sqlite3
import json
import uuid
import hashlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from ai_usage import AIUsageLimitError

from stage_editor import StagePlanConflictError, cleaned_stages, validate_stages
from safety_editor import (
    SafetyChecklistConflictError, cleaned_items, validate_items,
)
from publication import publication_requirements, require_publishable
from statistics_service import in_kst_period, is_safe_question_answer_record
from guidance_service import (
    GuidanceConflictError, ReviewConflictError, normalized_review_status,
    safe_teacher_text, select_guidance, select_improvement_cases, validate_scope,
)
from help_request_service import (
    clean_stage, new_code, normalize_code, utc_now, validate_seat,
    validate_settings, validate_student_session, session_expiry, session_is_current,
)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("PRACTICE_DB_PATH", str(BASE_DIR / "practice_data.db")))
__all__ = [
    "get_connection", "init_db", "create_practice", "list_practices", "get_practice",
    "update_practice", "set_vector_store", "list_practice_files", "delete_practice",
    "add_practice_file", "get_practice_file", "remove_practice_file",
    "get_stage_plan", "save_stage_plan",
    "get_safety_checklist", "save_safety_checklist",
    "get_publish_requirements", "set_practice_published",
    "list_published_practices", "get_student_practice_data",
    "create_learning_session", "mark_learning_safety",
    "record_learning_question", "get_learning_statistics",
    "record_question_answer", "get_question_answers",
    "save_question_review", "delete_question_review",
    "list_guidance_instructions", "save_guidance_instruction",
    "delete_guidance_instruction", "get_active_guidance_instructions",
    "get_relevant_improvement_cases",
    "save_material_pages", "get_student_material_catalog", "get_student_material_page",
    "get_help_settings", "save_help_settings", "start_help_session", "end_help_session",
    "get_active_help_session", "join_help_session", "list_pending_help_requests",
    "create_help_request", "get_student_help_request", "cancel_help_request",
    "complete_help_request", "get_help_session", "has_active_help_session",
    "reserve_ai_request", "join_class_session", "validate_student_ai_access",
    "get_ai_service_status", "set_ai_service_enabled", "count_active_class_sessions",
    "is_help_request_enabled",
]


def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_readonly_connection():
    if not DB_PATH.is_file():
        raise FileNotFoundError(f"SQLite 데이터베이스를 찾을 수 없습니다: {DB_PATH}")
    conn = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_next_id_floor(table_name):
    """Return one above both the highest row ID and SQLite allocation history."""
    if table_name not in {"practices", "practice_files"} or not DB_PATH.is_file():
        return 1
    with closing(get_readonly_connection()) as conn:
        maximum = conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table_name}").fetchone()[0]
        has_sequence = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
        ).fetchone()
        sequence = 0
        if has_sequence:
            row = conn.execute(
                "SELECT seq FROM sqlite_sequence WHERE name = ?", (table_name,)
            ).fetchone()
            sequence = row[0] if row else 0
    return max(maximum, sequence) + 1


def reserve_ai_request(session_id, request_id, reserved_at, day, limits,
                       class_session_id=None, practice_id=None):
    """Atomically reserve one paid call; duplicate request IDs are rejected."""
    minute_start = reserved_at[:16]
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        service = conn.execute(
            "SELECT enabled FROM student_ai_service WHERE id = 1"
        ).fetchone()
        class_session = conn.execute(
            "SELECT * FROM help_class_sessions WHERE id = ?", (class_session_id,)
        ).fetchone()
        practice = conn.execute(
            "SELECT * FROM practices WHERE id = ?", (practice_id,)
        ).fetchone()
        if service and not service["enabled"]:
            raise AIUsageLimitError("현재 학생 AI 서비스가 일시 중지되었습니다.")
        if not session_is_current(dict(class_session) if class_session else None) \
                or int(class_session["practice_id"]) != int(practice_id or -1) \
                or not practice or not practice["is_published"]:
            raise AIUsageLimitError("수업이 종료되었거나 이 실습에 참여할 권한이 없습니다.")
        if conn.execute(
            "SELECT 1 FROM student_ai_requests WHERE request_id = ?", (request_id,)
        ).fetchone():
            raise AIUsageLimitError("이미 처리 중이거나 완료된 요청입니다.")
        minute_count = conn.execute(
            "SELECT COUNT(*) FROM student_ai_requests "
            "WHERE session_id = ? AND substr(reserved_at, 1, 16) = ?",
            (session_id, minute_start),
        ).fetchone()[0]
        daily_count = conn.execute(
            "SELECT COUNT(*) FROM student_ai_requests WHERE session_id = ? AND day = ?",
            (session_id, day),
        ).fetchone()[0]
        global_count = conn.execute(
            "SELECT COUNT(*) FROM student_ai_requests WHERE day = ?", (day,)
        ).fetchone()[0]
        if minute_count >= limits.per_minute:
            raise AIUsageLimitError("요청이 너무 빠릅니다. 잠시 후 다시 시도해 주세요.")
        if daily_count >= limits.per_session_day:
            raise AIUsageLimitError("오늘 사용할 수 있는 AI 요청 횟수에 도달했습니다.")
        if global_count >= limits.global_day:
            raise AIUsageLimitError("오늘의 전체 AI 이용 한도에 도달했습니다.")
        conn.execute(
            "INSERT INTO student_ai_requests VALUES (?, ?, ?, ?)",
            (request_id, session_id, day, reserved_at),
        )
        if not service:
            conn.execute("INSERT INTO student_ai_service (id, enabled, updated_at) VALUES (1, 1, ?)",
                         (reserved_at,))
    return True


def init_db():
    with closing(get_connection()) as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS practices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                vector_store_id TEXT,
                is_published INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(practices)")}
        if "school_id" not in columns:
            conn.execute("ALTER TABLE practices ADD COLUMN school_id TEXT")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS practice_stage_plans (
                practice_id INTEGER PRIMARY KEY,
                stages_json TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (practice_id) REFERENCES practices(id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS practice_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                practice_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                openai_file_id TEXT,
                vector_store_file_id TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (practice_id) REFERENCES practices(id) ON DELETE CASCADE
            )
        """)
        file_columns = {row[1] for row in conn.execute("PRAGMA table_info(practice_files)")}
        for name, definition in (
            ("visual_status", "TEXT NOT NULL DEFAULT 'unavailable'"),
            ("page_count", "INTEGER NOT NULL DEFAULT 0"),
            ("visual_source_filename", "TEXT"),
        ):
            if name not in file_columns:
                conn.execute(f"ALTER TABLE practice_files ADD COLUMN {name} {definition}")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS practice_material_pages (
                file_id INTEGER NOT NULL,
                page_number INTEGER NOT NULL,
                image_bytes BLOB NOT NULL,
                mime_type TEXT NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                PRIMARY KEY (file_id, page_number),
                FOREIGN KEY (file_id) REFERENCES practice_files(id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS practice_safety_checklists (
                practice_id INTEGER PRIMARY KEY,
                items_json TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (practice_id) REFERENCES practices(id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS anonymous_learning_sessions (
                session_id TEXT PRIMARY KEY,
                practice_id INTEGER NOT NULL,
                started_at TEXT NOT NULL,
                safety_checklist_complete INTEGER NOT NULL DEFAULT 0,
                ai_safety_complete INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS anonymous_learning_questions (
                event_id TEXT PRIMARY KEY,
                practice_id INTEGER NOT NULL,
                session_id TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                stage_index INTEGER,
                stage_title TEXT,
                step_index INTEGER,
                step_title TEXT,
                stage_plan_version INTEGER,
                question_type TEXT NOT NULL,
                has_image INTEGER NOT NULL,
                ai_response_success INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS learning_question_answers (
                event_id TEXT PRIMARY KEY,
                practice_id INTEGER NOT NULL,
                occurred_at TEXT NOT NULL,
                stage_index INTEGER,
                stage_title TEXT,
                step_index INTEGER,
                step_title TEXT,
                question_type TEXT NOT NULL,
                student_question TEXT NOT NULL,
                ai_answer TEXT NOT NULL,
                keywords_json TEXT NOT NULL DEFAULT '[]',
                has_image INTEGER NOT NULL,
                ai_response_success INTEGER NOT NULL,
                review_status TEXT NOT NULL DEFAULT 'unreviewed',
                retention_until TEXT,
                schema_version INTEGER NOT NULL DEFAULT 1
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS teacher_qa_reviews (
                event_id TEXT PRIMARY KEY,
                practice_id INTEGER NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                review_status TEXT NOT NULL DEFAULT 'unreviewed',
                apply_to_ai INTEGER NOT NULL DEFAULT 0,
                guidance_id TEXT,
                author_uid TEXT NOT NULL,
                author_email TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS practice_guidance_instructions (
                id TEXT PRIMARY KEY,
                practice_id INTEGER NOT NULL,
                source_event_id TEXT,
                content TEXT NOT NULL,
                scope TEXT NOT NULL,
                stage_title TEXT,
                question_type TEXT,
                active INTEGER NOT NULL DEFAULT 1,
                author_uid TEXT NOT NULL,
                author_email TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS practice_help_settings (
                practice_id INTEGER NOT NULL,
                teacher_uid TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                class_label TEXT NOT NULL,
                group_count INTEGER NOT NULL,
                max_seats INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (practice_id, teacher_uid),
                FOREIGN KEY (practice_id) REFERENCES practices(id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS help_class_sessions (
                id TEXT PRIMARY KEY,
                practice_id INTEGER NOT NULL,
                school_id TEXT,
                teacher_uid TEXT NOT NULL,
                teacher_email TEXT NOT NULL,
                class_label TEXT NOT NULL,
                join_code TEXT NOT NULL UNIQUE,
                group_count INTEGER NOT NULL,
                max_seats INTEGER NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                FOREIGN KEY (practice_id) REFERENCES practices(id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS teacher_help_requests (
                id TEXT PRIMARY KEY,
                class_session_id TEXT NOT NULL,
                practice_id INTEGER NOT NULL,
                student_session_id TEXT NOT NULL,
                group_number INTEGER NOT NULL,
                seat_number INTEGER NOT NULL,
                stage_index INTEGER,
                stage_title TEXT,
                step_index INTEGER,
                step_title TEXT,
                requested_at TEXT NOT NULL,
                status TEXT NOT NULL,
                resolved_at TEXT,
                FOREIGN KEY (class_session_id) REFERENCES help_class_sessions(id) ON DELETE CASCADE
            )
        """)
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS help_waiting_student ON teacher_help_requests "
                     "(class_session_id, student_session_id) WHERE status = 'waiting'")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS help_waiting_seat ON teacher_help_requests "
                     "(class_session_id, group_number, seat_number) WHERE status = 'waiting'")
        session_columns = {row[1] for row in conn.execute("PRAGMA table_info(help_class_sessions)")}
        if "expires_at" not in session_columns:
            conn.execute("ALTER TABLE help_class_sessions ADD COLUMN expires_at TEXT")
        if "help_enabled" not in session_columns:
            conn.execute("ALTER TABLE help_class_sessions ADD COLUMN help_enabled INTEGER")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS student_ai_requests (
                request_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                day TEXT NOT NULL,
                reserved_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS student_ai_session_day "
                     "ON student_ai_requests(session_id, day)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS student_ai_service (
                id INTEGER PRIMARY KEY CHECK (id = 1), enabled INTEGER NOT NULL,
                updated_at TEXT NOT NULL, updated_by TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS student_join_attempts (
                key TEXT PRIMARY KEY, count INTEGER NOT NULL
            )
        """)


def create_practice(title, description="", school_id=None):
    title = title.strip()
    if not title:
        raise ValueError("실습명을 입력해야 합니다.")
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            "INSERT INTO practices (title, description, school_id) VALUES (?, ?, ?)",
            (title, description.strip(), school_id),
        )
        return cursor.lastrowid


def list_practices():
    with closing(get_connection()) as conn, conn:
        rows = conn.execute("SELECT * FROM practices ORDER BY id DESC").fetchall()
        return [dict(row) for row in rows]


def list_published_practices():
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT * FROM practices WHERE is_published = 1 ORDER BY id DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def get_practice(practice_id):
    with closing(get_connection()) as conn, conn:
        row = conn.execute("SELECT * FROM practices WHERE id = ?", (practice_id,)).fetchone()
        return dict(row) if row else None


def update_practice(practice_id, title, description):
    if not title.strip():
        raise ValueError("실습명을 입력해야 합니다.")
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            "UPDATE practices SET title = ?, description = ? WHERE id = ?",
            (title.strip(), description.strip(), practice_id),
        )
        return cursor.rowcount > 0


def set_vector_store(practice_id, vector_store_id):
    with closing(get_connection()) as conn, conn:
        conn.execute(
            "UPDATE practices SET vector_store_id = ? WHERE id = ?",
            (vector_store_id, practice_id),
        )


def list_practice_files(practice_id):
    with closing(get_connection()) as conn, conn:
        rows = conn.execute(
            "SELECT * FROM practice_files WHERE practice_id = ? ORDER BY id DESC",
            (practice_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def delete_practice(practice_id):
    raise NotImplementedError("원격 RAG 자료 정리 기능을 연결한 후 활성화합니다.")


def add_practice_file(
    practice_id, filename, openai_file_id, vector_store_file_id, status="completed"
):
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            """
            INSERT INTO practice_files (
                practice_id, filename, openai_file_id, vector_store_file_id, status
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (practice_id, filename, openai_file_id, vector_store_file_id, status),
        )
        return cursor.lastrowid


def get_practice_file(file_id):
    with closing(get_connection()) as conn, conn:
        row = conn.execute("SELECT * FROM practice_files WHERE id = ?", (file_id,)).fetchone()
        return dict(row) if row else None


def remove_practice_file(file_id):
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute("DELETE FROM practice_files WHERE id = ?", (file_id,))
        return cursor.rowcount > 0


def save_material_pages(file_id, pages, source_filename):
    with closing(get_connection()) as conn, conn:
        file = conn.execute("SELECT id FROM practice_files WHERE id = ?", (file_id,)).fetchone()
        if not file:
            raise ValueError("등록된 실습 자료를 찾을 수 없습니다.")
        conn.execute("DELETE FROM practice_material_pages WHERE file_id = ?", (file_id,))
        conn.executemany(
            "INSERT INTO practice_material_pages "
            "(file_id, page_number, image_bytes, mime_type, width, height) VALUES (?, ?, ?, ?, ?, ?)",
            [(file_id, item["page_number"], item["image_bytes"], item["mime_type"],
              item["width"], item["height"]) for item in pages],
        )
        conn.execute(
            "UPDATE practice_files SET visual_status = 'completed', page_count = ?, "
            "visual_source_filename = ? WHERE id = ?",
            (len(pages), source_filename, file_id),
        )


def get_student_material_catalog(practice_id):
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT f.id AS file_id, f.filename, f.visual_source_filename, f.page_count "
            "FROM practice_files f JOIN practices p ON p.id = f.practice_id "
            "WHERE f.practice_id = ? AND p.is_published = 1 "
            "AND f.visual_status = 'completed' AND f.page_count > 0 ORDER BY f.id",
            (int(practice_id),),
        ).fetchall()
    return [dict(row) for row in rows]


def get_student_material_page(practice_id, file_id, page_number):
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT mp.*, f.filename, f.visual_source_filename FROM practice_material_pages mp "
            "JOIN practice_files f ON f.id = mp.file_id JOIN practices p ON p.id = f.practice_id "
            "WHERE p.is_published = 1 AND f.practice_id = ? AND f.id = ? AND mp.page_number = ?",
            (int(practice_id), int(file_id), int(page_number)),
        ).fetchone()
    return dict(row) if row else None


def get_help_settings(practice_id, teacher_uid):
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM practice_help_settings WHERE practice_id = ? AND teacher_uid = ?",
            (int(practice_id), teacher_uid),
        ).fetchone()
    return dict(row) if row else {
        "practice_id": int(practice_id), "teacher_uid": teacher_uid, "enabled": 0, "class_label": "",
        "group_count": 1, "max_seats": 1,
    }


def save_help_settings(practice_id, teacher_uid, enabled, class_label, group_count, max_seats):
    label, groups, seats = validate_settings(class_label, group_count, max_seats)
    now = utc_now()
    with closing(get_connection()) as conn, conn:
        if not conn.execute("SELECT 1 FROM practices WHERE id = ?", (practice_id,)).fetchone():
            raise ValueError("등록된 실습을 찾을 수 없습니다.")
        conn.execute(
            "INSERT INTO practice_help_settings "
            "(practice_id, teacher_uid, enabled, class_label, group_count, max_seats, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(practice_id, teacher_uid) DO UPDATE SET "
            "enabled=excluded.enabled, class_label=excluded.class_label, "
            "group_count=excluded.group_count, max_seats=excluded.max_seats, "
            "updated_at=excluded.updated_at",
            (practice_id, teacher_uid, int(bool(enabled)), label, groups, seats, now),
        )
        conn.execute(
            "UPDATE help_class_sessions SET help_enabled=? "
            "WHERE practice_id=? AND teacher_uid=? AND active=1",
            (int(bool(enabled)), practice_id, teacher_uid),
        )
    return get_help_settings(practice_id, teacher_uid)


def _end_help_sessions(conn, practice_id, now, teacher_uid=None):
    teacher_clause = " AND teacher_uid = ?" if teacher_uid else ""
    params = (practice_id, teacher_uid) if teacher_uid else (practice_id,)
    session_ids = [row[0] for row in conn.execute(
        "SELECT id FROM help_class_sessions WHERE practice_id = ? AND active = 1" + teacher_clause,
        params,
    )]
    conn.execute(
        "UPDATE help_class_sessions SET active = 0, ended_at = ? "
        "WHERE practice_id = ? AND active = 1" + teacher_clause, (now, *params),
    )
    if session_ids:
        placeholders = ",".join("?" for _ in session_ids)
        conn.execute(
            f"UPDATE teacher_help_requests SET status = 'cancelled', resolved_at = ? "
            f"WHERE status = 'waiting' AND class_session_id IN ({placeholders})",
            (now, *session_ids),
        )


def start_help_session(practice_id, teacher_uid, teacher_email, school_id):
    settings = get_help_settings(practice_id, teacher_uid)
    if not settings.get("class_label"):
        raise ValueError("수업 설정을 먼저 저장해 주세요.")
    now = utc_now()
    session_id = uuid.uuid4().hex
    with closing(get_connection()) as conn, conn:
        practice = conn.execute("SELECT * FROM practices WHERE id = ?", (practice_id,)).fetchone()
        if not practice or not practice["is_published"]:
            raise ValueError("공개된 실습에서만 수업을 시작할 수 있습니다.")
        _end_help_sessions(conn, practice_id, now, teacher_uid)
        for _ in range(20):
            code = new_code()
            if not conn.execute("SELECT 1 FROM help_class_sessions WHERE join_code = ?", (code,)).fetchone():
                break
        else:
            raise RuntimeError("수업 코드를 만들지 못했습니다. 다시 시도해 주세요.")
        conn.execute(
            "INSERT INTO help_class_sessions "
            "(id, practice_id, school_id, teacher_uid, teacher_email, class_label, join_code, "
            "group_count, max_seats, active, started_at, expires_at, help_enabled) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
            (session_id, practice_id, school_id, teacher_uid, teacher_email,
             settings["class_label"], code, settings["group_count"], settings["max_seats"],
             now, session_expiry(now), int(bool(settings.get("enabled")))),
        )
    return get_help_session(session_id)


def get_help_session(session_id):
    with closing(get_connection()) as conn:
        row = conn.execute("SELECT * FROM help_class_sessions WHERE id = ?", (session_id,)).fetchone()
    value = dict(row) if row else None
    return value if session_is_current(value) else None


def get_active_help_session(practice_id, teacher_uid=None):
    teacher_clause = " AND teacher_uid = ?" if teacher_uid else ""
    params = (int(practice_id), teacher_uid) if teacher_uid else (int(practice_id),)
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM help_class_sessions WHERE practice_id = ? AND active = 1" + teacher_clause +
            " ORDER BY started_at DESC LIMIT 1", params,
        ).fetchone()
    value = dict(row) if row else None
    return value if session_is_current(value) else None


def has_active_help_session(practice_id):
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT 1 FROM help_class_sessions s JOIN practices p ON p.id=s.practice_id "
            "WHERE s.practice_id=? AND s.active=1 AND p.is_published=1 LIMIT 1",
            (int(practice_id),),
        ).fetchone()
    return bool(row and get_active_help_session(practice_id))


def end_help_session(session_id):
    now = utc_now()
    with closing(get_connection()) as conn, conn:
        session = conn.execute("SELECT * FROM help_class_sessions WHERE id = ?", (session_id,)).fetchone()
        if not session:
            return False
        conn.execute("UPDATE help_class_sessions SET active = 0, ended_at = ? WHERE id = ?",
                     (now, session_id))
        conn.execute("UPDATE teacher_help_requests SET status = 'cancelled', resolved_at = ? "
                     "WHERE class_session_id = ? AND status = 'waiting'", (now, session_id))
    return True


def join_help_session(practice_id, join_code):
    session = join_class_session(join_code)
    return session if session and int(session["practice_id"]) == int(practice_id) else None


def join_class_session(join_code):
    code = normalize_code(join_code)
    if len(code) != 6:
        return None
    minute = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    global_key = f"global-{minute}"
    candidate_key = f"candidate-{minute}-{hashlib.sha256(code.encode()).hexdigest()}"
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        global_count = conn.execute(
            "SELECT count FROM student_join_attempts WHERE key=?", (global_key,)
        ).fetchone()
        candidate_count = conn.execute(
            "SELECT count FROM student_join_attempts WHERE key=?", (candidate_key,)
        ).fetchone()
        if (global_count and global_count[0] >= 120) or (candidate_count and candidate_count[0] >= 5):
            return None
        conn.execute(
            "INSERT INTO student_join_attempts VALUES (?, 1) "
            "ON CONFLICT(key) DO UPDATE SET count=count+1", (global_key,),
        )
        row = conn.execute(
            "SELECT s.* FROM help_class_sessions s JOIN practices p ON p.id=s.practice_id "
            "WHERE s.join_code=? AND s.active=1 AND p.is_published=1", (code,),
        ).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO student_join_attempts VALUES (?, 1) "
                "ON CONFLICT(key) DO UPDATE SET count=count+1", (candidate_key,),
            )
            return None
        session = dict(row)
        return session if session_is_current(session) else None


def validate_student_ai_access(class_session_id, practice_id):
    session = get_help_session(class_session_id)
    with closing(get_connection()) as conn:
        practice = conn.execute(
            "SELECT p.*, sp.version AS stage_version, sc.version AS safety_version FROM practices p "
            "LEFT JOIN practice_stage_plans sp ON sp.practice_id = p.id "
            "LEFT JOIN practice_safety_checklists sc ON sc.practice_id = p.id WHERE p.id=?",
            (practice_id,),
        ).fetchone()
    if not (session_is_current(session) and int(session.get("practice_id", -1)) == int(practice_id)
            and practice and practice["is_published"]):
        return False
    return {"valid": True, "config_version": (practice["stage_version"], practice["safety_version"])}


def is_help_request_enabled(session_id, session=None):
    session = session or get_help_session(session_id)
    if not session:
        return False
    settings_enabled = bool(get_help_settings(
        session["practice_id"], session["teacher_uid"]
    ).get("enabled"))
    stored = session.get("help_enabled")
    return settings_enabled and bool(settings_enabled if stored is None else stored)


def get_ai_service_status(day=None):
    with closing(get_connection()) as conn:
        service = conn.execute("SELECT enabled FROM student_ai_service WHERE id=1").fetchone()
        count = conn.execute(
            "SELECT COUNT(*) FROM student_ai_requests WHERE day=?", (day,)
        ).fetchone()[0] if day else 0
    return {"enabled": bool(service[0]) if service else True, "today_count": int(count)}


def set_ai_service_enabled(enabled, actor):
    if not actor or actor.get("role") not in {"super_admin", "admin"}:
        raise PermissionError("관리자만 학생 AI 서비스를 변경할 수 있습니다.")
    with closing(get_connection()) as conn, conn:
        conn.execute(
            "INSERT INTO student_ai_service (id, enabled, updated_at, updated_by) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled, "
            "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            (int(bool(enabled)), utc_now(), actor["uid"]),
        )
    return bool(enabled)


def count_active_class_sessions():
    with closing(get_connection()) as conn:
        rows = conn.execute("SELECT * FROM help_class_sessions WHERE active=1").fetchall()
    return sum(1 for row in rows if session_is_current(dict(row)))


def create_help_request(session_id, practice_id, student_session_id, group_number, seat_number,
                        stage=None):
    student_session_id = validate_student_session(student_session_id)
    now = utc_now()
    request_id = uuid.uuid4().hex
    with closing(get_connection()) as conn, conn:
        session = conn.execute(
            "SELECT s.* FROM help_class_sessions s JOIN practices p ON p.id=s.practice_id "
            "JOIN practice_help_settings h ON h.practice_id=s.practice_id AND h.teacher_uid=s.teacher_uid "
            "WHERE s.id=? AND s.practice_id=? AND s.active=1 AND p.is_published=1 AND h.enabled=1",
            (session_id, int(practice_id)),
        ).fetchone()
        if not session:
            raise ValueError("수업이 종료되었거나 도움 요청을 받을 수 없습니다.")
        if session["help_enabled"] is not None and not session["help_enabled"]:
            raise ValueError("수업이 종료되었거나 도움 요청을 받을 수 없습니다.")
        group, seat = validate_seat(dict(session), group_number, seat_number)
        stage = clean_stage(stage)
        try:
            conn.execute(
                "INSERT INTO teacher_help_requests "
                "(id, class_session_id, practice_id, student_session_id, group_number, seat_number, "
                "stage_index, stage_title, step_index, step_title, requested_at, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting')",
                (request_id, session_id, practice_id, student_session_id, group, seat,
                 stage["stage_index"], stage["stage_title"],
                 stage["step_index"], stage["step_title"], now),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("이미 대기 중인 도움 요청이 있습니다.") from exc
    return get_student_help_request(session_id, student_session_id)


def get_student_help_request(session_id, student_session_id):
    student_session_id = validate_student_session(student_session_id)
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM teacher_help_requests WHERE class_session_id = ? "
            "AND student_session_id = ? ORDER BY requested_at DESC LIMIT 1",
            (session_id, student_session_id),
        ).fetchone()
    return dict(row) if row else None


def cancel_help_request(request_id, session_id, student_session_id):
    student_session_id = validate_student_session(student_session_id)
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            "UPDATE teacher_help_requests SET status='cancelled', resolved_at=? "
            "WHERE id=? AND class_session_id=? AND student_session_id=? AND status='waiting'",
            (utc_now(), request_id, session_id, student_session_id),
        )
    return cursor.rowcount > 0


def list_pending_help_requests(session_id):
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT * FROM teacher_help_requests WHERE class_session_id=? AND status='waiting' "
            "ORDER BY requested_at ASC", (session_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def complete_help_request(request_id, session_id):
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            "UPDATE teacher_help_requests SET status='completed', resolved_at=? "
            "WHERE id=? AND class_session_id=? AND status='waiting'",
            (utc_now(), request_id, session_id),
        )
    return cursor.rowcount > 0


def get_stage_plan(practice_id):
    with closing(get_connection()) as conn, conn:
        row = conn.execute(
            "SELECT * FROM practice_stage_plans WHERE practice_id = ?",
            (practice_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "practice_id": int(row["practice_id"]),
            "stages": json.loads(row["stages_json"]),
            "version": int(row["version"]),
            "updated_at": row["updated_at"],
        }


def save_stage_plan(practice_id, stages, expected_version=None):
    errors = validate_stages(stages)
    if errors:
        raise ValueError(" ".join(errors))
    normalized = cleaned_stages(stages)
    with closing(get_connection()) as conn, conn:
        row = conn.execute(
            "SELECT version FROM practice_stage_plans WHERE practice_id = ?",
            (practice_id,),
        ).fetchone()
        if row is None:
            if expected_version is not None:
                raise StagePlanConflictError("저장된 제작 단계가 변경되었습니다.")
            version = 1
            conn.execute(
                """
                INSERT INTO practice_stage_plans (practice_id, stages_json, version)
                VALUES (?, ?, ?)
                """,
                (practice_id, json.dumps(normalized, ensure_ascii=False), version),
            )
        else:
            current_version = int(row["version"])
            if expected_version != current_version:
                raise StagePlanConflictError("다른 교사가 먼저 제작 단계를 저장했습니다.")
            version = current_version + 1
            conn.execute(
                """
                UPDATE practice_stage_plans
                SET stages_json = ?, version = ?, updated_at = CURRENT_TIMESTAMP
                WHERE practice_id = ?
                """,
                (json.dumps(normalized, ensure_ascii=False), version, practice_id),
            )
    return version


def get_safety_checklist(practice_id):
    with closing(get_connection()) as conn, conn:
        row = conn.execute(
            "SELECT * FROM practice_safety_checklists WHERE practice_id = ?",
            (practice_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "practice_id": int(row["practice_id"]),
            "items": json.loads(row["items_json"]),
            "version": int(row["version"]),
            "updated_at": row["updated_at"],
        }


def get_student_practice_data(practice_id):
    with closing(get_connection()) as conn:
        practice = conn.execute(
            "SELECT * FROM practices WHERE id = ? AND is_published = 1", (practice_id,)
        ).fetchone()
        if not practice or not practice["vector_store_id"]:
            return None
        stage_plan = conn.execute(
            "SELECT stages_json, version FROM practice_stage_plans WHERE practice_id = ?", (practice_id,)
        ).fetchone()
        safety_checklist = conn.execute(
            "SELECT items_json FROM practice_safety_checklists WHERE practice_id = ?",
            (practice_id,),
        ).fetchone()
        if not stage_plan or not safety_checklist:
            return None
        return {
            "practice": dict(practice),
            "stages": json.loads(stage_plan["stages_json"]),
            "safety_items": json.loads(safety_checklist["items_json"]),
            "vector_store_id": practice["vector_store_id"],
            "stage_plan_version": int(stage_plan["version"]),
        }


def create_learning_session(practice_id, session_id, started_at):
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO anonymous_learning_sessions "
            "(session_id, practice_id, started_at) VALUES (?, ?, ?)",
            (session_id, int(practice_id), started_at),
        )
        return cursor.rowcount > 0


def mark_learning_safety(session_id, checklist_complete=False, ai_complete=False):
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            "UPDATE anonymous_learning_sessions SET "
            "safety_checklist_complete = MAX(safety_checklist_complete, ?), "
            "ai_safety_complete = MAX(ai_safety_complete, ?) WHERE session_id = ?",
            (int(bool(checklist_complete)), int(bool(ai_complete)), session_id),
        )
        return cursor.rowcount > 0


def record_learning_question(event):
    fields = (
        "event_id", "practice_id", "session_id", "occurred_at", "stage_index",
        "stage_title", "step_index", "step_title", "stage_plan_version",
        "question_type", "has_image", "ai_response_success",
    )
    values = [event.get(field) for field in fields]
    values[-2:] = [int(bool(value)) for value in values[-2:]]
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            f"INSERT OR IGNORE INTO anonymous_learning_questions ({', '.join(fields)}) "
            f"VALUES ({', '.join('?' for _ in fields)})",
            values,
        )
        return cursor.rowcount > 0


def get_learning_statistics(practice_id, start_date, end_date):
    with closing(get_connection()) as conn:
        sessions = conn.execute(
            "SELECT * FROM anonymous_learning_sessions WHERE practice_id = ?",
            (int(practice_id),),
        ).fetchall()
        questions = conn.execute(
            "SELECT * FROM anonymous_learning_questions WHERE practice_id = ?",
            (int(practice_id),),
        ).fetchall()
    return {
        "sessions": [dict(item) for item in sessions if in_kst_period(item["started_at"], start_date, end_date)],
        "questions": [dict(item) for item in questions if in_kst_period(item["occurred_at"], start_date, end_date)],
    }


def record_question_answer(record):
    if not is_safe_question_answer_record(record):
        return False
    fields = (
        "event_id", "practice_id", "occurred_at", "stage_index", "stage_title",
        "step_index", "step_title", "question_type", "student_question", "ai_answer",
        "has_image", "ai_response_success", "review_status", "retention_until", "schema_version",
    )
    values = [record.get(field) for field in fields]
    values[10:12] = [int(bool(value)) for value in values[10:12]]
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            f"INSERT OR IGNORE INTO learning_question_answers "
            f"({', '.join(fields)}, keywords_json) VALUES "
            f"({', '.join('?' for _ in fields)}, ?)",
            values + [json.dumps(record.get("keywords", []), ensure_ascii=False)],
        )
        return cursor.rowcount > 0


def get_question_answers(practice_id, start_date, end_date):
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT qa.*, r.comment AS teacher_comment, r.apply_to_ai, "
            "r.guidance_id, r.author_email AS review_author_email, "
            "r.version AS review_version, r.updated_at AS review_updated_at, "
            "r.review_status AS saved_review_status, g.scope AS guidance_scope, "
            "g.stage_title AS guidance_stage_title, "
            "g.question_type AS guidance_question_type "
            "FROM learning_question_answers qa LEFT JOIN teacher_qa_reviews r "
            "ON r.event_id = qa.event_id LEFT JOIN practice_guidance_instructions g "
            "ON g.id = r.guidance_id WHERE qa.practice_id = ?",
            (int(practice_id),),
        ).fetchall()
    result = []
    for row in rows:
        if not in_kst_period(row["occurred_at"], start_date, end_date):
            continue
        item = dict(row)
        item["keywords"] = json.loads(item.pop("keywords_json"))
        item["has_image"] = bool(item["has_image"])
        item["ai_response_success"] = bool(item["ai_response_success"])
        item["review_status"] = normalized_review_status(
            item.pop("saved_review_status") or item.get("review_status")
        )
        item["apply_to_ai"] = bool(item.get("apply_to_ai"))
        result.append(item)
    return result


def save_question_review(
    practice_id, event_id, comment, review_status, apply_to_ai, scope,
    stage_title, question_type, actor, expected_version=None,
):
    comment = safe_teacher_text(comment)
    review_status = normalized_review_status(review_status)
    if apply_to_ai:
        if not comment:
            raise ValueError("AI 답변에 반영하려면 교사 코멘트를 입력해 주세요.")
        validate_scope(scope, stage_title, question_type)
    with closing(get_connection()) as conn, conn:
        question = conn.execute(
            "SELECT event_id FROM learning_question_answers WHERE event_id = ? AND practice_id = ?",
            (event_id, int(practice_id)),
        ).fetchone()
        if not question:
            raise ValueError("질문·답변 기록을 찾을 수 없습니다.")
        current = conn.execute(
            "SELECT * FROM teacher_qa_reviews WHERE event_id = ?", (event_id,)
        ).fetchone()
        current_version = int(current["version"]) if current else None
        if current_version != expected_version:
            raise ReviewConflictError("다른 교사가 먼저 검토 내용을 변경했습니다.")
        guidance_id = current["guidance_id"] if current else None
        if apply_to_ai:
            guidance_id = guidance_id or f"review-{event_id}"
            guidance = conn.execute(
                "SELECT version FROM practice_guidance_instructions WHERE id = ?", (guidance_id,)
            ).fetchone()
            if guidance:
                conn.execute(
                    "UPDATE practice_guidance_instructions SET content = ?, scope = ?, "
                    "stage_title = ?, question_type = ?, active = 1, author_uid = ?, "
                    "author_email = ?, version = version + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (comment, scope, stage_title, question_type, actor["uid"], actor["email"], guidance_id),
                )
            else:
                conn.execute(
                    "INSERT INTO practice_guidance_instructions "
                    "(id, practice_id, source_event_id, content, scope, stage_title, question_type, "
                    "active, author_uid, author_email) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                    (guidance_id, int(practice_id), event_id, comment, scope, stage_title,
                     question_type, actor["uid"], actor["email"]),
                )
        elif guidance_id:
            conn.execute(
                "UPDATE practice_guidance_instructions SET active = 0, version = version + 1, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?", (guidance_id,)
            )
        version = (current_version or 0) + 1
        if current:
            conn.execute(
                "UPDATE teacher_qa_reviews SET comment = ?, review_status = ?, apply_to_ai = ?, "
                "guidance_id = ?, author_uid = ?, author_email = ?, version = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE event_id = ?",
                (comment, review_status, int(bool(apply_to_ai)), guidance_id, actor["uid"],
                 actor["email"], version, event_id),
            )
        else:
            conn.execute(
                "INSERT INTO teacher_qa_reviews (event_id, practice_id, comment, review_status, "
                "apply_to_ai, guidance_id, author_uid, author_email, version) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (event_id, int(practice_id), comment, review_status, int(bool(apply_to_ai)),
                 guidance_id, actor["uid"], actor["email"], version),
            )
    return version


def delete_question_review(practice_id, event_id, actor, expected_version):
    with closing(get_connection()) as conn, conn:
        current = conn.execute(
            "SELECT * FROM teacher_qa_reviews WHERE event_id = ? AND practice_id = ?",
            (event_id, int(practice_id)),
        ).fetchone()
        if not current:
            return False
        if int(current["version"]) != expected_version:
            raise ReviewConflictError("다른 교사가 먼저 검토 내용을 변경했습니다.")
        if current["guidance_id"]:
            conn.execute(
                "UPDATE practice_guidance_instructions SET active = 0, version = version + 1, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?", (current["guidance_id"],)
            )
        conn.execute("DELETE FROM teacher_qa_reviews WHERE event_id = ?", (event_id,))
        return True


def list_guidance_instructions(practice_id):
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT g.*, qa.student_question, qa.ai_answer, qa.keywords_json, "
            "qa.stage_title AS source_stage_title, qa.question_type AS source_question_type "
            "FROM practice_guidance_instructions g LEFT JOIN learning_question_answers qa "
            "ON qa.event_id = g.source_event_id WHERE g.practice_id = ? ORDER BY g.updated_at DESC",
            (int(practice_id),),
        ).fetchall()
    result = []
    for row in rows:
        item = {**dict(row), "active": bool(row["active"])}
        item["keywords"] = json.loads(item.pop("keywords_json") or "[]")
        item["stage_title"] = item.get("source_stage_title") or item.get("stage_title")
        item["question_type"] = item.get("source_question_type") or item.get("question_type")
        result.append(item)
    return result


def save_guidance_instruction(
    practice_id, instruction_id, content, scope, stage_title, question_type,
    active, actor, expected_version=None,
):
    content = safe_teacher_text(content, required=True)
    validate_scope(scope, stage_title, question_type)
    instruction_id = instruction_id or uuid.uuid4().hex
    with closing(get_connection()) as conn, conn:
        current = conn.execute(
            "SELECT * FROM practice_guidance_instructions WHERE id = ? AND practice_id = ?",
            (instruction_id, int(practice_id)),
        ).fetchone()
        current_version = int(current["version"]) if current else None
        if current_version != expected_version:
            raise GuidanceConflictError("다른 교사가 먼저 지도 지침을 변경했습니다.")
        version = (current_version or 0) + 1
        if current:
            conn.execute(
                "UPDATE practice_guidance_instructions SET content = ?, scope = ?, stage_title = ?, "
                "question_type = ?, active = ?, author_uid = ?, author_email = ?, version = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (content, scope, stage_title, question_type, int(bool(active)), actor["uid"],
                 actor["email"], version, instruction_id),
            )
        else:
            conn.execute(
                "INSERT INTO practice_guidance_instructions (id, practice_id, content, scope, "
                "stage_title, question_type, active, author_uid, author_email, version) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (instruction_id, int(practice_id), content, scope, stage_title, question_type,
                 int(bool(active)), actor["uid"], actor["email"], version),
            )
    return instruction_id, version


def delete_guidance_instruction(practice_id, instruction_id, expected_version):
    with closing(get_connection()) as conn, conn:
        current = conn.execute(
            "SELECT version FROM practice_guidance_instructions WHERE id = ? AND practice_id = ?",
            (instruction_id, int(practice_id)),
        ).fetchone()
        if not current:
            return False
        if int(current["version"]) != expected_version:
            raise GuidanceConflictError("다른 교사가 먼저 지도 지침을 변경했습니다.")
        conn.execute("DELETE FROM practice_guidance_instructions WHERE id = ?", (instruction_id,))
        conn.execute(
            "UPDATE teacher_qa_reviews SET apply_to_ai = 0, guidance_id = NULL, "
            "version = version + 1, updated_at = CURRENT_TIMESTAMP WHERE guidance_id = ?",
            (instruction_id,),
        )
        return True


def get_active_guidance_instructions(practice_id, stage_title=None, question_type=None):
    return select_guidance(list_guidance_instructions(practice_id), stage_title, question_type)


def get_relevant_improvement_cases(
    practice_id, question, conversation_context="", stage_title=None, question_type=None,
):
    return select_improvement_cases(
        list_guidance_instructions(practice_id), question, conversation_context,
        stage_title, question_type,
    )


def save_safety_checklist(practice_id, items, expected_version=None):
    errors = validate_items(items)
    if errors:
        raise ValueError(" ".join(errors))
    normalized = cleaned_items(items)
    with closing(get_connection()) as conn, conn:
        row = conn.execute(
            "SELECT version FROM practice_safety_checklists WHERE practice_id = ?",
            (practice_id,),
        ).fetchone()
        if row is None:
            if expected_version is not None:
                raise SafetyChecklistConflictError("저장된 안전 체크리스트가 변경되었습니다.")
            version = 1
            conn.execute(
                """
                INSERT INTO practice_safety_checklists (practice_id, items_json, version)
                VALUES (?, ?, ?)
                """,
                (practice_id, json.dumps(normalized, ensure_ascii=False), version),
            )
        else:
            current_version = int(row["version"])
            if expected_version != current_version:
                raise SafetyChecklistConflictError("다른 교사가 먼저 안전 체크리스트를 저장했습니다.")
            version = current_version + 1
            conn.execute(
                """
                UPDATE practice_safety_checklists
                SET items_json = ?, version = ?, updated_at = CURRENT_TIMESTAMP
                WHERE practice_id = ?
                """,
                (json.dumps(normalized, ensure_ascii=False), version, practice_id),
            )
    return version


def _publish_requirements(conn, practice_id):
    practice = conn.execute(
        "SELECT * FROM practices WHERE id = ?", (practice_id,)
    ).fetchone()
    if not practice:
        raise ValueError("실습을 찾을 수 없습니다.")
    files = conn.execute(
        "SELECT * FROM practice_files WHERE practice_id = ?", (practice_id,)
    ).fetchall()
    stage_plan = conn.execute(
        "SELECT 1 FROM practice_stage_plans WHERE practice_id = ?", (practice_id,)
    ).fetchone()
    safety_checklist = conn.execute(
        "SELECT 1 FROM practice_safety_checklists WHERE practice_id = ?", (practice_id,)
    ).fetchone()
    return publication_requirements(
        dict(practice), [dict(item) for item in files], stage_plan, safety_checklist
    )


def get_publish_requirements(practice_id):
    with closing(get_connection()) as conn:
        return _publish_requirements(conn, practice_id)


def set_practice_published(practice_id, published):
    with closing(get_connection()) as conn, conn:
        if published:
            require_publishable(_publish_requirements(conn, practice_id))
        elif not conn.execute(
            "SELECT 1 FROM practices WHERE id = ?", (practice_id,)
        ).fetchone():
            raise ValueError("실습을 찾을 수 없습니다.")
        conn.execute(
            "UPDATE practices SET is_published = ? WHERE id = ?",
            (int(bool(published)), practice_id),
        )
        return True
