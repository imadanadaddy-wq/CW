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

### DASH: PC · 세션 · 3교대

`lua/farm_controller.lua` 의 `PC_ID` 를 1 이상으로 두면 **PC 모드**가 된다(0이면 위의 단일 클라이언트 전환 방식). 한 클라이언트는 자기 게임 프로필(`core.game_profiles.get_current()`)의 계정 하나만 맡고 계정 전환은 하지 않는다.

- PC 번호 > 세션(`1-1` … `1-10`) > 세션당 계정 3개. 세션은 한 번에 클라이언트 하나만 돌린다.
- 화면은 세 탭이다. **MAIN**: PC 켜짐 / 세션 활성 / 계정 진척도 도넛·막대와 PC별 카드. **PART**: PC를 고르면 그 PC의 세션이 세로로 늘어서고, 0~24시를 한 칸(1시간)씩 나눈 막대에 교대 1~3이 색으로 나뉜다(대략적인 하루 흐름, 자정을 넘는 교대는 양끝에 `←`/`→`로 이어 표시). **관리**: `계정` / `프록시` 두 칸.
- 관리는 `계정` / `프록시` / `그룹` 세 칸이다. 계정·프록시는 붙여넣기 한 줄씩 등록(서버로는 **계정 ID**와 **프록시 IP:PORT**만 간다. 비밀번호·이메일·프록시 로그인은 브라우저 밖으로 나가지 않는다).
- 그룹: 세션 1개 = 계정 3 + 프록시 1. 단위(1/3/5/10세션)를 골라 **자동 매칭**하면 미배정 계정과 미사용 프록시를 단위씩 묶어 세션에 앉힌다(`/api/fleet/group`). 그룹이 있으면 DASH는 그룹만 세션에 배정하고 프록시는 그룹의 것을 쓴다. 한 계정이 밴/오류가 되면 그 세션(계정 3 + 프록시)이 통째로 빠진다.
- 가벼움: 탭마다 필요한 조각만 받고(`/api/fleet/state?v=main|part|manage`), 화면이 숨겨지면 폴링을 멈추고, 긴 목록은 400줄·계정 카드는 60개로 자른다.
- Violet 프로필과의 연결은 이름으로 한다: 프로필 이름이 계정 ID와 같거나, Violet이 가린 `ab***@example.com` 형태가 ID와 맞을 때. 여러 개 맞으면 추측하지 않고 "프로필 여러 개 일치"로 표시한다.
- 하루 24시간을 세션의 3계정이 나눠 쓴다. 블록 길이는 매일 달라지지만(5.5~10.5시간) 계정당 주간 합계는 56시간이고, 시작 시각은 같은 시간대 근처에 머문다. 블록 양 끝에 0~15분의 무작위 여유가 있어 실제 러닝은 하루 평균 약 7.5~8시간이다.
- 시간표는 서버가 계산하고 재시작해도 같다. 자리가 빈 세션은 대기열의 계정으로 채우고, BANNED 계정은 자리에서 빠진다.
- 클라이언트는 PC마다 **하나만 손으로** 켠다(웹의 LAUNCH). 그 클라이언트가 서버 지시를 받아 같은 PC에서 `core.game_profiles.launch` 로 나머지를 띄운다(Violet 제한: 한 번에 5개, 이후 초당 1개). 자기 차례가 아닌 클라이언트는 교대할 클라이언트가 접속하면 스스로 종료한다. PC의 마지막 클라이언트는 다음 계정을 띄워야 하므로 남아 있는다.
- 계정 생애주기는 그대로다: NEW/ON 이면 자기 시간에 캐릭터를 만들고 목표 레벨까지 올린 뒤 WAIT. WAIT 계정은 자기 시간 동안 그 캐릭터로 러닝한다. 72시간 뒤 ON.
- 테스트: `python tests/farm/test_fleet.py`, `python tests/farm/run_fleet_lua.py` (lupa 필요).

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
