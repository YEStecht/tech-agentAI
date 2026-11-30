"""Teacher UI for short-lived anonymous help-request queues."""

from datetime import datetime
from functools import lru_cache
from io import BytesIO
import os
from string import punctuation
from urllib.parse import urlsplit

import qrcode
import streamlit as st

from ai_usage import KST, configured_limits, reservation_time
from auth import AuthenticationError
from help_request_service import waiting_seconds
from secure_database import (
    authenticated_actor_context, complete_help_request, end_help_session,
    get_active_help_session, get_ai_service_status, get_help_settings,
    list_pending_help_requests, list_practices, save_help_settings,
    set_ai_service_enabled, start_help_session,
)


STUDENT_APP_URL = "https://tech-agent-ai.streamlit.app"


def _clock(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(KST).strftime("%H:%M:%S")
    except (TypeError, ValueError):
        return "-"


def _duration(seconds):
    minutes, remainder = divmod(seconds, 60)
    return f"{minutes}분 {remainder}초" if minutes else f"{remainder}초"


def _student_site():
    configured = os.getenv("STUDENT_APP_URL", STUDENT_APP_URL).strip()
    try:
        url = urlsplit(configured)
        if (url.scheme == "https" and url.hostname and url.username is None
                and url.path in ("", "/") and not (url.query or url.fragment)
                and all(not char.isspace() and char != "\\" for char in configured)):
            return f"https://{url.netloc}"
    except ValueError:
        pass
    return STUDENT_APP_URL


@lru_cache(maxsize=4)
def _student_qr(url):
    image = qrcode.make(url)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _student_access(join_code):
    url = _student_site()
    qr = _student_qr(url)
    access, qr_column = st.columns([2, 1])
    with access:
        st.markdown("**수업 참여 코드**")
        if join_code:
            with st.container(key="class_join_code"):
                st.code(join_code, language=None)
        else:
            st.caption("미발급 · 수업을 시작하면 코드가 표시됩니다.")
        st.caption("학생은 사이트에 접속한 뒤 6자리 코드를 입력합니다.")
        st.code(url, language=None)
    with qr_column:
        st.image(qr, width=144, caption="학생용 사이트 QR")
        st.download_button("QR PNG 다운로드", qr, "student-qr.png", "image/png", on_click="ignore")
    with st.expander("QR 확대 보기"):
        with st.container(key="class_qr_enlarged"):
            st.image(qr, width=380)
            if join_code:
                st.markdown("**수업 참여 코드**")
                st.code(join_code, language=None)


def _overview(status, daily_limit, session, waiting):
    with st.container(key="class_kpis"):
        classes, usage, queue = st.columns(3)
        classes.metric(
            "진행 중인 수업" if status else "선택 실습 진행 수업",
            status["active_classes"] if status else int(bool(session)),
            border=True,
        )
        usage.metric(
            "오늘 학생 AI 이용량", f"{status['today_count']} / {daily_limit}" if status else "관리자 전용",
            border=True,
        )
        if status:
            usage.progress(min(status["today_count"] / daily_limit, 1.0), text="일일 사용량")
        queue_key = "class_help_pending_kpi" if isinstance(waiting, int) and waiting > 0 else "class_help_kpi"
        with queue, st.container(key=queue_key):
            st.metric("대기 중인 도움 요청", waiting, border=True)
    if session:
        st.caption("도움 요청 수는 선택한 수업 기준입니다.")


def _notify_new_requests(session, requests):
    seen_by_class = st.session_state.setdefault("class_help_seen", {})
    session_id = session["id"]
    current_ids = {item["id"] for item in requests}
    if session_id not in seen_by_class:
        seen_by_class[session_id] = current_ids
        return

    seen = seen_by_class[session_id]
    class_label = session.get("class_label") or "학급 미지정"
    label = "".join(f"\\{char}" if char in punctuation else char for char in class_label)
    for item in requests:
        if item["id"] not in seen:
            st.toast(f"도움 요청 · {label} · {item['group_number']}모둠 · {item['seat_number']}번 좌석", icon="🔔")
            seen.add(item["id"])


@st.fragment(run_every="7s")
def _request_queue(id_token, status, daily_limit, session, practice_title):
    try:
        with authenticated_actor_context(id_token):
            requests = list_pending_help_requests(session["id"])
            _notify_new_requests(session, requests)
            _overview(status, daily_limit, session, len(requests))
            with st.container(key="class_help_queue", border=True):
                title, refresh = st.columns([3, 1], vertical_alignment="center")
                title.markdown("#### 도움 요청 목록")
                if refresh.button("새로고침", key=f"help_refresh_{session['id']}"):
                    st.rerun(scope="fragment")
                if not requests:
                    st.caption("기다리는 학생이 없습니다.")
                else:
                    with st.container(key="class_help_pending_rows", height=320 if len(requests) >= 3 else "content", border=False):
                        for item in requests:
                            stage = item.get("stage_title") or "미분류"
                            if item.get("step_title"):
                                stage += f" → {item['step_title']}"
                            with st.container(border=True):
                                details, action = st.columns([3, 1])
                                details.markdown(f"**{item['group_number']}모둠 · {item['seat_number']}번 좌석**")
                                details.badge(f"대기 {_duration(waiting_seconds(item))}", color="orange")
                                details.text(practice_title)
                                details.text(f"제작 단계 · {stage}")
                                details.caption(f"요청 시각 {_clock(item['requested_at'])}")
                                if action.button("해결 완료", key=f"complete_help_{item['id']}", width="stretch"):
                                    complete_help_request(item["id"], session["id"])
                                    st.rerun(scope="fragment")
    except AuthenticationError:
        st.warning("로그인 정보가 만료되었거나 교사 권한이 변경되었습니다. 다시 로그인해 주세요.")
        if st.button("다시 로그인", key=f"help_relogin_{session['id']}"):
            st.session_state.pop("firebase_id_token", None)
            st.session_state["firebase_logout_requested"] = True
            st.rerun()


def render_help_management(id_token, actor):
    owner = (actor.get("uid"), actor.get("email"), actor.get("school_id"))
    if st.session_state.get("class_help_owner") != owner:
        st.session_state.pop("class_help_seen", None)
        st.session_state.class_help_owner = owner
    st.header("수업 운영")
    st.caption("수업을 열고 학생 참여와 도움 요청을 관리합니다.")
    status = None
    daily_limit = None
    if actor.get("role") in {"super_admin", "admin"}:
        _, today = reservation_time()
        status = get_ai_service_status(today)
        daily_limit = configured_limits().global_day

    practices = list_practices()
    labels = {item["id"]: item["title"] for item in practices}
    practice_id = None
    settings = {}
    session = None
    if labels:
        practice_id = st.selectbox(
            "대상 실습", options=list(labels), format_func=labels.get, key="help_practice_id",
        )
        settings = get_help_settings(practice_id)
        session = get_active_help_session(practice_id)

    if session and settings.get("enabled"):
        _request_queue(id_token, status, daily_limit, session, labels[practice_id])
    else:
        _overview(status, daily_limit, session, "사용 안 함" if session else "수업 없음")
        with st.container(key="class_help_queue", border=True):
            st.markdown("#### 도움 요청 목록")
            st.caption("도움 요청이 꺼져 있습니다." if session else "진행 중인 선택 수업이 없습니다.")

    with st.container(key="class_board"):
        setup_column, access_column = st.columns([1, 1.15])
    with setup_column, st.container(key="class_setup"):
        st.markdown("#### 수업 설정")
        if practice_id is None:
            st.info("먼저 실습을 등록해 주세요.")
        else:
            _render_settings(practice_id, settings)
            if session:
                st.caption("진행 중인 수업에서 도움 요청 설정을 바꿀 수 있습니다. 학급·좌석 범위는 다음 수업부터 적용됩니다.")
            else:
                st.caption("학급과 좌석 설정을 저장한 뒤 수업을 시작하세요.")
                if st.button("수업 시작", type="primary", width="stretch"):
                    try:
                        start_help_session(practice_id)
                        st.rerun()
                    except ValueError as exc:
                        st.warning(str(exc))

    with access_column, st.container(key="class_current"):
        st.markdown("#### 학생 접속")
        if practice_id is not None:
            st.text(labels[practice_id])
        if session:
            st.badge("진행 중", color="green")
            if session.get("class_label"):
                st.text(session["class_label"])
            st.caption(
                f"{session['group_count']}개 모둠 · 모둠당 최대 {session['max_seats']}석 · "
                f"시작 {_clock(session['started_at'])}"
            )
        else:
            st.caption("진행 중인 선택 수업이 없습니다." if labels else "먼저 실습을 등록해 주세요.")
        _student_access(session.get("join_code") if session else None)
        if session:
            if st.button("수업 종료", type="secondary"):
                end_help_session(session["id"])
                st.session_state.get("class_help_seen", {}).pop(session["id"], None)
                st.rerun()

    if status:
        with st.container(border=True, key="class_ai_controls"):
            service, action = st.columns([2, 1])
            service.markdown("**학생 AI 이용 가능**" if status["enabled"] else "**학생 AI 중지**")
            service.caption("수업 종료와 별개로 새 AI 요청을 제어합니다.")
            target = not status["enabled"]
            if action.button(
                "전체 AI 이용 재개" if target else "전체 AI 이용 중지",
                type="primary" if target else "secondary",
                width="stretch",
                key="class_ai_service_toggle",
            ):
                set_ai_service_enabled(target)
                st.rerun()


def _render_settings(practice_id, settings):
    with st.form(f"help_settings_{practice_id}", border=False):
        class_label = st.text_input("학급 또는 수업 구분명", value=settings.get("class_label") or "")
        enabled = st.toggle("수업 중 도움 요청 사용", value=bool(settings.get("enabled")))
        groups, seats = st.columns(2)
        group_count = groups.number_input(
            "모둠 수", min_value=1, max_value=30, value=int(settings.get("group_count", 1)),
        )
        max_seats = seats.number_input(
            "모둠당 최대 좌석 수", min_value=1, max_value=12, value=int(settings.get("max_seats", 1)),
        )
        if st.form_submit_button("설정 저장"):
            try:
                save_help_settings(practice_id, enabled, class_label, group_count, max_seats)
                st.session_state.class_settings_notice = practice_id
                st.rerun()
            except (AuthenticationError, ValueError) as exc:
                st.warning(str(exc))
    if st.session_state.pop("class_settings_notice", None) == practice_id:
        st.success("수업 설정을 저장했습니다.")

