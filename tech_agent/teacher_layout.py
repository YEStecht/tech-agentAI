"""Presentation helpers scoped to the teacher app."""

import streamlit as st


STYLE = """
<style>
.stApp {
    --navy: #0F172A; --primary: #2563EB; --hover: #1D4ED8;
    --teal: #0D9488; --indigo: #6366F1; --surface: #FFFFFF; --canvas: #F1F5F9;
    --muted: #64748B; --line: #E2E8F0; --success: #16A34A; --warning: #F59E0B; --danger: #DC2626;
    background: var(--canvas); color: var(--navy);
    font-family: "Noto Sans KR", "Malgun Gothic", sans-serif;
}
.stMainBlockContainer { max-width: 1280px; padding: 1.5rem clamp(1rem,3vw,2rem) 2rem; }
.stApp [data-testid="stHeader"] { display: none; }
.stApp :is(h1,h2,h3,h4,p) { overflow-wrap: anywhere; word-break: keep-all; }
.stApp h2 { font-size: 1.625rem; }
.stApp h3 { font-size: 1.5rem; }
.stApp h4 { font-size: 1.125rem; }
.stApp :is(p,li) { line-height: 1.55; }
.stApp button { min-height: 44px; border-radius: 12px; white-space: normal; }
.stApp :is(button,input,textarea,a,[role="tab"]):focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
.stApp button:is([kind="primary"],[kind="primaryFormSubmit"],[data-variant="primary"],[data-variant="primaryFormSubmit"]):not(:disabled) {
    background: var(--primary); border-color: var(--primary); color: #fff;
}
.stApp button:is([kind="primary"],[kind="primaryFormSubmit"],[data-variant="primary"],[data-variant="primaryFormSubmit"]):not(:disabled):hover {
    background: var(--hover); border-color: var(--hover);
}
.stApp button:is([aria-pressed="true"], [role="radio"][aria-checked="true"]) {
    background: #DBEAFE; color: #1E40AF; border-color: #93C5FD;
}
.stApp button:is([aria-pressed="false"], [role="radio"][aria-checked="false"]):not(:disabled):hover {
    background: #EFF6FF; border-color: #93C5FD; color: #1E40AF;
}
.stApp [role="tab"][aria-selected="true"] { color: var(--hover); }
.stApp :is([data-baseweb="tab-highlight"], [role="tab"] .react-aria-SelectionIndicator) { background: var(--primary); }
.stApp :is([data-baseweb="input"],[data-baseweb="textarea"],[data-baseweb="select"] > div):focus-within {
    border-color: var(--primary);
}
.stApp input[role="switch"]:checked + div, .stApp [data-baseweb="progress-bar"] > div > div { background: var(--primary); }
.studio-brand { min-height: 64px; display: flex; align-items: center; gap: 12px; }
.studio-brand strong { display: block; font-size: clamp(1.125rem,2vw,1.5rem); line-height: 1.15; color: #fff; }
.studio-brand small { color: #BFDBFE; font-size: .8125rem; letter-spacing: .14em; }
.studio-mark {
    flex: 0 0 40px; height: 40px; display: grid; place-items: center;
    background: var(--primary); color: #fff; border-radius: 12px; font-size: 22px;
}
.st-key-teacher_brand { background: var(--navy); border-radius: 16px; padding: 4px 16px; }
.st-key-teacher_account { background: #EAF2FF; border: 1px solid #DBEAFE; padding: 8px 12px; border-radius: 12px; }
.st-key-teacher_account pre { white-space: pre-wrap; overflow-wrap: anywhere; }
.st-key-teacher_auth_card {
    max-width: 450px; margin: clamp(24px,8vh,72px) auto;
    text-align: center; background: var(--surface); padding: 24px;
    border: 1px solid var(--line); border-radius: 16px; box-shadow: 0 8px 28px #0F172A0C;
}
.st-key-teacher_auth_card:has(.st-key-teacher_auth_ok) { display: none; }
.st-key-teacher_auth_card :is(h2,p) { text-align: center; }
.st-key-teacher_workspace { min-width: 0; }
.st-key-teacher_workspace pre { white-space: pre-wrap; overflow-wrap: anywhere; }
.st-key-teacher_nav, .st-key-practice_nav, .st-key-practice_progress, [class*="st-key-practice_card_"],
.st-key-permissions_registration, .st-key-permissions_filters,
.st-key-class_current, .st-key-class_ai_controls, .st-key-class_setup,
.st-key-stat_filters, .st-key-stat_trend, .st-key-stat_stages, .st-key-stat_patterns {
    background: var(--surface); border: 1px solid var(--line); border-radius: 16px;
    padding: clamp(14px,2vw,24px); box-shadow: 0 4px 16px #0F172A07; min-width: 0;
}
.st-key-teacher_nav, .st-key-practice_nav { padding: 8px 12px; }
.st-key-teacher_workspace [data-testid="stMetric"] { background: var(--surface); border-color: var(--line); border-radius: 12px; }
.st-key-class_kpis [data-testid="stMetric"] { padding: 12px; }
.st-key-class_kpis [data-testid="stMetricValue"],
.st-key-class_kpis [data-testid="stMetricValue"] * {
    font-size: clamp(1rem,2.6vw,1.8rem); white-space: normal; overflow-wrap: anywhere;
}
.st-key-class_kpis [data-testid="stMetricLabel"] p { white-space: normal; font-size: .8125rem; }
.st-key-class_help_queue { background: var(--surface); }
.st-key-class_help_pending_kpi [data-testid="stMetric"],
.st-key-class_help_queue:has(.st-key-class_help_pending_rows) {
    background: #FFF7ED; border-color: #FDBA74;
}
.st-key-class_help_pending_kpi [data-testid="stMetric"] :is([data-testid="stMetricValue"], p),
.st-key-class_help_queue:has(.st-key-class_help_pending_rows) h4,
.st-key-class_help_pending_rows :is(strong, [data-testid="stBadge"]) { color: #C2410C; }
.st-key-class_qr_enlarged code { font-size: clamp(1rem,4vw,2rem); letter-spacing: .12em; }
.st-key-class_current code { overflow-wrap: anywhere; }
.st-key-class_join_code code { font-size: clamp(1.125rem,2vw,1.5rem); letter-spacing: .12em; }
.studio-steps { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(5,minmax(0,1fr)); gap: 8px; }
.studio-steps li { border-top: 3px solid var(--line); background: var(--canvas); padding: 8px; border-radius: 8px; overflow-wrap: anywhere; }
.studio-steps li[aria-current="step"] { border-color: var(--primary); color: #1E40AF; background: #EFF6FF; }
.studio-steps li[data-status="done"] { border-color: var(--teal); }
.studio-steps small { display: block; color: #475569; }
.st-key-permissions_header {
    background: var(--navy); color: white; padding: 10px 14px; border-radius: 12px 12px 0 0;
}
.st-key-permissions_table { gap: 0; }
[class*="st-key-permissions_row_"] { background: var(--surface); border: 1px solid var(--line); border-top: 0; padding: 10px 14px; }
@media (max-width: 850px) {
    .st-key-class_board [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-class_setup) { flex-direction: column; }
    .st-key-class_board [data-testid="stColumn"]:is(:has(.st-key-class_setup), :has(.st-key-class_current)) { width: 100% !important; }
}
@media (max-width: 640px) {
    .st-key-class_kpis [data-testid="stHorizontalBlock"] { flex-direction: row; flex-wrap: nowrap; gap: 6px; }
    .st-key-class_kpis [data-testid="stColumn"] { flex: 1 1 0; width: 33% !important; min-width: 0 !important; }
    .st-key-teacher_workspace .st-key-class_kpis [data-testid="stMetric"] { padding: 8px; }
    .studio-steps { grid-template-columns: repeat(auto-fit, minmax(100px,1fr)); }
    .st-key-permissions_header { display: none; }
    [class*="st-key-permissions_row_"] { border-top: 1px solid var(--line); border-radius: 12px; }
    .st-key-permissions_table { gap: 8px; }
    .st-key-teacher_workspace [data-testid="stMetric"] { padding: 12px; }
}
</style>
"""


def render_brand():
    with st.container(key="teacher_brand"):
        st.html("""
            <header class="studio-brand">
                <span class="studio-mark" aria-hidden="true">⚙</span>
                <div><strong>TECH MAKER AI</strong><small>TEACHER STUDIO</small></div>
            </header>
        """)


def render_stepper(labels, step, completed):
    from html import escape

    items = []
    for index, label in enumerate(labels, 1):
        current = index == step
        done = completed[index - 1] and not current
        status = "현재" if current else "완료" if done else "미완료"
        marker = ' aria-current="step"' if current else ' data-status="done"' if done else ""
        items.append(f'<li{marker}><strong>{index}. {escape(label)}</strong><small>{status}</small></li>')
    st.html('<ol aria-label="실습 등록 단계" class="studio-steps">' + "".join(items) + "</ol>")
