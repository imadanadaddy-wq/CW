# Hyeong dash

토큰으로 보호되는 작은 대시보드 웹서버. Python 표준 라이브러리와 `cryptography`만 쓴다.

지금 있는 기능:

- 대시보드 페이지와 서버 상태 표시
- 로고만 보이는 잠금 화면 (클릭 패턴으로 토큰 받기)
- Discord 웹훅 알림 설정 (주소는 암호화 저장, 다시 보여주지 않음)

## 로컬 실행

```
cp .env.example .env
pip install 'cryptography>=42'
python server.py          # http://127.0.0.1:8787
```

## Railway 배포

저장소의 `Dockerfile`로 빌드한다. 서비스 변수:

| 변수 | 필수 | 설명 |
|---|---|---|
| `PROXYCHECK_TOKEN` | 예 | 대시보드와 API 접속 토큰. 없으면 서버가 시작을 거부한다 |
| `PROXYCHECK_DATA_DIR` | 아니오 | 볼륨 경로. 암호화된 비밀값 파일을 여기에 저장한다 |
| `FARM_UNLOCK_PATTERN` | 아니오 | 숫자 3~16자리. 넣으면 첫 화면은 로고만 보이고, 이 패턴을 눌러야 대시보드가 열린다 |
| `SECRETS_KEY` | 아니오 | 비밀값 저장소 키. 없으면 `PROXYCHECK_TOKEN`을 쓴다 |
| `DISCORD_WEBHOOK_URL` | 아니오 | Discord 웹훅 주소(비밀값). 대시보드에서 저장해도 된다 |

서버는 플랫폼이 넣어주는 `PORT` 변수를 읽어 `0.0.0.0`에서 연다. 상태 확인 경로는 `/api/health`.

`.env` 파일은 `.gitignore`에 들어 있다. 키를 저장소에 올리지 말 것.

## API

`/api/health`와 `/api/unlock`을 뺀 모든 경로는 `Authorization: Bearer <PROXYCHECK_TOKEN>` 헤더가 필요하다.

```
GET  /api/health
GET  /api/app
POST /api/unlock      {"pattern": "..."}
GET  /api/webhook
POST /api/webhook     {"action": "set", "url": "..."} | {"action": "clear"} | {"action": "test"}
```
