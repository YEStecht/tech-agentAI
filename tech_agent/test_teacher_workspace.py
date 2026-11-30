"""Teacher workspace tests with temporary SQLite and mocked external services."""

from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

import practice_management_ui as management
import publication_ui
import safety_ui
import sqlite_database as db
import stage_ui
import teacher_permissions_ui as permissions
from auth import AuthenticationError
from test_publication import STAGES


ACTOR = {"uid": "admin", "email": "admin@example.com", "role": "admin", "school_id": "school"}
RULES = [{
    "question": "작업 전에 보안경을 착용합니다.", "question_type": "yes_no",
    "options": ["예", "아니오"], "answer": 0, "explanation": "눈을 보호합니다.",
    "origin": "ai_suggested", "source": "",
}]


def button(app, name):
    return next(widget for widget in app.button if widget.label == name or widget.key == name)


class PracticeWorkspaceTest(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.object(db, "DB_PATH", Path(directory) / "workspace.db"))
        db.init_db()
        for module, names in (
            (management, (
                "add_practice_file", "create_practice", "get_practice", "get_practice_file",
                "get_publish_requirements", "list_practice_files", "list_practices", "remove_practice_file",
                "set_vector_store", "update_practice",
            )),
            (stage_ui, ("get_practice", "list_practice_files", "get_stage_plan", "save_stage_plan")),
            (safety_ui, ("get_practice", "list_practice_files", "get_safety_checklist", "save_safety_checklist")),
            (publication_ui, ("set_practice_published",)),
        ):
            for name in names:
                stack.enter_context(patch.object(module, name, getattr(db, name)))
        self.index = stack.enter_context(patch.object(management, "upload_and_index", side_effect=lambda _, name, data: {
            "openai_file_id": f"file_{name}", "vector_store_file_id": f"vector_{name}", "status": "completed",
        }))
        self.store = stack.enter_context(patch.object(management, "create_vector_store", return_value="vs_test"))
        self.stages = stack.enter_context(patch.object(stage_ui, "generate_stage_draft", return_value={"stages": deepcopy(STAGES)}))
        self.safety = stack.enter_context(patch.object(safety_ui, "generate_safety_checklist", return_value={"items": deepcopy(RULES)}))

    def open(self):
        return AppTest.from_string(
            f"from practice_management_ui import render_practice_management\nrender_practice_management({ACTOR!r})"
        ).run(timeout=12)

    def test_registration_resume_failure_and_explicit_publication(self):
        app = self.open()
        button(app, "＋ 새 실습 등록").click().run()
        button(app, "기본 정보 저장").click().run()
        self.assertTrue(app.warning)
        self.assertEqual(("register", None, 1), app.session_state.practice_workspace)
        app.text_input[0].set_value("조립 실습")
        app.text_area[0].set_value("안전한 제작")
        button(app, "기본 정보 저장").click().run()
        practice_id = db.list_practices()[0]["id"]
        self.assertEqual(("register", practice_id, 2), app.session_state.practice_workspace)
        self.assertTrue(button(app, "자료 등록 완료").disabled)
        for name in ("lesson.txt", "safety.txt"):
            app.file_uploader[0].upload(name, b"mock indexed material", "text/plain").run()
            button(app, "자료 업로드 및 RAG 색인").click().run()
            self.assertEqual(2, app.session_state.practice_workspace[-1])
            app.run()
        self.assertEqual(2, self.index.call_count)
        self.store.assert_called_once()
        button(app, "자료 등록 완료").click().run()
        self.assertEqual(3, app.session_state.practice_workspace[-1])
        app = self.open()
        button(app, f"resume_practice_{practice_id}").click().run()
        self.assertEqual(3, app.session_state.practice_workspace[-1])
        button(app, "✨ AI 제작 단계 초안 생성").click().run()
        next(field for field in app.text_input if field.key.startswith("stage_title_")).set_value("편집한 단계")
        button(app, "← 이전 단계").click().run()
        button(app, "자료 등록 완료").click().run()
        self.assertEqual("편집한 단계", next(field.value for field in app.text_input if field.key.startswith("stage_title_")))
        with patch.object(stage_ui, "save_stage_plan", side_effect=ValueError("mock save failure")):
            button(app, "💾 제작 단계 저장").click().run()
        self.assertEqual(3, app.session_state.practice_workspace[-1])
        self.assertIsNone(db.get_stage_plan(practice_id))
        button(app, "💾 제작 단계 저장").click().run()
        self.assertEqual(4, app.session_state.practice_workspace[-1])
        button(app, "✨ AI 안전 수칙 생성").click().run()
        self.assertIsNone(db.get_safety_checklist(practice_id))
        button(app, "💾 안전 수칙 저장").click().run()
        self.assertEqual(5, app.session_state.practice_workspace[-1])
        self.assertEqual(0, db.get_practice(practice_id)["is_published"])
        button(app, "실습 공개").click().run()
        self.assertEqual(0, db.get_practice(practice_id)["is_published"])
        button(app, "전환 확인").click().run()
        self.assertNotIn("practice_workspace", app.session_state)
        self.assertEqual(1, db.get_practice(practice_id)["is_published"])
        self.stages.assert_called_once()
        self.safety.assert_called_once()

    def test_direct_edit_preserves_draft_and_blocks_unready_publication(self):
        practice_id = db.create_practice("기존 실습")
        app = self.open()
        button(app, f"edit_practice_{practice_id}").click().run()
        app.text_input[0].set_value("새 이름")
        app.segmented_control[0].set_value(5).run()
        self.assertTrue(button(app, "실습 공개").disabled)
        app.segmented_control[0].set_value(1).run()
        self.assertEqual("새 이름", app.text_input[0].value)
        button(app, "기본 정보 저장").click().run()
        self.assertEqual("새 이름", db.get_practice(practice_id)["title"])
        self.assertEqual(("edit", practice_id, 1), app.session_state.practice_workspace)
        self.stages.assert_not_called()
        self.index.assert_not_called()


class TeacherPermissionsViewTest(unittest.TestCase):
    def test_filters_protection_confirmation_and_revalidation_failure(self):
        teachers = [
            {"id": "root", "email": "root@example.com", "role": "super_admin", "active": True},
            {"id": "me", "email": ACTOR["email"], "role": "admin", "active": True},
            {"id": "one", "email": "first@example.com", "role": "teacher", "active": False},
            {"id": "two", "email": "second@example.com", "role": "teacher", "active": True},
        ]
        role_change, activate, delete = Mock(), Mock(), Mock(side_effect=AuthenticationError("권한 변경됨"))
        with (
            patch.object(permissions, "list_teachers", return_value=teachers),
            patch.object(permissions, "set_teacher_role", role_change),
            patch.object(permissions, "set_teacher_active", activate),
            patch.object(permissions, "delete_teacher", delete),
        ):
            app = AppTest.from_string(
                f"from teacher_permissions_ui import render_teacher_permissions\nrender_teacher_permissions({ACTOR!r})"
            ).run()
            self.assertFalse(any(widget.key in {"teacher_role_root", "teacher_role_me"} for widget in app.button))
            app.text_input[0].set_value("EXAMPLE")
            app.selectbox[0].select("일반 교사")
            app.selectbox[1].select("비활성")
            app.run()
            self.assertEqual(["first@example.com"], [item.value for item in app.text])
            button(app, "teacher_role_one").click().run()
            role_change.assert_not_called()
            button(app, "teacher_confirm_one").click().run()
            role_change.assert_called_once_with(ACTOR, "first@example.com", "admin")
            button(app, "teacher_active_one").click().run()
            activate.assert_not_called()
            button(app, "teacher_confirm_one").click().run()
            activate.assert_called_once_with(ACTOR, "first@example.com", True)
            button(app, "teacher_delete_one").click().run()
            delete.assert_not_called()
            button(app, "teacher_confirm_one").click().run()
            self.assertTrue(any(item.value == "권한 변경됨" for item in app.error))
