# 6. 계획 — 로그인과 팀 Workspace

> 상태: **1단계 완료**, 2·3단계 계획. 작성 2026-12-01. 단계가 끝날 때마다 이 문서 맨 아래 "진행 기록"을 고칩니다.

## 6.1 왜 하는가

데모 배포를 앞두고 있는데 지금 앱은 **로그인이 없습니다.** 링크를 아는 누구나 회의를 보고 지우고,
Slack 채널을 추가하고, OpenAI 비용을 쓸 수 있습니다. 또 회사 안에서는 **팀마다 회의 공간이 따로** 있어야 합니다.

목표:

1. 계정과 로그인이 있어야만 앱과 API를 쓸 수 있게 합니다.
2. 팀 단위 **Workspace**를 만들고, 회의·요약·정기 회의·저장 화자·Slack 채널·채팅을 workspace 안에 가둡니다.
3. 사람은 **초대 링크**로만 들어옵니다(공개 가입 없음). 한 사람이 여러 workspace에 속할 수 있습니다.

범위 밖: 이메일(보류), SSO(Google/Microsoft 로그인), 결제, 워크스페이스 간 회의 이동.

## 6.2 개념

```
User (계정) ──< Membership (role: owner | admin | member) >── Workspace (팀)
                                                              ├─ meetings ─┬─ voice_profiles, meeting_speakers, auto_speakers
                                                              │            └─ (회의 오디오 파일: data/voices/{meeting_id} 등)
                                                              ├─ recurring_meetings ─ tracked_tasks, task_changes, task_reviews, task_runs
                                                              ├─ speaker_profiles (저장 화자)
                                                              ├─ slack_channels
                                                              └─ chat_messages (+ user_id: 대화 기록은 사람마다)
```

- **현재 workspace**: 화면이 매 요청에 `X-Workspace: <id>` 헤더를 붙입니다. 서버는 그 사람이 그 workspace의 멤버인지 매번 확인합니다.
  마지막에 쓴 workspace는 브라우저(localStorage)와 사용자 표(`last_workspace_id`)에 기억합니다.
- 개인 설정(Theme, Language)은 지금처럼 브라우저에 둡니다. Profile의 이름은 계정 이름으로 바꿉니다.

### 역할 (workspace마다)

| 할 수 있는 일 | member | admin | owner |
|---|:-:|:-:|:-:|
| 회의 만들기·녹음·업로드·요약·이름 바꾸기·Slack 보내기·채팅 | ✅ | ✅ | ✅ |
| 정기 회의 만들기, 저장 화자 등록 | ✅ | ✅ | ✅ |
| 회의 삭제, 저장 화자 삭제 | ❌ | ✅ | ✅ |
| Slack 채널(Webhooks) 추가·삭제 | ❌ | ✅ | ✅ |
| 멤버 초대·내보내기·역할 변경(owner 제외) | ❌ | ✅ | ✅ |
| workspace 이름 변경·삭제, owner 넘기기 | ❌ | ❌ | ✅ |

- 마지막 owner는 나가거나 역할을 내릴 수 없습니다(먼저 다른 사람에게 owner를 넘김).
- **사이트 관리자**(`users.is_site_admin`): `.env`로 만든 첫 계정. 모든 workspace 목록 보기, 계정 잠금/비밀번호 초기화. 데모 운영용.

## 6.3 데이터 (SQLite, `shared/db.py` · `shared/task_store.py`)

### 새 표

```sql
users(id, username UNIQUE, display_name, password_hash, is_site_admin, is_active,
      last_workspace_id, created_at, updated_at)
sessions(id_hash PRIMARY KEY, user_id, created_at, expires_at, last_seen_at, user_agent)
workspaces(id, name, created_by, created_at)
memberships(workspace_id, user_id, role, created_at, PRIMARY KEY(workspace_id, user_id))
invites(id, workspace_id, token_hash UNIQUE, role, created_by, expires_at, max_uses, uses, revoked, created_at)
login_attempts(key, failed_count, locked_until)   -- 아이디·IP별 잠금
```

- 비밀번호: `hashlib.scrypt`(n=2^14, r=8, p=1, salt 16바이트) → `scrypt$n$r$p$salt$hash`. 추가 패키지 없음.
- 세션·초대 토큰: `secrets.token_urlsafe(32)`. **DB에는 SHA-256 해시만** 저장(유출돼도 바로 못 씀).

### 기존 표에 칸 추가 (`ALTER TABLE ... ADD COLUMN`, 기존 `series_id`·`headline` 추가 방식과 같음)

| 표 | 추가 칸 | 비고 |
|---|---|---|
| meetings | `workspace_id` | 자식 표(voice_profiles, meeting_speakers, auto_speakers)는 meeting을 통해 확인 |
| recurring_meetings | `workspace_id` | tracked_tasks, task_* 는 series/meeting을 통해 확인 |
| speaker_profiles | `workspace_id` | `speaker_key` UNIQUE → `(workspace_id, speaker_key)` UNIQUE로 바꿈(표 재생성 필요) |
| slack_channels | `workspace_id` | `name` UNIQUE → `(workspace_id, name)` UNIQUE(표 재생성) |
| chat_messages | `workspace_id`, `user_id` | 대화 목록은 (workspace, user)로 거름 |

### 기존 데이터 옮기기 (서버 시작 때 한 번, 트랜잭션)

1. 사용자가 하나도 없고 `.env`에 `ADMIN_USERNAME`/`ADMIN_PASSWORD`가 있으면 사이트 관리자 계정 생성.
2. workspace가 없으면 **"Default workspace"** 생성, 관리자를 owner로.
3. `workspace_id`가 NULL인 모든 행을 Default workspace로, `chat_messages.user_id`가 NULL인 행은 관리자로.
4. UNIQUE가 바뀌는 두 표는 새 표 생성 → 복사 → 이름 교체.
5. 시작 전 `data/meeting.db`를 `data/meeting.db.bak-YYYYMMDD`로 복사(되돌리기용).

## 6.4 백엔드

### 인증 (새 파일 `backend/app/auth.py`)

- `current_user(request)`: 쿠키 `mr_session` → 세션 해시 조회 → 만료·비활성 확인 → user. 없으면 401.
  세션 유효 14일(`SESSION_DAYS`), 마지막 사용 후 갱신(슬라이딩), 하루 한 번만 DB 쓰기.
- `current_workspace(request, user)`: `X-Workspace` 헤더 → membership 확인 → `(workspace, role)`. 아니면 403.
- `require_role("admin")` 같은 의존성으로 역할 검사.
- **전역 미들웨어**: `/api/v1/auth/*`(로그인·초대 확인·가입), `/health` 말고는 전부 로그인 필요.
  화면만 막는 게 아니라 API 직접 호출도 막힘.
- 쿠키: `HttpOnly`, `SameSite=Lax`, `Path=/`, HTTPS면 `Secure`(`COOKIE_SECURE=auto`).
- **CSRF**: 상태를 바꾸는 요청(POST/PUT/PATCH/DELETE)은 `Origin`이 `ALLOWED_ORIGINS`에 있어야 하고
  `X-Requested-With: meetcap` 헤더가 있어야 함(화면의 `request()`가 붙임). 지금의 `allow_origins=["*"]` CORS는 좁힘.
- **로그인 실패 제한**: 같은 아이디 또는 IP로 5번 실패 → 1분 잠금, 이후 두 배씩(최대 15분). 실패 문구는 "아이디 또는 비밀번호가 틀렸습니다" 하나로 통일.

### 새 API

```
POST /api/v1/auth/login            {username, password}  → 쿠키 설정, {user, workspaces}
POST /api/v1/auth/logout           → 세션 삭제
GET  /api/v1/auth/me               → {user, workspaces:[{id,name,role}], last_workspace_id}
POST /api/v1/auth/password         {current, new}  (다른 세션 모두 끊음)
GET  /api/v1/auth/invite/{token}   → {workspace_name, role, valid}   (로그인 없이)
POST /api/v1/auth/invite/{token}/accept  가입 {username, display_name, password} 또는 로그인 상태로 수락

GET/POST   /api/v1/workspaces                  내 목록 / 새로 만들기(만든 사람 owner)
PATCH/DELETE /api/v1/workspaces/{id}           이름 변경 / 삭제(owner, 이름 다시 입력해 확인)
GET    /api/v1/workspaces/{id}/members         멤버 목록
PATCH  /api/v1/workspaces/{id}/members/{uid}   역할 변경
DELETE /api/v1/workspaces/{id}/members/{uid}   내보내기(본인은 "나가기")
GET/POST /api/v1/workspaces/{id}/invites       초대 링크 목록 / 만들기 {role, days=7, max_uses}
DELETE /api/v1/workspaces/{id}/invites/{iid}   초대 취소
```

### 기존 API를 workspace 안으로 (`backend/app/main.py`, `shared/db.py`)

- **목록·검색**: `list_meetings`, `search_meetings`, `list_series`, `list_speaker_profiles`, `list_slack_channels`,
  `list_chat_sessions`에 `workspace_id`(채팅은 `user_id`도) 인자 추가.
- **id로 여는 모든 경로**(`/meetings/{id}/…`, `/series/{id}`, `/speakers/{id}`, `/slack/channels/{id}`, `/chat/{session}`):
  공통 함수 `owned_meeting(meeting_id, ws)` 등으로 **다른 workspace 것이면 404**(존재 여부도 숨김).
- **만들기**: `create_meeting`, `create_series`, `add_speaker_profile`, `add_slack_channel`, `add_chat_message`에 workspace 넣기.
  회의를 정기 회의 회차로 만들 때·저장 화자를 회의에 붙일 때 **같은 workspace인지** 확인.
- **챗봇** (`backend/app/graph/chat.py`): 회의 검색과 답변 근거를 현재 workspace 회의로만 제한. 가장 중요한 누수 지점.
- **잡**(`/jobs/*`): 잡을 만든 workspace를 기록하고 다른 workspace에서는 조회 불가.
- **오디오 파일**: 경로는 meeting_id 기준 그대로. 파일을 직접 내려주는 API가 생기면 같은 확인을 거침.
- **장치 녹음** (`/capture/*`, `require_local_app`): 서버 PC 한 대 기준이라 **전체에서 동시에 한 회의**만. 다른 workspace가
  녹음 중이면 "다른 팀이 녹음 중" 오류. 터널로 들어온 원격 사용자는 지금처럼 장치 녹음 불가(마이크·업로드만).
- **ASR 서버(:8001)**: 지금은 화면이 `/asr/*`로 **직접** 부름(인증 없음). 백엔드에 `/api/v1/asr/*` 프록시를 두고
  로그인을 확인한 뒤 넘기며, ASR 포트는 외부에 열지 않음(127.0.0.1 바인딩).
- **MCP 서버** (`mcp_server/server.py`): 백엔드 API를 부르므로 그대로면 401. `MCP_API_TOKEN`(사이트 관리자 전용,
  `.env`) + `MCP_WORKSPACE_ID`로 한 workspace만 보게 함. 데모 배포에서는 끔.

## 6.5 화면 (`web/`)

- **로그인 화면** (`/login`): 아이디·비밀번호. 성공 시 원래 가려던 주소로.
- **초대 화면** (`/invite/<token>`): "Sales팀에 초대되었습니다 (member)". 계정 없으면 가입 폼, 있으면 로그인 후 "Join".
- **앱 시작**: `GET /auth/me` 먼저 → 401이면 로그인 화면. 모든 요청은 `credentials: "same-origin"` + `X-Workspace`.
  어떤 요청이든 401이 오면 로그인 화면으로(세션 만료).
- **헤더**: 브랜드 옆 **workspace 전환 메뉴** `Sales팀 ▾` (내 workspace 목록, "+ New workspace").
  오른쪽 `New Meeting` 옆에 이름 이니셜 버튼 → Profile, Log out.
  전환하면 회의 목록·선택·채팅·Slack 채널 등 workspace별 상태를 모두 비우고 다시 불러옴(`App.tsx`의 `refresh`).
- **Settings 메뉴 추가**: `Workspace`(이름, 삭제, 나가기) · `Members`(목록, 역할, 초대 링크 만들기·복사·취소).
  역할에 따라 버튼 숨김(서버도 막음). Profile에 표시 이름·비밀번호 변경.
- 역할 때문에 못 하는 동작(예: member의 회의 삭제)은 버튼을 숨기거나 "admin만 할 수 있습니다"로 안내.
- `web/src/prefs.ts`의 Profile 이름(localStorage)은 계정 이름으로 대체, "내 저장 목소리"는 workspace별로 기억.

## 6.6 설정 (`.env`, `shared/config.py`)

```
ADMIN_USERNAME=lucas            # 첫 실행 때만 사이트 관리자 생성
ADMIN_PASSWORD=...              # 생성 후에는 DB 비밀번호를 씀(로그인 후 변경 권장)
SESSION_DAYS=14
COOKIE_SECURE=auto              # auto | true | false
ALLOWED_ORIGINS=http://localhost:5173,https://demo.example.com
AUTH_REQUIRED=true              # 로컬 개발용으로만 false 허용(경고 출력)
```

## 6.7 단계

| 단계 | 내용 | 끝났다는 기준 |
|---|---|---|
| **1. 계정·로그인** | users·sessions·login_attempts 표, `auth.py`, 미들웨어, 로그인/로그아웃/me/비밀번호 API, 로그인 화면, 401 처리, ASR 프록시, CORS·CSRF | 로그인 없이 API·화면 모두 막힘. 로그인 후 지금 기능 전부 동작 |
| **2. Workspace로 나누기** | workspaces·memberships 표, 기존 표 칸 추가·옮기기·백업, 모든 조회·생성·id 접근 범위 제한, 챗봇 범위, 잡 범위, 헤더 전환 메뉴, 새 workspace 만들기 | 두 workspace 사이에 어떤 데이터도 보이거나 바뀌지 않음(아래 테스트) |
| **3. 멤버·초대** | invites 표, 초대 링크·가입 화면, Members·Workspace 설정, 역할 검사, 마지막 owner 보호 | 초대 링크로 가입→그 workspace만 보임, 역할별 버튼·API 제한 |

각 단계는 따로 동작하는 상태로 끝냅니다(1단계만 끝나도 "로그인 있는 단일 공간" 데모 가능).

## 6.8 테스트

- 별도 DB(`DATABASE_PATH`=임시 폴더), 포트 8010/8011. 실제 `data/meeting.db`는 옮기기 테스트도 **복사본**으로.
- `fastapi.testclient`로 자동 테스트 스크립트(`scripts/test_auth.py` 정도):
  - 로그인 없이 모든 `/api/v1/*` 경로 → 401 (경로 목록을 앱에서 뽑아 전수 검사).
  - 틀린 비밀번호 5번 → 잠금. 세션 만료·로그아웃 후 → 401. 비밀번호 변경 후 다른 세션 → 401.
  - workspace A 사용자로 B의 회의·정기 회의·화자·채널·채팅·잡 id 접근 → 404. 목록·검색·챗봇 답 근거에 B 데이터 없음.
  - 다른 workspace의 저장 화자/정기 회의를 회의에 붙이기 → 거부.
  - member로 삭제·채널 추가·초대 → 403. 마지막 owner 강등·나가기 → 거부.
  - 초대: 만료·취소·횟수 초과 → 거부. 수락 후 해당 workspace만 보임.
  - CSRF: 다른 Origin의 POST → 403.
  - 옮기기: 지금 DB 복사본으로 시작 → 모든 행이 Default workspace, 개수 동일.
- 화면: `npx tsc --noEmit`, `npx vite build`, 브라우저로 로그인→전환→초대 흐름 확인.

## 6.9 정한 것

1. 회의 삭제(·저장 화자 삭제·Slack 채널 관리)는 **admin 이상만**. ✅ 확정
2. 채팅 기록은 **사람마다 따로**. ✅ 확정
3. 첫 관리자 아이디: **아직 미정**. 코드에는 고정하지 않고 `.env`의 `ADMIN_USERNAME`으로 받음(비우면 `admin`).
   첫 실행 전에만 정하면 되고, 나중에 Profile에서 표시 이름은 언제든 바꿀 수 있음.
4. 로그인 유지 기간: **마지막 사용 후 14일**(그 안에 한 번이라도 쓰면 다시 14일로 연장). 로그아웃하면 즉시 끝. `SESSION_DAYS`로 변경 가능.

## 6.10 진행 기록

- 2026-12-01: 계획 작성. 6.9 결정(삭제 admin 이상, 채팅 개인별, 유지 14일 연장식, 관리자 아이디는 .env로 나중에).
- 2026-12-01: **1단계 완료.** `shared/auth_store.py`(users·sessions·login_attempts, scrypt), `backend/app/auth.py`(미들웨어·로그인 API·CSRF·잠금·MCP 토큰),
  `backend/app/asr_proxy.py`(/api/v1/asr/* → ASR, Vite /asr 직통 제거), CORS를 ALLOWED_ORIGINS로. 화면: `web/src/auth.tsx`(AuthGate), 로그인 화면,
  헤더 사용자 칩·로그아웃, Profile에 이름(계정)·비밀번호 변경. 테스트: 로그인 없이 모든 /api 경로 401(전수), CSRF 403, 5회 실패 잠금 429,
  비밀번호 변경 시 다른 세션 끊김, 세션 토큰 원문 미저장, MCP 토큰, ASR 중계(파일 크기 일치). 브라우저 확인은 아직.
  1단계 범위 밖으로 남은 것: 계정 추가 화면(3단계 초대 링크로), 사이트 관리자 기능.
- 2026-12-01: **회원가입 추가**(요청에 따라 계획의 "공개 가입 없음"을 바꿈). `GET/POST /api/v1/auth/signup`, 로그인 화면의 Create one.
  `SIGNUP_ENABLED`(기본 true), `SIGNUP_CODE`(있으면 코드 필수, 틀리면 로그인과 같은 잠금). 가입하면 바로 로그인, 일반 계정(관리자 아님).
  주의: 2단계 전까지는 가입자가 모든 회의를 봄. 3단계 초대 링크와 함께 가입 방식을 다시 정할 것.
- 2026-12-16: **2단계를 "계정별 분리"로 먼저 함**(요청: 모든 계정은 서로의 데이터를 볼 수 없음). workspace 없이 `owner_id`(= users.id)로 나눔:
  meetings·recurring_meetings·speaker_profiles·chat_messages에 칸 추가(speaker_profiles는 `(owner_id, speaker_key)` UNIQUE로 재생성),
  옛 행은 백업 후 첫 사이트 관리자 것으로. 목록·검색·챗봇은 내 것만, 주소의 id는 `main.py` `_guard_ids`(앱 전체 dependency)가 확인해 남의 것은 404,
  작업·ASR 작업도 주인만. 사이트 관리자도 남의 데이터 불가. MCP 토큰은 `MCP_USERNAME`(비우면 첫 관리자) 계정으로.
  팀 workspace가 필요해지면 owner_id 대신 workspace_id로 거르는 쪽으로 넓힐 것. 테스트 `tests/test_account_isolation.py`.
