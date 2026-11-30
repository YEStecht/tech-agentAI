"""Class dashboard layout and query boundaries with mocked services."""

from contextlib import nullcontext
from io import BytesIO
import os
import unittest
from unittest.mock import patch

from PIL import Image
from streamlit.testing.v1 import AppTest

import help_request_ui as ui


SOURCE = """
from help_request_ui import render_help_management
render_help_management("mock-token", {"role": "admin"})
"""


class ClassDashboardTest(unittest.TestCase):
    def test_visible_class_settings_save_before_start(self):
        with (
            patch.object(ui, "list_practices", return_value=[{"id": 1, "title": "로봇 조립"}]),
            patch.object(ui, "get_active_help_session", return_value=None),
            patch.object(ui, "get_help_settings", return_value={}),
            patch.object(ui, "get_ai_service_status", return_value={
                "enabled": True, "today_count": 5, "active_classes": 0,
            }),
            patch.object(ui, "save_help_settings") as save,
            patch.object(ui, "start_help_session") as start,
        ):
            app = AppTest.from_string(SOURCE).run(timeout=12)
            self.assertEqual("학급 또는 수업 구분명", app.text_input[0].label)
            self.assertFalse(any("도움 요청 설정" in expander.label for expander in app.expander))
            app.text_input[0].set_value("2학년 3반")
            app.toggle[0].set_value(True)
            app.number_input[0].set_value(5)
            app.number_input[1].set_value(4)
            next(item for item in app.button if item.label == "설정 저장").click().run()
            save.assert_called_once_with(1, True, "2학년 3반", 5, 4)
            start.assert_not_called()
            next(item for item in app.button if item.label == "수업 시작").click().run()
            start.assert_called_once_with(1)

    def test_qr_is_available_without_a_class_and_only_encodes_a_site(self):
        with (
            patch.dict(os.environ, {"STUDENT_APP_URL": "https://example.org/?code=ABC123"}),
            patch.object(ui, "list_practices", return_value=[]),
            patch.object(ui, "get_ai_service_status", return_value={
                "enabled": False, "today_count": 0, "active_classes": 0,
            }),
            patch.object(ui, "get_active_help_session") as get_session,
        ):
            app = AppTest.from_string(SOURCE).run(timeout=12)
            self.assertFalse(app.exception)
            self.assertTrue(any("미발급" in item.value for item in app.caption))
            self.assertEqual([ui.STUDENT_APP_URL], [item.value for item in app.code])
            self.assertEqual("QR PNG 다운로드", app.get("download_button")[0].proto.label)
            self.assertTrue(any(item.label == "QR 확대 보기" for item in app.expander))
            get_session.assert_not_called()
            qr = ui._student_qr(ui._student_site())
            self.assertEqual("PNG", Image.open(BytesIO(qr)).format)
            self.assertIs(qr, ui._student_qr(ui.STUDENT_APP_URL))

    def test_active_class_fetches_one_queue_for_count_and_rows(self):
        session = {
            "id": "class-1", "join_code": "ABC123", "class_label": "1학년",
            "group_count": 4, "max_seats": 5, "started_at": "2026-11-30T10:00:00Z",
        }
        request = {
            "id": "request-1", "group_number": 2, "seat_number": 3,
            "stage_title": "준비", "step_title": "도구 확인", "requested_at": "2026-11-30T10:00:00Z",
        }
        queue_rows = [request]
        with (
            patch.object(ui, "list_practices", return_value=[{"id": 1, "title": "로봇 조립"}]),
            patch.object(ui, "get_active_help_session", return_value=session),
            patch.object(ui, "get_help_settings", return_value={"enabled": True}),
            patch.object(ui, "get_ai_service_status", return_value={
                "enabled": True, "today_count": 8, "active_classes": 3,
            }) as get_status,
            patch.object(ui, "list_pending_help_requests", side_effect=lambda _: list(queue_rows)) as queue,
            patch.object(ui, "authenticated_actor_context", return_value=nullcontext()) as verify,
        ):
            app = AppTest.from_string(SOURCE).run(timeout=12)
            self.assertFalse(app.exception)
            self.assertEqual("1", next(item.value for item in app.metric if item.label == "대기 중인 도움 요청"))
            self.assertTrue(any("도구 확인" in item.value for item in app.text))
            self.assertEqual(1, len(app.get("download_button")))
            self.assertTrue(any(item.label == "해결 완료" for item in app.button))
            self.assertFalse(any(item.label == "도움 요청 목록" for item in app.expander))
            self.assertFalse(app.toast)
            verify.assert_called_once_with("mock-token")
            queue.assert_called_once_with("class-1")
            get_status.assert_called_once()

            queue_rows.extend([
                {**request, "id": "request-2", "seat_number": 4},
                {**request, "id": "request-3", "seat_number": 5},
            ])
            app.run()
            self.assertEqual([
                "도움 요청 · 1학년 · 2모둠 · 4번 좌석",
                "도움 요청 · 1학년 · 2모둠 · 5번 좌석",
            ], [item.value for item in app.toast])
            self.assertEqual(3, sum(item.label == "해결 완료" for item in app.button))
            app.run()
            self.assertFalse(app.toast)
            self.assertEqual(3, sum(item.label == "해결 완료" for item in app.button))

            queue_rows.clear()
            app.run()
            self.assertFalse(app.toast)
            self.assertTrue(any(item.value == "기다리는 학생이 없습니다." for item in app.caption))
            self.assertEqual("0", next(item.value for item in app.metric if item.label == "대기 중인 도움 요청"))
            self.assertEqual(4, queue.call_count)
