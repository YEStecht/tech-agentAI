"""Deployment secrets, access-code, and paid-call guard tests."""

from concurrent.futures import ThreadPoolExecutor
import tempfile
from threading import Barrier
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import firebase_client
import firestore_database
import sqlite_database
from ai_usage import AIUsageLimitError, Limits
from help_request_service import new_code
from test_database_backends import FakeClient


class FirebaseSecretsTest(unittest.TestCase):
    def test_streamlit_service_account_is_passed_without_a_file(self):
        secret = {"project_id": "test-project", "client_email": "service@example.invalid",
                  "private_key": "-----BEGIN PRIVATE KEY-----\\nexample\\n-----END PRIVATE KEY-----\\n"}
        certificate = object()
        with (patch("streamlit.secrets", {"firebase_service_account": secret}),
              patch.object(firebase_client.credentials, "Certificate", return_value=certificate) as make,
              patch.object(firebase_client.firebase_admin, "initialize_app", return_value="app") as initialize):
            self.assertEqual("app", firebase_client._initialize_firebase_app())
        self.assertIn("\n", make.call_args.args[0]["private_key"])
        initialize.assert_called_once_with(certificate)

    def test_invalid_cloud_secret_fails_closed_without_fallback(self):
        with (patch("streamlit.secrets", {"firebase_service_account": {"project_id": "x"}}),
              patch.object(firebase_client.firebase_admin, "initialize_app") as initialize):
            with self.assertRaisesRegex(RuntimeError, "firebase_service_account"):
                firebase_client._initialize_firebase_app()
        initialize.assert_not_called()


class ClassCodeTest(unittest.TestCase):
    def test_codes_are_six_random_safe_characters(self):
        values = {new_code() for _ in range(20)}
        self.assertEqual(20, len(values))
        self.assertTrue(all(len(value) == 6 and value.isalnum() for value in values))

    def test_ai_management_is_integrated_into_class_page(self):
        base = Path(__file__).resolve().parent
        teacher = (base / "teacher.py").read_text(encoding="utf-8")
        class_ui = (base / "help_request_ui.py").read_text(encoding="utf-8")
        self.assertNotIn('"🛡️ AI 서비스 관리"', teacher)
        self.assertIn("전체 AI 이용 중지", class_ui)
        self.assertIn("get_ai_service_status", class_ui)


class SQLiteUsageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(sqlite_database, "DB_PATH", Path(self.temp.name) / "usage.db")
        self.path_patch.start()
        sqlite_database.init_db()
        self.practice_id = sqlite_database.create_practice("class")
        with closing(sqlite_database.get_connection()) as connection, connection:
            connection.execute("UPDATE practices SET is_published=1 WHERE id=?", (self.practice_id,))
        sqlite_database.save_help_settings(self.practice_id, "teacher", False, "1반", 1, 1)
        self.class_session = sqlite_database.start_help_session(
            self.practice_id, "teacher", "teacher@example.invalid", "school"
        )

    def tearDown(self):
        self.path_patch.stop()
        self.temp.cleanup()

    def test_all_limits_duplicate_and_day_reset(self):
        limits = Limits(2, 3, 4)
        reserve = sqlite_database.reserve_ai_request
        args = (self.class_session["id"], self.practice_id)
        reserve("one", "r1", "2026-11-29T10:00:00+09:00", "2026-11-29", limits, *args)
        with self.assertRaises(AIUsageLimitError):
            reserve("one", "r1", "2026-11-29T10:00:01+09:00", "2026-11-29", limits, *args)
        reserve("one", "r2", "2026-11-29T10:00:02+09:00", "2026-11-29", limits, *args)
        with self.assertRaisesRegex(AIUsageLimitError, "빠릅니다"):
            reserve("one", "r3", "2026-11-29T10:00:03+09:00", "2026-11-29", limits, *args)
        reserve("one", "r3", "2026-11-29T10:01:00+09:00", "2026-11-29", limits, *args)
        with self.assertRaisesRegex(AIUsageLimitError, "오늘 사용할"):
            reserve("one", "r4", "2026-11-29T10:02:00+09:00", "2026-11-29", limits, *args)
        reserve("two", "r4", "2026-11-29T10:02:00+09:00", "2026-11-29", limits, *args)
        with self.assertRaisesRegex(AIUsageLimitError, "전체"):
            reserve("three", "r5", "2026-11-29T10:02:00+09:00", "2026-11-29", limits, *args)
        self.assertTrue(reserve("one", "r5", "2026-11-30T00:00:00+09:00", "2026-11-30", limits, *args))

    def test_simultaneous_duplicate_and_global_quota_reservations(self):
        ids = ["same-id", "same-id", "other-a", "other-b"]
        ready = Barrier(len(ids), timeout=10)

        def reserve(request_id):
            ready.wait()
            try:
                return sqlite_database.reserve_ai_request(
                    request_id, request_id, "2026-11-29T10:00:00+09:00", "2026-11-29",
                    Limits(5, 30, 2), self.class_session["id"], self.practice_id,
                )
            except AIUsageLimitError:
                return False

        with ThreadPoolExecutor(max_workers=len(ids)) as pool:
            accepted = list(pool.map(reserve, ids))
        self.assertEqual(2, sum(accepted))
        self.assertLessEqual(sum(accepted[:2]), 1)
        self.assertEqual(2, sqlite_database.get_ai_service_status("2026-11-29")["today_count"])

    def test_class_end_private_practice_and_admin_stop_block_ai(self):
        limits = Limits(5, 30, 300)
        args = (self.class_session["id"], self.practice_id)
        sqlite_database.set_ai_service_enabled(False, {"role": "admin", "uid": "admin"})
        with self.assertRaisesRegex(AIUsageLimitError, "중지"):
            sqlite_database.reserve_ai_request("one", "x1", "2026-11-29T10:00:00+09:00",
                                               "2026-11-29", limits, *args)
        with self.assertRaises(PermissionError):
            sqlite_database.set_ai_service_enabled(True, {"role": "teacher", "uid": "teacher"})
        sqlite_database.set_ai_service_enabled(True, {"role": "admin", "uid": "admin"})
        other = sqlite_database.create_practice("other")
        with closing(sqlite_database.get_connection()) as connection, connection:
            connection.execute("UPDATE practices SET is_published=1 WHERE id=?", (other,))
        with self.assertRaisesRegex(AIUsageLimitError, "권한"):
            sqlite_database.reserve_ai_request("one", "x2", "2026-11-29T10:00:01+09:00",
                                               "2026-11-29", limits,
                                               self.class_session["id"], other)
        sqlite_database.end_help_session(self.class_session["id"])
        with self.assertRaisesRegex(AIUsageLimitError, "수업"):
            sqlite_database.reserve_ai_request("one", "x3", "2026-11-29T10:00:02+09:00",
                                               "2026-11-29", limits, *args)

    def test_class_code_join_invalid_and_expired(self):
        self.assertEqual(self.class_session["id"], sqlite_database.join_class_session(
            self.class_session["join_code"]
        )["id"])
        self.assertIsNone(sqlite_database.join_class_session("BAD999"))
        with closing(sqlite_database.get_connection()) as connection, connection:
            connection.execute(
                "UPDATE help_class_sessions SET expires_at=? WHERE id=?",
                ("2000-01-01T00:00:00+00:00", self.class_session["id"]),
            )
        self.assertIsNone(sqlite_database.join_class_session(self.class_session["join_code"]))


class FirestoreUsageTest(unittest.TestCase):
    def test_class_authority_quota_and_admin_stop_share_firestore(self):
        client = FakeClient()
        with (patch.object(firestore_database, "get_firestore_client", return_value=client),
              patch.object(firestore_database.firestore, "transactional", side_effect=lambda fn: fn),
              patch.object(firestore_database.sqlite_database, "get_next_id_floor", return_value=1)):
            practice_id = firestore_database.create_practice("class", school_id="school")
            client.collection("practices").document(str(practice_id)).set(
                {"is_published": True}, merge=True
            )
            firestore_database.save_help_settings(practice_id, "teacher", False, "1반", 1, 1)
            session = firestore_database.start_help_session(
                practice_id, "teacher", "teacher@example.invalid", "school"
            )
            limits = Limits(5, 30, 300)
            self.assertTrue(firestore_database.reserve_ai_request(
                "student", "request-1", "2026-11-29T10:00:00+09:00", "2026-11-29",
                limits, session["id"], practice_id,
            ))
            self.assertEqual(1, firestore_database.get_ai_service_status("2026-11-29")["today_count"])
            with self.assertRaises(PermissionError):
                firestore_database.set_ai_service_enabled(False, {"role": "teacher", "uid": "teacher"})
            firestore_database.set_ai_service_enabled(False, {"role": "admin", "uid": "admin"})
            with self.assertRaisesRegex(AIUsageLimitError, "중지"):
                firestore_database.reserve_ai_request(
                    "student", "request-2", "2026-11-29T10:00:01+09:00", "2026-11-29",
                    limits, session["id"], practice_id,
                )


if __name__ == "__main__":
    unittest.main()
