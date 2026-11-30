"""Teacher practice list, guided registration and direct editing."""

from pathlib import Path

import streamlit as st

from auth import AuthenticationError
from knowledge_service import (
    MAX_FILE_BYTES, SUPPORTED_EXTENSIONS, create_vector_store, delete_indexed_file, upload_and_index,
)
from material_service import render_pdf_pages
from publication_ui import REQUIREMENTS, render_publication_controls
from safety_ui import _clear_safety_widget_keys, render_safety_editor
from secure_database import (
    add_practice_file, create_practice, get_practice, get_practice_file,
    get_publish_requirements, list_practice_files, list_practices,
    remove_practice_file, save_material_pages, set_vector_store, update_practice,
)
from stage_ui import _clear_stage_widget_keys, render_stage_editor
from teacher_layout import render_stepper


STEPS = ("기본 정보", "실습 자료", "제작 단계", "안전 수칙", "최종 확인 및 공개")


def _move(mode, practice_id, step):
    st.session_state.practice_workspace = (mode, practice_id, step)


def _resume_step(requirements):
    for step, (key, _, _) in enumerate(REQUIREMENTS, start=2):
        if not requirements[key]:
            return step
    return 5


def render_practice_management(actor):
    state = st.session_state
    owner = (actor["uid"], actor["email"], actor.get("school_id"))
    if state.get("practice_workspace_owner") != owner:
        for practice_id in state.get("stage_drafts", {}):
            _clear_stage_widget_keys(state, practice_id)
        for practice_id in state.get("safety_drafts", {}):
            _clear_safety_widget_keys(state, practice_id)
        for key in list(state):
            if key.startswith(("practice_", "stage_", "safety_", "upload_", "publication_")):
                del state[key]
        state.pop("confirm_delete_file", None)
        state.practice_workspace_owner = owner
    st.header("실습 관리")
    for key in ("practice_notice", "stage_editor_notice", "safety_editor_notice"):
        notice = state.pop(key, None)
        if notice:
            st.success(notice)
    workspace = state.get("practice_workspace")
    if workspace is None:
        practices = list_practices()
        section, action = st.columns([3, 1.3])
        section.markdown("#### 등록된 실습")
        if action.button("＋ 새 실습 등록", type="primary", width="stretch"):
            _move("register", None, 1)
            st.rerun()
        st.caption("실습은 교사가 검토하고 공개한 뒤 학생에게 표시됩니다.")
        query = st.text_input("실습명 검색", placeholder="실습명 일부 입력").strip().casefold()
        if not practices:
            st.info("등록된 실습이 없습니다.")
        matches = [practice for practice in practices if query in practice["title"].casefold()]
        if practices and not matches:
            st.info("검색 조건에 맞는 실습이 없습니다.")
        for practice in matches:
            practice_id = practice["id"]
            with st.container(border=True, key=f"practice_card_{practice_id}"):
                details, actions = st.columns([3, 2])
                details.text(practice["title"])
                published = bool(practice["is_published"])
                details.badge("공개 · 학생 이용 가능" if published else "비공개 · 교사용",
                              color="green" if published else "gray")
                with actions:
                    if st.button("관리", key=f"edit_practice_{practice_id}", width="stretch"):
                        _move("edit", practice_id, 1)
                        st.rerun()
                    if not published and st.button(
                        "등록 이어서 하기", key=f"resume_practice_{practice_id}", width="stretch",
                    ):
                        try:
                            requirements = get_publish_requirements(practice_id)
                        except Exception:
                            st.error("저장된 등록 상태를 확인하지 못했습니다.")
                        else:
                            _move("register", practice_id, _resume_step(requirements))
                            st.rerun()
        return

    mode, practice_id, step = workspace
    practice = get_practice(practice_id) if practice_id is not None else None
    back = st.button("← 실습 목록")
    if practice_id is not None and not practice:
        st.warning("실습을 찾을 수 없거나 접근 권한이 없습니다.")
        if back:
            state.pop("practice_workspace", None)
            st.rerun()
        return

    requirements = None
    if practice and (mode == "register" or step == 5):
        try:
            requirements = get_publish_requirements(practice_id)
        except Exception:
            st.error("저장 상태를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.")

    if practice:
        st.text(practice["title"])
        st.caption("공개 상태" if practice["is_published"] else "비공개 상태")
    else:
        st.markdown("#### 새 실습 등록")

    previous = False
    requested_step = step
    if mode == "register":
        completed = (bool(practice), *(
            bool(requirements and requirements[key]) for key, _, _ in REQUIREMENTS
        ), bool(practice and practice["is_published"]))
        with st.container(border=True, key="practice_progress"):
            st.progress(sum(completed) / len(STEPS), text="저장된 등록 진행 상태")
            render_stepper(STEPS, step, completed)
        st.caption("저장된 단계는 다시 이어서 할 수 있습니다. 편집 초안은 현재 브라우저 세션에 보관됩니다.")
        if step > 1:
            previous = st.button("← 이전 단계")
    else:
        sections = (*STEPS[:-1], "공개 관리")
        with st.container(key="practice_nav"):
            requested_step = st.segmented_control(
                "관리 항목", range(1, len(sections) + 1), default=step, required=True,
                label_visibility="collapsed", format_func=lambda number: sections[number - 1],
                key=f"practice_section_{practice_id}_{step}",
            )

    if step == 1:
        _render_basic_info(mode, practice_id, practice)
    elif step == 2:
        if not (back or previous or requested_step != step):
            _render_materials(practice_id, practice)
        if mode == "register" and st.button(
            "자료 등록 완료", type="primary", disabled=not (requirements and requirements["rag_ready"]),
        ):
            _move(mode, practice_id, 3)
            st.rerun()
    elif step == 3:
        render_stage_editor(practice_id, on_saved=(lambda: _move(mode, practice_id, 4)) if mode == "register" else None)
    elif step == 4:
        render_safety_editor(practice_id, on_saved=(lambda: _move(mode, practice_id, 5)) if mode == "register" else None)
    elif requirements is not None:
        def finish_registration():
            state.pop("practice_workspace", None)
            state.practice_notice = "실습을 공개했습니다."

        render_publication_controls(
            practice_id, practice=practice, requirements=requirements,
            on_published=finish_registration if mode == "register" else None,
        )

    # Render the current editor once before navigation so submitted widget values reach its draft.
    if back:
        state.pop("practice_workspace", None)
        state.pop("publication_pending", None)
        st.rerun()
    if previous or requested_step != step:
        state.pop("publication_pending", None)
        _move(mode, practice_id, step - 1 if previous else requested_step)
        st.rerun()


def _render_basic_info(mode, practice_id, practice):
    st.markdown("#### 기본 정보")
    drafts = st.session_state.setdefault("practice_basic_drafts", {})
    title, description = drafts.get(practice_id, (
        (practice["title"], practice["description"]) if practice else ("", "")
    ))
    title_key = f"practice_title_{practice_id}"
    description_key = f"practice_description_{practice_id}"

    def keep_draft():
        drafts[practice_id] = (st.session_state[title_key], st.session_state[description_key])

    st.text_input("실습명", value=title, key=title_key, on_change=keep_draft)
    st.text_area("실습 설명", value=description, key=description_key, on_change=keep_draft)
    if st.button("기본 정보 저장", type="primary"):
        try:
            name = st.session_state[title_key]
            summary = st.session_state[description_key]
            if practice_id is None:
                saved_id = create_practice(name, summary)
            else:
                if not update_practice(practice_id, name, summary):
                    raise ValueError("수정할 실습을 찾을 수 없습니다.")
                saved_id = practice_id
        except (ValueError, AuthenticationError) as exc:
            st.warning(str(exc))
        except Exception:
            st.error("기본 정보를 저장하지 못했습니다. 입력한 내용은 유지됩니다.")
        else:
            drafts.pop(practice_id, None)
            st.session_state.practice_notice = "기본 정보를 저장했습니다."
            if mode == "register":
                _move(mode, saved_id, 2)
            st.rerun()


def _render_materials(selected_id, practice):
    st.subheader("② 실습 자료 업로드 및 RAG 색인")
    st.info(
        "PDF 자료를 등록하면 AI 검색과 학생용 시각 자료 표시 기능을 함께 사용할 수 있습니다. "
        "시각 자료 활용을 위해 PDF 형식을 권장합니다."
    )
    st.write(
        "PPTX도 AI 검색용으로 등록할 수 있습니다. 학생에게 시각 자료가 필요하면 "
        "등록된 PPTX에 같은 내용의 PDF를 추가로 연결할 수 있습니다."
    )
    st.caption("파일당 최대 20MB · 이미지로만 된 PDF는 검색되지 않을 수 있어요.")
    st.caption("아직 등록하지 않은 파일 선택은 다른 탭이나 단계로 이동하면 해제됩니다.")
    upload_epoch = st.session_state.setdefault("practice_upload_epochs", {})
    epoch = upload_epoch.get(selected_id, 0)
    upload = st.file_uploader(
        "실습 매뉴얼이나 안전 자료 선택",
        type=[e.lstrip(".") for e in sorted(SUPPORTED_EXTENSIONS)],
        max_upload_size=20,
        key=f"upload_{selected_id}_{epoch}",
    )
    if upload is not None and st.button("자료 업로드 및 RAG 색인", type="primary"):
        data = upload.getvalue()
        if not data or len(data) > MAX_FILE_BYTES:
            st.error("파일은 비어 있지 않아야 하며 20MB 이하여야 합니다.")
        else:
            store_id = practice["vector_store_id"]
            try:
                if not store_id:
                    with st.spinner("실습 전용 Vector Store 생성 중..."):
                        store_id = create_vector_store(selected_id, practice["title"])
                    set_vector_store(selected_id, store_id)
                with st.spinner("OpenAI에 업로드하고 검색 색인을 완료하는 중..."):
                    result = upload_and_index(store_id, upload.name, data)
                try:
                    file_id = add_practice_file(
                        selected_id, upload.name,
                        result["openai_file_id"],
                        result["vector_store_file_id"],
                        result["status"],
                    )
                except Exception:
                    st.error("원격 색인은 완료됐지만 DB 기록에 실패했습니다. 같은 파일을 다시 올리지 말고 관리자에게 확인해 주세요.")
                    st.code(f"Vector Store: {store_id}\nOpenAI file: {result['openai_file_id']}")
                    st.stop()
                if Path(upload.name).suffix.lower() == ".pdf":
                    try:
                        save_material_pages(file_id, render_pdf_pages(data), upload.name)
                    except Exception as exc:
                        st.warning(f"검색 색인은 완료됐지만 페이지 이미지 준비에 실패했습니다: {exc}")
                upload_epoch[selected_id] = epoch + 1
                st.session_state.practice_notice = f"'{upload.name}' 파일 색인이 완료됐습니다."
                st.rerun()
            except Exception:
                st.error("파일 업로드 또는 색인에 실패했습니다.")
                st.info("연결 상태, API 사용 한도, 문서 형식을 확인한 후 다시 시도해 주세요.")

    st.divider()
    st.subheader("📄 등록된 파일")
    files = list_practice_files(selected_id)
    if not files:
        st.info("이 실습에 등록된 파일이 없습니다.")
    else:
        for f in files:
            with st.container(border=True):
                left, right = st.columns([4, 1])
                with left:
                    st.write(f"**{f['filename']}**")
                    st.caption(f"색인 상태: {f['status']} · 등록: {f['created_at']}")
                    if f.get("visual_status") == "completed":
                        st.caption(f"🖼️ 시각 자료 {f.get('page_count', 0)}페이지 준비됨")
                    else:
                        st.caption("시각 자료 없음 · 기존 자료는 원본 PDF 재등록이 필요합니다.")
                with right:
                    if st.button("삭제", key=f"delete_{f['id']}"):
                        st.session_state["confirm_delete_file"] = f["id"]
                if st.session_state.get("confirm_delete_file") == f["id"]:
                    st.warning("이 파일을 RAG 검색 자료에서도 삭제할까요? 되돌릴 수 없습니다.")
                    yes, no = st.columns(2)
                    with yes:
                        if st.button("삭제 확인", key=f"confirm_{f['id']}", type="primary"):
                            current_file = get_practice_file(f["id"])
                            if current_file:
                                try:
                                    delete_indexed_file(
                                        practice["vector_store_id"],
                                        current_file["openai_file_id"],
                                    )
                                    remove_practice_file(f["id"])
                                    st.session_state.pop("confirm_delete_file", None)
                                    st.success("파일이 삭제됐습니다.")
                                    st.rerun()
                                except Exception:
                                    st.error("원격 파일 삭제 중 오류가 발생했습니다.")
                                    st.info("DB 기록은 유지했으니, 상태를 확인한 후 다시 시도해 주세요.")
                    with no:
                        if st.button("취소", key=f"cancel_{f['id']}"):
                            st.session_state.pop("confirm_delete_file", None)
                            st.rerun()
                if f.get("visual_status") != "completed":
                    visual_pdf = st.file_uploader(
                        "시각 표시용 PDF (Vector Store에 중복 색인하지 않음)",
                        type=["pdf"], key=f"visual_pdf_{f['id']}", max_upload_size=20,
                        help="PPTX는 PowerPoint 없이 안정적으로 표시하기 위해 같은 자료의 PDF를 등록해 주세요.",
                    )
                    if visual_pdf is not None:
                        st.caption("이 PDF를 저장하기 전에 다른 탭이나 단계로 이동하면 파일을 다시 선택해야 합니다.")
                    if visual_pdf is not None and st.button(
                        "페이지 이미지 준비", key=f"prepare_visual_{f['id']}"
                    ):
                        try:
                            pages = render_pdf_pages(visual_pdf.getvalue())
                            save_material_pages(f["id"], pages, visual_pdf.name)
                            st.success("시각 자료 페이지를 준비했습니다.")
                            st.rerun()
                        except Exception as exc:
                            st.warning(f"시각 자료를 준비하지 못했습니다: {exc}")
