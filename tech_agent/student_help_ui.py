"""Optional teacher-help controls for a student already in a class session."""

import streamlit as st

from database import (
    cancel_help_request, create_help_request, get_help_session,
    get_student_help_request, is_help_request_enabled,
)


def _validate_position(group, seat, session):
    if not group.strip():
        return None, "모둠 번호를 입력해 주세요."
    if not seat.strip():
        return None, "좌석 번호를 입력해 주세요."
    try:
        group_number, seat_number = int(group), int(seat)
    except ValueError:
        return None, "모둠과 좌석 번호는 정수로 입력해 주세요."
    if str(group_number) != group.strip() or str(seat_number) != seat.strip():
        return None, "모둠과 좌석 번호는 정수로 입력해 주세요."
    if not 1 <= group_number <= int(session["group_count"]):
        return None, f"모둠 번호는 1~{session['group_count']}로 입력해 주세요."
    if not 1 <= seat_number <= int(session["max_seats"]):
        return None, f"좌석 번호는 1~{session['max_seats']}로 입력해 주세요."
    return (group_number, seat_number), None


def render_student_help(class_session, student_session_id, stage):
    if not class_session:
        return
    session = get_help_session(class_session["id"])
    if not session or not session.get("active"):
        return
    try:
        enabled = is_help_request_enabled(class_session["id"], session)
    except TypeError:  # Compatibility with older database adapters.
        enabled = is_help_request_enabled(class_session["id"])
    if not enabled:
        return
    position_key = f"help_position_{session['id']}"
    edit_key = f"help_edit_{session['id']}"
    with st.container(border=True):
        st.markdown("### 🙋 선생님 도움이 필요해?")
        st.caption("긴급한 안전 문제라면 기다리지 말고 즉시 선생님께 직접 알려.")
        current = get_student_help_request(session["id"], student_session_id)
        if current and current.get("status") == "waiting":
            @st.fragment(run_every="7s")
            def waiting_status():
                latest = get_student_help_request(session["id"], student_session_id)
                if not latest or latest.get("status") != "waiting":
                    st.rerun()
                st.info("선생님을 기다려 주세요.")
                if st.button("요청 취소", key=f"help_cancel_{latest['id']}",
                             use_container_width=True):
                    cancel_help_request(latest["id"], session["id"], student_session_id)
                    st.rerun()
            waiting_status()
            return
        if current and current.get("status") == "completed":
            st.success("선생님이 도움 요청을 처리했어. 필요하면 다시 요청할 수 있어.")

        saved = st.session_state.get(position_key)
        if saved:
            _, saved_error = _validate_position(str(saved[0]), str(saved[1]), session)
            if saved_error:
                st.warning("저장된 모둠·좌석 번호가 현재 수업 범위를 벗어났습니다. 번호를 수정해 주세요.")
                st.session_state[edit_key] = True

        if saved and not st.session_state.get(edit_key):
            label_col, edit_col = st.columns([5, 1])
            label_col.markdown(f"**{saved[0]}모둠 · {saved[1]}번 좌석**")
            if edit_col.button("수정", key=f"help_edit_button_{session['id']}"):
                st.session_state[edit_key] = True
                st.rerun()
            if st.button("도움 요청하기", key=f"help_submit_saved_{session['id']}",
                         type="primary", use_container_width=True):
                position, error = _validate_position(str(saved[0]), str(saved[1]), session)
                if error:
                    st.warning(error)
                else:
                    try:
                        create_help_request(
                            session["id"], session["practice_id"], student_session_id,
                            *position, stage,
                        )
                        st.rerun()
                    except ValueError as exc:
                        st.warning(str(exc))
            return

        editing = bool(saved)
        st.caption("모둠과 좌석 번호를 입력해 주세요.")
        with st.form(f"help_position_form_{session['id']}"):
            group_col, seat_col = st.columns(2)
            group = group_col.text_input("모둠", value=str(saved[0]) if saved else "")
            seat = seat_col.text_input("좌석 번호", value=str(saved[1]) if saved else "")
            if editing:
                save_col, cancel_col = st.columns(2)
                submitted = save_col.form_submit_button("저장", use_container_width=True)
                cancelled = cancel_col.form_submit_button("취소", use_container_width=True)
            else:
                submitted = st.form_submit_button(
                    "도움 요청하기", type="primary", use_container_width=True,
                )
                cancelled = False
        if cancelled:
            st.session_state[edit_key] = False
            st.rerun()
        if submitted:
            position, error = _validate_position(group, seat, session)
            if error:
                st.warning(error)
                return
            if editing:
                st.session_state[position_key] = position
                st.session_state[edit_key] = False
                st.rerun()
                return
            try:
                create_help_request(
                    session["id"], session["practice_id"], student_session_id,
                    *position, stage,
                )
                st.session_state[position_key] = position
                st.session_state[edit_key] = False
                st.rerun()
            except ValueError as exc:
                st.warning(str(exc))
