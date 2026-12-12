# 경주 시절 허브 (2026-12-12에 걷어냄)

형: "불필요한 것들은 다 레거시로 냅두고 다 없애. 지금 기조에 맞지 않는 것은 다 없애도 돼."
지금 기조: 모든 RACER 씨프, CAR 1대 육성, ENTRY 3교대, 경주 없음.

여기 있는 파일은 걷어내기 직전 그대로예요. 서버는 이 폴더를 읽지 않고, Dockerfile에도 들어가지 않아요.

- `fleet.py`, `server.py`: 집결(`gather_set`, `_gather_cmd`, `_gather_view`), 드롭 이전 · 메소 이전(`xfer_set`, `_xfer_*`), 타워 줍기(`loot`)
- `mirror.py`, `naming.json`: RACER 성격(`trait`, `traits`)
- `farm.py`: 씨프 고정 직전 (직업 랜덤)
- `lua/farm_controller.lua`(0.11.1), `lua/farm_controller_0.10.5.lua`(집결 · 이전이 있던 마지막 루아)
- `tests/`: 걷어낸 기능의 테스트
- `sim/run_sim.py` (2026-12-13에 옮김): 경주 단계(NEWBIE/READY/CHALLENGE WEEK/FINAL DAY)·성격을 따라가는지 보던 12일 시뮬레이션. V1이 레벨링 모델로 바뀌어 단계 바꾸기(`/api/cars/force` READY 등)가 400으로 막히고, `--no-sim-tab`으로 돌려도 성격·단계 거짓 경보만 나와서 옮겼어요.

되돌리려면 이 파일들을 제자리로 복사하고 git 기록(이 폴더가 생긴 PR)을 참고하세요.
