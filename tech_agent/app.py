import logging
import os
import random
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
from agents import SQLiteSession

from agent_service import (
    ask_agent, create_agent, resolve_stage, validated_keywords, validated_question_type,
    validated_material_references,
)
from database import (
    create_learning_session, get_student_practice_data, init_db,
    mark_learning_safety, record_learning_question, record_question_answer,
    get_relevant_improvement_cases,
    get_student_material_catalog, get_student_material_page,
    reserve_ai_request, join_class_session, validate_student_ai_access,
)
from ai_usage import AIUsageLimitError, configured_limits, reservation_time
from help_request_service import normalize_code
from image_service import prepare_image
from safety_agent_service import (
    create_safety_agent, evaluate_safety_answer, generate_safety_questions,
)
from safety_editor import is_choice_checklist, is_correct_choice, is_pledge
from student_layout import JOIN_ART, apply_student_style, message_bubble, render_brand, render_print_button
from statistics_service import classify_question, prepare_question_answer_record, strip_internal_references


st.set_page_config(page_title="TECH MAKER AI · 학생 실습", page_icon="⚙️", layout="wide")
apply_student_style()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
SESSION_DB = Path(__file__).resolve().parent.parent / ".local_data" / "student_conversations.db"


@contextmanager
def paid_call(request_id):
    class_session = st.session_state.get("class_session")
    practice_id = st.session_state.get("selected_practice_id")
    if not class_session or int(class_session.get("practice_id", -1)) != int(practice_id or -2):
        raise AIUsageLimitError("활성 수업 참여가 필요합니다.")
    if st.session_state.get("student_ai_request_in_progress"):
        raise AIUsageLimitError("AI가 이전 요청을 처리하고 있습니다. 잠시 기다려 주세요.")
    st.session_state.student_ai_request_in_progress = True
    session_id = st.session_state.get("student_usage_session_id")
    if not session_id:
        session_id = uuid.uuid4().hex
        st.session_state.student_usage_session_id = session_id
    try:
        reserved_at, day = reservation_time()
        reserve_ai_request(
            session_id, request_id, reserved_at, day, configured_limits(),
            class_session["id"], practice_id,
        )
        yield
    finally:
        st.session_state.student_ai_request_in_progress = False


try:
    init_db()
except Exception:
    logger.exception("데이터 저장소 초기화 실패")


def reset_conversation(practice_id, reset_learning_session=False):
    session_id = f"practice-{practice_id}-{uuid.uuid4().hex}"
    os.makedirs(SESSION_DB.parent, exist_ok=True)
    st.session_state.student_session_id = session_id
    st.session_state.agent_session = SQLiteSession(session_id, str(SESSION_DB))
    st.session_state.messages = []
    st.session_state.pop(f"detected_stage_{practice_id}", None)
    st.session_state.pop(f"stage_conflict_{practice_id}", None)
    if reset_learning_session or "learning_session_id" not in st.session_state:
        st.session_state.learning_session_id = f"learning-{practice_id}-{uuid.uuid4().hex}"
        st.session_state.learning_started_at = datetime.now(timezone.utc).isoformat()
        st.session_state.pop("learning_session_created", None)


def reset_safety_check(practice_id):
    for key in list(st.session_state):
        if key.startswith("student_safety_check_"):
            del st.session_state[key]
    session_id = f"safety-{practice_id}-{uuid.uuid4().hex}"
    os.makedirs(SESSION_DB.parent, exist_ok=True)
    st.session_state.safety_session_id = session_id
    st.session_state.safety_agent_session = SQLiteSession(session_id, str(SESSION_DB))
    st.session_state.safety_questions = []
    st.session_state.safety_question_index = 0
    st.session_state.safety_messages = []
    st.session_state.safety_feedback = None
    st.session_state.safety_option_orders = {}
    st.session_state.safety_complete = False
    st.session_state.practice_started = False


def leave_practice():
    st.session_state.selected_practice_id = None
    for key in (
        "student_session_id", "agent_session", "messages", "safety_session_id",
        "safety_agent_session", "safety_questions", "safety_question_index",
        "safety_messages", "safety_complete", "practice_started",
        "safety_feedback",
        "safety_option_orders",
        "learning_started_at",
        "learning_session_id",
        "learning_session_created",
        "student_practice_data",
        "student_practice_config_version",
        "class_session",
    ):
        st.session_state.pop(key, None)
    for key in list(st.session_state):
        if key.startswith(("student_safety_check_", "selected_stage_", "selected_step_",
                           "specify_stage_", "detected_stage_", "stage_conflict_", "help_")):
            del st.session_state[key]


render_brand()
st.session_state.setdefault("selected_practice_id", None)
class_session = st.session_state.get("class_session")
config_version = None
if class_session:
    try:
        valid_class = validate_student_ai_access(
            class_session["id"], class_session["practice_id"]
        )
    except Exception:
        valid_class = False
    if not valid_class:
        leave_practice()
        class_session = None
    elif isinstance(valid_class, dict):
        config_version = valid_class.get("config_version")

if not class_session:
    attempts = [value for value in st.session_state.get("class_join_failures", [])
                if (datetime.now(timezone.utc) - datetime.fromisoformat(value)).total_seconds() < 60]
    st.session_state.class_join_failures = attempts
    join_card = st.container(key="student_join")
    with join_card:
        with st.container(horizontal=True, horizontal_alignment="center"):
            st.image(JOIN_ART.strip(), width=224)
        st.subheader("나만의 AI 실습 도우미")
        st.write("막히는 순간에도 스스로 해결할 수 있도록!")
        with st.form("class_join_form", border=False):
            code = st.text_input("수업 참여 코드", max_chars=6, placeholder="6자리 · 예: ABC123").upper()
            submitted = st.form_submit_button("수업 참여하기", type="primary", use_container_width=True)
        st.caption("선생님이 알려주신 코드로 회원가입 없이 참여해요.")
    if submitted:
        if len(attempts) >= 5:
            join_card.warning("참여 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.")
        else:
            try:
                joined = join_class_session(normalize_code(code))
            except Exception:
                logger.exception("수업 참여 코드 확인 실패")
                joined = None
            if not joined:
                st.session_state.class_join_failures.append(datetime.now(timezone.utc).isoformat())
                join_card.warning("유효한 수업 코드를 확인해 주세요. 종료되거나 만료된 수업에는 참여할 수 없습니다.")
            else:
                st.session_state.class_session = joined
                st.session_state.selected_practice_id = int(joined["practice_id"])
                st.session_state.pop("class_join_failures", None)
                reset_conversation(int(joined["practice_id"]), reset_learning_session=True)
                reset_safety_check(int(joined["practice_id"]))
                st.rerun()
    st.stop()

st.session_state.selected_practice_id = int(class_session["practice_id"])
if "student_session_id" not in st.session_state:
    reset_conversation(int(class_session["practice_id"]), reset_learning_session=True)
if "safety_agent_session" not in st.session_state:
    reset_safety_check(int(class_session["practice_id"]))

practice_id = st.session_state.selected_practice_id
cached_student_data = st.session_state.get("student_practice_data")
same_practice = cached_student_data and cached_student_data.get("practice", {}).get("id") == practice_id
try:
    if same_practice and st.session_state.get("student_practice_config_version") == config_version:
        student_data = cached_student_data
    else:
        student_data = get_student_practice_data(practice_id)
        if student_data:
            if same_practice and cached_student_data["safety_items"] != student_data["safety_items"]:
                reset_safety_check(practice_id)
            st.session_state.student_practice_data = student_data
            st.session_state.student_practice_config_version = config_version
except Exception:
    logger.exception("학생용 실습 데이터 조회 실패")
    student_data = None

if not student_data:
    st.error("이 실습은 현재 이용할 수 없어요. 비공개로 전환되었거나 자료를 불러오지 못했습니다.")
    if st.button("수업 나가기", key="return_from_unavailable"):
        leave_practice()
        st.rerun()
    st.stop()

practice = student_data["practice"]
st.session_state.setdefault(
    "learning_session_id", f"learning-{practice_id}-{uuid.uuid4().hex}"
)
st.session_state.setdefault("learning_started_at", datetime.now(timezone.utc).isoformat())


def record_stat(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except Exception as exc:
        logger.warning("익명 학습 통계 기록 실패 (%s)", type(exc).__name__)
        return None


if not st.session_state.get("learning_session_created"):
    created = record_stat(
        create_learning_session, practice_id, st.session_state.learning_session_id,
        st.session_state.learning_started_at,
    )
    # A duplicate insert is still a completed initialization; errors retry on the next rerun.
    if created is not None:
        st.session_state.learning_session_created = True
with st.container(key="student_safety_context" if not st.session_state.safety_complete else "student_lesson_context"):
    with st.container(key="student_context", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        with st.container(width="content", gap="small"):
            st.caption("현재 실습" + (f" · {class_session['class_label']}" if class_session.get("class_label") else ""))
            st.header(practice["title"])
        with st.container(width="content", gap="small"):
            if st.session_state.safety_complete:
                st.badge("안전 점검 완료", icon=":material/check_circle:", color="green")
            if st.button("← 수업 나가기", key="return_to_practices"):
                leave_practice()
                st.rerun()

if not st.session_state.safety_complete:
    with st.container(key="student_safety_page"):
        st.header("안전한 실습을 약속해요!")
        if is_choice_checklist(student_data["safety_items"]):
            items = student_data["safety_items"]
            question_index = st.session_state.safety_question_index
            current = items[question_index]
            pledge = is_pledge(current)
            safety_card = st.container(key="student_safety")
            with safety_card:
                st.badge(f"STEP {question_index + 1:02d} / {len(items):02d}", color="blue")
                st.progress(question_index / len(items), text=f"확인 완료 {question_index} / {len(items)}")
                with st.container(key="student_safety_rule"):
                    st.write(current["question"])
                if pledge:
                    st.caption("올바른 안전 행동이라면 O를 선택하고, 실습에서 지키기로 약속해요.")
                st.caption(
                    "이 점검의 통과가 실제 안전이나 도구 사용 허가를 의미하지 않습니다. "
                    "위험한 도구는 반드시 선생님의 지도와 확인을 받아 사용하세요."
                )

            feedback = st.session_state.safety_feedback
            if feedback and feedback["question_index"] == question_index:
                if feedback["correct"]:
                    message = "수칙을 확인했어요." if pledge else "정답입니다."
                    safety_card.success(f"{message} {current['explanation']}")
                    if safety_card.button(
                        "제작 실습으로 이동" if question_index == len(items) - 1 else "다음 문항",
                        type="primary", use_container_width=True,
                    ):
                        st.session_state.safety_question_index += 1
                        st.session_state.safety_feedback = None
                        if st.session_state.safety_question_index == len(items):
                            st.session_state.safety_complete = True
                            st.session_state.practice_started = True
                            record_stat(
                                mark_learning_safety, st.session_state.learning_session_id,
                                checklist_complete=True, ai_complete=True,
                            )
                        st.rerun()
                else:
                    message = "이 안전 수칙을 다시 확인해 주세요." if pledge else "다시 선택해 보세요."
                    safety_card.error(f"{message} {current['explanation']}")

            if not feedback or not feedback["correct"]:
                if pledge:
                    option_order = current["options"]
                    choice_columns = safety_card.container(key="student_choices").columns(2)
                else:
                    option_order = st.session_state.safety_option_orders.setdefault(
                        question_index, random.sample(current["options"], k=len(current["options"])),
                    )
                for option_index, option in enumerate(option_order):
                    target = choice_columns[option_index] if pledge else safety_card
                    label = ("O · 올바른 행동" if option == "예" else "X · 잘못된 행동") if pledge else option
                    if target.button(
                        label,
                        key=f"safety_choice_{st.session_state.safety_session_id}_{question_index}_{option_index}",
                        use_container_width=True,
                    ):
                        st.session_state.safety_feedback = {
                            "question_index": question_index,
                            "correct": is_correct_choice(current, option),
                        }
                        st.rerun()
            st.stop()

        if not st.session_state.safety_questions:
            st.subheader("1. 안전 체크리스트")
            checked_count = 0
            for index, item in enumerate(student_data["safety_items"]):
                if st.checkbox(
                    item["question"],
                    key=f"student_safety_check_{practice_id}_{index}",
                ):
                    checked_count += 1
            total_count = len(student_data["safety_items"])
            st.write(f"확인 완료: **{checked_count} / {total_count}**")
            st.progress(checked_count / total_count if total_count else 0)
            if checked_count < total_count:
                st.info("모든 안전 항목을 직접 확인해야 AI 안전 점검으로 진행할 수 있어요.")
                st.stop()

            record_stat(
                mark_learning_safety, st.session_state.learning_session_id,
                checklist_complete=True,
            )
        else:
            with st.expander("✅ 완료한 안전 체크리스트 다시 보기"):
                for index, item in enumerate(student_data["safety_items"], start=1):
                    st.markdown(f"**{index}. {item['question']}**")

        st.subheader("2. AI 대화형 안전 점검")
        try:
            safety_agent = create_safety_agent(
                student_data["vector_store_id"], student_data["safety_items"]
            )
        except ValueError:
            st.error("AI 안전 점검이 아직 준비되지 않았어요. 선생님께 알려 주세요.")
            st.stop()

        if not st.session_state.safety_questions:
            if st.button("AI 안전 점검 시작", type="primary", use_container_width=True):
                try:
                    with paid_call(f"safety-generate-{uuid.uuid4().hex}"):
                        st.session_state.safety_questions = generate_safety_questions(
                            safety_agent, st.session_state.safety_agent_session
                        )
                    st.rerun()
                except AIUsageLimitError as exc:
                    st.warning(str(exc))
                except Exception as exc:
                    logger.warning("안전 질문 생성 실패 (%s)", type(exc).__name__)
                    st.error("안전 질문을 불러오지 못했어요. 확인한 체크 항목은 그대로 유지됩니다.")
            st.stop()

        for message in st.session_state.safety_messages:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])
        question_index = st.session_state.safety_question_index
        current_question = st.session_state.safety_questions[question_index]
        st.info(f"안전 질문 {question_index + 1}/{len(st.session_state.safety_questions)}\n\n{current_question}")
        safety_answer = st.chat_input("안전한 행동을 설명해 보세요.", key="safety_chat_input")
        if safety_answer:
            try:
                with paid_call(f"safety-answer-{uuid.uuid4().hex}"):
                    turn = evaluate_safety_answer(
                        safety_agent, current_question, safety_answer,
                        st.session_state.safety_agent_session,
                    )
            except AIUsageLimitError as exc:
                st.warning(str(exc))
            except Exception as exc:
                logger.warning("안전 답변 판정 실패 (%s)", type(exc).__name__)
                st.error("답변을 확인하지 못했어요. 현재 진행 상태는 그대로 유지됩니다.")
            else:
                st.session_state.safety_messages.extend([
                    {
                        "role": "assistant",
                        "content": f"**안전 질문 {question_index + 1}**\n\n{current_question}",
                    },
                    {"role": "user", "content": safety_answer},
                    {
                        "role": "assistant",
                        "content": ("⚠️ " if turn.status == "danger" else "") + turn.message,
                    },
                ])
                if turn.status == "passed":
                    st.session_state.safety_question_index += 1
                    if st.session_state.safety_question_index == len(st.session_state.safety_questions):
                        st.session_state.safety_complete = True
                        record_stat(
                            mark_learning_safety, st.session_state.learning_session_id,
                            checklist_complete=True, ai_complete=True,
                        )
                st.rerun()
        st.stop()

if not st.session_state.practice_started:
    st.success("안전 체크리스트와 AI 안전 점검을 모두 마쳤어요.")
    st.warning(
        "안전 점검 완료가 실제 안전이나 도구 사용 승인을 보장하지 않습니다. "
        "위험한 도구는 반드시 선생님의 지도와 확인을 받아 사용하세요."
    )
    if st.button("제작 실습 시작", type="primary", use_container_width=True):
        st.session_state.practice_started = True
        st.rerun()
    st.stop()

stage_key = f"selected_stage_{practice_id}"
step_key = f"selected_step_{practice_id}"
specify_stage_key = f"specify_stage_{practice_id}"
detected_stage_key = f"detected_stage_{practice_id}"
stage_conflict_key = f"stage_conflict_{practice_id}"


def reset_selected_step():
    st.session_state.pop(step_key, None)


if "agent_session" not in st.session_state:
    reset_conversation(practice_id)
try:
    agent = create_agent(student_data["vector_store_id"])
except ValueError:
    st.error("AI 서비스가 아직 준비되지 않았어요. 선생님께 알려 주세요.")
    st.stop()


material_pages = {}


def show_material_references(references):
    if not references:
        return
    available = []
    for reference in references:
        page_key = (reference["file_id"], reference["page_number"])
        try:
            if page_key not in material_pages:
                material_pages[page_key] = get_student_material_page(practice_id, *page_key)
            page = material_pages[page_key]
        except Exception:
            logger.exception("관련 실습 자료 이미지 조회 실패")
            continue
        if page:
            available.append((reference, page))
    if not available:
        return
    with st.expander("관련 실습 자료 보기", expanded=False):
        st.caption("이미지를 탭한 뒤 브라우저 확대 기능이나 손가락 확대를 사용해 봐.")
        for reference, page in available:
            name = reference.get("filename") or page.get("visual_source_filename") or page.get("filename")
            st.markdown(f"**{name} · {reference['page_number']}페이지**")
            st.image(page["image_bytes"], width="stretch")


detected_stage = st.session_state.get(detected_stage_key)
current_stage = None
workspace = st.container(key="student_workspace")
with workspace:
    try:
        from student_help_ui import render_student_help

        render_student_help(class_session, st.session_state.learning_session_id, detected_stage)
    except Exception:
        logger.exception("교사 도움 요청 화면 처리 실패")
        with st.container(key="student_help_error"):
            st.caption("교사 도움 요청 기능을 잠시 사용할 수 없어요. AI 상담은 계속할 수 있어요.")

with workspace, st.container(key="student_tools"):
    with st.container(key="student_support"):
        with st.expander("📋 전체 제작 단계 참고 · 실습 자료", expanded=True):
            st.caption("기본은 AI 자동 파악입니다. 필요한 경우에만 직접 지정하세요.")
            if st.checkbox("제작 단계 직접 지정 또는 수정", key=specify_stage_key):
                stage_options = [
                    f"{index + 1}단계. {stage['title']}"
                    for index, stage in enumerate(student_data["stages"])
                ]
                selected_stage_label = st.selectbox(
                    "대단계", options=stage_options, key=stage_key, on_change=reset_selected_step,
                )
                stage_index = stage_options.index(selected_stage_label)
                selected_stage = student_data["stages"][stage_index]
                step_options = [
                    f"{stage_index + 1}-{index + 1}. {step['title']}"
                    for index, step in enumerate(selected_stage["steps"])
                ]
                selected_step_label = st.selectbox("세부 작업", options=step_options, key=step_key)
                step_index = step_options.index(selected_step_label)
                selected_step = selected_stage["steps"][step_index]
                current_stage = {
                    "stage_index": stage_index, "step_index": step_index,
                    "stage_title": selected_stage["title"], "step_title": selected_step["title"],
                    "activity": selected_step["activity"],
                }
            active_stage = current_stage or detected_stage
            with st.container(key="student_stage_list", gap="small"):
                for index, stage in enumerate(student_data["stages"]):
                    active = active_stage is not None and active_stage["stage_index"] == index
                    label = f"{index + 1}. {stage['title']}"
                    with st.expander(f"📍 현재 · {label}" if active else label):
                        for step_index, step in enumerate(stage["steps"], start=1):
                            st.markdown(f"**{index + 1}-{step_index}. {step['title']}**")
                            st.caption(step["activity"])
            st.markdown("**실습 자료**")
            recent_references = next((
                message["material_references"] for message in reversed(st.session_state.messages)
                if message.get("material_references")
            ), [])
            if recent_references:
                show_material_references(recent_references)
            else:
                st.caption("질문과 관련된 자료가 있으면 AI 답변과 함께 표시돼요.")
    with st.popover("안전 체크리스트 다시 보기", width="stretch"):
        for index, item in enumerate(student_data["safety_items"], start=1):
            st.text(f"{index}. {item['question']}")
    with st.popover("사진과 대화 기록 안내", width="stretch"):
        st.write(
            "질문과 첨부 이미지는 AI 서비스에 전달됩니다. 얼굴 사진은 올리지 마세요. "
            "앱에는 원본 사진이 저장되지 않아요. 개인정보를 제거한 질문과 AI 답변은 "
            "담당 교사의 수업 개선을 위해 기록될 수 있어요. "
            "서버가 다시 시작되면 이전 대화 문맥이 초기화될 수 있습니다."
        )
    with st.popover("대화 관리", width="stretch"):
        st.caption("새 대화를 시작하면 현재 대화 내용이 지워집니다.")
        if st.button("새 대화 시작", use_container_width=True):
            reset_conversation(practice_id)
            st.rerun()
    render_print_button()

with workspace, st.container(key="student_chat"):
    st.subheader("AI 실습 도우미")
    if current_stage:
        st.caption(f"📍 학생 지정 · {current_stage['stage_title']} → {current_stage['step_title']}")
    stage_status = st.empty()
    if detected_stage:
        stage_status.caption(f"📍 AI 판단 · {detected_stage['stage_title']} → {detected_stage['step_title']}")
    elif not current_stage:
        stage_status.caption("📍 현재 단계 · 질문 후 AI가 자동으로 파악해요")
    if st.session_state.get(stage_conflict_key):
        st.warning("단계가 서로 달라요. 직접 지정한 단계와 사진 속 작업을 확인해 주세요.")

    history = st.container(key="student_history", height=352, autoscroll=True, border=True)
    with history:
        welcome = st.empty() if not st.session_state.messages else None
        if welcome is not None:
            with welcome.container(), message_bubble("assistant", "welcome"):
                st.markdown("**어디에서 막혔나요?**")
                st.write("어려운 점을 글이나 사진으로 알려 주세요. 제작 순서나 도구 사용법도 함께 확인할 수 있어요.")
        for index, message in enumerate(st.session_state.messages):
            with message_bubble(message["role"], index):
                st.markdown(strip_internal_references(message["content"]))
                if message.get("has_image"):
                    st.caption("📷 사진 첨부됨 (원본은 저장하지 않음)")
                show_material_references(message.get("material_references", []))

    with st.container(key="student_composer"):
        submission = st.chat_input(
            "실습 질문을 입력하거나 사진을 첨부해요.",
            accept_file=True,
            file_type=["jpg", "jpeg", "png"],
            max_upload_size=5,
            key=f"diagnosis_chat_input_{practice_id}",
        )
        st.caption("📷 제작물만 찍어 주세요. 얼굴·이름표·연락처는 포함하지 마세요.")

with history:
    if submission:
        question = submission if isinstance(submission, str) else submission.text
        files = [] if isinstance(submission, str) else submission.files
        uploaded_image = files[0] if files else None
        image = None
        image_mime_type = None
        if uploaded_image:
            try:
                image, image_mime_type = prepare_image(uploaded_image.getvalue())
            except ValueError as exc:
                st.error(str(exc))
                st.stop()
        if not question.strip() and not image:
            st.stop()
        if welcome is not None:
            welcome.empty()
        display_question = question.strip() or "이 사진에서 확인할 점을 알고 싶어요."
        event_id = uuid.uuid4().hex
        occurred_at = datetime.now(timezone.utc).isoformat()
        st.session_state.messages.append({
            "role": "user", "content": display_question, "has_image": bool(image),
        })
        with message_bubble("user", f"{event_id}_user"):
            st.markdown(display_question)
            if image:
                st.image(image, caption="첨부한 제작물 사진", width="stretch")
        with message_bubble("assistant", f"{event_id}_assistant"):
            with st.spinner("실습 자료를 확인하고 있어요..."):
                response_success = False
                stage_resolution = {"confirmed": None}
                inferred_stage = None
                answer = ""
                record_keywords = []
                material_catalog = []
                material_references = []
                st.session_state.pop(detected_stage_key, None)
                st.session_state[stage_conflict_key] = False
                stage_status.caption("📍 AI 판단 · 현재 질문의 단계를 파악하고 있어요")
                try:
                    with paid_call(event_id):
                        guidance = []
                        try:
                            previous_questions = "\n".join(
                                message.get("content", "") for message in st.session_state.messages[:-1]
                                if message.get("role") == "user"
                            )
                            guidance = get_relevant_improvement_cases(
                                practice_id, display_question, previous_questions[-1000:],
                                current_stage.get("stage_title") if current_stage else None,
                                classify_question(display_question),
                            )
                        except Exception:
                            logger.exception("답변 개선 사례 조회 실패")
                        try:
                            material_catalog = get_student_material_catalog(practice_id)
                        except Exception:
                            logger.exception("시각 자료 목록 조회 실패")
                        turn = ask_agent(
                            agent, display_question, student_data["stages"],
                            st.session_state.agent_session, image, image_mime_type,
                            selected_stage=current_stage,
                            guidance=guidance,
                            material_catalog=material_catalog,
                        )
                except AIUsageLimitError as exc:
                    st.warning(str(exc))
                except Exception as exc:
                    logger.warning("학생 AI 응답 처리 실패 (%s)", type(exc).__name__)
                    st.error("답변을 불러오지 못했어요. 잠시 후 다시 시도하거나 선생님께 알려 주세요.")
                else:
                    response_success = True
                    answer = strip_internal_references(turn.answer)
                    record_keywords = validated_keywords(turn)
                    material_references = validated_material_references(turn, material_catalog)
                    stage_resolution = resolve_stage(
                        student_data["stages"], turn, selected_stage=current_stage,
                        has_image=bool(image),
                    )
                    inferred_stage = stage_resolution["inferred"]
                    if inferred_stage:
                        st.session_state[detected_stage_key] = inferred_stage
                        stage_status.caption(
                            f"📍 AI 판단 · {inferred_stage['stage_title']} → {inferred_stage['step_title']}"
                        )
                        st.caption(
                            f"AI 판단 단계: {inferred_stage['stage_title']} → "
                            f"{inferred_stage['step_title']}"
                        )
                    else:
                        st.session_state.pop(detected_stage_key, None)
                        stage_status.empty()
                        st.caption("AI 판단 단계: 미분류")
                    st.session_state[stage_conflict_key] = stage_resolution["conflict"]
                    if stage_resolution["conflict"]:
                        st.warning(
                            "학생 지정 단계와 사진에서 파악한 단계가 다릅니다. "
                            "단계를 확정하지 않고 현재 작업을 확인할게요."
                        )
                    st.markdown(answer)
                    show_material_references(material_references)
                    st.session_state.messages.append({
                        "role": "assistant", "content": answer,
                        "material_references": material_references,
                    })
                finally:
                    statistic_stage = (
                        stage_resolution["confirmed"] if response_success else None
                    )
                    question_type = (
                        validated_question_type(turn, classify_question(display_question))
                        if response_success else classify_question(display_question)
                    )
                    event = {
                        "event_id": event_id,
                        "practice_id": practice_id,
                        "session_id": st.session_state.learning_session_id,
                        "occurred_at": occurred_at,
                        "stage_index": statistic_stage["stage_index"] if statistic_stage else None,
                        "stage_title": statistic_stage["stage_title"] if statistic_stage else None,
                        "step_index": statistic_stage["step_index"] if statistic_stage else None,
                        "step_title": statistic_stage["step_title"] if statistic_stage else None,
                        "stage_plan_version": student_data.get("stage_plan_version"),
                        "question_type": question_type,
                        "has_image": bool(image),
                        "ai_response_success": response_success,
                    }
                    record_stat(record_learning_question, event)
                    qa_record = prepare_question_answer_record(
                        event, display_question, answer, record_keywords
                    )
                    if qa_record:
                        record_stat(record_question_answer, qa_record)
