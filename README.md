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
- 서버로 가는 데이터: 계정 id/이름, 상태, 레벨, 캐릭터명, 직업·프로필·프록시 **이름**뿐. 이메일/비밀번호/세션 ID는 읽지도 보내지도 않는다.
- 사전 조건: 직업별 설정 프로필 이름 = 직업 이름, 모든 직업 프로필에서 컨트롤러 스크립트 켜짐, Auto Login 활성화, 런처에서 저장된 게임 프로필로 실행한 계정, 빈 캐릭터 슬롯.
- 밴 자동 감지는 없다(공식 근거 없음). 탭의 BAN 버튼, 또는 연속 실패 한도 초과 시 `ERROR` 로 격리한다.
- 테스트: `python tests/farm/test_farm.py` (단위), `pip install lupa && python tests/farm/run_integration.py` (서버 + 컨트롤러 + 가짜 Violet 전체 사이클).

## PC 초기 세팅 스크립트

`setup.cmd`는 대시보드의 `/setup.cmd`에서 토큰 없이 내려받을 수 있다. 더블클릭하면 설치 파일 6개를 받아
서명을 확인한 뒤 차례대로 무인 설치한다.

- 5개(VC++ 2013, VC++ v14, Nexon Launcher, Jump Desktop Connect, FixPing)는 이 저장소의 `installers/` 폴더에서 받는다.
  2026-12-05에 올린 고정 버전이며, 교체하려면 같은 이름으로 파일을 바꿔 커밋한다.
- Discord는 163MB로 GitHub의 파일당 100MB 제한을 넘어서 discord.com에서 최신 버전을 직접 받는다.
