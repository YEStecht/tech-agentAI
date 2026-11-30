"""Isolated safety checklist tests."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import firestore_database as firestore_db
import safety_generator
import sqlite_database as sqlite_db
from safety_editor import (
    SafetyChecklistConflictError, add_item, cleaned_items, delete_item,
    is_choice_checklist, is_correct_choice, move_item, validate_items,
)
from test_database_backends import FakeClient


ITEMS = [
    {"question": "보안경을 착용했나요?", "origin": "source", "source": "슬라이드 2"},
    {"question": "교사의 확인을 받았나요?", "origin": "ai_suggested", "source": ""},
    {"question": "작업 공간을 확인했나요?", "origin": "teacher_added", "source": ""},
]
CHOICE_ITEMS = [
    {
        "question": "보안경을 착용해야 하나요?", "question_type": "yes_no",
        "options": ["예", "아니오"], "answer": 0,
        "explanation": "보안경은 눈을 파편으로부터 보호합니다.",
        "origin": "source", "source": "슬라이드 2",
    },
    {
        "question": "도구가 고장 났을 때 알맞은 행동은?", "question_type": "multiple_choice",
        "options": ["계속 사용한다", "교사에게 알린다", "친구에게 준다"], "answer": 1,
        "explanation": "사용을 멈추고 교사에게 알려야 합니다.",
        "origin": "ai_suggested", "source": "",
    },
]


class SafetyEditorTest(unittest.TestCase):
    def test_editing_and_validation(self):
        items = []
        add_item(items)
        self.assertEqual("teacher_added", items[0]["origin"])
        items[0]["question"] = "직접 추가한 질문인가요?"
        items[0]["explanation"] = "안전 행동을 확인합니다."
        self.assertEqual([], validate_items(items))
        items.extend(cleaned_items(ITEMS[:2]))
        self.assertTrue(move_item(items, 2, -1))
        delete_item(items, 1)
        self.assertEqual(2, len(items))

    def test_choice_validation_and_legacy_detection(self):
        self.assertTrue(is_choice_checklist(CHOICE_ITEMS))
        self.assertFalse(is_choice_checklist(ITEMS))
        shuffled = list(reversed(CHOICE_ITEMS[1]["options"]))
        self.assertEqual("친구에게 준다", shuffled[0])
        self.assertTrue(is_correct_choice(CHOICE_ITEMS[1], "교사에게 알린다"))
        self.assertFalse(is_correct_choice(CHOICE_ITEMS[1], shuffled[0]))
        invalid = deepcopy(CHOICE_ITEMS)
        invalid[0]["answer"] = 2
        invalid[1]["options"] = ["하나"]
        errors = validate_items(invalid)
        self.assertTrue(any("정답" in error for error in errors))
        self.assertTrue(any("2~4개" in error for error in errors))

    def test_source_requires_evidence(self):
        items = [{"question": "확인했나요?", "origin": "source", "source": ""}]
        self.assertTrue(any("자료 근거" in error for error in validate_items(items)))
        items[0]["origin"] = "ai_suggested"
        self.assertEqual([], validate_items(items))
        items[0]["origin"] = "invalid"
        self.assertTrue(any("구분" in error for error in validate_items(items)))


class SafetyBackendTest(unittest.TestCase):
    def test_sqlite_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sqlite_db, "DB_PATH", Path(directory) / "test.db"):
                sqlite_db.init_db()
                practice_id = sqlite_db.create_practice("test")
                self.assertEqual(1, sqlite_db.save_safety_checklist(practice_id, ITEMS))
                self.assertEqual(ITEMS, sqlite_db.get_safety_checklist(practice_id)["items"])
                self.assertEqual(2, sqlite_db.save_safety_checklist(practice_id, ITEMS, 1))
                with self.assertRaises(SafetyChecklistConflictError):
                    sqlite_db.save_safety_checklist(practice_id, ITEMS, 1)
                choice_practice_id = sqlite_db.create_practice("choice")
                sqlite_db.save_safety_checklist(choice_practice_id, CHOICE_ITEMS)
                self.assertEqual(
                    CHOICE_ITEMS, sqlite_db.get_safety_checklist(choice_practice_id)["items"]
                )

    def test_firestore_contract(self):
        client = FakeClient()
        with (
            patch.object(firestore_db, "get_firestore_client", return_value=client),
            patch.object(firestore_db.firestore, "transactional", side_effect=lambda fn: fn),
        ):
            self.assertEqual(1, firestore_db.save_safety_checklist(1, ITEMS))
            self.assertEqual(ITEMS, firestore_db.get_safety_checklist(1)["items"])
            self.assertEqual(2, firestore_db.save_safety_checklist(1, ITEMS, 1))
            with self.assertRaises(SafetyChecklistConflictError):
                firestore_db.save_safety_checklist(1, ITEMS, 1)
            firestore_db.save_safety_checklist(2, CHOICE_ITEMS)
            self.assertEqual(CHOICE_ITEMS, firestore_db.get_safety_checklist(2)["items"])


class SafetyGeneratorTest(unittest.TestCase):
    def test_file_search_and_origin_contract(self):
        captured = {}
        rules = [
            {**CHOICE_ITEMS[0], "question": "작업 전에 보안경을 착용합니다."},
            {**CHOICE_ITEMS[0], "question": "도구가 고장 나면 작업을 중단합니다."},
        ]

        class Responses:
            def create(self, **kwargs):
                captured.update(kwargs)
                return SimpleNamespace(
                    status="completed",
                    output=[SimpleNamespace(type="file_search_call", results=[{"id": "result"}])],
                    output_text=json.dumps({"items": rules}, ensure_ascii=False),
                )

        fake_client = SimpleNamespace(responses=Responses())
        with (
            patch.object(safety_generator, "get_practice", return_value={
                "title": "test", "description": "", "vector_store_id": "vs_test"
            }),
            patch.object(safety_generator, "get_setting", return_value="configured"),
            patch.object(safety_generator, "OpenAI", return_value=fake_client),
        ):
            result = safety_generator.generate_safety_checklist(1)
            self.assertEqual(rules, result["items"])
            self.assertEqual(["예", "아니오"], result["items"][0]["options"])
            self.assertTrue(all(item["answer"] == 0 for item in result["items"]))
            rules[:] = [
                {**CHOICE_ITEMS[0], "question": "  배선을 변경하기 전에   전원을 끕니다 ．\n "},
                {**CHOICE_ITEMS[0], "question": "이상 징후가 있으면 선생님께 알립니다"},
                {**CHOICE_ITEMS[0], "question": "물기가 남아 있는 손으로 전선을 만지지 않습니다!"},
            ]
            normalized = safety_generator.generate_safety_checklist(1)["items"]
            self.assertEqual([
                "배선을 변경하기 전에 전원을 끕니다.",
                "이상 징후가 있으면 선생님께 알립니다.",
                "물기가 남아 있는 손으로 전선을 만지지 않습니다.",
            ], [item["question"] for item in normalized])
            # A model response in the legacy format must not become a new draft.
            rules[:] = [CHOICE_ITEMS[1]]
            with self.assertRaisesRegex(ValueError, "O/X"):
                safety_generator.generate_safety_checklist(1)
        self.assertEqual(2, len(result["items"]))
        self.assertEqual("file_search", captured["tools"][0]["type"])
        self.assertEqual(["vs_test"], captured["tools"][0]["vector_store_ids"])
        self.assertNotIn("teacher_added", {item["origin"] for item in result["items"]})
        prompt = captured["input"]
        self.assertIn("'-ㅂ니다/-습니다'로 끝나는 평서문", prompt)
        self.assertIn("제작 정확도", prompt)
        self.assertIn("품질 점검과 안전 점검을", prompt)
        self.assertIn("위험 상황 대처", prompt)
        self.assertIn("한 질문에는 가급적 하나의 안전 점검 내용", prompt)
        self.assertIn("제작 결과만으로", prompt)
        self.assertIn("임의로 가정하지 않는다", prompt)
        self.assertIn("측정 정확성, 부품 완성, 조립 결과", prompt)
        self.assertIn("아직 만들지 않은 결과물", prompt)
        self.assertIn("재료의 취급 안전", prompt)
        self.assertIn("짧고 구체적인 한 문장", prompt)
        self.assertIn("기본 3~5개", prompt)
        self.assertIn("지식을 평가하는 시험", prompt)
        self.assertIn("개수를 채우기 위해 불필요한 문항", prompt)
        self.assertIn("과거형 점검이 아니라", prompt)
        self.assertIn('"했나요?", "사용했나요?", "확인했나요?"', prompt)
        self.assertIn("올바른 안전 행동만 제시", prompt)
        self.assertIn("자료에서 확인되는 작업 형태와 환경", prompt)
        self.assertIn("위험을 찾기 어렵다면", prompt)
        self.assertIn("실제로 발생할 가능성이 있는 주요 위험", prompt)
        self.assertIn("복장, 세부 안전 규정을", prompt)
        self.assertIn("실제로 필요한 안전 수칙과 보호구", prompt)
        self.assertIn('options ["예", "아니오"], answer 0', prompt)
        self.assertIn("중학생 눈높이의 짧고 자연스러운 문장", prompt)
        self.assertIn("긴 문장을 읽지 않고", prompt)
        self.assertIn("과거형을 현재형으로 바꾸는 데 그치지", prompt)
        self.assertIn("실습 종료 뒤의 상태", prompt)
        self.assertIn("추상적인 표현만 쓰지 말고", prompt)
        self.assertIn("실제 사고 예방과 직접 관련될 때만", prompt)

    def test_invalid_ai_payload_does_not_become_a_pledge(self):
        valid = {**CHOICE_ITEMS[0], "question": "배선을 변경하기 전에 전원을 끕니다."}
        cases = (
            (["wrong root"], "응답 구조"),
            ({"items": "wrong items"}, "응답 구조"),
            ({"items": [None]}, "문장·출처·해설"),
            ({"items": [{**valid, "options": ["아니오", "예"]}]}, "O/X"),
            ({"items": [{**valid, "answer": 1}]}, "O 정답"),
            ({"items": [{**valid, "answer": False}]}, "O 정답"),
            ({"items": [{**valid, "source": " "}]}, "자료 근거"),
            ({"items": [{**valid, "question": "전원을 끄나요?"}]}, "평서문"),
            ({"items": [{**valid, "question": "무엇을 해야 할까요? 전원을 끕니다."}]}, "평서문"),
            ({"items": [{**valid, "question": "젖은 손으로 전선을 만집니다."}]}, "위험하거나"),
            ({"items": [{**valid, "question": "완성도를 높입니다."}]}, "예방 행동"),
        )
        for payload, message in cases:
            with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, message):
                safety_generator._validate_generated_checklist(payload)


APP_TEST_SOURCE = r'''
from copy import deepcopy
import streamlit as st
import safety_ui

st.session_state.setdefault("test_saved", None)
st.session_state.setdefault("test_generation", 0)

def get_saved(_practice_id):
    return deepcopy(st.session_state.test_saved)

def save_saved(_practice_id, items, expected_version=None):
    current = st.session_state.test_saved
    current_version = current["version"] if current else None
    if current_version != expected_version:
        raise safety_ui.SafetyChecklistConflictError("version conflict")
    version = (current_version or 0) + 1
    st.session_state.test_saved = {"items": deepcopy(items), "version": version}
    return version

def generate(_practice_id):
    st.session_state.test_generation += 1
    if st.session_state.get("test_provider_failure"):
        raise RuntimeError("mock provider credential canary")
    if st.session_state.get("test_fail_generation"):
        raise ValueError("1번 안전 수칙을 실천할 행동을 나타내는 평서문으로 작성해야 합니다.")
    name = "초안 A" if st.session_state.test_generation == 1 else "초안 B"
    return {"items": [{
        "question": name, "question_type": "yes_no", "options": ["예", "아니오"],
        "answer": 0, "explanation": "짧은 안전 해설", "origin": "ai_suggested", "source": ""
    }]}

safety_ui.list_practices = lambda: [{"id": 999, "title": "격리 테스트"}]
safety_ui.get_practice = lambda _practice_id: {
    "id": 999, "title": "격리 테스트", "description": "", "vector_store_id": "vs_test"
}
safety_ui.list_practice_files = lambda _practice_id: []
safety_ui.get_safety_checklist = get_saved
safety_ui.save_safety_checklist = save_saved
safety_ui.generate_safety_checklist = generate
safety_ui.render_safety_editor()
'''


class SafetyAppTest(unittest.TestCase):
    @staticmethod
    def _button(app, label):
        return next(button for button in app.button if label in button.label)

    @staticmethod
    def _question(app):
        return next(area for area in app.text_area if area.label == "질문 *")

    def test_generate_save_regenerate_restore_and_cancel(self):
        app = AppTest.from_string(APP_TEST_SOURCE).run()
        self._button(app, "AI 안전 수칙 생성").click().run()
        self._question(app).set_value("저장한 초안 A").run()
        self._button(app, "선택형 안전 문항 저장").click().run()
        self.assertEqual("저장한 초안 A", app.session_state.test_saved["items"][0]["question"])

        self._button(app, "AI 안전 수칙 다시 생성").click().run()
        self._button(app, "취소").click().run()
        self.assertEqual("저장한 초안 A", self._question(app).value)

        self._button(app, "AI 안전 수칙 다시 생성").click().run()
        next(button for button in app.button if button.key == "confirm_safety_regenerate_999").click().run()
        self.assertEqual("초안 B", self._question(app).value)
        self.assertEqual("저장한 초안 A", app.session_state.test_saved["items"][0]["question"])

        self._button(app, "저장본 불러오기").click().run()
        next(button for button in app.button if button.key == "cancel_safety_load_999").click().run()
        self.assertEqual("초안 B", self._question(app).value)

        self._button(app, "저장본 불러오기").click().run()
        next(button for button in app.button if button.key == "confirm_safety_load_999").click().run()
        self.assertEqual("저장한 초안 A", self._question(app).value)
        self.assertTrue(any("불러왔습니다" in message.value for message in app.success))

        restarted = AppTest.from_string(APP_TEST_SOURCE)
        restarted.session_state.test_saved = deepcopy(app.session_state.test_saved)
        restarted.run()
        self.assertEqual("저장한 초안 A", self._question(restarted).value)

    def test_failed_regeneration_preserves_unsaved_edits_and_saved_checklist(self):
        app = AppTest.from_string(APP_TEST_SOURCE).run()
        self._button(app, "AI 안전 수칙 생성").click().run()
        self._question(app).set_value("작업 전에 보안경을 착용합니다.").run()
        self._button(app, "안전 수칙 저장").click().run()
        saved = deepcopy(app.session_state.test_saved)
        self._question(app).set_value("실습 중에는 보안경을 착용합니다.").run()
        app.session_state.test_fail_generation = True
        self._button(app, "AI 안전 수칙 다시 생성").click().run()
        self._button(app, "AI 재생성 확인").click().run()
        self.assertIn("기존 편집 내용은 유지됩니다", app.error[0].value)
        self.assertTrue(any("평서문으로 작성해야 합니다" in caption.value for caption in app.caption))
        self.assertEqual("실습 중에는 보안경을 착용합니다.", self._question(app).value)
        self.assertEqual(saved, app.session_state.test_saved)
        app.session_state.test_provider_failure = True
        self._button(app, "AI 안전 수칙 다시 생성").click().run()
        self._button(app, "AI 재생성 확인").click().run()
        self.assertTrue(app.error)
        self.assertFalse(any("mock provider credential canary" in element.value
                             for element in [*app.caption, *app.error]))
        self.assertEqual(saved, app.session_state.test_saved)


if __name__ == "__main__":
    unittest.main()
