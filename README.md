# tech-agentAI

## Streamlit Community Cloud deployment

Deploy two apps from `YEStecht/tech-agentAI`, branch `main`, using Python 3.12:

- Student: `tech_agent/app.py`
- Teacher: `tech_agent/teacher.py`

`tech_agent/requirements.txt` is shared by both entrypoints. Community Cloud runs
from the repository root, so use the same layout locally:

```powershell
py -3.12 -m venv tech_agent/.venv312
tech_agent/.venv312/Scripts/python -m pip install -r tech_agent/requirements.txt
tech_agent/.venv312/Scripts/python -m streamlit run tech_agent/app.py
tech_agent/.venv312/Scripts/python -m streamlit run tech_agent/teacher.py
```

Do not commit `.streamlit/secrets.toml`, service-account JSON, or class codes.
Create separate Community Cloud Secrets for each app. Both service accounts must
refer to the same Firebase project when the apps are meant to share data.

### Student app Secrets example

```toml
OPENAI_API_KEY = "example-not-a-real-key"
STUDENT_AI_PER_MINUTE = 5
STUDENT_AI_PER_DAY = 30
STUDENT_AI_GLOBAL_PER_DAY = 300
CLASS_SESSION_HOURS = 12

[firebase_service_account]
type = "service_account"
project_id = "example-project"
private_key_id = "example-key-id"
private_key = """-----BEGIN PRIVATE KEY-----
EXAMPLE-NOT-A-REAL-PRIVATE-KEY
-----END PRIVATE KEY-----
"""
client_email = "example@example-project.iam.gserviceaccount.com"
client_id = "000000000000000000000"
auth_uri = "https://accounts.google.com/o/oauth2/auth"
token_uri = "https://oauth2.googleapis.com/token"
auth_provider_x509_cert_url = "https://www.googleapis.com/oauth2/v1/certs"
client_x509_cert_url = "https://www.googleapis.com/robot/v1/metadata/x509/example"
universe_domain = "googleapis.com"
```

### Teacher app Secrets example

```toml
OPENAI_API_KEY = "example-not-a-real-key"
ADMIN_EMAIL = "admin@example.invalid"
FIREBASE_API_KEY = "example-web-api-key"
FIREBASE_AUTH_DOMAIN = "example-project.firebaseapp.com"
FIREBASE_PROJECT_ID = "example-project"
FIREBASE_APP_ID = "1:000000000000:web:example"
STUDENT_AI_PER_MINUTE = 5
STUDENT_AI_PER_DAY = 30
STUDENT_AI_GLOBAL_PER_DAY = 300
CLASS_SESSION_HOURS = 12

[firebase_service_account]
type = "service_account"
project_id = "example-project"
private_key_id = "example-key-id"
private_key = """-----BEGIN PRIVATE KEY-----
EXAMPLE-NOT-A-REAL-PRIVATE-KEY
-----END PRIVATE KEY-----
"""
client_email = "example@example-project.iam.gserviceaccount.com"
client_id = "000000000000000000000"
auth_uri = "https://accounts.google.com/o/oauth2/auth"
token_uri = "https://oauth2.googleapis.com/token"
auth_provider_x509_cert_url = "https://www.googleapis.com/oauth2/v1/certs"
client_x509_cert_url = "https://www.googleapis.com/robot/v1/metadata/x509/example"
universe_domain = "googleapis.com"
```

The Firebase Admin credential lookup order is Cloud Secrets, then
`GOOGLE_APPLICATION_CREDENTIALS`, then
`tech_agent/.credentials/firebase-admin.json`. An invalid higher-priority Cloud
configuration fails closed and never falls back to another database.

Students enter the six-character code generated from the teacher app's **수업 운영**
menu. There is no fixed student access code or deployment bypass. A class session
expires after `CLASS_SESSION_HOURS` (12 hours by default). The AI counters reset by
Korea Standard Time. They limit request counts, not actual
API charges, and therefore do not guarantee a monetary ceiling.
Teachers can start a class whether or not the optional help-request queue is enabled.
The configured `ADMIN_EMAIL` account and active co-administrators can pause or resume
new student AI calls from the management panel at the top of **수업 운영**.

After deploying the teacher app, add its exact `*.streamlit.app` hostname to
Firebase Console > Authentication > Settings > Authorized domains and enable the
Google provider. Keep `localhost` authorized only when local development requires it.

The local SQLite file `.local_data/student_conversations.db` stores temporary AI
conversation context. A reboot, sleep recovery, redeployment, or instance change can
clear that context; Firestore learning records remain. Test deployment may use a
small invited class and strict quotas. Before school production, approve retention,
deletion, privacy notices, support ownership, OpenAI budget alerts, and incident
procedures. This deployment guide does not change existing operating data or set a
retention period.

## 9단계: Google 로그인 및 교사 권한 설정

학생 앱(`app.py`)은 개인정보 로그인 없이 활성 수업 코드에 연결된 공개 실습만 제공합니다. 교사 앱(`teacher.py`)은
Firebase Authentication의 Google ID 토큰을 서버에서 검증한 뒤 Firestore의
`teacher_permissions` 허용 목록을 매 보호 요청마다 확인합니다. 기존 공유 비밀번호
`TEACHER_PASSWORD`는 더 이상 인증에 사용하지 않습니다.

### Firebase Console

1. **빌드 > Authentication > Sign-in method > Google**을 사용 설정합니다.
2. **빌드 > Authentication > Settings > Authorized domains**에 배포 도메인과
   로컬 테스트용 `localhost`가 있는지 확인합니다.
3. **프로젝트 설정(톱니바퀴) > 일반 > 내 앱 > 웹 앱 > SDK 설정 및 구성**에서
   아래 웹 설정 값을 확인합니다. 서비스 계정 키와 혼동하지 마세요.

### Streamlit 설정

`tech_agent/.streamlit/secrets.toml` 또는 같은 이름의 환경변수에 다음을 설정합니다.
값은 저장소에 커밋하지 않습니다.

```toml
ADMIN_EMAIL = "관리자 Google 이메일"
FIREBASE_API_KEY = "웹 앱 apiKey"
FIREBASE_AUTH_DOMAIN = "웹 앱 authDomain"
FIREBASE_PROJECT_ID = "웹 앱 projectId"
FIREBASE_APP_ID = "웹 앱 appId"
```

기존 `OPENAI_API_KEY`와 Firebase Admin SDK 서비스 계정 설정은 그대로 유지합니다.
`ADMIN_EMAIL`이 없으면 모든 교사 접근이 차단됩니다. 설정된 관리자는 교사 목록에서
비활성화하거나 삭제할 수 없으며, 실제 교사는 관리자가 **교사 계정 관리**에서 이메일과
학교 식별자를 등록해야 합니다. 같은 학교 식별자를 가진 승인 교사만 새로 만든 실습을
공동 관리합니다. 학교 정보가 없는 기존 실습은 관리자만 관리할 수 있습니다.

### 실제 로그인 확인

1. `tech_agent/.venv/Scripts/streamlit run tech_agent/teacher.py`를 실행합니다.
2. 미등록 Google 계정이 차단되고 로그아웃이 가능한지 확인합니다.
3. 관리자 계정으로 로그인해 테스트 교사를 등록한 뒤, 해당 교사가 접근 가능한지 확인합니다.
4. 교사를 비활성화 또는 삭제하고 다음 요청/새로고침에서 즉시 차단되는지 확인합니다.
5. 로그아웃 후 뒤로가기와 새로고침에서도 교사 화면이 열리지 않는지 확인합니다.

테스트가 끝나면 테스트 교사 권한은 관리자 화면에서 삭제합니다. 운영 Firestore 데이터와
Security Rules는 자동 테스트에서 변경하지 않습니다.
