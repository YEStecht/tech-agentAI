"""Filter and manage the accounts returned by the teacher permissions service."""

import streamlit as st

from auth import AuthenticationError
from teacher_permissions import (
    add_teacher, delete_teacher, list_teachers, set_teacher_active, set_teacher_role,
)


ROLES = {"super_admin": "최고 관리자", "admin": "공동 관리자", "teacher": "일반 교사"}
ROW_WIDTHS = [4, 2, 2, 2]


def render_teacher_permissions(actor):
    st.header("교사 권한")
    st.caption("교사 웹앱의 접근 권한을 관리합니다.")
    state = st.session_state
    notice = state.pop("teacher_permissions_notice", None)
    if notice:
        st.success(notice)
    try:
        teachers = list_teachers(actor)
    except AuthenticationError as exc:
        st.error(str(exc))
        return

    with st.container(key="permissions_filters"):
        search, roles, statuses = st.columns([2, 1, 1])
        query = search.text_input("이메일 검색", placeholder="이메일 일부 입력").strip().casefold()
        role_filter = roles.selectbox("권한", ["전체", *ROLES.values()])
        status_filter = statuses.selectbox("계정 상태", ["전체", "활성", "비활성"])
    rows = [
        teacher for teacher in teachers
        if query in teacher["email"].casefold()
        and (role_filter == "전체" or role_filter == ROLES[teacher["role"]])
        and (status_filter == "전체" or teacher["active"] == (status_filter == "활성"))
    ]
    st.caption(f"표시 계정 {len(rows)}명 / 전체 {len(teachers)}명")
    if rows:
        with st.container(key="permissions_table", gap=None):
            with st.container(key="permissions_header"):
                for column, label in zip(st.columns(ROW_WIDTHS), ("이메일", "권한", "계정 상태", "관리")):
                    column.markdown(f"**{label}**")
            for teacher in rows:
                _render_row(actor, teacher)
    else:
        st.info("검색 조건에 맞는 계정이 없습니다.")

    with st.container(border=True, key="permissions_registration"):
        st.markdown("#### 새 교사 등록")
        with st.form("add_teacher", border=False):
            email = st.text_input("교사 Google 이메일")
            if st.form_submit_button("교사 등록", type="primary"):
                try:
                    add_teacher(actor, email)
                except (AuthenticationError, ValueError) as exc:
                    st.warning(str(exc))
                else:
                    state.teacher_permissions_notice = "교사를 등록했습니다."
                    st.rerun()


def _render_row(actor, teacher):
    teacher_id, email, role, active = (teacher[key] for key in ("id", "email", "role", "active"))
    is_me = email == actor["email"]
    read_only = role == "super_admin" or is_me
    context = (actor["uid"], actor["email"], teacher_id, email, role, active)
    role_action = "공동 관리자 해제" if role == "admin" else "공동 관리자 지정"
    active_action = "비활성화" if active else "활성화"
    labels = {"role": role_action, "active": active_action, "delete": "접근 권한 삭제"}
    state = st.session_state
    pending = state.get("teacher_permissions_pending")
    with st.container(key=f"permissions_row_{teacher_id}"):
        address, permission, status, actions = st.columns(ROW_WIDTHS)
        address.text(email + (" (나)" if is_me else ""))
        permission.badge(ROLES[role], color="violet" if role != "teacher" else "blue")
        status.badge("활성" if active else "비활성", color="green" if active else "gray")
        if read_only:
            actions.caption("권한 변경 불가")
            return
        with actions.popover("관리", width="stretch"):
            for action, label in labels.items():
                if st.button(label, key=f"teacher_{action}_{teacher_id}", width="stretch"):
                    state.teacher_permissions_pending = (*context, action)
                    st.rerun()
        if not pending or pending[:-1] != context:
            return
        action = pending[-1]
        st.text(f"{email} · {labels[action]}")
        messages = {
            "role": ("공동 관리자에게 교사 관리와 전체 AI 서비스 제어 권한이 부여됩니다."
                     if role == "teacher" else "일반 교사로 전환되며 기존 자료와 활동 데이터는 유지됩니다."),
            "active": ("이 계정의 웹앱 접근을 차단할까요?" if active else "웹앱 접근을 다시 허용할까요?"),
            "delete": "이 계정의 웹앱 접근 권한을 삭제할까요? Google 계정은 유지됩니다.",
        }
        st.warning(messages[action])
        confirm, cancel = st.columns(2)
        if confirm.button("변경 확인", key=f"teacher_confirm_{teacher_id}", type="primary"):
            try:
                if action == "role":
                    set_teacher_role(actor, email, "teacher" if role == "admin" else "admin")
                elif action == "active":
                    set_teacher_active(actor, email, not active)
                else:
                    delete_teacher(actor, email)
            except (AuthenticationError, ValueError) as exc:
                state.pop("teacher_permissions_pending", None)
                st.error(str(exc))
            else:
                state.pop("teacher_permissions_pending", None)
                state.teacher_permissions_notice = "교사 접근 권한을 변경했습니다."
                st.rerun()
        if cancel.button("취소", key=f"teacher_cancel_{teacher_id}"):
            state.pop("teacher_permissions_pending", None)
            st.rerun()
