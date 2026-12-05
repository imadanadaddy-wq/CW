# Proxy Check

IP 또는 HTTP 프록시를 두 가지로 검사하는 대시보드와 API.

- ip-api.com: `proxy` 값이 `false`인지 확인
- Scamalytics: fraud score(0~100)와 risk 조회

Python 표준 라이브러리만 사용하며 설치할 패키지가 없다.

## 로컬 실행

```
cp .env.example .env      # SCAMALYTICS_USERNAME, SCAMALYTICS_KEY 입력
python server.py          # http://127.0.0.1:8787
python proxycheck.py 8.8.8.8
```

## Railway 배포

저장소에 `Dockerfile`이 있어서 Railway가 그것으로 빌드한다. 서비스 변수에 아래를 넣는다.

| 변수 | 필수 | 설명 |
|---|---|---|
| `PROXYCHECK_TOKEN` | 예 | 대시보드와 API 접속 토큰. 없으면 서버가 시작을 거부한다 |
| `SCAMALYTICS_USERNAME` | 예 | Scamalytics 계정 이름 |
| `SCAMALYTICS_KEY` | 예 | Scamalytics API 키 |
| `SCAMALYTICS_REGION` | 아니오 | `us`(기본) 또는 `eu` |
| `SCAMALYTICS_MAX_SCORE` | 아니오 | 넣으면 이 점수 초과 시 실패 처리 |
| `SCAMALYTICS_TEST_MODE` | 아니오 | `1`이면 크레딧 차감 없는 테스트 모드 |

서버는 플랫폼이 넣어주는 `PORT` 변수를 읽어 `0.0.0.0`에서 연다. 상태 확인 경로는 `/api/health`.

`.env` 파일은 `.gitignore`에 들어 있다. 키를 저장소에 올리지 말 것.

## API

`/api/health`를 뺀 모든 경로는 `Authorization: Bearer <PROXYCHECK_TOKEN>` 헤더가 필요하다.

```
GET  /api/ip-api?ip=1.2.3.4
GET  /api/scamalytics?ip=1.2.3.4
GET  /api/proxy-check?ip=1.2.3.4
POST /api/proxy-check     {"targets": ["1.2.3.4", "host:port:user:pass"]}
```

프록시는 HTTP 프록시만 지원한다(SOCKS 미지원). 한 번에 최대 50개.

## 제한

- ip-api.com 무료판은 분당 45회, HTTP 전용. 이 한도는 서버의 IP 기준이라 Railway의 공유 출구 IP에서는 더 빨리 걸릴 수 있다.
- 결과는 IP별로 10분간 메모리에 캐시된다(`PROXYCHECK_CACHE_TTL_SECONDS`).

## 계정 파밍 (Violet 컨트롤러)

대시보드의 **계정 파밍** 탭과 `lua/farm_controller.lua` 가 한 쌍이다. 컨트롤러는 게임 클라이언트 안에서 상태만 보고하고, 다음에 뭘 할지는 서버(`farm.py`)가 정해서 돌려준다.

사이클: NEW/ON 계정 → 랜덤 직업(마법사 계열 제외, 탭에서 변경) 캐릭터 생성 → 직업 프로필 장착 → 목표 레벨(기본 15) → `WAIT` 표시 후 다음 계정으로 전환 → 72시간 뒤 `ON` → 더 돌릴 계정이 없으면 WAIT 계정을 1~3시간(랜덤) 러닝하고 종료.

- API: `/api/farm/*` 전부 `Authorization: Bearer <PROXYCHECK_TOKEN>` 필요. 상태는 `PROXYCHECK_DATA_DIR/farm_state.json` 에 저장되므로 볼륨이 붙어 있으면 재배포해도 유지된다.
- 설치: `lua/farm_controller.lua` 의 `SERVER`(기본 `https://hcw.up.railway.app`)와 `TOKEN`(= `PROXYCHECK_TOKEN`)을 채워서 Violet 스크립트로 올린다.
- 컨트롤러가 서버로 보내는 데이터: 계정 id/이름, 상태, 레벨, 캐릭터명, 직업·프로필·프록시 **이름**뿐(세션 ID는 읽지도 보내지도 않는다). 반대로 서버가 `create` op로 내려주는 비밀번호는 `core.game_profiles`에만 넘기고 로그에 남기지 않는다.
- 사전 조건: 직업별 설정 프로필 이름 = 직업 이름, 모든 직업 프로필에서 컨트롤러 스크립트 켜짐, Auto Login 활성화, 런처에서 저장된 게임 프로필로 실행한 계정, 빈 캐릭터 슬롯.
- **웹 LAUNCH (Firefox 에이전트)**: 서버가 `/api/fleet/web` 응답의 `launch`에 지금 켤 프로필 `{pc, profile, login}`을 최대 3개 내려준다(그 시각 자리의 계정, 밴·정지 제외, 사이트가 `Active on N`으로 보여주는 실행 중 프로필 제외, 같은 계정은 2분에 한 번). **첫 실행은 항상 이 경로**다(타워의 `core.game_profiles.launch`는 ok를 돌려주고도 게임이 안 떴다 — 그래서 타워는 launch op를 받지 않고 `LAUNCH_VIA_WEB`로 막혀 있다). 에이전트는 `--launch`가 있으면(`run_read.cmd`에 들어 있음) 실제로, 없으면 드라이런(누를 예정만 출력)으로 그 PC 페이지에서 해당 카드의 Launch를 누른다. 카드는 이름(첫 줄)이 `profName`(없으면 로그인 ID)과 같은 것만 누른다. 대량 밴 정지 중에는 비어 있다. 
- **지금 켜기 · 새로고침 버튼**: 관리 › 그룹 상세에 계정별 `지금 켜기`와 `그룹 지금 켜기`가 있고(스케줄과 상관없이, 이미 켜진 프로필·전체 정지 중은 제외), MAIN 위에 `새로고침`이 있다. 둘 다 `/api/fleet/force`로 서버에 요청만 남기고, 에이전트가 대기 중 5초마다 `{ask:true}`로 물어봐 바로 Launch를 누르거나(`launch`) 읽기 대기를 끊고 새로 읽는다(`readNow`). 10분 안에 못 가져간 요청은 버린다.
- **대량 밴 정지**: Firefox 에이전트가 보고한 프로필 중 **최근 1시간에 새로 밴이 5건 이상** 늘면 서버가 전체 정지한다(처음 본 밴은 기준선이라 세지 않음). 정지 중에는 모든 클라이언트에 `finish(terminate)`가 내려가고 새 실행·프로필 생성이 막히며, MAIN에 빨간 띠와 `정지 해제` 버튼이 뜬다. 해제하면 그 시점의 밴은 확인한 것으로 처리되고, 닫힌 게임은 자동으로 다시 열리지 않으니 스케줄이 다시 이어지는 걸 확인한다. `/api/fleet/halt` `{action: halt|resume}`.
- 밴 자동 감지는 없다(공식 근거 없음). 관리 탭의 `밴 표시`(계정·프록시), 또는 연속 실패 한도 초과 시 `ERROR` 로 격리한다.
- 테스트: `python tests/farm/test_farm.py` (단위), `pip install lupa && python tests/farm/run_integration.py` (서버 + 컨트롤러 + 가짜 Violet 전체 사이클).

### DASH: PC · 세션 · 3교대

`lua/farm_controller.lua` 의 `PC_ID` 를 1 이상으로 두면 **PC 모드**가 된다(0이면 위의 단일 클라이언트 전환 방식). 한 클라이언트는 자기 게임 프로필(`core.game_profiles.get_current()`)의 계정 하나만 맡고 계정 전환은 하지 않는다.

- PC 번호 > 세션(`1-1` … `1-10`) > 세션당 계정 3개. 세션은 한 번에 클라이언트 하나만 돌린다.
- 화면은 세 탭이다. **MAIN**: 확인 필요 알림 줄, PC 켜짐 / 세션 활성 / 계정 진척도, PC별 카드, 레벨링 진행 · 곧 ON이 되는 계정 · 이벤트 로그(계정별 카드는 없다). 설정은 맨 아래 접힌 칸. **PART**: PC를 고르면 그 PC의 세션이 세로로 늘어서고, 0~24시를 한 칸(1시간)씩 나눈 막대에 교대 1~3이 색으로 나뉜다(자정을 넘는 교대는 양끝에 `←`/`→`). 줄을 누르면 그 세션의 계정 3개가 보인다. **관리**: `계정` / `프록시` / `그룹`.
- **관리 › 계정 · 프록시**: 붙여넣기 칸과 숫자 요약(등록 / 그룹에 배치 / 미배치·미사용 / 밴·오류 / Violet 연결)만 있고 목록은 없다. **계정 탭은 `계정ID:PW`만** 읽고(뒤 칸은 무시), **프록시 탭의 `IP:PORT:ID:PW`** 줄에서 프록시 로그인을 읽는다. 둘 다 서버(Railway)의 **암호화 저장소**(`/data/secrets.enc`, Fernet, 키는 `SECRETS_KEY` 또는 `PROXYCHECK_TOKEN`에서 유도)로 가고, 비밀번호 없는 줄은 ID/IP:PORT만 간다. 저장된 비밀값은 화면·상태 응답·배치 내보내기·undo·로그 어디에도 다시 나오지 않는다(쓰기 전용). **프로필 만들기** 패널: PC·**그룹 수**·프록시 종류를 정하고 시작하면 서버가 그룹 순서대로 타워에 `create` op를 한 번에 1개씩 내려 `create_proxy` → `create`(이름=`묶음-세션_로그인` 예 `3-2_acc1`, 이메일=계정 ID, 프록시=그룹의 프록시)를 실행한다. 그룹이 먼저 있어야 한다(시간당 25개, 계정당 프로필 500개 한도 근처에서 중지, 이미 있는 이름은 건너뜀). `Ctrl+Enter`로 등록. 붙여넣은 줄을 **밴 표시 / 밴 해제**할 수 있다(자동 밴 감지는 없으므로 프록시 밴은 이렇게 알려준다).
- **정리**(확인창 뒤 실행): 밴/오류 삭제, 미배치·미사용 삭제, Violet에서 못 찾은 것 삭제(Violet이 목록을 보낸 적이 없으면 거부), 붙여넣은 목록에 없는 것 삭제, 전체 삭제. 누르면 먼저 서버가 개수만 세어(`dry`) 확인창에 정확한 수와 영향받는 그룹 수를 보여준다. 지운 뒤 30분 동안 **되돌리기**(1단계)가 된다.
- **관리 › 그룹**: `10묶음 × n`, `3묶음 × n`, `1묶음 × n`을 정하면 **그만큼만** 만든다(묶음 k = 세션 k개, 세션 1개 = 계정 3 + 프록시 1). 필요한 수와 쓸 수 있는 수(미배치 계정, 미사용 프록시, 밴 제외)를 보여주고, 모자라면 만들기가 막히며 얼마나 모자란지 알려준다. 이름은 `묶음-세션`(`1-1`, `1-2`, `2-1` …). 목록은 번호 칩만 보이고, 누르면 자리 · 계정 3 · 프록시 · 상태가 뜬다.
- 묶음 안의 세션마다 계정 3 + 프록시 1이 하위 그룹이다. 계정 하나가 밴/오류이거나 **프록시가 밴 표시**되면 그 번호만 빠지고 같은 묶음의 나머지는 계속 돈다. 빠진 자리는 자리 없이 기다리던 그룹이 이어받고, PC/세션을 줄여 자리가 없어진 그룹도 빈 세션이 생기면 자동으로 다시 앉는다. 상세에서 `이 그룹 해제` · `밴 계정 삭제` · `빈자리 채우기`(미배치 계정으로) · `프록시 교체`(미사용 프록시 중 선택) · 계정/프록시 `밴` 표시를 한다.
- 그 밖에: `번호 정리`(묶음 번호를 1부터 다시), `배치 내보내기 / 가져오기`(계정 ID · 프록시 IP:PORT · 그룹 배치만 든 JSON, 백업·이전용), `변경 기록`(대시보드에서 바꾼 일 최근 200건).
- API: `GET /api/fleet/state?v=main|part|manage|group`(`&pc=N`, `&id=N`), `GET /api/fleet/export`, `POST /api/fleet/group`(`create {b10,b3,b1}` / `release` / `remove_bundle` / `clear` / `delete_bad` / `fill` / `fill_all` / `replace_proxy` / `renumber`), `POST /api/fleet/cleanup`(`target`, `what`, `keep`, `dry`), `/api/fleet/mark`, `/api/fleet/undo`, `/api/fleet/layout`.
- 가벼움: 탭마다 필요한 조각만 받는다(관리 탭은 숫자와 번호 칩만, PART는 고른 PC만). 서버는 화면 조각을 1.5초 동안 재사용하고 `ETag`를 붙여, 바뀐 게 없으면 `304`(본문 없음)로 답하며 본문은 gzip으로 보낸다. 브라우저는 바뀐 칸만 다시 그리고(PC 카드·세션 줄·묶음은 항목 단위), 화면이 숨겨지면 폴링을 멈추고, 서버가 느리면 마지막 화면을 유지한 채 간격을 5초→최대 30초로 늘린다. 저장은 2초 묶음으로 잠금 밖에서 쓰고, 재배포(SIGTERM) 때 마지막 상태를 쓰고 내려간다.
- 측정(계정 600 · PC 20 × 세션 10 · 그룹 200, 컨트롤러 보고 초당 40건, `python tests/farm/bench_fleet.py --browser`): 폴링 1회 전송량 MAIN 454KB → 1.1KB(변화 없으면 304), PART 216KB → 1.8KB, 관리 162KB → 1.8KB. 20초 동안 브라우저 메인 스레드 작업 MAIN 458ms → 18ms, PART 135ms → 19ms, 관리 103ms → 16ms.
- Violet 프로필과의 연결은 이름으로 한다: 프로필 이름이 계정 ID와 같거나, Violet이 가린 `ab***@example.com` 형태가 ID와 맞을 때. 여러 개 맞으면 추측하지 않고 "프로필 여러 개 일치"로 표시한다.
- 하루 24시간을 세션의 3계정이 나눠 쓴다. 블록 길이는 매일 달라지지만(5.5~10.5시간) 계정당 주간 합계는 56시간이고, 시작 시각은 같은 시간대 근처에 머문다. 블록 양 끝에 0~15분의 무작위 여유가 있어 실제 러닝은 하루 평균 약 7.5~8시간이다.
- 시간표는 서버가 계산하고 재시작해도 같다. 자리가 빈 세션은 대기열의 계정으로 채우고, BANNED 계정은 자리에서 빠진다.
- 클라이언트는 PC마다 **하나만 손으로** 켠다(웹의 LAUNCH). 그 클라이언트가 서버 지시를 받아 같은 PC에서 `core.game_profiles.launch` 로 나머지를 띄운다(Violet 제한: 한 번에 5개, 이후 초당 1개). 자기 차례가 아닌 클라이언트는 교대할 클라이언트가 접속하면 스스로 종료한다. PC의 마지막 클라이언트는 다음 계정을 띄워야 하므로 남아 있는다.
- 계정 생애주기는 그대로다: NEW/ON 이면 자기 시간에 캐릭터를 만들고 목표 레벨까지 올린 뒤 WAIT. WAIT 계정은 자기 시간 동안 그 캐릭터로 러닝한다. 72시간 뒤 ON.
- 테스트: `python tests/farm/test_fleet.py`, `python tests/farm/test_http_fleet.py`, `python tests/farm/run_fleet_lua.py` (lupa 필요), `python tests/farm/e2e_dash.py` (playwright + chromium, 화면 전체 흐름과 비밀번호가 `/api/fleet/secrets` 밖으로 나가거나 상태 응답으로 돌아오지 않는지 확인), `python tests/farm/run_create_lua.py` (lupa + cryptography, 프로필 생성 op).

### 숨김 잠금 (로고 클릭)

`FARM_UNLOCK_PATTERN` 환경 변수(숫자 3~16자리)를 설정하면 `/` 는 로고만 있는 빈 화면이 되고 대시보드 HTML·토큰은 어디에도 노출되지 않는다.

- 로고를 위치 상관없이 연속 5번 클릭하면 열린다(클릭 간격 2.5초 이내). `FARM_UNLOCK_PATTERN=00000` 로 설정한다.
- 맞으면 서버가 토큰을 돌려주고 브라우저 localStorage(`proxycheck-token`)에 저장한다. 이후 그 브라우저는 바로 열린다. 틀리면 아무 반응이 없다.
- 전체 5회 실패 시 15분간 잠금(429). 대시보드 본문은 `/api/app`(토큰 필요)에서 내려간다.
- 헤더의 **토큰 복사** 버튼으로 `lua/farm_controller.lua` 의 `TOKEN` 에 붙여 넣을 값을 얻는다.
- 작은 비밀번호 수준이다(은폐 + 시도 제한). 패턴을 바꾸려면 변수를 바꾸고 재배포한다. 변수를 비우면 잠금 없이 원래 화면으로 돌아간다.
- 테스트: `python tests/farm/test_unlock.py`

## PC 초기 세팅 스크립트

`setup.cmd`는 대시보드의 `/setup.cmd`에서 토큰 없이 내려받을 수 있다. 더블클릭하면 설치 파일 6개를 받아
서명을 확인한 뒤 차례대로 무인 설치한다.

- 5개(VC++ 2013, VC++ v14, Nexon Launcher, Jump Desktop Connect, FixPing)는 이 저장소의 `installers/` 폴더에서 받는다.
  2026-12-05에 올린 고정 버전이며, 교체하려면 같은 이름으로 파일을 바꿔 커밋한다.
- Discord는 163MB로 GitHub의 파일당 100MB 제한을 넘어서 discord.com에서 최신 버전을 직접 받는다.

- 관리 › 계정/프록시에는 **검색해서 지우기**가 있다. 일부만 입력하면 서버가 찾아 주고(`GET /api/fleet/find`, 최대 30줄), 한 줄씩 삭제하거나 검색된 것 모두 삭제할 수 있다. 삭제 전 확인창에 개수와 영향받는 그룹 수가 뜨고 30분 안에는 되돌릴 수 있다.

- 실행 실패 문구: `core.game_profiles.launch` 결과가 실패하면 컨트롤러가 `result.message`(Violet의 사용자용 문구, 300자까지)를 서버로 보낸다. 서버는 이벤트 로그와 계정에 저장하고 관리 › 그룹 상세에 "실행 실패"로 보여 준다. 밴 문구가 오는지는 실제 Violet에서 확인 전이라 자동 밴 처리는 하지 않는다.
