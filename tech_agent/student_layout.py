"""Student-only visual components. Dynamic lesson content uses Streamlit widgets."""

import streamlit as st


_STYLE = """
<style>
.stApp {
    --maker-blue: #2563EB;
    --maker-hover: #1D4ED8;
    --maker-mint: #0D9488;
    --maker-border: #E2E8F0;
    --maker-muted: #64748B;
    background: #F1F5F9; color: #0F172A;
    font-family: "Noto Sans KR", "Malgun Gothic", sans-serif;
}
.stMainBlockContainer { max-width: 1280px; padding: 1.5rem clamp(1rem, 3vw, 2rem) 2rem; }
.stApp [data-testid="stHeader"] { display: none; }
.stApp :is(h1,h2,h3,h4) { color: #0F172A; word-break: keep-all; overflow-wrap: anywhere; }
.stApp h2 { font-size: clamp(1.375rem, 3vw, 1.75rem); }
.stApp h3 { font-size: 1.2rem; }
.stApp p, .stApp li { line-height: 1.6; overflow-wrap: anywhere; }
.stApp p { word-break: keep-all; }
.stApp button { min-height: 44px; border-radius: 12px; white-space: normal; }
.stApp button:is([kind="primary"], [kind="primaryFormSubmit"]),
.stApp button[data-testid="stChatInputSubmitButton"]:not(:disabled) {
    background: var(--maker-blue); border-color: var(--maker-blue); color: white;
}
.stApp button:is([kind="primary"], [kind="primaryFormSubmit"]):hover,
.stApp button[data-testid="stChatInputSubmitButton"]:not(:disabled):hover {
    background: var(--maker-hover); border-color: var(--maker-hover); color: white;
}
.stApp :is(button,input,textarea):focus-visible { outline: 2px solid var(--maker-blue); outline-offset: 2px; }
.stApp [data-baseweb="input"]:focus-within, .stApp [data-baseweb="textarea"]:focus-within { border-color: var(--maker-blue); }
.st-key-student_composer [data-testid="stChatInput"]:focus-within > div:first-child {
    border-color: var(--maker-blue) !important;
}
.st-key-student_composer textarea:focus-visible { outline: none; }
.stApp [role="radiogroup"] label:has(input:checked) > div:first-child { background-color: var(--maker-blue); }
.stApp img { max-width: 100%; height: auto; }
.maker-brand {
    min-height: 64px; display: flex; align-items: center; gap: 12px;
    padding: 10px 16px; background: #fff; border-bottom: 1px solid var(--maker-border);
    border-radius: 12px; box-sizing: border-box;
}
.maker-brand-mark {
    flex: 0 0 40px; width: 40px; height: 40px; border-radius: 12px;
    display: grid; place-items: center; background: var(--maker-blue); color: #fff; font-size: 23px;
}
.maker-brand strong { display: block; font-size: clamp(1.125rem, 2vw, 1.5rem); line-height: 1.14; }
.maker-brand small { display: block; font-size: 13px; color: #475569; margin-top: 3px; }
.maker-mode {
    margin-inline-start: auto; white-space: nowrap; border-radius: 999px;
    padding: 4px 10px; background: #EFF6FF; color: #1E40AF; font-size: 13px; font-weight: 650;
}
.st-key-student_join, .st-key-student_safety, .st-key-student_context,
.st-key-student_support, .st-key-student_chat, .st-key-student_help {
    background: #fff; border: 1px solid var(--maker-border); border-radius: 16px;
    padding: clamp(12px, 2vw, 24px); box-shadow: 0 6px 20px #0F172A08; min-width: 0;
}
.st-key-student_join { max-width: 464px; margin: clamp(24px, 7vh, 68px) auto; text-align: center; }
.st-key-student_join label { justify-content: center; }
.st-key-student_join input { text-align: center; font-size: 1.125rem; letter-spacing: .16em; text-transform: uppercase; }
.st-key-student_join h3 { font-size: clamp(1.375rem, 3vw, 1.625rem); }
.st-key-student_join :is(h3, p) { text-align: center; }
.st-key-student_join [data-testid="stImage"] { display: flex; justify-content: center; }
.st-key-student_safety_page, .st-key-student_safety_context { max-width: 720px; margin-inline: auto; }
.st-key-student_safety_rule p { font-size: 1.2rem; font-weight: 650; }
.st-key-student_safety [data-baseweb="progress-bar"] > div > div { background-color: var(--maker-blue); }
.st-key-student_choices [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; gap: 8px; }
.st-key-student_choices [data-testid="stColumn"] { width: calc(50% - 4px) !important; min-width: 0; }
.st-key-student_choices button { min-height: 58px; }
.st-key-student_choices [data-testid="stColumn"]:first-child button { background: #EFF6FF; border-color: #BFDBFE; color: #1E40AF; }
.st-key-student_choices [data-testid="stColumn"]:last-child button { background: #FFF7F7; border-color: #FECACA; color: #991B1B; }
.st-key-student_context { padding-block: 12px; }
.st-key-student_safety_context .st-key-student_context { padding-block: 20px; }
.st-key-student_context h2 { margin: 0; padding: 0; line-height: 1.25; }
.st-key-student_help { background: #F0FDFA; border-color: #99F6E4; padding: clamp(12px, 2vw, 20px); }
.stApp .st-key-student_help button:is([kind="primary"], [kind="primaryFormSubmit"]) { background: #0F766E; border-color: #0F766E; color: #fff; }
.stApp .st-key-student_help button:is([kind="primary"], [kind="primaryFormSubmit"]):hover { background: #115E59; }
.st-key-student_workspace {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 2.65fr);
    grid-template-rows: auto 1fr;
    grid-template-areas: "help chat" "tools chat";
    gap: 16px 24px; align-items: start;
}
.st-key-student_workspace > * { min-width: 0; }
.st-key-student_workspace > :is(.st-key-student_help, .st-key-student_help_error,
        :has(.st-key-student_help, .st-key-student_help_error)) { grid-area: help; }
.st-key-student_workspace > :is(.st-key-student_tools, :has(.st-key-student_tools)) { grid-area: tools; }
.st-key-student_workspace > :is(.st-key-student_chat, :has(.st-key-student_chat)) { grid-area: chat; }
.st-key-student_workspace:not(:has(.st-key-student_help, .st-key-student_help_error)) {
    grid-template-rows: auto; grid-template-areas: "tools chat";
}
.st-key-student_stage_list { max-height: min(34vh, 320px); overflow-y: auto; }
.st-key-student_chat { --maker-history-height: clamp(200px, calc(100dvh - 450px), 800px); }
.st-key-student_chat > :has(> .st-key-student_history),
.st-key-student_history {
    /* Streamlit reserves its pixel height on the block and its flex wrapper. */
    height: var(--maker-history-height) !important;
    min-height: 0 !important;
    max-height: none !important;
    flex: none !important;
}
.st-key-student_history { border-color: var(--maker-border); background: #FAFCFF; }
.st-key-student_history [class*="st-key-student_bubble_"] { min-width: 0; }
.st-key-student_history [data-testid="stChatMessage"] {
    border-radius: 14px; background: #fff; border: 1px solid var(--maker-border); min-width: 0;
}
[class*="st-key-student_bubble_user_"] { width: fit-content; max-width: 92%; margin-inline-start: auto; }
[class*="st-key-student_bubble_user_"] [data-testid="stChatMessage"] { background: #DBEAFE; border-color: #BFDBFE; flex-direction: row-reverse; }
.st-key-student_history [data-testid="stChatMessageContent"] { min-width: 0; }
.st-key-student_history :is(pre,table) { max-width: 100%; overflow: auto; }
.st-key-student_composer { padding-top: 8px; }
.maker-print {
    width: 100%; padding: 8px 12px; border: 1px solid var(--maker-border);
    background: #fff; color: #0F172A; font: inherit; cursor: pointer;
}
.maker-print:hover { border-color: var(--maker-blue); color: var(--maker-hover); }
@media (max-width: 900px) {
    .st-key-student_workspace {
        grid-template-columns: minmax(0, 1fr);
        grid-template-rows: auto;
        grid-template-areas: "chat" "help" "tools";
    }
    .st-key-student_workspace:not(:has(.st-key-student_help, .st-key-student_help_error)) { grid-template-areas: "chat" "tools"; }
    .st-key-student_chat { --maker-history-height: clamp(160px, 33dvh, 440px); }
}
@media (max-width: 480px) {
    .maker-brand { padding-inline: 10px; gap: 8px; }
    .maker-brand small { font-size: 12px; }
    .maker-mode { padding-inline: 7px; font-size: 12px; }
    .st-key-student_chat { padding: 10px; }
    .st-key-student_history { padding: 6px; border: 0; background: transparent; }
    .st-key-student_history [data-testid="stChatMessage"] { padding: 9px; gap: 8px; }
    [class*="st-key-student_bubble_user_"] { max-width: 100%; }
}
@media print {
    .st-key-student_workspace { display: block; }
    .st-key-student_chat > :has(> .st-key-student_history),
    .st-key-student_history, .st-key-student_stage_list { height: auto !important; max-height: none; overflow: visible; }
    .st-key-student_composer, .st-key-student_help, .maker-print { display: none; }
}
</style>
"""

JOIN_ART = """
<svg class="maker-chip" viewBox="0 0 280 112" role="img" aria-label="회로가 연결된 AI 칩" xmlns="http://www.w3.org/2000/svg">
  <rect x="0" y="0" width="280" height="112" rx="20" fill="#EFF6FF"/>
  <path d="M20 34H53L71 52H104 M30 81H68L86 64H106 M174 47H198L217 26H260 M175 65H216L234 84H255" fill="none" stroke="#60A5FA" stroke-width="2"/>
  <circle cx="20" cy="34" r="4" fill="#2563EB"/><circle cx="30" cy="81" r="4" fill="#0D9488"/>
  <circle cx="260" cy="26" r="4" fill="#0D9488"/><circle cx="255" cy="84" r="4" fill="#2563EB"/>
  <path d="M119 22V12 M133 22V12 M147 22V12 M161 22V12 M119 100V90 M133 100V90 M147 100V90 M161 100V90" stroke="#93C5FD" stroke-width="3" stroke-linecap="round"/>
  <rect x="101" y="22" width="78" height="68" rx="14" fill="#2563EB"/>
  <rect x="111" y="32" width="58" height="48" rx="9" fill="#1D4ED8" stroke="#93C5FD"/>
  <text x="140" y="64" text-anchor="middle" font-family="sans-serif" font-size="24" font-weight="700" fill="white">AI</text>
</svg>
"""


def apply_student_style():
    st.html(_STYLE)


def render_brand():
    st.html("""
        <header class="maker-brand">
            <span class="maker-brand-mark" aria-hidden="true">⚙</span>
            <div><strong>TECH MAKER AI</strong><small>기술을 배우고, 만들고, 해결하다.</small></div>
            <span class="maker-mode">학생 모드</span>
        </header>
    """)


def render_print_button():
    st.html("""
        <button type="button" class="maker-print" id="maker-print">인쇄 / PDF 저장</button>
        <script>
            document.getElementById("maker-print").onclick = () => window.print();
        </script>
    """, unsafe_allow_javascript=True)


def message_bubble(role, key):
    variant = "user" if role == "user" else "ai"
    wrapper = st.container(key=f"student_bubble_{variant}_{key}")
    avatar = ":material/smart_toy:" if variant == "ai" else ":material/person:"
    return wrapper.chat_message(role, avatar=avatar)
