# Violet 웹 에이전트 (1단계: 읽기 전용)

Violet 웹 화면(컴퓨터 목록, 프로필 카드, 밴 안내)을 **읽기만** 합니다. 실행/종료는 하지 않습니다.

## 설치 (Windows, 한 번만)
```
pip install playwright
python -m playwright install firefox
```

## 실행
```
python violet_read.py
```
1. Firefox가 열리면 **직접 로그인**합니다. 비밀번호는 이 프로그램이 다루지 않습니다.
2. 로그인 상태는 이 폴더의 `firefox-profile`에 남아 다음부터는 로그인이 필요 없을 수 있습니다.
3. 온라인 컴퓨터의 프로필 카드를 읽어 `violet_dump.json`으로 저장하고 요약을 출력합니다. (`--all`: 오프라인 컴퓨터도 열기)

저장되는 것: 컴퓨터 이름과 온라인 여부, 프로필 이름, 마스킹된 이메일(`ab***@x.com`), 프록시 주소, 밴 안내 문구.
비밀번호, 전체 이메일, 세션 값은 읽지도 저장하지도 않습니다.

## 테스트
```
python agent/test_parse.py   # 실제 화면의 문구를 본뜬 모형 페이지로 파서를 검사
```
