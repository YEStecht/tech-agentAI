"""교사용 관리 화면."""

import streamlit as st

from auth import AuthenticationError, admin_email, get_setting, verify_id_token
from firebase_auth_component import firebase_google_auth
from secure_database import init_db
import secure_database
from teacher_layout import STYLE, render_brand
from teacher_permissions import authorize

st.set_page_config(page_title="TECH MAKER AI · Teacher Studio", page_icon="⚙️", layout="wide")
st.html(STYLE)
render_brand()

firebase_config = {
    "apiKey": get_setting("FIREBASE_API_KEY"),
    "authDomain": get_setting("FIREBASE_AUTH_DOMAIN"),
    "projectId": get_setting("FIREBASE_PROJECT_ID"),
    "appId": get_setting("FIREBASE_APP_ID"),
}
if not admin_email() or not all(firebase_config.values()):
    st.error("관리자 이메일 또는 Firebase 웹 설정이 누락되어 교사 로그인을 차단했습니다.")
    st.stop()

logout_requested = st.session_state.pop("firebase_logout_requested", False)
auth_card = st.container(key="teacher_auth_card")
with auth_card:
    st.header("교사 Google 로그인")
    st.write("수업을 열고 학생의 작업과 실습 자료를 관리하세요.")
    st.caption("승인된 교사 Google 계정으로 로그인할 수 있습니다.")
    result = firebase_google_auth(firebase_config, logout=logout_requested)
if result and result.get("token"):
    st.session_state["firebase_id_token"] = result["token"]
elif result and result.get("token") is None:
    st.session_state.pop("firebase_id_token", None)

token = st.session_state.get("firebase_id_token")
try:
    identity = verify_id_token(token)
    actor = authorize(identity)
except AuthenticationError as exc:
    st.session_state.pop("firebase_id_token", None)
    secure_database.set_actor(None)
    with auth_card:
        if token:
            st.warning(str(exc))
            if st.button("로그아웃", key="teacher_failed_logout"):
                st.session_state["firebase_logout_requested"] = True
                st.rerun()
    st.stop()

# Keep the Firebase component mounted to receive token updates and logout.
with auth_card:
    with st.container(key="teacher_auth_ok"):
        st.html("<span aria-hidden='true'></span>")

secure_database.set_actor(actor)
init_db()

with st.container(key="teacher_account", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
    role_label = {"super_admin": "최고 관리자", "admin": "공동 관리자", "teacher": "일반 교사"}[actor["role"]]
    st.text(f"{actor['email']} · {role_label}")
    if st.button("로그아웃"):
        st.session_state.pop("firebase_id_token", None)
        st.session_state.pop("teacher_menu", None)
        st.session_state.pop("teacher_menu_actor", None)
        secure_database.set_actor(None)
        st.session_state["firebase_logout_requested"] = True
        st.rerun()

menus = ["수업 운영", "실습 관리", "학습 통계"]
if actor["role"] in {"super_admin", "admin"}:
    menus.append("교사 권한")
if (st.session_state.get("teacher_menu_actor") != actor["email"]
        or st.session_state.get("teacher_menu") not in menus):
    st.session_state.teacher_menu_actor = actor["email"]
    st.session_state.teacher_menu = menus[0]
with st.container(key="teacher_nav"):
    menu = st.segmented_control("교사 메뉴", menus, required=True, label_visibility="collapsed", key="teacher_menu")

with st.container(key="teacher_workspace"):
    if menu == "수업 운영":
        from help_request_ui import render_help_management

        render_help_management(st.session_state.get("firebase_id_token"), actor)
    elif menu == "실습 관리":
        from practice_management_ui import render_practice_management

        render_practice_management(actor)
    elif menu == "학습 통계":
        from statistics_ui import render_statistics_dashboard

        render_statistics_dashboard()
    elif menu == "교사 권한" and actor["role"] in {"super_admin", "admin"}:
        from teacher_permissions_ui import render_teacher_permissions

        render_teacher_permissions(actor)
